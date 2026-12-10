"""Settings view: theme switching, runtime paths, configurable categories/subcategories/statuses."""

from __future__ import annotations

from typing import Callable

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

from app.core.paths import AppPaths
from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.settings_repo import SettingsRepository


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
        add_cat_btn = QPushButton("+ Add Custom Category")
        add_cat_btn.clicked.connect(self._add_category)
        cl.addWidget(self.cat_list)
        cl.addWidget(add_cat_btn)
        lists_row.addWidget(cat_box)

        sub_box = QGroupBox("Subcategories (Selected Category)")
        sl = QVBoxLayout(sub_box)
        self.sub_list = QListWidget()
        add_sub_btn = QPushButton("+ Add Subcategory")
        add_sub_btn.clicked.connect(self._add_subcategory)
        sl.addWidget(self.sub_list)
        sl.addWidget(add_sub_btn)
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

    def refresh(self) -> None:
        theme = self.settings.get("theme", "system")
        self.theme_combo.blockSignals(True)
        idx = self.theme_combo.findData(theme)
        self.theme_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.theme_combo.blockSignals(False)

        self.war_days_spin.blockSignals(True)
        self.war_days_spin.setValue(int(self.settings.get("warranty_alert_days", "60")))
        self.war_days_spin.blockSignals(False)

        self._cats = self.assets.list_categories(active_only=False)
        self.cat_list.clear()
        for c in self._cats:
            self.cat_list.addItem(f"{c['name']} ({c['slug']})")

        self.status_list.clear()
        for s in self.assets.list_statuses(active_only=False):
            self.status_list.addItem(s["name"])

        if self._cats:
            self.cat_list.setCurrentRow(5 if len(self._cats) > 5 else 0)  # Default highlight Peripherals

    def _load_subcats(self, row: int) -> None:
        self.sub_list.clear()
        if row < 0 or row >= len(self._cats):
            return
        cid = int(self._cats[row]["id"])
        for sc in self.assets.list_subcategories(category_id=cid, active_only=False):
            self.sub_list.addItem(sc["name"])

    def _save_theme(self) -> None:
        mode = self.theme_combo.currentData() or "system"
        self.settings.set("theme", mode)
        self.on_theme_changed(mode)

    def _save_war_days(self, val: int) -> None:
        self.settings.set("warranty_alert_days", str(val))

    def _add_category(self) -> None:
        name, ok = QInputDialog.getText(self, "Add Category", "New category name:")
        if ok and name.strip():
            try:
                self.assets.add_category(name.strip(), has_subcategories=True)
                self.refresh()
                self.on_schema_ref_changed()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _add_subcategory(self) -> None:
        row = self.cat_list.currentRow()
        if row < 0 or row >= len(self._cats):
            return
        cat = self._cats[row]
        name, ok = QInputDialog.getText(self, "Add Subcategory", f"New subcategory under '{cat['name']}':")
        if ok and name.strip():
            try:
                self.assets.add_subcategory(int(cat["id"]), name.strip())
                self._load_subcats(row)
                self.on_schema_ref_changed()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _add_status(self) -> None:
        name, ok = QInputDialog.getText(self, "Add Status", "New status label:")
        if ok and name.strip():
            try:
                self.assets.add_status(name.strip())
                self.refresh()
                self.on_schema_ref_changed()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))
