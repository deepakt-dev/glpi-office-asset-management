"""Shared pytest fixtures using isolated temporary AppData directories and synthetic test data."""

from __future__ import annotations

from pathlib import Path
import pytest

from app.core.paths import AppPaths, resolve_app_paths
from app.database.connection import DatabaseManager
from app.database.migrations import run_migrations
from app.services.asset_service import AssetService


@pytest.fixture()
def app_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Provide isolated AppPaths, migrated SQLite DB, and AssetService."""
    monkeypatch.setenv("IAM_DATA_DIR", str(tmp_path / "userdata"))
    paths: AppPaths = resolve_app_paths()
    db = DatabaseManager(paths.db_path)
    ver = run_migrations(db)
    svc = AssetService(db, paths)
    return {"paths": paths, "db": db, "schema_version": ver, "service": svc, "tmp": tmp_path}
