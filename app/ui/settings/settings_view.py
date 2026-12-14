"""Settings view: theme switching, runtime paths, configurable categories/subcategories/statuses."""

from __future__ import annotations

import html
from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QListWidget,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from app import __version__
from app.core.credits import load_creator_credits
from app.core.paths import AppPaths
from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.settings_repo import SettingsRepository
from app.ui.widgets.category_dialogs import (
    run_add_category_dialog,
    run_add_subcategory_dialog,
    run_delete_category_dialog,
    run_delete_subcategory_dialog,
    run_rename_category_dialog,
    run_rename_subcategory_dialog,
)


class SettingsView(QWidget):
    """Manage Light/Dark/System themes, preferences, categories, peripheral subcategories, and statuses."""

    def __init__(
        self,
        settings_repo: SettingsRepository,
        asset_repo: AssetRepository,
        paths: AppPaths,
        on_theme_changed: Callable[[str], None],
        on_schema_ref_changed: Callable[[], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.settings = settings_repo
        self.assets = asset_repo
        self.paths = paths
        self.on_theme_changed = on_theme_changed
        self.on_schema_ref_changed = on_schema_ref_changed
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        t = QLabel("Settings & Configuration")
        t.setProperty("class", "PageTitle")
        root.addWidget(t)

        # Appearance & Preferences
        app_box = QGroupBox("Appearance && Application Preferences")
        af = QFormLayout(app_box)
        self.theme_combo = QComboBox()
        self.theme_combo.addItem("System Default", "system")
        self.theme_combo.addItem("Light Theme", "light")
        self.theme_combo.addItem("Dark Theme", "dark")
        self.theme_combo.currentIndexChanged.connect(self._save_theme)

        self.war_days_spin = QSpinBox()
        self.war_days_spin.setRange(7, 365)
        self.war_days_spin.valueChanged.connect(self._save_war_days)

        af.addRow("Theme:", self.theme_combo)
        af.addRow("Dashboard Warranty Alert Window (days):", self.war_days_spin)
        af.addRow("User Data Root (Separate from App Install):", QLabel(str(self.paths.root)))
        af.addRow("SQLite Database File:", QLabel(str(self.paths.db_path)))
        root.addWidget(app_box)

        # Configurable Categories, Subcategories & Statuses
        lists_row = QHBoxLayout()

        cat_box = QGroupBox("Asset Categories")
        cl = QVBoxLayout(cat_box)
        self.cat_list = QListWidget()
        self.cat_list.currentRowChanged.connect(self._load_subcats)
        cat_btns = QHBoxLayout()
        add_cat_btn = QPushButton("+ Add")
        add_cat_btn.clicked.connect(self._add_category)
        ren_cat_btn = QPushButton("Rename")
        ren_cat_btn.clicked.connect(self._rename_category)
        del_cat_btn = QPushButton("Delete")
        del_cat_btn.clicked.connect(self._delete_category)
        cat_btns.addWidget(add_cat_btn)
        cat_btns.addWidget(ren_cat_btn)
        cat_btns.addWidget(del_cat_btn)
        cl.addWidget(self.cat_list)
        cl.addLayout(cat_btns)
        lists_row.addWidget(cat_box)

        sub_box = QGroupBox("Subcategories (Selected Category)")
        sl = QVBoxLayout(sub_box)
        self.sub_list = QListWidget()
        sub_btns = QHBoxLayout()
        add_sub_btn = QPushButton("+ Add")
        add_sub_btn.clicked.connect(self._add_subcategory)
        ren_sub_btn = QPushButton("Rename")
        ren_sub_btn.clicked.connect(self._rename_subcategory)
        del_sub_btn = QPushButton("Delete")
        del_sub_btn.clicked.connect(self._delete_subcategory)
        sub_btns.addWidget(add_sub_btn)
        sub_btns.addWidget(ren_sub_btn)
        sub_btns.addWidget(del_sub_btn)
        sl.addWidget(self.sub_list)
        sl.addLayout(sub_btns)
        lists_row.addWidget(sub_box)

        st_box = QGroupBox("Asset Statuses")
        stl = QVBoxLayout(st_box)
        self.status_list = QListWidget()
        add_st_btn = QPushButton("+ Add Status")
        add_st_btn.clicked.connect(self._add_status)
        stl.addWidget(self.status_list)
        stl.addWidget(add_st_btn)
        lists_row.addWidget(st_box)

        root.addLayout(lists_row, 1)

        credits_meta = load_creator_credits()

        about_box = QGroupBox("About Application")
        about_box.setObjectName("AboutApplicationBox")
        about_lay = QVBoxLayout(about_box)
        about_lay.setSpacing(6)

        app_hdr = QLabel(
            f"<b>{html.escape(credits_meta.application_name)}</b>  ·  Version {html.escape(__version__)}"
        )
        app_sub = QLabel(credits_meta.subtitle)
        app_sub.setProperty("class", "PageSubtitle")
        dev_hdr = QLabel(f"<b>{html.escape(credits_meta.section_heading)}</b>")
        dev_hdr.setStyleSheet("margin-top: 6px;")

        about_lay.addWidget(app_hdr)
        about_lay.addWidget(app_sub)
        about_lay.addWidget(dev_hdr)

        credits_form = QFormLayout()
        credits_form.setContentsMargins(0, 2, 0, 0)
        credits_form.setSpacing(4)
        for creator in credits_meta.creators:
            safe_email = html.escape(creator.email)
            email_lbl = QLabel(f'<a href="mailto:{safe_email}">{safe_email}</a>')
            email_lbl.setTextFormat(Qt.TextFormat.RichText)
            email_lbl.setOpenExternalLinks(True)
            email_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
            credits_form.addRow(f"{creator.name}:", email_lbl)

        about_lay.addLayout(credits_form)
        root.addWidget(about_box)

    def refresh(self) -> None:
        theme = self.settings.get("theme", "system")
        self.theme_combo.blockSignals(True)
        idx = self.theme_combo.findData(theme)
        self.theme_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.theme_combo.blockSignals(False)

        self.war_days_spin.blockSignals(True)
        self.war_days_spin.setValue(int(self.settings.get("warranty_alert_days", "60")))
        self.war_days_spin.blockSignals(False)

        self._cats = self.assets.list_categories(active_only=True)
        self.cat_list.clear()
        for c in self._cats:
            tag = "" if int(c.get("is_system", 1)) == 1 else " [Custom]"
            self.cat_list.addItem(f"{c['name']} ({c['slug']}){tag}")

        self.status_list.clear()
        for s in self.assets.list_statuses(active_only=False):
            self.status_list.addItem(s["name"])

        if self._cats:
            self.cat_list.setCurrentRow(2 if len(self._cats) > 2 else 0)

    def _load_subcats(self, row: int) -> None:
        self.sub_list.clear()
        self._subs: list[dict] = []
        if row < 0 or row >= len(self._cats):
            return
        cid = int(self._cats[row]["id"])
        self._subs = self.assets.list_subcategories(category_id=cid, active_only=True)
        for sc in self._subs:
            self.sub_list.addItem(sc["name"])

    def _save_theme(self) -> None:
        mode = self.theme_combo.currentData() or "system"
        self.settings.set("theme", mode)
        self.on_theme_changed(mode)

    def _save_war_days(self, val: int) -> None:
        self.settings.set("warranty_alert_days", str(val))

    def _add_category(self) -> None:
        new_id = run_add_category_dialog(self, self.assets)
        if new_id is not None:
            self.refresh()
            for i, c in enumerate(self._cats):
                if int(c["id"]) == new_id:
                    self.cat_list.setCurrentRow(i)
                    break
            self.on_schema_ref_changed()

    def _rename_category(self) -> None:
        row = self.cat_list.currentRow()
        if row < 0 or row >= len(self._cats):
            return
        if run_rename_category_dialog(self, self.assets, self._cats[row]):
            self.refresh()
            if row < self.cat_list.count():
                self.cat_list.setCurrentRow(row)
            self.on_schema_ref_changed()

    def _delete_category(self) -> None:
        row = self.cat_list.currentRow()
        if row < 0 or row >= len(self._cats):
            return
        if run_delete_category_dialog(self, self.assets, self._cats[row]):
            self.refresh()
            self.on_schema_ref_changed()

    def _add_subcategory(self) -> None:
        row = self.cat_list.currentRow()
        default_cid = int(self._cats[row]["id"]) if 0 <= row < len(self._cats) else None
        res = run_add_subcategory_dialog(self, self.assets, default_category_id=default_cid)
        if res is not None:
            self._load_subcats(row)
            self.on_schema_ref_changed()

    def _rename_subcategory(self) -> None:
        crow = self.cat_list.currentRow()
        srow = self.sub_list.currentRow()
        if crow < 0 or crow >= len(self._cats) or srow < 0 or srow >= len(self._subs):
            return
        if run_rename_subcategory_dialog(self, self.assets, self._subs[srow]):
            self._load_subcats(crow)
            self.on_schema_ref_changed()

    def _delete_subcategory(self) -> None:
        crow = self.cat_list.currentRow()
        srow = self.sub_list.currentRow()
        if crow < 0 or crow >= len(self._cats) or srow < 0 or srow >= len(self._subs):
            return
        if run_delete_subcategory_dialog(self, self.assets, self._cats[crow], self._subs[srow]):
            self._load_subcats(crow)
            self.on_schema_ref_changed()

    def _add_status(self) -> None:
        name, ok = QInputDialog.getText(self, "Add Status", "New status label:")
        if ok and name.strip():
            try:
                self.assets.add_status(name.strip())
                self.refresh()
                self.on_schema_ref_changed()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))
