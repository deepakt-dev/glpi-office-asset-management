"""Build standalone Windows executable bundle for Independent Asset Manager using PyInstaller."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import __version__
from scripts.code_signing import (
    DEFAULT_TIMESTAMP_URL,
    generate_pyinstaller_version_file,
    sign_portable_binaries,
    write_signature_report,
)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build standalone Windows EXE for Independent Asset Manager.")
    parser.add_argument("--sign", action="store_true", help="Sign built binaries using configured CA certificate.")
    parser.add_argument("--pfx", default="", help="Optional CA-issued PFX/P12 certificate path.")
    parser.add_argument("--thumbprint", default="", help="Optional certificate SHA-1 thumbprint in Windows store.")
    parser.add_argument("--subject-name", default="", help="Optional certificate Subject CN in Windows store.")
    parser.add_argument("--timestamp-url", default=DEFAULT_TIMESTAMP_URL, help="RFC 3161 timestamp server URL.")
    parser.add_argument("--require-signed", action="store_true", help="Fail if resulting binaries are unsigned.")
    args = parser.parse_args()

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
        str(ROOT / "dist"),
        "--workpath",
        str(ROOT / "build"),
        "--specpath",
        str(ROOT / "build"),
        str(ROOT / "app" / "main.py"),
    ]
    print("Running:", " ".join(cmd))
    res = subprocess.run(cmd, cwd=str(ROOT))
    if res.returncode != 0:
        return res.returncode

    dist_dir = ROOT / "dist" / "IndependentAssetManager"
    should_sign = args.sign or any(
        bool(x)
        for x in (
            args.pfx,
            args.thumbprint,
            args.subject_name,
            os.environ.get("IAM_SIGN_PFX", ""),
            os.environ.get("IAM_SIGN_THUMBPRINT", ""),
            os.environ.get("IAM_SIGN_SUBJECT", ""),
        )
    )
    if should_sign:
        sign_res = sign_portable_binaries(
            dist_dir,
            pfx_path=args.pfx,
            thumbprint=args.thumbprint,
            subject_name=args.subject_name,
            timestamp_url=args.timestamp_url,
        )
        if sign_res["failed"]:
            print("Signing failures:", sign_res["failed"], file=sys.stderr)
            return 1

    sig_info = write_signature_report(
        dist_dir,
        dist_dir / "SIGNATURE_INFO.txt",
        version=__version__,
        schema_version=12,
    )
    if args.require_signed and not sig_info["fully_signed"]:
        print("ERROR: EXE build contains unsigned binaries under --require-signed.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
