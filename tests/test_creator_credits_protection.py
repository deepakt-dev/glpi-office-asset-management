"""Regression guard tests protecting official creator attribution and About screen rendering."""

from __future__ import annotations

import os
import re
from pathlib import Path

from PySide6.QtWidgets import QApplication, QLabel, QLineEdit

from app import __version__
from app.core.credits import load_creator_credits
from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.settings_repo import SettingsRepository
from app.ui.settings.settings_view import SettingsView

EXPECTED_CREATORS = (
    ("Deepak T", "deepakthillai01@gmail.com"),
    ("Yash A", "yashkhivasara03@gmail.com"),
)


def test_creator_metadata_exact_values_and_no_ui_edit_path():
    meta = load_creator_credits()
    assert meta.application_name == "Independent Asset Manager"
    assert meta.subtitle == "Office Asset Management System"
    assert meta.section_heading == "Developed & Maintained By"
    assert len(meta.creators) == 2
    assert [(c.name, c.email) for c in meta.creators] == list(EXPECTED_CREATORS)

    # Protected CODEOWNERS rules must remain present
    codeowners = Path(__file__).resolve().parent.parent / ".github" / "CODEOWNERS"
    assert codeowners.exists()
    co_txt = codeowners.read_text(encoding="utf-8")
    assert "/app_metadata/creator_credits.json" in co_txt
    assert "/app/core/credits.py" in co_txt
    assert "/app/ui/settings/settings_view.py" in co_txt


def test_about_application_ui_displays_exact_creators_and_no_phone_numbers(app_env):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    QApplication.instance() or QApplication([])

    sv = SettingsView(
        settings_repo=SettingsRepository(app_env["db"]),
        asset_repo=AssetRepository(app_env["db"]),
        paths=app_env["paths"],
        on_theme_changed=lambda _: None,
        on_schema_ref_changed=lambda: None,
    )
    try:
        about_box = sv.findChild(object, "AboutApplicationBox")
        assert about_box is not None
        assert about_box.title() == "About Application"

        # No editable line edits inside About Application
        assert about_box.findChildren(QLineEdit) == []

        labels_txt = " ".join(lbl.text() for lbl in about_box.findChildren(QLabel))
        assert "Independent Asset Manager" in labels_txt
        assert "Office Asset Management System" in labels_txt
        assert f"Version {__version__}" in labels_txt
        assert "Developed &amp; Maintained By" in labels_txt or "Developed & Maintained By" in labels_txt
        for name, email in EXPECTED_CREATORS:
            assert name in labels_txt
            assert email in labels_txt
            assert f"mailto:{email}" in labels_txt

        # Must never contain telephone numbers inside About Application
        assert not re.search(r"\b\d{7,}\b|\+\d{1,3}[-\s]\d{4,}", labels_txt)
    finally:
        sv.close()
        sv.deleteLater()
