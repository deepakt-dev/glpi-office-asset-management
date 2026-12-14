"""Lifecycle action dialogs: Assign/Transfer, Return, Register/Complete Repair, Bulk Status."""

from __future__ import annotations

from datetime import date
from typing import Any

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

from app.ui.widgets.searchable_combo import SearchableComboBox


def format_employee_search_entry(e: dict[str, Any]) -> dict[str, Any]:
    """Build compact input text and rich multi-detail dropdown suggestion entry for an employee."""
    emp_name = str(e.get("full_name") or "").strip()
    emp_code = str(e.get("employee_code") or "").strip()
    dept_name = str(e.get("department_name") or "").strip()
    loc_name = str(e.get("last_location_name") or "").strip()
    emp_db_id = int(e["id"])

    tag_part = emp_code or dept_name or f"ID #{emp_db_id}"
    label = f"{emp_name} ({tag_part})"

    detail_parts = [f"ID: {emp_code}" if emp_code else f"DB ID: {emp_db_id}"]
    if dept_name:
        detail_parts.append(f"Dept: {dept_name}")
    if loc_name:
        detail_parts.append(f"Loc: {loc_name}")
    popup_label = f"{emp_name}\n{'  |  '.join(detail_parts)}"

    return {
        "label": label,
        "popup_label": popup_label,
        "data": emp_db_id,
        "primary": emp_name,
        "secondary": emp_code or str(emp_db_id),
        "search_text": f"{emp_name} {emp_code} {emp_db_id} {dept_name} {loc_name}".strip(),
        "meta": {
            "department_id": e.get("department_id"),
            "last_location_id": e.get("last_location_id"),
            "department_name": dept_name,
            "last_location_name": loc_name,
        },
    }


def make_org_query_callbacks(
    org_repo: Any,
    *,
    emp_sentinel: str | None = "-- Unassigned / Dept Pool Only --",
    dept_sentinel: str | None = "-- Keep / Auto from Employee --",
    loc_sentinel: str | None = "-- Keep Current Location --",
) -> tuple[Any, Any, Any]:
    """Return thread-safe SQLite search callbacks for Employee, Department, and Location combos."""

    def _query_employees(q: str, limit: int | None) -> tuple[list[dict[str, Any]], int]:
        rows, total = org_repo.search_employees(q, limit=limit)
        out: list[dict[str, Any]] = []
        include_sentinel = bool(emp_sentinel) and not (q or "").strip()
        if include_sentinel:
            out.append({"label": emp_sentinel, "popup_label": emp_sentinel, "data": None, "primary": emp_sentinel, "secondary": "", "search_text": "", "meta": {}})
        for e in rows:
            out.append(format_employee_search_entry(e))
        return out, total + (1 if include_sentinel else 0)

    def _query_departments(q: str, limit: int | None) -> tuple[list[dict[str, Any]], int]:
        rows, total = org_repo.search_departments(q, limit=limit)
        out: list[dict[str, Any]] = []
        has_q = bool((q or "").strip())
        if not has_q:
            out.append({"label": dept_sentinel, "popup_label": dept_sentinel, "data": None, "primary": dept_sentinel, "secondary": "", "search_text": "", "meta": {}})
        for d in rows:
            code = str(d.get("code") or "").strip()
            lbl = d["name"]
            pop = f"{d['name']} ({code})" if code else d["name"]
            out.append({"label": lbl, "popup_label": pop, "data": int(d["id"]), "primary": str(d["name"]), "secondary": code, "search_text": f"{d['name']} {code}", "meta": {}})
        return out, total + (1 if not has_q else 0)

    def _query_locations(q: str, limit: int | None) -> tuple[list[dict[str, Any]], int]:
        rows, total = org_repo.search_locations(q, limit=limit)
        out: list[dict[str, Any]] = []
        has_q = bool((q or "").strip())
        if not has_q:
            out.append({"label": loc_sentinel, "popup_label": loc_sentinel, "data": None, "primary": loc_sentinel, "secondary": "", "search_text": "", "meta": {}})
        for l in rows:
            bldg = str(l.get("building") or "").strip()
            pop = f"{l['name']} ({bldg})" if bldg else l["name"]
            out.append({"label": l["name"], "popup_label": pop, "data": int(l["id"]), "primary": str(l["name"]), "secondary": bldg, "search_text": f"{l['name']} {bldg}", "meta": {}})
        return out, total + (1 if not has_q else 0)

    return _query_employees, _query_departments, _query_locations


