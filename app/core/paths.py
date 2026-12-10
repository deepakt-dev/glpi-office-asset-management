"""Application runtime paths keeping user data in Windows AppData separate from install files."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

APP_DIR_NAME = "IndependentAssetManager"


@dataclass(frozen=True)
class AppPaths:
    """Resolved runtime directories under the user data root."""

    root: Path
    data_dir: Path
    db_path: Path
    documents_dir: Path
    import_copies_dir: Path
    backups_dir: Path
    reports_dir: Path
    exports_dir: Path
    logs_dir: Path

    def ensure_all(self) -> None:
        """Create all runtime directories if they do not exist."""
        for p in (
            self.root,
            self.data_dir,
            self.documents_dir,
            self.import_copies_dir,
            self.backups_dir,
            self.reports_dir,
            self.exports_dir,
            self.logs_dir,
        ):
            p.mkdir(parents=True, exist_ok=True)


def get_default_user_data_root() -> Path:
    """Return Windows LocalAppData directory (or IAM_DATA_DIR override)."""
    override = os.environ.get("IAM_DATA_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        return (Path(local_app_data) / APP_DIR_NAME).resolve()
    return (Path.home() / "AppData" / "Local" / APP_DIR_NAME).resolve()


def resolve_app_paths(root: Path | None = None) -> AppPaths:
    """Build and ensure AppPaths for a given root (defaults to AppData)."""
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
    )
    paths.ensure_all()
    return paths
