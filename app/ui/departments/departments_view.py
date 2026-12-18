"""Departments management view (create, edit, search, activate/deactivate)."""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable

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
from app.ui.widgets.table_helpers import (
    configure_asset_id_table,
    install_asset_id_copy_menu,
    resize_asset_id_columns,
)

if TYPE_CHECKING:
    from app.services.asset_service import AssetService


class _DepartmentAssetsDialog(QDialog):
    """Display all physical assets assigned to a selected department with complete Asset IDs."""

    def __init__(self, asset_service: AssetService, dept: dict, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.asset_service = asset_service
        self.dept = dept
        self.setWindowTitle(f"Department Assets — {dept['name']}")
        self.resize(940, 560)
        lay = QVBoxLayout(self)
        hdr = QLabel(f"Assets in {dept['name']}")
        hdr.setProperty("class", "PageTitle")
        lay.addWidget(hdr)

        rows = asset_service.assets.list_assets(department_id=int(dept["id"]))
        self._rows = rows
        cnt_lbl = QLabel(f"{len(rows)} asset(s)")
        cnt_lbl.setStyleSheet("font-weight: 600;")
        lay.addWidget(cnt_lbl)

        self.tbl = QTableWidget(len(rows), 8)
        self.tbl.setHorizontalHeaderLabels(
            ["Asset ID", "Category", "Manufacturer", "Model", "Capacity", "Serial Number", "Assigned Employee", "Status"]
        )
        configure_asset_id_table(self.tbl, id_columns=(0,), min_id_width=240, min_other_width=105)
        install_asset_id_copy_menu(self.tbl, id_column=0)
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        for r, a in enumerate(rows):
            cat = a["category_name"] + (f" / {a['subcategory_name']}" if a["subcategory_name"] else "")
            vals = [
                a["asset_tag"],
                cat,
                a["manufacturer"],
                a["model"],
                a.get("spec_capacity", ""),
                a["serial_number"],
                a["employee_name"],
                a["status"],
            ]
            for c, v in enumerate(vals):
                item = QTableWidgetItem(str(v or ""))
                if c == 0 and v:
                    item.setToolTip(f"{v} (Right-click to copy)")
                self.tbl.setItem(r, c, item)
        resize_asset_id_columns(self.tbl, id_columns=(0,), min_id_width=240, min_other_width=105)
        lay.addWidget(self.tbl, 1)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        lay.addWidget(close_btn)


class _DeptDialog(QDialog):
    def __init__(self, existing: dict | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Department" if existing else "Add Department")
        form = QFormLayout(self)
        self.name_edit = QLineEdit(existing.get("name", "") if existing else "")
        self.code_edit = QLineEdit(existing.get("code", "") if existing else "")
        self.desc_edit = QLineEdit(existing.get("description", "") if existing else "")
        self.active_chk = QCheckBox("Active")
        self.active_chk.setChecked(bool(existing.get("active", 1)) if existing else True)
        form.addRow("Department Name *:", self.name_edit)
        form.addRow("Short Code:", self.code_edit)
        form.addRow("Description:", self.desc_edit)
        form.addRow("", self.active_chk)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        form.addRow(btns)


class DepartmentsView(QWidget):
    """Manage office departments."""

    def __init__(
        self,
        org: OrgRepository,
        on_changed: Callable[[], None] | None = None,
        asset_service: AssetService | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.org = org
        self.on_changed = on_changed
        self.asset_service = asset_service
        self._rows: list[dict] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        t = QLabel("Departments")
        t.setProperty("class", "PageTitle")
        hdr.addWidget(t, 1)
        view_assets_btn = QPushButton("View Assets")
        view_assets_btn.clicked.connect(self._view_assets)
        add_btn = QPushButton("+ Add Department")
        add_btn.setProperty("primary", "true")
        add_btn.clicked.connect(self._add)
        edit_btn = QPushButton("Edit Selected")
        edit_btn.clicked.connect(self._edit)
        toggle_btn = QPushButton("Toggle Active / Inactive")
        toggle_btn.clicked.connect(self._toggle)
        del_btn = QPushButton("Delete")
        del_btn.setProperty("danger", "true")
        del_btn.clicked.connect(self._delete)
        hdr.addWidget(view_assets_btn)
        hdr.addWidget(add_btn)
        hdr.addWidget(edit_btn)
        hdr.addWidget(toggle_btn)
        hdr.addWidget(del_btn)
        root.addLayout(hdr)

        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search department name or code...")
        self.search_edit.textChanged.connect(lambda _: self.refresh())
        root.addWidget(self.search_edit)

        self.tbl = QTableWidget(0, 6)
        self.tbl.setHorizontalHeaderLabels(["Department Name", "Code", "Description", "Employees", "Assets", "Status"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.doubleClicked.connect(lambda _: self._view_assets())
        root.addWidget(self.tbl, 1)

    def refresh(self) -> None:
        rows = self.org.list_departments(search=self.search_edit.text(), include_inactive=True)
        self._rows = rows
        self.tbl.setRowCount(len(rows))
        for r, d in enumerate(rows):
            vals = [d["name"], d["code"], d["description"], d["employee_count"], d["asset_count"], "Active" if d["active"] else "Inactive"]
            for c, v in enumerate(vals):
                self.tbl.setItem(r, c, QTableWidgetItem(str(v or "")))

    def _add(self) -> None:
        dlg = _DeptDialog(parent=self)
        if dlg.exec():
            try:
                self.org.upsert_department(dlg.name_edit.text(), dlg.code_edit.text(), dlg.desc_edit.text(), active=1 if dlg.active_chk.isChecked() else 0)
                self.refresh()
                if self.on_changed:
                    self.on_changed()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _edit(self) -> None:
        r = self.tbl.currentRow()
        if r < 0 or r >= len(self._rows):
            return
        d = self._rows[r]
        dlg = _DeptDialog(existing=d, parent=self)
        if dlg.exec():
            try:
                self.org.upsert_department(dlg.name_edit.text(), dlg.code_edit.text(), dlg.desc_edit.text(), dept_id=int(d["id"]), active=1 if dlg.active_chk.isChecked() else 0)
                self.refresh()
                if self.on_changed:
                    self.on_changed()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _view_assets(self) -> None:
        if self.asset_service is None:
            return
        r = self.tbl.currentRow()
        if r < 0 or r >= len(self._rows):
            QMessageBox.information(self, "Select Department", "Please select a department first.")
            return
        dlg = _DepartmentAssetsDialog(self.asset_service, self._rows[r], parent=self)
        dlg.exec()

    def _toggle(self) -> None:
        r = self.tbl.currentRow()
        if r < 0 or r >= len(self._rows):
            return
        d = self._rows[r]
        new_state = 0 if d["active"] else 1
        self.org.upsert_department(d["name"], d["code"], d["description"], dept_id=int(d["id"]), active=new_state)
        self.refresh()
        if self.on_changed:
            self.on_changed()

    def _delete(self) -> None:
        r = self.tbl.currentRow()
        if r < 0 or r >= len(self._rows):
            QMessageBox.information(self, "Select Department", "Please select a department to delete.")
            return
        d = self._rows[r]
        ans = QMessageBox.question(
            self,
            "Delete Department",
            f"Permanently delete department '{d['name']}'?\n\n"
            "(Only departments with zero employees, assets, and assignment history can be deleted.)",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            self.org.delete_department(int(d["id"]))
            self.refresh()
            if self.on_changed:
                self.on_changed()
        except ValueError as exc:
            QMessageBox.warning(self, "Cannot Delete Department", str(exc))
        except Exception as exc:
            QMessageBox.critical(self, "Error", str(exc))
