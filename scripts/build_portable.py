"""Build the clean standalone Portable Windows Edition (Option A) and transfer archive."""

from __future__ import annotations

import argparse
import json
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.core.paths import PORTABLE_MARKER, resolve_app_paths
from app.database.connection import DatabaseManager
from app.database.migrations import run_migrations

PORTABLE_README_TEXT = """INDEPENDENT ASSET MANAGER - PORTABLE WINDOWS EDITION
====================================================

1. HOW TO COPY THIS PORTABLE EDITION TO A USB DRIVE
   - Copy the entire 'IndependentAssetManager_Portable' folder (do not split
     IndependentAssetManager.exe from the '_internal', 'Data', 'Backups', or
     'portable.mode' files/folders) onto your USB drive.
   - If transferring your existing inventory separately, also copy
     'IndependentAssetManager_Data_Backup_v12.zip' onto the USB drive.

2. HOW TO TRANSFER TO ANOTHER WINDOWS COMPUTER
   - Plug the USB drive into the target Windows 10 or Windows 11 (64-bit) PC.
   - No Python installation, administrator rights, or internet access required.
   - Target prerequisite: Standard Microsoft Visual C++ 2015-2022 Redistributable (x64)
     (already present on standard Windows 10/11 machines; Qt & VC++ DLLs are bundled
      in '_internal').

3. WHERE TO PLACE THE FOLDER LOCALLY (IMPORTANT)
   - Do NOT run the live SQLite database directly off a USB flash drive for normal
     daily office use (USB disconnects or slow flash writes can interrupt SQLite WAL).
   - Copy the entire 'IndependentAssetManager_Portable' folder to a writable local
     folder on the target PC, for example:
       C:\\Users\\<YourName>\\IndependentAssetManager_Portable\\
       or D:\\Apps\\IndependentAssetManager_Portable\\
   - Avoid C:\\Program Files\\ unless you have write permissions, because Portable Mode
     writes 'Data\\' and 'Backups\\' inside the application folder.

4. HOW TO LAUNCH THE APPLICATION
   - Double-click 'IndependentAssetManager.exe' inside 'IndependentAssetManager_Portable'.
   - Verify the bottom status bar displays:
       "Portable Mode  •  SQLite Schema v12  •  Data: ...\\Data"
   - On first launch with an empty database, the app automatically initialises a clean
     local SQLite inventory database inside 'Data\\inventory.db'.

5. HOW TO RESTORE EXISTING INVENTORY DATA
   - Open the app -> click 'Backup & Restore' in the left sidebar.
   - Click 'Restore From File...' -> select 'IndependentAssetManager_Data_Backup_v12.zip'.
   - Confirm the restore prompt (a pre-restore safety snapshot is created first).
   - Your assets, employees, assignments, remarks, Excel Notes, import history,
     change journals, settings, and attachments will load immediately.

6. HOW TO CREATE BACKUPS
   - Inside the app, go to 'Backup & Restore' -> click 'Create Verified Backup Now'.
   - Verified ZIP backups (SQLite Online Backup + SHA-256 manifest + attachments) are
     saved inside the portable 'Backups\\' folder.

7. HOW TO MOVE INVENTORY DATA TO ANOTHER COMPUTER LATER
   - Option 1 (Full Portable Move): Close the app cleanly, then copy the entire
     'IndependentAssetManager_Portable' folder to the new computer's local drive.
   - Option 2 (Data Backup Transfer): Create a verified backup in 'Backups\\', copy
     that ZIP file to the new computer, and use 'Backup & Restore -> Restore From File...'.
"""


def _write_clean_portable_db(portable_dir: Path) -> int:
    """Initialise an empty schema-verified database cleanly in Data/inventory.db (no confidential data)."""
    paths = resolve_app_paths(portable_dir, portable=True)
    db = DatabaseManager(paths.db_path)
    ver = run_migrations(db)
    # Flush WAL cleanly into main DB file so USB copying never needs stray shm/wal files
    conn = sqlite3.connect(str(paths.db_path))
    try:
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        conn.execute("PRAGMA journal_mode=DELETE;")
    finally:
        conn.close()
    for suffix in ("-wal", "-shm"):
        p = Path(f"{paths.db_path}{suffix}")
        if p.exists():
            p.unlink()
    return ver


