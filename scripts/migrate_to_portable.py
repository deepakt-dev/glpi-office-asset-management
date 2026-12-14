"""Safely export existing AppData inventory into a verified portable backup or populate a portable copy (Option B)."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.paths import resolve_app_paths
from app.database.connection import DatabaseManager
from app.database.migrations import run_migrations
from app.services.backup_service import BackupService


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def export_verified_inventory_backup(
    *,
    source_root: Path | None = None,
    output_zip: Path | None = None,
    target_portable_dir: Path | None = None,
) -> dict[str, object]:
    """
    Create a verified backup archive ('IndependentAssetManager_Data_Backup.zip') from an
    existing AppData or source directory using SQLite Online Backup API + FK/integrity checks.
    Optionally restores that verified backup cleanly into a separate Portable Edition copy.
    """
    src_paths = resolve_app_paths(source_root, portable=False)
    if not src_paths.db_path.exists():
        raise FileNotFoundError(f"Source inventory database not found: {src_paths.db_path}")

    dest_zip = (output_zip or (ROOT / "release" / "IndependentAssetManager_Data_Backup.zip")).resolve()
    dest_zip.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory() as tmp:
        tmp_db = Path(tmp) / "inventory.db"
        src_conn = sqlite3.connect(str(src_paths.db_path), timeout=30.0)
        dst_conn = sqlite3.connect(str(tmp_db))
        try:
            src_conn.backup(dst_conn)
        finally:
            dst_conn.close()
            src_conn.close()

        # Verify integrity, foreign keys, and schema cleanly on snapshot copy (never modifies source!)
        db_snap = DatabaseManager(tmp_db)
        schema_ver = run_migrations(db_snap)
        conn = sqlite3.connect(str(tmp_db))
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            integ = conn.execute("PRAGMA integrity_check;").fetchone()[0]
            if str(integ).lower() != "ok":
                raise RuntimeError(f"Integrity check failed: {integ}")
            fk = conn.execute("PRAGMA foreign_key_check;").fetchall()
            if fk:
                raise RuntimeError(f"Foreign key check failed: {len(fk)} violation(s)")

            asset_cnt = int(conn.execute("SELECT COUNT(*) FROM assets WHERE is_deleted = 0").fetchone()[0])
            emp_cnt = int(conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0])
            asg_cnt = int(conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0])
            rem_cnt = int(conn.execute("SELECT COUNT(*) FROM asset_remarks").fetchone()[0])
            batch_cnt = int(conn.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0])
            journal_cnt = int(conn.execute("SELECT COUNT(*) FROM import_change_journal").fetchone()[0])
            att_rows = conn.execute("SELECT stored_path FROM attachments").fetchall()
        finally:
            conn.close()

        db_bytes = tmp_db.read_bytes()
        checksums: dict[str, str] = {"data/inventory.db": _sha256_bytes(db_bytes)}
        doc_count = 0

        if dest_zip.exists():
            dest_zip.unlink()
        with zipfile.ZipFile(dest_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("data/inventory.db", db_bytes)
            if src_paths.documents_dir.exists():
                for f in sorted(src_paths.documents_dir.rglob("*")):
                    if f.is_file():
                        rel = f"documents/{f.relative_to(src_paths.documents_dir).as_posix()}"
                        raw = f.read_bytes()
                        checksums[rel] = _sha256_bytes(raw)
                        zf.writestr(rel, raw)
                        doc_count += 1
            manifest = {
                "created_at": datetime.now().isoformat(),
                "label": "portable_migration_export",
                "schema_version": schema_ver,
                "asset_count": asset_cnt,
                "employee_count": emp_cnt,
                "assignment_count": asg_cnt,
                "remark_count": rem_cnt,
                "import_batch_count": batch_cnt,
                "journal_count": journal_cnt,
                "document_count": doc_count,
                "checksums": checksums,
            }
            zf.writestr("manifest.json", json.dumps(manifest, indent=2))

        # Verify created backup archive cleanly
        ver = BackupService(db_snap, src_paths).verify_backup(dest_zip)
        if not ver["ok"]:
            raise RuntimeError(f"Exported backup failed verification: {ver['error']}")

        # Verify all attachments present in archive
        for r in att_rows:
            norm = str(r["stored_path"]).replace("\\", "/")
            if norm.startswith("Data/attachments/"):
                norm = "documents/" + norm[len("Data/attachments/"):]
            elif norm.startswith("attachments/"):
                norm = "documents/" + norm[len("attachments/"):]
            if norm not in checksums:
                raise RuntimeError(f"Referenced attachment missing from source documents: {r['stored_path']}")

    restored_info = None
    if target_portable_dir is not None:
        p_paths = resolve_app_paths(target_portable_dir.resolve(), portable=True)
        p_db = DatabaseManager(p_paths.db_path)
        run_migrations(p_db)
        restored_info = BackupService(p_db, p_paths).restore_backup(dest_zip)
        conn2 = sqlite3.connect(str(p_paths.db_path))
        try:
            conn2.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            conn2.execute("PRAGMA journal_mode=DELETE;")
        finally:
            conn2.close()
        for suffix in ("-wal", "-shm"):
            wp = Path(f"{p_paths.db_path}{suffix}")
            if wp.exists():
                wp.unlink()

    return {
        "backup_zip": str(dest_zip),
        "size_bytes": dest_zip.stat().st_size,
        "schema_version": schema_ver,
        "asset_count": asset_cnt,
        "employee_count": emp_cnt,
        "assignment_count": asg_cnt,
        "remark_count": rem_cnt,
        "import_batch_count": batch_cnt,
        "journal_count": journal_cnt,
        "document_count": doc_count,
        "verified": True,
        "restored_into_portable": restored_info,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export verified inventory backup for Portable Edition")
    parser.add_argument("--source-dir", default="", help="Optional source data root (defaults to AppData)")
    parser.add_argument("--output-zip", default="", help="Optional destination ZIP path")
    parser.add_argument("--target-portable-dir", default="", help="Optional Portable folder to populate (Option B)")
    args = parser.parse_args()
    res = export_verified_inventory_backup(
        source_root=Path(args.source_dir) if args.source_dir else None,
        output_zip=Path(args.output_zip) if args.output_zip else None,
        target_portable_dir=Path(args.target_portable_dir) if args.target_portable_dir else None,
    )
    print(json.dumps(res, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
