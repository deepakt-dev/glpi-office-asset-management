"""Safe backup and restore using SQLite Online Backup API + ZIP manifest verification."""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.paths import AppPaths
from app.database.connection import DatabaseManager
from app.database.repositories.settings_repo import SettingsRepository


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class BackupError(RuntimeError):
    """Raised when a mandatory safety backup cannot be created or verified."""


class BackupService:
    """Create, verify, and safely restore timestamped backups of SQLite DB + documents."""

    def __init__(self, db: DatabaseManager, paths: AppPaths) -> None:
        self.db = db
        self.paths = paths
        self.settings = SettingsRepository(db)

    def list_backups(self) -> list[dict[str, Any]]:
        self.paths.backups_dir.mkdir(parents=True, exist_ok=True)
        items: list[dict[str, Any]] = []
        for zp in sorted(self.paths.backups_dir.glob("*.zip"), reverse=True):
            st = zp.stat()
            items.append(
                {
                    "filename": zp.name,
                    "path": str(zp),
                    "size_bytes": st.st_size,
                    "modified_at": datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S"),
                }
            )
        return items

    def create_backup(
        self,
        label: str = "manual",
        dest_dir: Path | None = None,
        apply_retention: bool = False,
        reason: str = "",
    ) -> dict[str, Any]:
        """Use sqlite3.Connection.backup() + documents folder + SHA256 manifest in a ZIP archive."""
        if not self.paths.db_path.exists():
            raise BackupError(f"Database file does not exist: {self.paths.db_path}")

        out_dir = Path(dest_dir) if dest_dir else self.paths.backups_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:18]
        safe_lbl = "".join(c if c.isalnum() or c in "-_" else "_" for c in label).strip("_") or "backup"
        zip_path = out_dir / f"iam_backup_{stamp}_{safe_lbl}.zip"
        reason_txt = (reason or label or "manual").strip()

        try:
            with tempfile.TemporaryDirectory() as tmp:
                tmp_db = Path(tmp) / "inventory.db"
                src_conn = sqlite3.connect(str(self.paths.db_path), timeout=30.0)
                dst_conn = sqlite3.connect(str(tmp_db))
                try:
                    src_conn.backup(dst_conn)
                finally:
                    dst_conn.close()
                    src_conn.close()

                stats = self._quick_db_stats(tmp_db)
                asset_cnt = stats["asset_count"]
                db_bytes = tmp_db.read_bytes()
                checksums: dict[str, str] = {"data/inventory.db": _sha256_bytes(db_bytes)}
                doc_count = 0

                with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                    zf.writestr("data/inventory.db", db_bytes)
                    if self.paths.documents_dir.exists():
                        for f in self.paths.documents_dir.rglob("*"):
                            if f.is_file():
                                # Always store attachments under canonical 'documents/...' so backups
                                # restore cleanly across both AppData and Portable modes
                                rel = f"documents/{f.relative_to(self.paths.documents_dir).as_posix()}"
                                raw = f.read_bytes()
                                checksums[rel] = _sha256_bytes(raw)
                                zf.writestr(rel, raw)
                                doc_count += 1

                    manifest = {
                        "created_at": datetime.now().astimezone().isoformat(),
                        "label": safe_lbl,
                        "reason": reason_txt,
                        "schema_version": stats["schema_version"],
                        "asset_count": asset_cnt,
                        "employee_count": stats["employee_count"],
                        "assignment_count": stats["assignment_count"],
                        "remark_count": stats["remark_count"],
                        "document_count": doc_count,
                        "checksums": checksums,
                    }
                    zf.writestr("manifest.json", json.dumps(manifest, indent=2))

            verification = self.verify_backup(zip_path)
            if not verification["ok"]:
                zip_path.unlink(missing_ok=True)
                raise BackupError(f"Safety backup verification failed: {verification['error']}")
        except BackupError:
            raise
        except Exception as exc:
            zip_path.unlink(missing_ok=True)
            raise BackupError(f"Safety backup creation failed: {exc}") from exc

        try:
            self.settings.log_audit(
                "backup",
                zip_path.name,
                "CREATE_BACKUP",
                {"label": safe_lbl, "reason": reason_txt, "asset_count": asset_cnt, "document_count": doc_count},
            )
        except sqlite3.OperationalError:
            pass
        if apply_retention and dest_dir is None:
            try:
                keep = max(1, int(self.settings.get("backup_retention_count", "10") or "10"))
            except (ValueError, sqlite3.OperationalError):
                keep = 10
            all_zips = sorted(self.paths.backups_dir.glob("*.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old_zip in all_zips[keep:]:
                if old_zip != zip_path and len(all_zips) > 1:
                    old_zip.unlink(missing_ok=True)

        return {
            "path": str(zip_path),
            "filename": zip_path.name,
            "size_bytes": zip_path.stat().st_size,
            "asset_count": asset_cnt,
            "document_count": doc_count,
            "reason": reason_txt,
            "verified": True,
        }

    def verify_backup(self, zip_path: Path) -> dict[str, Any]:
        """Verify ZIP integrity, SHA256 checksums, and SQLite PRAGMA integrity_check."""
        if not zip_path.exists():
            return {"ok": False, "error": "Backup file not found."}
        try:
            with zipfile.ZipFile(zip_path, "r") as zf:
                names = set(zf.namelist())
                if "manifest.json" not in names or "data/inventory.db" not in names:
                    return {"ok": False, "error": "Missing manifest.json or data/inventory.db in archive."}
                manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
                checksums = manifest.get("checksums", {})
                for rel, expected in checksums.items():
                    if rel not in names:
                        return {"ok": False, "error": f"Missing archived file: {rel}"}
                    actual = _sha256_bytes(zf.read(rel))
                    if actual != expected:
                        return {"ok": False, "error": f"Checksum mismatch for {rel}"}

                with tempfile.TemporaryDirectory() as tmp:
                    db_tmp = Path(tmp) / "verify.db"
                    db_tmp.write_bytes(zf.read("data/inventory.db"))
                    conn = sqlite3.connect(str(db_tmp))
                    try:
                        res = conn.execute("PRAGMA integrity_check;").fetchone()
                        if not res or str(res[0]).lower() != "ok":
                            return {"ok": False, "error": f"SQLite integrity_check failed: {res}"}
                        cnt = self._quick_asset_count(db_tmp)
                        stats = self._quick_db_stats(db_tmp)
                    finally:
                        conn.close()
                from app.database.migrations import CURRENT_SCHEMA_VERSION

                sch = int(stats["schema_version"] or manifest.get("schema_version") or 0)
                compatible = sch <= CURRENT_SCHEMA_VERSION
                compat_note = (
                    f"Compatible (v{sch})"
                    if sch == CURRENT_SCHEMA_VERSION
                    else (
                        f"Compatible older backup (v{sch} -> upgrades cleanly to v{CURRENT_SCHEMA_VERSION})"
                        if compatible
                        else f"Incompatible newer schema v{sch} (app supports up to v{CURRENT_SCHEMA_VERSION})"
                    )
                )
                return {
                    "ok": True,
                    "filename": zip_path.name,
                    "path": str(zip_path),
                    "schema_version": sch,
                    "compatible": compatible,
                    "compatibility_note": compat_note,
                    "asset_count": cnt,
                    "employee_count": stats["employee_count"],
                    "assignment_count": stats["assignment_count"],
                    "remark_count": stats["remark_count"],
                    "document_count": manifest.get("document_count", 0),
                    "created_at": manifest.get("created_at", ""),
                    "label": manifest.get("label", ""),
                    "reason": manifest.get("reason", "") or manifest.get("label", "manual"),
                }
        except Exception as exc:
            return {"ok": False, "error": str(exc), "filename": zip_path.name, "path": str(zip_path)}

    def restore_backup(self, zip_path: Path, *, actor: str = "Local Operator") -> dict[str, Any]:
        """Validate backup + schema compatibility, create automatic safety backup, then restore cleanly."""
        ver = self.verify_backup(zip_path)
        if not ver["ok"]:
            raise ValueError(f"Selected backup is invalid: {ver['error']}")
        if not ver.get("compatible", True):
            raise ValueError(str(ver.get("compatibility_note") or "Incompatible backup schema version."))

        # Mandatory pre-restore safety snapshot before touching live files/database
        safety = self.create_backup(
            label="pre_restore_safety",
            reason=f"Automatic pre-restore safety backup before restoring {zip_path.name}",
        )
        safety_path = Path(safety["path"])

        try:
            self._apply_backup_archive(zip_path)

            # Bring older compatible restored backups up to current schema safely without recursive backup
            from app.database.migrations import run_migrations

            restored_schema = run_migrations(self.db, paths=self.paths, auto_backup=False)

            with self.db.read_conn() as conn:
                integ = conn.execute("PRAGMA integrity_check;").fetchone()[0]
                if str(integ).lower() != "ok":
                    raise RuntimeError(f"Restored database failed PRAGMA integrity_check: {integ}")
                fk_violations = conn.execute("PRAGMA foreign_key_check;").fetchall()
                if fk_violations:
                    raise RuntimeError(f"Restored database failed foreign_key_check ({len(fk_violations)} violation(s)).")
                restored_assets = int(conn.execute("SELECT COUNT(*) FROM assets WHERE is_deleted = 0").fetchone()[0])
                restored_employees = int(conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0])
                docs_in_db = conn.execute("SELECT stored_path FROM attachments").fetchall()
                missing_docs = [
                    r["stored_path"]
                    for r in docs_in_db
                    if not self.paths.resolve_attachment_path(str(r["stored_path"])).exists()
                ]
                if missing_docs:
                    raise RuntimeError(
                        f"Restored archive is missing {len(missing_docs)} referenced attachment file(s)."
                    )
        except Exception as exc:
            # Automatically roll back to pre-restore safety snapshot so live state never stays corrupted
            try:
                self._apply_backup_archive(safety_path)
            except Exception as rollback_exc:
                raise RuntimeError(
                    f"Restore failed ({exc}) AND automatic rollback from safety backup failed ({rollback_exc}). "
                    f"Safety backup preserved at: {safety_path}"
                ) from exc
            raise RuntimeError(
                f"Restore failed and was rolled back cleanly to previous database state: {exc}"
            ) from exc

        self.settings.log_audit(
            "backup",
            zip_path.name,
            "RESTORE_BACKUP",
            {
                "safety_backup": safety["filename"],
                "restored_assets": restored_assets,
                "restored_employees": restored_employees,
                "restored_schema": restored_schema,
                "missing_docs": 0,
            },
            actor=actor,
        )
        return {
            "ok": True,
            "safety_backup": safety["path"],
            "restored_assets": restored_assets,
            "restored_employees": restored_employees,
            "schema_version": restored_schema,
            "missing_documents": [],
        }

    def _apply_backup_archive(self, zip_path: Path) -> None:
        """Extract verified archive and replace live SQLite DB + managed documents."""
        with tempfile.TemporaryDirectory() as tmp:
            extract_dir = Path(tmp)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            restored_db = extract_dir / "data" / "inventory.db"
            src_conn = sqlite3.connect(str(restored_db))
            dst_conn = sqlite3.connect(str(self.paths.db_path), timeout=30.0)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()

            extracted_docs = extract_dir / "documents"
            if self.paths.documents_dir.exists():
                shutil.rmtree(self.paths.documents_dir)
            if extracted_docs.exists():
                shutil.copytree(extracted_docs, self.paths.documents_dir)
            else:
                self.paths.documents_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _quick_db_stats(db_file: Path) -> dict[str, int]:
        conn = sqlite3.connect(str(db_file))
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}

            def _safe(sql: str) -> int:
                try:
                    row = conn.execute(sql).fetchone()
                    return int(row[0] or 0) if row else 0
                except sqlite3.OperationalError:
                    return 0

            sch = _safe("SELECT MAX(version) FROM schema_migrations") if "schema_migrations" in tables else 0
            assets = (
                _safe("SELECT COUNT(*) FROM assets WHERE is_deleted = 0")
                if "assets" in tables
                else 0
            )
            employees = _safe("SELECT COUNT(*) FROM employees") if "employees" in tables else 0
            assignments = _safe("SELECT COUNT(*) FROM assignments") if "assignments" in tables else 0
            remarks = _safe("SELECT COUNT(*) FROM asset_remarks") if "asset_remarks" in tables else 0
            return {
                "schema_version": sch,
                "asset_count": assets,
                "employee_count": employees,
                "assignment_count": assignments,
                "remark_count": remarks,
            }
        finally:
            conn.close()

    @staticmethod
    def _quick_asset_count(db_file: Path) -> int:
        conn = sqlite3.connect(str(db_file))
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
            if "assets" not in tables:
                return 0
            try:
                row = conn.execute("SELECT COUNT(*) FROM assets WHERE is_deleted = 0").fetchone()
            except sqlite3.OperationalError:
                row = conn.execute("SELECT COUNT(*) FROM assets").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()

    @staticmethod
    def _quick_count(db_file: Path, table_where: str) -> int:
        conn = sqlite3.connect(str(db_file))
        try:
            row = conn.execute(f"SELECT COUNT(*) FROM {table_where}").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()