class AssignTransferDialog(QDialog):
    """Assign an available asset or transfer an assigned asset with searchable Employee/Dept/Location dropdowns."""

    def __init__(
        self,
        asset_tag: str,
        employees: list[dict],
        departments: list[dict],
        locations: list[dict],
        is_transfer: bool = False,
        org_repo: Any = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{'Transfer' if is_transfer else 'Assign'} Asset — {asset_tag}")
        self.resize(500, 350)
        self._org_repo = org_repo
        self._dept_manual_override = False
        self._loc_manual_override = False
        self._programmatic_fill = False

        layout = QVBoxLayout(self)
        form = QFormLayout()

        self.emp_combo = SearchableComboBox(
            placeholder="Employee ID / Name",
            empty_text="No matching employees found",
            show_on_empty_click=False,
            show_dropdown_button=False,
            allow_show_all=False,
        )
        for e in employees:
            item = format_employee_search_entry(e)
            self.emp_combo.addItem(
                item["label"],
                item["data"],
                primary=item["primary"],
                secondary=item["secondary"],
                search_text=item["search_text"],
                popup_label=item["popup_label"],
                meta=item["meta"],
            )

        self.dept_combo = SearchableComboBox(
            placeholder="Search or enter Department...",
            empty_text="No matching departments found",
        )
        self.dept_combo.addItem("-- Keep / Auto from Employee --", None, primary="-- Keep / Auto from Employee --")
        for d in departments:
            self.dept_combo.addItem(
                d["name"],
                int(d["id"]),
                primary=str(d["name"]),
                secondary=str(d.get("code") or ""),
            )

        self.loc_combo = SearchableComboBox(
            placeholder="Search or enter Location...",
            empty_text="No matching locations found",
        )
        self.loc_combo.addItem("-- Keep Current Location --", None, primary="-- Keep Current Location --")
        for l in locations:
            self.loc_combo.addItem(l["name"], int(l["id"]), primary=str(l["name"]))

        if org_repo is not None:
            q_emp, q_dept, q_loc = make_org_query_callbacks(org_repo, emp_sentinel=None)
            self.emp_combo.set_query_fn(q_emp)
            self.dept_combo.set_query_fn(q_dept)
            self.loc_combo.set_query_fn(q_loc)

        self.emp_combo.selectionChanged.connect(self._on_employee_selected)
        self.dept_combo.selectionChanged.connect(self._on_dept_manual)
        self.loc_combo.selectionChanged.connect(self._on_loc_manual)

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

    def _on_dept_manual(self, val: object) -> None:
        if not self._programmatic_fill:
            self._dept_manual_override = val is not None

    def _on_loc_manual(self, val: object) -> None:
        if not self._programmatic_fill:
            self._loc_manual_override = val is not None

    def _on_employee_selected(self, emp_id: object) -> None:
        if emp_id is None:
            return
        meta = self.emp_combo.currentMeta()
        dept_id = meta.get("department_id")
        loc_id = meta.get("last_location_id")
        self._programmatic_fill = True
        try:
            if not self._dept_manual_override and dept_id is not None:
                self.dept_combo.setCurrentData(int(dept_id))
            if not self._loc_manual_override and loc_id is not None:
                self.loc_combo.setCurrentData(int(loc_id))
        finally:
            self._programmatic_fill = False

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
