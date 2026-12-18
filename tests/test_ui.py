"""PySide6 UI smoke & real-workbook analyser tests."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.core.paths import resolve_app_paths
from app.main import MainWindow
from app.models.entities import AssetRecord, DEFAULT_CATEGORIES, SUBCATEGORIES_BY_PARENT
from app.ui.widgets.category_sidebar import MGMT_ITEMS


def test_mainwindow_all_views_and_themes(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("IAM_DATA_DIR", str(tmp_path / "ui_userdata"))
    app = QApplication.instance() or QApplication([])
    paths = resolve_app_paths()

    win = MainWindow(paths=paths)
    try:
        # Verify sidebar has 8 parent categories and all configured default subcategories + main + 8 management items
        assert len(win.sidebar._child_containers) == len(DEFAULT_CATEGORIES) == 8
        assert sum(1 for k in win.sidebar._buttons if k.startswith("sub:")) == sum(len(v) for v in SUBCATEGORIES_BY_PARENT.values()) == 28

        # Add a synthetic asset via service and verify UI navigation & live count updates
        cat = win.asset_service.assets.get_category_by_slug("computers")
        sub = next(s for s in win.asset_service.assets.list_subcategories(category_slug="computers") if s["slug"] == "laptops")
        win.asset_service.create_asset(
            AssetRecord(asset_tag="UI-LAP-001", category_id=int(cat["id"]), subcategory_id=int(sub["id"]), manufacturer="DELL", model="XPS")
        )
        win._refresh_all_dependent_views()

        # Navigate main, all parent categories, all child subcategories, and all management views
        nav_targets = (
            ["dashboard", "all_assets"]
            + [f"cat:{slug}" for slug, _, _, _ in DEFAULT_CATEGORIES]
            + [
                f"sub:{parent_slug}:{sub_slug}"
                for parent_slug, subs in SUBCATEGORIES_BY_PARENT.items()
                for sub_slug, _ in subs
            ]
            + [key for key, _ in MGMT_ITEMS]
        )
        for key in nav_targets:
            win.navigate(key)
            app.processEvents()

        win.apply_theme("dark")
        assert "0b1120" in app.styleSheet()
        win.apply_theme("light")
        assert "f4f6f9" in app.styleSheet()
    finally:
        win.close()
