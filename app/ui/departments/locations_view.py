"""Physical Office Locations management view."""

from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database.repositories.org_repo import OrgRepository


class _LocDialog(QDialog):
    def __init__(self, existing: dict | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Location" if existing else "Add Location")
        form = QFormLayout(self)
        self.name_edit = QLineEdit(existing.get("name", "") if existing else "")
        self.bldg_edit = QLineEdit(existing.get("building", "") if existing else "")
        self.floor_edit = QLineEdit(existing.get("floor", "") if existing else "")
        self.room_edit = QLineEdit(existing.get("room", "") if existing else "")
        self.desc_edit = QLineEdit(existing.get("description", "") if existing else "")
        self.active_chk = QCheckBox("Active")
        self.active_chk.setChecked(bool(existing.get("active", 1)) if existing else True)
        form.addRow("Location Name *:", self.name_edit)
        form.addRow("Building:", self.bldg_edit)
        form.addRow("Floor:", self.floor_edit)
        form.addRow("Room / Block:", self.room_edit)
        form.addRow("Description:", self.desc_edit)
        form.addRow("", self.active_chk)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        form.addRow(btns)


class LocationsView(QWidget):
    """Manage physical office locations."""

    def __init__(self, org: OrgRepository, on_changed: Callable[[], None] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.org = org
        self.on_changed = on_changed
        self._rows: list[dict] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        t = QLabel("Locations")
        t.setProperty("class", "PageTitle")
        hdr.addWidget(t, 1)
        add_btn = QPushButton("+ Add Location")
        add_btn.setProperty("primary", "true")
        add_btn.clicked.connect(self._add)
        edit_btn = QPushButton("Edit Selected")
        edit_btn.clicked.connect(self._edit)
        hdr.addWidget(add_btn)
        hdr.addWidget(edit_btn)
        root.addLayout(hdr)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search location, building, floor, room...")
        self.search_edit.textChanged.connect(lambda _: self.refresh())
        root.addWidget(self.search_edit)

        self.tbl = QTableWidget(0, 6)
        self.tbl.setHorizontalHeaderLabels(["Location Name", "Building", "Floor", "Room", "Assets", "Status"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        root.addWidget(self.tbl, 1)

    def refresh(self) -> None:
        rows = self.org.list_locations(search=self.search_edit.text(), include_inactive=True)
        self._rows = rows
        self.tbl.setRowCount(len(rows))
        for r, l in enumerate(rows):
            vals = [l["name"], l["building"], l["floor"], l["room"], l["asset_count"], "Active" if l["active"] else "Inactive"]
            for c, v in enumerate(vals):
                self.tbl.setItem(r, c, QTableWidgetItem(str(v or "")))

    def _add(self) -> None:
        dlg = _LocDialog(parent=self)
        if dlg.exec():
            try:
                self.org.upsert_location(
                    dlg.name_edit.text(), dlg.bldg_edit.text(), dlg.floor_edit.text(), dlg.room_edit.text(), dlg.desc_edit.text(),
                    active=1 if dlg.active_chk.isChecked() else 0,
                )
                self.refresh()
                if self.on_changed:
                    self.on_changed()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _edit(self) -> None:
        r = self.tbl.currentRow()
        if r < 0 or r >= len(self._rows):
            return
        l = self._rows[r]
        dlg = _LocDialog(existing=l, parent=self)
        if dlg.exec():
            try:
                self.org.upsert_location(
                    dlg.name_edit.text(), dlg.bldg_edit.text(), dlg.floor_edit.text(), dlg.room_edit.text(), dlg.desc_edit.text(),
                    loc_id=int(l["id"]), active=1 if dlg.active_chk.isChecked() else 0,
                )
                self.refresh()
                if self.on_changed:
                    self.on_changed()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))