def build_portable_release(
    *,
    release_root: Path | None = None,
    skip_pyinstaller: bool = False,
) -> dict[str, object]:
    out_root = (release_root or (ROOT / "release")).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    portable_dir = out_root / "IndependentAssetManager_Portable"
    zip_path = out_root / "IndependentAssetManager_Portable.zip"
    readme_deploy = out_root / "README_DEPLOYMENT.txt"

    pyinstaller_dist = ROOT / "build" / "portable_dist" / "IndependentAssetManager"
    live_dist = ROOT / "dist" / "IndependentAssetManager"
    if not skip_pyinstaller or not (pyinstaller_dist / "IndependentAssetManager.exe").exists():
        build_work = ROOT / "build" / "portable_work"
        build_spec = ROOT / "build" / "portable_spec"
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--windowed",
            "--name",
            "IndependentAssetManager",
            "--paths",
            str(ROOT),
            "--add-data",
            f"{ROOT / 'app_metadata'};app_metadata",
            "--distpath",
            str(ROOT / "build" / "portable_dist"),
            "--workpath",
            str(build_work),
            "--specpath",
            str(build_spec),
            str(ROOT / "app" / "main.py"),
        ]
        res = subprocess.run(cmd, cwd=str(ROOT))
        if res.returncode != 0:
            raise RuntimeError(f"PyInstaller failed with exit code {res.returncode}")

    # Best-effort mirror to dist/IndependentAssetManager unless currently open/locked by user
    dist_updated = False
    try:
        if live_dist.exists():
            shutil.rmtree(live_dist)
        shutil.copytree(pyinstaller_dist, live_dist)
        dist_updated = True
    except OSError:
        dist_updated = False

    if portable_dir.exists():
        shutil.rmtree(portable_dir)
    shutil.copytree(pyinstaller_dist, portable_dir)

    # Mark portable mode cleanly right next to IndependentAssetManager.exe
    (portable_dir / PORTABLE_MARKER).write_text(
        f"portable=1\ncreated_at={datetime.now().isoformat()}\n",
        encoding="utf-8",
    )

    # Copy protected creator metadata alongside portable bundle
    meta_src = ROOT / "app_metadata"
    if meta_src.exists():
        meta_dst = portable_dir / "app_metadata"
        if meta_dst.exists():
            shutil.rmtree(meta_dst)
        shutil.copytree(meta_src, meta_dst)

    # Initialise clean portable directories & empty schema DB
    schema_ver = _write_clean_portable_db(portable_dir)
    (portable_dir / "README.txt").write_text(PORTABLE_README_TEXT, encoding="utf-8")
    (portable_dir / "README_DEPLOYMENT.txt").write_text(PORTABLE_README_TEXT, encoding="utf-8")
    readme_deploy.write_text(PORTABLE_README_TEXT, encoding="utf-8")

    # Package clean transfer ZIP archive (no confidential inventory), including empty dirs
    if zip_path.exists():
        zip_path.unlink()
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for f in sorted(portable_dir.rglob("*")):
            arc = f"IndependentAssetManager_Portable/{f.relative_to(portable_dir).as_posix()}"
            if f.is_dir():
                zf.writestr(f"{arc}/", b"")
            elif f.is_file():
                zf.write(f, arcname=arc)

    exe_size = (portable_dir / "IndependentAssetManager.exe").stat().st_size
    zip_size = zip_path.stat().st_size
    total_size = sum(f.stat().st_size for f in portable_dir.rglob("*") if f.is_file())
    return {
        "portable_dir": str(portable_dir),
        "zip_path": str(zip_path),
        "readme_path": str(readme_deploy),
        "staged_dist": str(pyinstaller_dist),
        "dist_updated": dist_updated,
        "schema_version": schema_ver,
        "exe_size_bytes": exe_size,
        "bundle_size_bytes": total_size,
        "zip_size_bytes": zip_size,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build clean Portable Windows Edition")
    parser.add_argument("--release-dir", default="", help="Optional output release directory")
    parser.add_argument("--skip-pyinstaller", action="store_true", help="Reuse existing dist/IndependentAssetManager build")
    args = parser.parse_args()
    info = build_portable_release(
        release_root=Path(args.release_dir) if args.release_dir else None,
        skip_pyinstaller=args.skip_pyinstaller,
    )
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
