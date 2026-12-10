"""Offline file safety, macro rejection, path traversal checks, and validation helpers."""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

ALLOWED_IMPORT_EXTENSIONS = {".xlsx", ".csv"}
MAX_IMPORT_FILE_BYTES = 50 * 1024 * 1024  # 50 MB
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024  # 25 MB

ALLOWED_ATTACHMENT_EXTENSIONS = {
    ".pdf", ".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff",
    ".txt", ".csv", ".xlsx", ".doc", ".docx",
}

SENSITIVE_HEADER_PATTERNS = (
    re.compile(r"\b(user\s*name|employee\s*name|staff\s*name)\b", re.I),
    re.compile(r"\b(desig|designation|inter\s*com|phone|mobile|email|contact)\b", re.I),
    re.compile(r"\b(key|license|mso\s*key|office\s*suite\s*key|adobe\s*acrobat\s*key)\b", re.I),
)


def validate_import_file(path: Path) -> None:
    """Validate extension, macro exclusion (.xlsm), existence, and size."""
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Import file not found: {path}")
    ext = path.suffix.lower()
    if ext == ".xlsm":
        raise ValueError(
            "Macro-enabled workbooks (.xlsm) are rejected to prevent macro execution. "
            "Please save as standard .xlsx or .csv first."
        )
    if ext not in ALLOWED_IMPORT_EXTENSIONS:
        raise ValueError(f"Unsupported import format '{ext}'. Only .xlsx and .csv are supported.")
    size = path.stat().st_size
    if size <= 0:
        raise ValueError("Selected file is empty.")
    if size > MAX_IMPORT_FILE_BYTES:
        raise ValueError(f"File size ({size:,} bytes) exceeds maximum allowed {MAX_IMPORT_FILE_BYTES:,} bytes.")


def validate_attachment_file(path: Path) -> None:
    """Validate supporting document extension and size."""
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"Attachment file not found: {path}")
    ext = path.suffix.lower()
    if ext not in ALLOWED_ATTACHMENT_EXTENSIONS:
        raise ValueError(f"Unsupported attachment extension '{ext}'.")
    size = path.stat().st_size
    if size > MAX_ATTACHMENT_BYTES:
        raise ValueError(f"Attachment exceeds maximum allowed size of {MAX_ATTACHMENT_BYTES // (1024 * 1024)} MB.")


def safe_filename(name: str) -> str:
    """Sanitise a filename into a single-segment safe name."""
    base = Path(name).name
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._")
    return cleaned or "file"


def sha256_file(path: Path) -> str:
    """Compute SHA-256 hex digest of a file cleanly in chunks."""
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(65536):
            h.update(chunk)
    return h.hexdigest()


def ensure_within_dir(target: Path, parent: Path) -> Path:
    """Prevent path traversal outside an intended directory."""
    resolved_target = target.resolve()
    resolved_parent = parent.resolve()
    if resolved_target != resolved_parent and resolved_parent not in resolved_target.parents:
        raise ValueError(f"Unsafe path outside allowed directory: {target}")
    return resolved_target


def is_sensitive_header(header: str) -> bool:
    """Return True if a spreadsheet header likely holds PII or software license keys."""
    h = (header or "").strip()
    return any(p.search(h) for p in SENSITIVE_HEADER_PATTERNS)
