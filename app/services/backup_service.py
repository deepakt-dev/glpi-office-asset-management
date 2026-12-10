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

    def create_backup(self, label: str = "manual", dest_dir: Path | None = None) -> dict[str, Any]:
        """Use sqlite3.Connection.backup() + documents folder + SHA256 manifest in a ZIP archive."""
        out_dir = Path(dest_dir) if dest_dir else self.paths.backups_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_lbl = "".join(c if c.isalnum() or c in "-_" else "_" for c in label).strip("_") or "backup"
        zip_path = out_dir / f"iam_backup_{stamp}_{safe_lbl}.zip"

        with tempfile.TemporaryDirectory() as tmp:
            tmp_db = Path(tmp) / "inventory.db"
            src_conn = sqlite3.connect(str(self.paths.db_path), timeout=30.0)
            dst_conn = sqlite3.connect(str(tmp_db))
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()

            asset_cnt = self._quick_count(tmp_db, "assets WHERE is_deleted = 0")
            db_bytes = tmp_db.read_bytes()
            checksums: dict[str, str] = {"data/inventory.db": _sha256_bytes(db_bytes)}
            doc_count = 0

            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                zf.writestr("data/inventory.db", db_bytes)
                if self.paths.documents_dir.exists():
                    for f in self.paths.documents_dir.rglob("*"):
                        if f.is_file():
                            rel = f.relative_to(self.paths.root).as_posix()
                            raw = f.read_bytes()
                            checksums[rel] = _sha256_bytes(raw)
                            zf.writestr(rel, raw)
                            doc_count += 1

                manifest = {
                    "created_at": datetime.now().isoformat(),
                    "label": safe_lbl,
                    "asset_count": asset_cnt,
                    "document_count": doc_count,
                    "checksums": checksums,
                }
                zf.writestr("manifest.json", json.dumps(manifest, indent=2))

        verification = self.verify_backup(zip_path)
        if not verification["ok"]:
            raise RuntimeError(f"Backup verification failed: {verification['error']}")

        self.settings.log_audit(
            "backup",
            zip_path.name,
            "CREATE_BACKUP",
            {"asset_count": asset_cnt, "document_count": doc_count},
        )
        return {
            "path": str(zip_path),
            "filename": zip_path.name,
            "size_bytes": zip_path.stat().st_size,
            "asset_count": asset_cnt,
            "document_count": doc_count,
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
                        cnt = self._quick_count(db_tmp, "assets WHERE is_deleted = 0")
                    finally:
                        conn.close()
                return {
                    "ok": True,
                    "asset_count": cnt,
                    "document_count": manifest.get("document_count", 0),
                    "created_at": manifest.get("created_at", ""),
                }
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def restore_backup(self, zip_path: Path) -> dict[str, Any]:
        """Validate backup, create automatic safety backup of current state, then restore cleanly."""
        ver = self.verify_backup(zip_path)
        if not ver["ok"]:
            raise ValueError(f"Selected backup is invalid: {ver['error']}")

        # Mandatory pre-restore safety snapshot
        safety = self.create_backup(label="pre_restore_safety")

        with tempfile.TemporaryDirectory() as tmp:
            extract_dir = Path(tmp)
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(extract_dir)

            restored_db = extract_dir / "data" / "inventory.db"
            # Restore via SQLite backup API into live db_path cleanly
            src_conn = sqlite3.connect(str(restored_db))
            dst_conn = sqlite3.connect(str(self.paths.db_path), timeout=30.0)
            try:
                src_conn.backup(dst_conn)
            finally:
                dst_conn.close()
                src_conn.close()

            # Restore documents cleanly
            extracted_docs = extract_dir / "documents"
            if self.paths.documents_dir.exists():
                shutil.rmtree(self.paths.documents_dir)
            if extracted_docs.exists():
                shutil.copytree(extracted_docs, self.paths.documents_dir)
            else:
                self.paths.documents_dir.mkdir(parents=True, exist_ok=True)

        # Verify restored DB & documents
        with self.db.read_conn() as conn:
            integ = conn.execute("PRAGMA integrity_check;").fetchone()[0]
            restored_assets = int(conn.execute("SELECT COUNT(*) FROM assets WHERE is_deleted = 0").fetchone()[0])
            docs_in_db = conn.execute("SELECT stored_path FROM attachments").fetchall()
            missing_docs = [r["stored_path"] for r in docs_in_db if not (self.paths.root / r["stored_path"]).exists()]

        self.settings.log_audit(
            "backup",
            zip_path.name,
            "RESTORE_BACKUP",
            {"safety_backup": safety["filename"], "restored_assets": restored_assets, "missing_docs": len(missing_docs)},
        )
        return {
            "ok": str(integ).lower() == "ok" and len(missing_docs) == 0,
            "safety_backup": safety["path"],
            "restored_assets": restored_assets,
            "missing_documents": missing_docs,
        }

    @staticmethod
    def _quick_count(db_file: Path, table_where: str) -> int:
        conn = sqlite3.connect(str(db_file))
        try:
            row = conn.execute(f"SELECT COUNT(*) FROM {table_where}").fetchone()
            return int(row[0]) if row else 0
        finally:
            conn.close()
