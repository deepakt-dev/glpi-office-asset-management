"""Lifecycle action dialogs: Assign/Transfer, Return, Register/Complete Repair, Bulk Status."""

from __future__ import annotations

from datetime import date

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)


class AssignTransferDialog(QDialog):
    """Assign an available asset or transfer an assigned asset to another employee/department/location."""

    def __init__(
        self,
        asset_tag: str,
        employees: list[dict],
        departments: list[dict],
        locations: list[dict],
        is_transfer: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{'Transfer' if is_transfer else 'Assign'} Asset — {asset_tag}")
        self.resize(440, 320)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.emp_combo = QComboBox()
        self.emp_combo.addItem("-- Unassigned / Dept Pool Only --", None)
        for e in employees:
            lbl = f"{e['full_name']} ({e.get('employee_code') or e.get('department_name') or 'Staff'})"
            self.emp_combo.addItem(lbl, int(e["id"]))

        self.dept_combo = QComboBox()
        self.dept_combo.addItem("-- Keep / Auto from Employee --", None)
        for d in departments:
            self.dept_combo.addItem(d["name"], int(d["id"]))

        self.loc_combo = QComboBox()
        self.loc_combo.addItem("-- Keep Current Location --", None)
        for l in locations:
            self.loc_combo.addItem(l["name"], int(l["id"]))

        self.date_edit = QLineEdit(date.today().isoformat())
        self.notes_edit = QTextEdit()
        self.notes_edit.setMaximumHeight(80)

        form.addRow("Employee:", self.emp_combo)
        form.addRow("Department:", self.dept_combo)
        form.addRow("Location:", self.loc_combo)
        form.addRow("Effective Date (YYYY-MM-DD):", self.date_edit)
        form.addRow("Notes:", self.notes_edit)
        layout.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def values(self) -> dict:
        return {
            "employee_id": self.emp_combo.currentData(),
            "department_id": self.dept_combo.currentData(),
            "location_id": self.loc_combo.currentData(),
            "assigned_date": self.date_edit.text().strip(),
            "notes": self.notes_edit.toPlainText().strip(),
        }


class ReturnAssetDialog(QDialog):
    """Record asset return while preserving full assignment history."""

    def __init__(self, asset_tag: str, locations: list[dict], statuses: list[dict], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Return Asset — {asset_tag}")
        self.resize(420, 280)

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.date_edit = QLineEdit(date.today().isoformat())
        self.condition_combo = QComboBox()
        self.condition_combo.addItems(["Good / Working", "Minor Wear", "Needs Repair / Faulty", "Damaged"])
        self.status_combo = QComboBox()
        for st in statuses:
            if st["name"] != "Assigned":
                self.status_combo.addItem(st["name"])
        self.loc_combo = QComboBox()
        self.loc_combo.addItem("-- Keep Current Location --", None)
        for l in locations:
            self.loc_combo.addItem(l["name"], int(l["id"]))
        self.notes_edit = QTextEdit()
        self.notes_edit.setMaximumHeight(70)

        form.addRow("Return Date:", self.date_edit)
        form.addRow("Return Condition:", self.condition_combo)
        form.addRow("Resulting Status:", self.status_combo)
        form.addRow("Return Location:", self.loc_combo)
        form.addRow("Notes:", self.notes_edit)
        layout.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def values(self) -> dict:
        return {
            "returned_date": self.date_edit.text().strip(),
            "return_condition": self.condition_combo.currentText(),
            "new_status": self.status_combo.currentText(),
            "location_id": self.loc_combo.currentData(),
            "notes": self.notes_edit.toPlainText().strip(),
        }


class RepairDialog(QDialog):
    """Register a new repair ticket on an asset."""

    def __init__(self, asset_tag: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"Register Repair — {asset_tag}")
        self.resize(440, 300)

        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.date_edit = QLineEdit(date.today().isoformat())
        self.vendor_edit = QLineEdit()
        self.cost_spin = QDoubleSpinBox()
        self.cost_spin.setRange(0.0, 10_000_000.0)
        self.cost_spin.setDecimals(2)
        self.issue_edit = QTextEdit()
        self.issue_edit.setMaximumHeight(90)
        self.mark_repair_chk = QCheckBox("Set asset status to 'Under Repair'")
        self.mark_repair_chk.setChecked(True)

        form.addRow("Reported Date:", self.date_edit)
        form.addRow("Service Vendor:", self.vendor_edit)
        form.addRow("Estimated / Actual Cost:", self.cost_spin)
        form.addRow("Issue Description *:", self.issue_edit)
        form.addRow("", self.mark_repair_chk)
        layout.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def values(self) -> dict:
        cost = self.cost_spin.value()
        return {
            "reported_date": self.date_edit.text().strip(),
            "vendor_name": self.vendor_edit.text().strip(),
            "repair_cost": cost if cost > 0 else None,
            "issue_description": self.issue_edit.toPlainText().strip(),
            "mark_under_repair": self.mark_repair_chk.isChecked(),
        }


class BulkStatusDialog(QDialog):
    """Change status for multiple selected assets."""

    def __init__(self, count: int, statuses: list[dict], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Bulk Update Asset Status")
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(f"Update status for {count} selected asset(s):"))
        self.status_combo = QComboBox()
        for s in statuses:
            self.status_combo.addItem(s["name"])
        layout.addWidget(self.status_combo)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)
