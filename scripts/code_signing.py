"""Windows Authenticode code-signing, PE version metadata, and verification helpers."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TIMESTAMP_URL = "http://timestamp.digicert.com"
PE_EXTENSIONS = {".exe", ".dll", ".pyd"}


def parse_version_tuple(version: str) -> tuple[int, int, int, int]:
    """Parse semantic version string like '1.0.0' into a 4-part Windows file version tuple."""
    nums = [int(x) for x in re.findall(r"\d+", version or "")[:4]]
    while len(nums) < 4:
        nums.append(0)
    return tuple(nums[:4])  # type: ignore[return-value]


def generate_pyinstaller_version_file(
    output_path: Path,
    *,
    version: str = "1.0.0",
    company_name: str = "Independent Asset Manager",
    file_description: str = "Independent Asset Manager - Offline IT Asset Management",
    product_name: str = "Independent Asset Manager",
    internal_name: str = "IndependentAssetManager",
    original_filename: str = "IndependentAssetManager.exe",
    copyright_text: str = "Copyright (c) Independent Asset Manager",
) -> Path:
    """Write a PyInstaller VSVersionInfo resource file for clean Windows File Properties metadata."""
    v_tuple = parse_version_tuple(version)
    v_str = ".".join(str(x) for x in v_tuple)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    content = f"""# UTF-8
VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={v_tuple},
    prodvers={v_tuple},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
    ),
  kids=[
    StringFileInfo(
      [
      StringTable(
        '040904B0',
        [StringStruct('CompanyName', '{company_name}'),
        StringStruct('FileDescription', '{file_description}'),
        StringStruct('FileVersion', '{v_str}'),
        StringStruct('InternalName', '{internal_name}'),
        StringStruct('LegalCopyright', '{copyright_text}'),
        StringStruct('OriginalFilename', '{original_filename}'),
        StringStruct('ProductName', '{product_name}'),
        StringStruct('ProductVersion', '{version}')])
      ]),
    VarFileInfo([VarStruct('Translation', [1033, 1200])])
  ]
)
"""
    output_path.write_text(content, encoding="utf-8")
    return output_path


def find_signtool() -> Path | None:
    """Locate Microsoft signtool.exe from PATH or installed Windows 10/11 SDK kits."""
    on_path = shutil.which("signtool.exe") or shutil.which("signtool")
    if on_path:
        return Path(on_path)

    kit_roots = [
        Path(r"C:\Program Files (x86)\Windows Kits\10\bin"),
        Path(r"C:\Program Files\Windows Kits\10\bin"),
    ]
    candidates: list[Path] = []
    for root in kit_roots:
        if not root.exists():
            continue
        for match in root.glob("*/x64/signtool.exe"):
            candidates.append(match)
        direct = root / "x64" / "signtool.exe"
        if direct.exists():
            candidates.append(direct)
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.as_posix(), reverse=True)
    return candidates[0]


def sha256_file(path: Path) -> str:
    """Compute lowercase hexadecimal SHA-256 digest of a file."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def collect_pe_files(portable_dir: Path) -> list[Path]:
    """Collect IndependentAssetManager.exe and all PE binaries inside _internal."""
    targets: list[Path] = []
    main_exe = portable_dir / "IndependentAssetManager.exe"
    if main_exe.is_file():
        targets.append(main_exe)
    internal = portable_dir / "_internal"
    if internal.is_dir():
        for p in sorted(internal.rglob("*")):
            if p.is_file() and p.suffix.lower() in PE_EXTENSIONS:
                targets.append(p)
    return targets


