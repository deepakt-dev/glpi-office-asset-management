"""Employees directory and per-employee assigned asset viewer."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.database.repositories.org_repo import OrgRepository


class _EmployeeDialog(QDialog):
    def __init__(self, org: OrgRepository, existing: dict | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit Employee" if existing else "Add Employee")
        self.resize(420, 340)
        form = QFormLayout(self)

        self.code_edit = QLineEdit(existing.get("employee_code", "") if existing else "")
        self.name_edit = QLineEdit(existing.get("full_name", "") if existing else "")
        self.dept_combo = QComboBox()
        self.dept_combo.addItem("-- Unassigned --", None)
        for d in org.list_departments(include_inactive=False):
            self.dept_combo.addItem(d["name"], int(d["id"]))
        if existing and existing.get("department_id"):
            idx = self.dept_combo.findData(int(existing["department_id"]))
            if idx >= 0:
                self.dept_combo.setCurrentIndex(idx)

        self.desig_edit = QLineEdit(existing.get("designation", "") if existing else "")
        self.email_edit = QLineEdit(existing.get("email", "") if existing else "")
        self.phone_edit = QLineEdit(existing.get("phone", "") if existing else "")
        self.type_combo = QComboBox()
        self.type_combo.addItems(["Permanent", "Contract", "Outsourced", "Intern"])
        if existing and existing.get("employment_type"):
            self.type_combo.setCurrentText(existing["employment_type"])
        self.status_combo = QComboBox()
        self.status_combo.addItems(["Active", "On Leave", "Separated"])
        if existing and existing.get("employment_status"):
            self.status_combo.setCurrentText(existing["employment_status"])

        form.addRow("Employee ID / Code:", self.code_edit)
        form.addRow("Full Name *:", self.name_edit)
        form.addRow("Department:", self.dept_combo)
        form.addRow("Designation:", self.desig_edit)
        form.addRow("Email:", self.email_edit)
        form.addRow("Phone / Intercom:", self.phone_edit)
        form.addRow("Employment Type:", self.type_combo)
        form.addRow("Employment Status:", self.status_combo)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        form.addRow(btns)

    def values(self) -> dict:
        return {
            "employee_code": self.code_edit.text().strip(),
            "full_name": self.name_edit.text().strip(),
            "department_id": self.dept_combo.currentData(),
            "designation": self.desig_edit.text().strip(),
            "email": self.email_edit.text().strip(),
            "phone": self.phone_edit.text().strip(),
            "employment_type": self.type_combo.currentText(),
            "employment_status": self.status_combo.currentText(),
        }


class EmployeesView(QWidget):
    """Manage employees and inspect every asset assigned to a selected employee."""

    def __init__(self, org: OrgRepository, on_changed: Callable[[], None] | None = None, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.org = org
        self.on_changed = on_changed
        self._employees: list[dict] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        t = QLabel("Employees")
        t.setProperty("class", "PageTitle")
        hdr.addWidget(t, 1)
        add_btn = QPushButton("+ Add Employee")
        add_btn.setProperty("primary", "true")
        add_btn.clicked.connect(self._add_emp)
        edit_btn = QPushButton("Edit Selected")
        edit_btn.clicked.connect(self._edit_emp)
        hdr.addWidget(add_btn)
        hdr.addWidget(edit_btn)
        root.addLayout(hdr)

        fbar = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search name, employee ID, designation, department...")
        self.search_edit.textChanged.connect(lambda _: self.refresh())
        self.dept_filter = QComboBox()
        self.dept_filter.currentIndexChanged.connect(lambda _: self.refresh())
        fbar.addWidget(self.search_edit, 2)
        fbar.addWidget(self.dept_filter, 1)
        root.addLayout(fbar)

        splitter = QSplitter(Qt.Orientation.Vertical)

        self.tbl = QTableWidget(0, 7)
        self.tbl.setHorizontalHeaderLabels(["Emp ID", "Full Name", "Department", "Designation", "Contact", "Status", "Assigned Assets"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.tbl.itemSelectionChanged.connect(self._load_assigned_assets)
        splitter.addWidget(self.tbl)

        bot = QWidget()
        bl = QVBoxLayout(bot)
        bl.setContentsMargins(0, 6, 0, 0)
        self._assigned_lbl = QLabel("Assigned Assets for Selected Employee")
        self._assigned_lbl.setStyleSheet("font-weight: 700;")
        bl.addWidget(self._assigned_lbl)
        self.assigned_tbl = QTableWidget(0, 6)
        self.assigned_tbl.setHorizontalHeaderLabels(["Asset ID", "Category", "Manufacturer", "Model", "Serial Number", "Location"])
        self.assigned_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.assigned_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        bl.addWidget(self.assigned_tbl)
        splitter.addWidget(bot)
        splitter.setSizes([380, 220])
        root.addWidget(splitter, 1)

    def refresh(self) -> None:
        cur_dept = self.dept_filter.currentData()
        self.dept_filter.blockSignals(True)
        self.dept_filter.clear()
        self.dept_filter.addItem("All Departments", None)
        for d in self.org.list_departments():
            self.dept_filter.addItem(d["name"], int(d["id"]))
        if cur_dept is not None:
            idx = self.dept_filter.findData(cur_dept)
            if idx >= 0:
                self.dept_filter.setCurrentIndex(idx)
        self.dept_filter.blockSignals(False)

        emps = self.org.list_employees(search=self.search_edit.text(), department_id=self.dept_filter.currentData())
        self._employees = emps
        self.tbl.setRowCount(len(emps))
        for r, e in enumerate(emps):
            contact = " / ".join(x for x in (e["phone"], e["email"]) if x)
            vals = [e["employee_code"], e["full_name"], e["department_name"], e["designation"], contact, e["employment_status"], e["assigned_asset_count"]]
            for c, v in enumerate(vals):
                self.tbl.setItem(r, c, QTableWidgetItem(str(v or "")))
        self.assigned_tbl.setRowCount(0)

    def _load_assigned_assets(self) -> None:
        row = self.tbl.currentRow()
        if row < 0 or row >= len(self._employees):
            self.assigned_tbl.setRowCount(0)
            return
        emp = self._employees[row]
        assets = self.org.get_employee_assets(int(emp["id"]))
        self._assigned_lbl.setText(f"Assigned Assets for {emp['full_name']} ({len(assets)})")
        self.assigned_tbl.setRowCount(len(assets))
        for r, a in enumerate(assets):
            cat = a["category_name"] + (f" / {a['subcategory_name']}" if a["subcategory_name"] else "")
            for c, v in enumerate([a["asset_tag"], cat, a["manufacturer"], a["model"], a["serial_number"], a["location_name"]]):
                self.assigned_tbl.setItem(r, c, QTableWidgetItem(str(v or "")))

    def _add_emp(self) -> None:
        dlg = _EmployeeDialog(self.org, parent=self)
        if dlg.exec():
            try:
                self.org.upsert_employee(**dlg.values())
                self.refresh()
                if self.on_changed:
                    self.on_changed()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))

    def _edit_emp(self) -> None:
        row = self.tbl.currentRow()
        if row < 0 or row >= len(self._employees):
            return
        emp = self._employees[row]
        dlg = _EmployeeDialog(self.org, existing=emp, parent=self)
        if dlg.exec():
            try:
                self.org.upsert_employee(emp_id=int(emp["id"]), **dlg.values())
                self.refresh()
                if self.on_changed:
                    self.on_changed()
            except Exception as exc:
                QMessageBox.critical(self, "Error", str(exc))
