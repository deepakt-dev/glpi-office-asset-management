"""Tests for Windows code signing helpers, PE version metadata, checksums, and honest verification."""

from __future__ import annotations

import hashlib
import os
import pytest
from pathlib import Path

from app import __version__
from scripts.code_signing import (
    DEFAULT_TIMESTAMP_URL,
    generate_checksum_manifest,
    generate_pyinstaller_version_file,
    parse_version_tuple,
    sign_portable_binaries,
    write_signature_report,
)


def test_parse_version_tuple_and_generate_version_file(tmp_path):
    assert parse_version_tuple("1.0.0") == (1, 0, 0, 0)
    assert parse_version_tuple("2.3.14.5") == (2, 3, 14, 5)

    vf = generate_pyinstaller_version_file(tmp_path / "version_info.txt", version=__version__)
    text = vf.read_text(encoding="utf-8")
    assert "VSVersionInfo(" in text
    assert f"ProductVersion', '{__version__}'" in text
    assert "OriginalFilename', 'IndependentAssetManager.exe'" in text
    assert "Independent Asset Manager" in text


def test_checksum_manifest_matches_real_sha256(tmp_path):
    pdir = tmp_path / "IndependentAssetManager_Portable"
    pdir.mkdir()
    exe = pdir / "IndependentAssetManager.exe"
    exe.write_bytes(b"synthetic-portable-exe-payload")
    readme = pdir / "README.txt"
    readme.write_text("Portable readme\n", encoding="utf-8")

    manifest = generate_checksum_manifest(
        [exe, readme],
        base_dir=pdir,
        output_path=pdir / "SHA256SUMS.txt",
    )
    lines = manifest.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 2

    expected_exe_hash = hashlib.sha256(b"synthetic-portable-exe-payload").hexdigest()
    assert lines[0] == f"{expected_exe_hash} *IndependentAssetManager.exe"


def test_signature_report_never_claims_unsigned_binary_is_signed(tmp_path):
    pdir = tmp_path / "IndependentAssetManager_Portable"
    pdir.mkdir()
    exe = pdir / "IndependentAssetManager.exe"
    exe.write_bytes(b"not-a-signed-pe")

    # Simulate honest audit row without launching slow external PowerShell in unit test
    rows = [
        {
            "relative_path": "IndependentAssetManager.exe",
            "full_path": str(exe),
            "status": "NotSigned",
            "status_message": "The file is not digitally signed.",
            "signer_subject": "",
            "signer_issuer": "",
            "signer_thumbprint": "",
            "timestamp_subject": "",
            "sha256": hashlib.sha256(b"not-a-signed-pe").hexdigest(),
        }
    ]
    report_path = pdir / "SIGNATURE_INFO.txt"
    summary = write_signature_report(
        pdir,
        report_path,
        version="1.0.0",
        schema_version=12,
        inspection_rows=rows,
    )
    assert summary["fully_signed"] is False
    assert summary["exe_status"] == "NotSigned"
    assert summary["unsigned_count"] == 1
    assert "IndependentAssetManager.exe" in summary["unsigned_files"]

    content = report_path.read_text(encoding="utf-8")
    assert "Not Signed" in content
    assert "Smart App Control" in content
    assert "Do NOT disable Windows Defender" in content


def test_sign_portable_binaries_refuses_missing_certificate_or_signtool(tmp_path, monkeypatch):
    pdir = tmp_path / "IndependentAssetManager_Portable"
    pdir.mkdir()
    (pdir / "IndependentAssetManager.exe").write_bytes(b"dummy")

    for var in ("IAM_SIGN_PFX", "IAM_SIGN_THUMBPRINT", "IAM_SIGN_SUBJECT", "IAM_SIGN_PASSWORD"):
        monkeypatch.delenv(var, raising=False)

    # Even if signtool exists, missing cert parameters must raise cleanly instead of creating fake self-signed certs
    monkeypatch.setattr("scripts.code_signing.find_signtool", lambda: Path(r"C:\mock\signtool.exe"))
    with pytest.raises(RuntimeError, match="No code signing certificate configured"):
        sign_portable_binaries(pdir, timestamp_url=DEFAULT_TIMESTAMP_URL)

    # Missing signtool must raise cleanly
    monkeypatch.setattr("scripts.code_signing.find_signtool", lambda: None)
    with pytest.raises(RuntimeError, match="signtool.exe was not found"):
        sign_portable_binaries(pdir, thumbprint="ABCDEF")