def inspect_pe_signatures(portable_dir: Path) -> list[dict[str, Any]]:
    """Inspect Windows Authenticode signatures and SHA-256 hashes for all portable PE files."""
    pe_files = collect_pe_files(portable_dir)
    if not pe_files:
        return []

    ps_script = r"""
$ErrorActionPreference = 'Stop'
$base = $env:IAM_INSPECT_BASE
$paths = [System.IO.File]::ReadAllLines($env:IAM_INSPECT_LIST)
$out = @()
foreach ($p in $paths) {
    if (-not (Test-Path -LiteralPath $p)) { continue }
    $sig = Get-AuthenticodeSignature -LiteralPath $p
    $rel = $p
    if ($base -and $p.StartsWith($base, [System.StringComparison]::OrdinalIgnoreCase)) {
        $rel = $p.Substring($base.Length).TrimStart('\', '/')
    }
    $out += [PSCustomObject]@{
        relative_path     = $rel
        full_path         = $p
        status            = [string]$sig.Status
        status_message    = [string]$sig.StatusMessage
        signer_subject    = if ($sig.SignerCertificate) { [string]$sig.SignerCertificate.Subject } else { "" }
        signer_issuer     = if ($sig.SignerCertificate) { [string]$sig.SignerCertificate.Issuer } else { "" }
        signer_thumbprint = if ($sig.SignerCertificate) { [string]$sig.SignerCertificate.Thumbprint } else { "" }
        timestamp_subject = if ($sig.TimeStamperCertificate) { [string]$sig.TimeStamperCertificate.Subject } else { "" }
    }
}
$out | ConvertTo-Json -Depth 4 -Compress
"""
    import tempfile

    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".txt", delete=False) as tf:
        tf.write("\n".join(str(p) for p in pe_files))
        list_path = Path(tf.name)
    try:
        env = dict(os.environ)
        env["IAM_INSPECT_BASE"] = str(portable_dir.resolve())
        env["IAM_INSPECT_LIST"] = str(list_path)
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", ps_script],
            capture_output=True,
            text=True,
            env=env,
            timeout=120,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"PowerShell signature audit failed: {proc.stderr.strip()}")
        raw = proc.stdout.strip()
        if not raw:
            return []
        parsed = json.loads(raw)
        if isinstance(parsed, dict):
            parsed = [parsed]
        for row in parsed:
            fp = Path(row["full_path"])
            row["sha256"] = sha256_file(fp) if fp.is_file() else ""
        return parsed
    finally:
        list_path.unlink(missing_ok=True)


