"""Application runtime paths keeping AppData and Portable Deployment modes cleanly separated."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

APP_DIR_NAME = "IndependentAssetManager"
PORTABLE_MARKER = "portable.mode"


@dataclass(frozen=True)
class AppPaths:
    """Resolved runtime directories under the active data root."""

    root: Path
    data_dir: Path
    db_path: Path
    documents_dir: Path
    import_copies_dir: Path
    backups_dir: Path
    reports_dir: Path
    exports_dir: Path
    logs_dir: Path
    config_dir: Path | None = None
    is_portable: bool = False

    def ensure_all(self) -> None:
        """Create all required runtime directories safely on first launch without overwriting data."""
        dirs = [
            self.root,
            self.data_dir,
            self.documents_dir,
            self.import_copies_dir,
            self.backups_dir,
            self.reports_dir,
            self.exports_dir,
            self.logs_dir,
        ]
        if self.config_dir is not None:
            dirs.append(self.config_dir)
        for p in dirs:
            p.mkdir(parents=True, exist_ok=True)
        if self.is_portable and self.config_dir is not None:
            cfg = self.config_dir / "portable.json"
            if not cfg.exists():
                cfg.write_text(
                    json.dumps({"mode": "portable", "data_root": "Data", "backups_root": "Backups"}, indent=2),
                    encoding="utf-8",
                )

    def resolve_attachment_path(self, stored_path: str) -> Path:
        """
        Resolve attachment paths cleanly across AppData ('documents/...') and
        Portable ('Data/attachments/...') layouts.
        """
        norm = (stored_path or "").replace("\\", "/").lstrip("/")
        direct = self.root / norm
        if direct.exists():
            return direct
        for prefix in ("Data/attachments/", "documents/", "attachments/"):
            if norm.lower().startswith(prefix.lower()):
                sub = norm[len(prefix):]
                cand = self.documents_dir / sub
                if cand.exists():
                    return cand
        return direct


def get_app_executable_dir() -> Path:
    """Return folder containing the frozen EXE (or project root when running from source)."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent.parent


def is_portable_mode(base_dir: Path | None = None) -> bool:
    """Detect portable mode via marker file next to EXE, '--portable' CLI flag, or IAM_PORTABLE env var."""
    if os.environ.get("IAM_PORTABLE", "").strip().lower() in ("1", "true", "yes"):
        return True
    if any(arg == "--portable" for arg in sys.argv[1:]):
        return True
    target_dir = base_dir or get_app_executable_dir()
    return (target_dir / PORTABLE_MARKER).exists()


def get_default_user_data_root() -> Path:
    """Return Windows LocalAppData directory (or IAM_DATA_DIR override)."""
    override = os.environ.get("IAM_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return (Path(local_app_data) / APP_DIR_NAME).resolve()
    return (Path.home() / "AppData" / "Local" / APP_DIR_NAME).resolve()


def _resolve_portable_root() -> Path:
    override = os.environ.get("IAM_PORTABLE_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    return get_app_executable_dir()


def resolve_app_paths(root: Path | None = None, *, portable: bool | None = None) -> AppPaths:
    """
    Build and ensure AppPaths cleanly.
    - Explicit `root` (tests / `--data-dir`): isolated standard layout under `root`.
    - Explicit `IAM_DATA_DIR`: custom AppData-style layout unless `portable=True`.
    - Portable mode (`portable=True` or `portable.mode` marker beside EXE / `--portable`):
      uses `Data/` (database, attachments, import_history, configuration, reports, exports, logs) + `Backups/`.
    - Default Windows install: AppData/Local/IndependentAssetManager.
    """
    if portable is True or (root is None and not os.environ.get("IAM_DATA_DIR", "").strip() and portable is not False and is_portable_mode()):
        base = (root or _resolve_portable_root()).resolve()
        data_dir = base / "Data"
        paths = AppPaths(
            root=base,
            data_dir=data_dir,
            db_path=data_dir / "inventory.db",
            documents_dir=data_dir / "attachments",
            import_copies_dir=data_dir / "import_history",
            backups_dir=base / "Backups",
            reports_dir=data_dir / "reports",
            exports_dir=data_dir / "exports",
            logs_dir=data_dir / "logs",
            config_dir=data_dir / "configuration",
            is_portable=True,
        )
        paths.ensure_all()
        return paths

    base = (root or get_default_user_data_root()).resolve()
    paths = AppPaths(
        root=base,
        data_dir=base / "data",
        db_path=base / "data" / "inventory.db",
        documents_dir=base / "documents",
        import_copies_dir=base / "import_copies",
        backups_dir=base / "backups",
        reports_dir=base / "reports",
        exports_dir=base / "exports",
        logs_dir=base / "logs",
        config_dir=base / "data",
        is_portable=False,
    )
    paths.ensure_all()
    return paths
