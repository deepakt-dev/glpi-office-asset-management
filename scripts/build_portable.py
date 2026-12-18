"""Build the clean standalone Portable Windows Edition (Option A) with Authenticode signing support & SHA-256 verification."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import __version__
from app.core.paths import PORTABLE_MARKER, resolve_app_paths
from app.database.connection import DatabaseManager
from app.database.migrations import run_migrations
from scripts.code_signing import (
    DEFAULT_TIMESTAMP_URL,
    collect_pe_files,
    generate_checksum_manifest,
    generate_pyinstaller_version_file,
    inspect_pe_signatures,
    sign_portable_binaries,
    write_signature_report,
)


def _render_portable_readme(version: str, sig_info: dict[str, object]) -> str:
    pub = str(sig_info.get("publisher") or "Not Signed (No Trusted CA Certificate)")
    status = str(sig_info.get("exe_status") or "Unknown")
    exe_sha = str(sig_info.get("exe_sha256") or "See SHA256SUMS.txt")
    return f"""INDEPENDENT ASSET MANAGER - PORTABLE WINDOWS EDITION (v{version})
=================================================================

Release Version: {version}
Signature Status: {status}
Publisher: {pub}
IndependentAssetManager.exe SHA-256: {exe_sha}

1. HOW TO COPY THIS PORTABLE EDITION TO ANOTHER PC
   - Copy the ZIP archive 'IndependentAssetManager_Portable.zip' (recommended when
     transferring via phone, messaging, or USB so files are not altered in transit),
     OR copy the complete 'IndependentAssetManager_Portable' folder without separating
     IndependentAssetManager.exe from '_internal', 'Data', 'Backups', or 'portable.mode'.
   - On the target Windows 10/11 (64-bit) PC, extract the ZIP to a normal writable
     folder such as:
       C:\\Users\\<YourName>\\IndependentAssetManager_Portable\\
       or D:\\Apps\\IndependentAssetManager_Portable\\
   - Avoid C:\\Program Files\\ because Portable Mode writes 'Data\\' and 'Backups\\'
     inside the application folder.
   - No Python installation, administrator rights, or internet access required.

2. VERIFY PACKAGE INTEGRITY & DIGITAL SIGNATURE BEFORE RUNNING
   - Check publisher details: Right-click 'IndependentAssetManager.exe' -> Properties
     -> Digital Signatures (when signed with a trusted CA certificate) and Details.
   - Check signature & SHA-256 via PowerShell inside the portable folder:
       Get-AuthenticodeSignature .\\IndependentAssetManager.exe | Format-List
       Get-FileHash .\\IndependentAssetManager.exe -Algorithm SHA256
     Compare the hash against 'SHA256SUMS.txt' and 'SIGNATURE_INFO.txt'.

3. WINDOWS SMART APP CONTROL NOTICE
   - Do NOT disable Windows Defender or Windows Smart App Control on any computer.
   - Windows 11 Smart App Control blocks executables that do not yet carry BOTH a
     trusted Certificate Authority (CA) Authenticode signature (with RFC 3161
     timestamp) AND sufficient Microsoft cloud application reputation.
   - See 'SIGNATURE_INFO.txt' inside this folder to verify whether this build is
     currently signed by a trusted CA or still awaiting an official code-signing
     certificate.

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

6. HOW TO CREATE BACKUPS
   - Inside the app, go to 'Backup & Restore' -> click 'Create Verified Backup Now'.
   - Verified ZIP backups (SQLite Online Backup + SHA-256 manifest + attachments) are
     saved inside the portable 'Backups\\' folder.