def list_unsigned_binaries(inspection_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return binaries without a currently Valid Authenticode signature."""
    return [r for r in inspection_rows if str(r.get("status") or "") != "Valid"]


def _verify_with_signtool(signtool: Path, file_path: Path) -> tuple[bool, str]:
    proc = subprocess.run(
        [str(signtool), "verify", "/pa", "/all", str(file_path)],
        capture_output=True,
        text=True,
        timeout=60,
    )
    msg = (proc.stdout + "\n" + proc.stderr).strip()
    return proc.returncode == 0, msg


def sign_portable_binaries(
    portable_dir: Path,
    *,
    pfx_path: str = "",
    pfx_password: str = "",
    thumbprint: str = "",
    subject_name: str = "",
    timestamp_url: str = DEFAULT_TIMESTAMP_URL,
    sign_internal_unsigned: bool = True,
) -> dict[str, Any]:
    """
    Sign IndependentAssetManager.exe and unsigned bundled PE binaries using a trusted CA certificate
    via Microsoft signtool.exe with SHA-256 digest and RFC 3161 trusted timestamping.
    Never creates or accepts self-signed certificates silently.
    """
    signtool = find_signtool()
    if signtool is None:
        raise RuntimeError(
            "Microsoft signtool.exe was not found on this computer. "
            "Install Windows 10/11 SDK (Signing Tools for Desktop Apps) and a trusted CA Code Signing certificate."
        )

    pfx = pfx_path.strip() or os.environ.get("IAM_SIGN_PFX", "").strip()
    thumb = thumbprint.strip() or os.environ.get("IAM_SIGN_THUMBPRINT", "").strip()
    subj = subject_name.strip() or os.environ.get("IAM_SIGN_SUBJECT", "").strip()
    ts_url = timestamp_url.strip() or os.environ.get("IAM_SIGN_TIMESTAMP_URL", DEFAULT_TIMESTAMP_URL).strip()

    if not (pfx or thumb or subj):
        raise RuntimeError(
            "No code signing certificate configured. Provide --thumbprint / --subject-name / --pfx "
            "(or IAM_SIGN_THUMBPRINT / IAM_SIGN_SUBJECT / IAM_SIGN_PFX)."
        )

    pwd = pfx_password or os.environ.get("IAM_SIGN_PASSWORD", "")
    if pfx and not pwd and sys.stdin.isatty():
        pwd = getpass.getpass("Enter PFX certificate password: ")

    before = inspect_pe_signatures(portable_dir)
    main_exe = (portable_dir / "IndependentAssetManager.exe").resolve()
    targets: list[Path] = []
    if main_exe.is_file():
        targets.append(main_exe)
    if sign_internal_unsigned:
        for row in before:
            p = Path(row["full_path"]).resolve()
            if p == main_exe:
                continue
            if str(row.get("status") or "") != "Valid":
                targets.append(p)

    signed_ok: list[str] = []
    failed: list[dict[str, str]] = []
    for target in targets:
        cmd = [str(signtool), "sign", "/fd", "SHA256", "/td", "SHA256", "/tr", ts_url]
        if pfx:
            cmd.extend(["/f", pfx])
            if pwd:
                cmd.extend(["/p", pwd])
        elif thumb:
            cmd.extend(["/sha1", thumb, "/s", "My"])
            if os.environ.get("IAM_SIGN_MACHINE_STORE") == "1":
                cmd.append("/sm")
        elif subj:
            cmd.extend(["/n", subj, "/s", "My"])
            if os.environ.get("IAM_SIGN_MACHINE_STORE") == "1":
                cmd.append("/sm")
        cmd.extend(["/d", "Independent Asset Manager", str(target)])

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if proc.returncode != 0:
            failed.append({"file": target.name, "error": (proc.stderr or proc.stdout).strip()})
            continue

        ok_ver, ver_msg = _verify_with_signtool(signtool, target)
        if not ok_ver:
            failed.append({"file": target.name, "error": f"Post-sign verification failed: {ver_msg}"})
            continue
        signed_ok.append(str(target.relative_to(portable_dir.resolve())))

    after = inspect_pe_signatures(portable_dir)
    still_unsigned = list_unsigned_binaries(after)
    return {
        "signtool": str(signtool),
        "timestamp_url": ts_url,
        "targets_attempted": len(targets),
        "signed_and_verified": signed_ok,
        "failed": failed,
        "remaining_unsigned_count": len(still_unsigned),
        "remaining_unsigned": [r["relative_path"] for r in still_unsigned],
    }


def generate_checksum_manifest(
    files: list[Path],
    *,
    base_dir: Path,
    output_path: Path,
) -> Path:
    """Write standard sha256sum-compatible manifest for distributed portable files."""
    lines: list[str] = []
    seen: set[Path] = set()
    for p in files:
        rp = p.resolve()
        if rp in seen or not rp.is_file():
            continue
        seen.add(rp)
        rel = rp.relative_to(base_dir.resolve()).as_posix()
        lines.append(f"{sha256_file(rp)} *{rel}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return output_path


def write_signature_report(
    portable_dir: Path,
    output_path: Path,
    *,
    version: str,
    schema_version: int,
    inspection_rows: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Generate honest publisher/signature metadata report from actual PE Authenticode state."""
    rows = inspection_rows if inspection_rows is not None else inspect_pe_signatures(portable_dir)
    exe_row = next((r for r in rows if r["relative_path"].lower() == "independentassetmanager.exe"), None)
    unsigned_rows = list_unsigned_binaries(rows)
    valid_count = len(rows) - len(unsigned_rows)
    exe_status = str(exe_row["status"]) if exe_row else "Missing"
    exe_sha256 = str(exe_row.get("sha256", "")) if exe_row else ""
    publisher = str(exe_row.get("signer_subject") or "Not Signed (No Trusted CA Certificate)") if exe_row else "N/A"
    issuer = str(exe_row.get("signer_issuer") or "N/A") if exe_row else "N/A"
    ts_cert = str(exe_row.get("timestamp_subject") or "None") if exe_row else "N/A"
    is_fully_signed = bool(exe_row and exe_status == "Valid" and len(unsigned_rows) == 0)

    lines = [
        "INDEPENDENT ASSET MANAGER - PUBLISHER & DIGITAL SIGNATURE STATUS",
        "================================================================",
        f"Generated At: {datetime.now().isoformat(timespec='seconds')}",
        f"Release Version: {version}",
        f"SQLite Schema Version: v{schema_version}",
        f"Primary Executable: IndependentAssetManager.exe",
        f"Executable SHA-256: {exe_sha256 or 'Unavailable'}",
        f"Authenticode Signature Status: {exe_status}",
        f"Publisher Subject: {publisher}",
        f"Certificate Issuer: {issuer}",
        f"Trusted Timestamp Authority: {ts_cert}",
        f"Portable Binaries Audited (.exe/.dll/.pyd): {len(rows)}",
        f"Valid Trusted Signatures: {valid_count}",
        f"Unsigned / Unverified Binaries: {len(unsigned_rows)}",
        "",
        "SMART APP CONTROL & REPUTATION NOTE:",
        "Windows 11 Smart App Control checks BOTH:",
        "  1. A valid SHA-256 Authenticode signature with RFC 3161 timestamp from a publicly",
        "     trusted Certificate Authority (or Microsoft Trusted Signing / EV Code Signing).",
        "  2. Microsoft Intelligent Security Graph cloud application reputation.",
        "Therefore, even after obtaining a CA code-signing certificate, newly distributed",
        "binaries may still require Microsoft Security Intelligence submission or EV/Trusted",
        "Signing reputation to avoid initial blocks on strict Smart App Control PCs.",
        "Do NOT disable Windows Defender or Windows Smart App Control to work around blocks.",
    ]
    if unsigned_rows:
        lines.append("")
        lines.append("UNSIGNED / UNVERIFIED BINARIES REQUIRING CODE SIGNING:")
        for r in unsigned_rows:
            lines.append(f"  - {r['relative_path']} [{r['status']}]")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    return {
        "exe_status": exe_status,
        "exe_sha256": exe_sha256,
        "publisher": publisher,
        "issuer": issuer,
        "timestamp": ts_cert,
        "total_binaries": len(rows),
        "valid_signed_count": valid_count,
        "unsigned_count": len(unsigned_rows),
        "unsigned_files": [r["relative_path"] for r in unsigned_rows],
        "fully_signed": is_fully_signed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Inspect or sign IndependentAssetManager portable binaries.")
    parser.add_argument("--portable-dir", default=str(ROOT / "release" / "IndependentAssetManager_Portable"))
    parser.add_argument("--inspect-only", action="store_true", help="Audit signatures without modifying binaries.")
    parser.add_argument("--sign", action="store_true", help="Sign IndependentAssetManager.exe and unsigned _internal binaries.")
    parser.add_argument("--require-signed", action="store_true", help="Exit non-zero if any binary lacks a Valid signature.")
    parser.add_argument("--pfx", default="", help="Path to CA-issued .pfx/.p12 certificate file.")
    parser.add_argument("--thumbprint", default="", help="Certificate SHA-1 thumbprint in Windows Certificate Store.")
    parser.add_argument("--subject-name", default="", help="Certificate Subject CN in Windows Certificate Store.")
    parser.add_argument("--timestamp-url", default=DEFAULT_TIMESTAMP_URL, help="RFC 3161 timestamp server URL.")
    args = parser.parse_args()

    pdir = Path(args.portable_dir).resolve()
    if not pdir.exists():
        print(f"Portable directory not found: {pdir}", file=sys.stderr)
        return 2

    if args.sign:
        res = sign_portable_binaries(
            pdir,
            pfx_path=args.pfx,
            thumbprint=args.thumbprint,
            subject_name=args.subject_name,
            timestamp_url=args.timestamp_url,
        )
        print(json.dumps(res, indent=2))
        if res["failed"]:
            return 1

    rows = inspect_pe_signatures(pdir)
    report_summary = write_signature_report(
        pdir,
        pdir / "SIGNATURE_INFO.txt",
        version="1.0.0",
        schema_version=12,
        inspection_rows=rows,
    )
    print(json.dumps(report_summary, indent=2))
    if args.require_signed and not report_summary["fully_signed"]:
        print("ERROR: Portable package contains unsigned or unverified binaries.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