"""


def _write_clean_portable_db(portable_dir: Path) -> int:
    """Initialise an empty schema-verified database cleanly in Data/inventory.db (no confidential data)."""
    paths = resolve_app_paths(portable_dir, portable=True)
    db = DatabaseManager(paths.db_path)
    ver = run_migrations(db)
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
    sign: bool = False,
    pfx_path: str = "",
    pfx_password: str = "",
    thumbprint: str = "",
    subject_name: str = "",
    timestamp_url: str = DEFAULT_TIMESTAMP_URL,
    require_signed: bool = False,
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
        version_file = generate_pyinstaller_version_file(
            ROOT / "build" / "version_info.txt",
            version=__version__,
        )
        cmd = [
            sys.executable,
            "-m",
            "PyInstaller",
            "--noconfirm",
            "--clean",
            "--windowed",
            "--name",
            "IndependentAssetManager",
            "--version-file",
            str(version_file),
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

    if portable_dir.exists():
        shutil.rmtree(portable_dir)
    shutil.copytree(pyinstaller_dist, portable_dir)

    # Mark portable mode cleanly right next to IndependentAssetManager.exe
    (portable_dir / PORTABLE_MARKER).write_text(
        f"portable=1\nversion={__version__}\ncreated_at={datetime.now().isoformat()}\n",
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

    # Optional Authenticode signing BEFORE archiving ZIP or writing checksums
    signing_result: dict[str, object] | None = None
    should_sign = sign or any(
        bool(x)
        for x in (
            pfx_path,
            thumbprint,
            subject_name,
            os.environ.get("IAM_SIGN_PFX", ""),
            os.environ.get("IAM_SIGN_THUMBPRINT", ""),
            os.environ.get("IAM_SIGN_SUBJECT", ""),
        )
    )
    if should_sign:
        signing_result = sign_portable_binaries(
            portable_dir,
            pfx_path=pfx_path,
            pfx_password=pfx_password,
            thumbprint=thumbprint,
            subject_name=subject_name,
            timestamp_url=timestamp_url,
        )
        if signing_result["failed"]:
            raise RuntimeError(f"Code signing failed: {signing_result['failed']}")

    # Inspect live Authenticode status and write VERSION.txt, SIGNATURE_INFO.txt, README, SHA256SUMS.txt
    inspection_rows = inspect_pe_signatures(portable_dir)
    sig_info = write_signature_report(
        portable_dir,
        portable_dir / "SIGNATURE_INFO.txt",
        version=__version__,
        schema_version=schema_ver,
        inspection_rows=inspection_rows,
    )
    if require_signed and not sig_info["fully_signed"]:
        raise RuntimeError(
            "Portable build contains unsigned binaries under --require-signed: "
            + ", ".join(sig_info.get("unsigned_files", []))
        )

    (portable_dir / "VERSION.txt").write_text(
        f"Independent Asset Manager\nVersion: {__version__}\nSQLite Schema: v{schema_ver}\n"
        f"Build Timestamp: {datetime.now().isoformat(timespec='seconds')}\n"
        f"Signature Status: {sig_info['exe_status']}\n",
        encoding="utf-8",
    )

    readme_text = _render_portable_readme(__version__, sig_info)
    (portable_dir / "README.txt").write_text(readme_text, encoding="utf-8")
    (portable_dir / "README_DEPLOYMENT.txt").write_text(readme_text, encoding="utf-8")
    readme_deploy.write_text(readme_text, encoding="utf-8")

    # Write SHA-256 checksum manifest inside portable directory (before zipping so recipients get it inside ZIP)
    checksum_targets = [
        portable_dir / "IndependentAssetManager.exe",
        portable_dir / "VERSION.txt",
        portable_dir / "SIGNATURE_INFO.txt",
        portable_dir / "README.txt",
        portable_dir / "portable.mode",
        portable_dir / "app_metadata" / "creator_credits.json",
    ]
    for pe in collect_pe_files(portable_dir):
        if pe not in checksum_targets:
            checksum_targets.append(pe)
    generate_checksum_manifest(
        checksum_targets,
        base_dir=portable_dir,
        output_path=portable_dir / "SHA256SUMS.txt",
    )

    # Best-effort mirror to dist/IndependentAssetManager unless currently open/locked by user
    dist_updated = False
    try:
        if live_dist.exists():
            shutil.rmtree(live_dist)
        shutil.copytree(pyinstaller_dist, live_dist)
        # Keep non-portable dist/ updated with SIGNATURE_INFO & signed binaries if signed
        if should_sign:
            for pe in collect_pe_files(portable_dir):
                rel = pe.relative_to(portable_dir)
                dst_pe = live_dist / rel
                dst_pe.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(pe, dst_pe)
        dist_updated = True
    except OSError:
        dist_updated = False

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

    # Generate top-level release SHA256SUMS.txt for transfer ZIPs and README
    release_files = [
        zip_path,
        portable_dir / "IndependentAssetManager.exe",
        readme_deploy,
    ]
    data_zip = out_root / "IndependentAssetManager_Data_Backup_v12.zip"
    if data_zip.is_file():
        release_files.append(data_zip)
    generate_checksum_manifest(
        release_files,
        base_dir=out_root,
        output_path=out_root / "SHA256SUMS.txt",
    )

    exe_size = (portable_dir / "IndependentAssetManager.exe").stat().st_size
    zip_size = zip_path.stat().st_size
    total_size = sum(f.stat().st_size for f in portable_dir.rglob("*") if f.is_file())
    return {
        "portable_dir": str(portable_dir),
        "zip_path": str(zip_path),
        "readme_path": str(readme_deploy),
        "checksum_manifest": str(portable_dir / "SHA256SUMS.txt"),
        "release_checksums": str(out_root / "SHA256SUMS.txt"),
        "signature_report": str(portable_dir / "SIGNATURE_INFO.txt"),
        "staged_dist": str(pyinstaller_dist),
        "dist_updated": dist_updated,
        "version": __version__,
        "schema_version": schema_ver,
        "exe_size_bytes": exe_size,
        "bundle_size_bytes": total_size,
        "zip_size_bytes": zip_size,
        "signature_status": sig_info,
        "signing_result": signing_result,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Build clean Portable Windows Edition")
    parser.add_argument("--release-dir", default="", help="Optional output release directory")
    parser.add_argument("--skip-pyinstaller", action="store_true", help="Reuse existing staged PyInstaller build")
    parser.add_argument("--sign", action="store_true", help="Sign IndependentAssetManager.exe & unsigned _internal PE binaries")
    parser.add_argument("--pfx", default="", help="CA-issued .pfx/.p12 certificate path")
    parser.add_argument("--thumbprint", default="", help="Certificate SHA-1 thumbprint in Windows store")
    parser.add_argument("--subject-name", default="", help="Certificate Subject CN in Windows store")
    parser.add_argument("--timestamp-url", default=DEFAULT_TIMESTAMP_URL, help="RFC 3161 timestamp server URL")
    parser.add_argument("--require-signed", action="store_true", help="Abort build if any PE binary lacks Valid Authenticode signature")
    args = parser.parse_args()
    info = build_portable_release(
        release_root=Path(args.release_dir) if args.release_dir else None,
        skip_pyinstaller=args.skip_pyinstaller,
        sign=args.sign,
        pfx_path=args.pfx,
        thumbprint=args.thumbprint,
        subject_name=args.subject_name,
        timestamp_url=args.timestamp_url,
        require_signed=args.require_signed,
    )
    print(json.dumps(info, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
