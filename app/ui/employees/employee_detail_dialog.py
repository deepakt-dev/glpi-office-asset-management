"""Employee Details dialog displaying employee profile, all assigned assets, and dedicated External Hard Disks."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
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


def is_external_hdd_asset(asset: dict[str, Any]) -> bool:
    """Identify dedicated external hard disk physical assets (excluding internal PC/laptop drives)."""
    cat_slug = str(asset.get("category_slug") or "").strip().lower()
    sub_slug = str(asset.get("subcategory_slug") or "").strip().lower()
    sub_name = str(asset.get("subcategory_name") or "").strip().lower()
    if sub_slug in ("hdd", "external_hdd"):
        return True
    if sub_name in ("hdd", "external hard disk (hdd)", "external hdds / ssds"):
        return True
    if cat_slug == "storage_devices" and sub_slug != "ssd":
        return True
    return False


class EmployeeDetailsDialog(QDialog):
    """Show employee info, dedicated External Hard Disks section, and all assigned assets."""

    def __init__(
        self,
        org: OrgRepository,
        employee: dict[str, Any],
        *,
        asset_service: AssetService | None = None,
        on_changed: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.org = org
        self.employee = dict(employee)
        self.asset_service = asset_service
        self.on_changed = on_changed
        self._all_assets: list[dict[str, Any]] = []
        self._hdd_assets: list[dict[str, Any]] = []

        self.setWindowTitle(f"Employee Details — {self.employee.get('full_name', '')}")
        self.resize(940, 660)
        self._build_ui()
        self.reload()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(12)

        # Header & profile summary card
        prof_card = QFrame()
        prof_card.setProperty("class", "Card")
        pl = QVBoxLayout(prof_card)
        pl.setContentsMargins(14, 12, 14, 12)
        pl.setSpacing(4)

        self._title_lbl = QLabel(str(self.employee.get("full_name") or "Employee"))
        self._title_lbl.setProperty("class", "PageTitle")
        pl.addWidget(self._title_lbl)

        self._meta_lbl = QLabel("")
        self._meta_lbl.setWordWrap(True)
        self._meta_lbl.setProperty("class", "PageSubtitle")
        pl.addWidget(self._meta_lbl)
        root.addWidget(prof_card)

        # Dedicated External Hard Disks section
        hdd_card = QFrame()
        hdd_card.setProperty("class", "Card")
        hl = QVBoxLayout(hdd_card)
        hl.setContentsMargins(12, 10, 12, 10)
        hl.setSpacing(8)

        hdd_hdr = QHBoxLayout()
        self._hdd_title_lbl = QLabel("External Hard Disks (0)")
        self._hdd_title_lbl.setStyleSheet("font-weight: 700; font-size: 10.5pt;")
        hdd_hdr.addWidget(self._hdd_title_lbl, 1)
        hl.addLayout(hdd_hdr)

        self._hdd_empty_lbl = QLabel("No external hard disks assigned to this employee.")
        self._hdd_empty_lbl.setProperty("class", "PageSubtitle")
        self._hdd_empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        hl.addWidget(self._hdd_empty_lbl)

        self.hdd_tbl = QTableWidget(0, 6)
        self.hdd_tbl.setHorizontalHeaderLabels(
            ["Asset ID", "Manufacturer", "Model", "Capacity", "Serial Number", "Status"]
        )
        configure_asset_id_table(self.hdd_tbl, id_columns=(0,), min_id_width=240, min_other_width=105)
        install_asset_id_copy_menu(self.hdd_tbl, id_column=0)
        self.hdd_tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.hdd_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.hdd_tbl.setMinimumHeight(140)
        self.hdd_tbl.doubleClicked.connect(lambda _: self._open_asset_from_table(self.hdd_tbl, self._hdd_assets))
        hl.addWidget(self.hdd_tbl)
        root.addWidget(hdd_card)

        # All Assigned Assets section
        all_card = QFrame()
        all_card.setProperty("class", "Card")
        al = QVBoxLayout(all_card)
        al.setContentsMargins(12, 10, 12, 10)
        al.setSpacing(8)

        self._all_title_lbl = QLabel("All Assigned Assets (0)")
        self._all_title_lbl.setStyleSheet("font-weight: 700; font-size: 10.5pt;")
        al.addWidget(self._all_title_lbl)

        self.all_tbl = QTableWidget(0, 8)
        self.all_tbl.setHorizontalHeaderLabels(
            ["Asset ID", "Category", "Manufacturer", "Model", "Capacity", "Serial Number", "Location", "Status"]
        )
        configure_asset_id_table(self.all_tbl, id_columns=(0,), min_id_width=240, min_other_width=105)
        install_asset_id_copy_menu(self.all_tbl, id_column=0)
        self.all_tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.all_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.all_tbl.doubleClicked.connect(lambda _: self._open_asset_from_table(self.all_tbl, self._all_assets))
        al.addWidget(self.all_tbl, 1)
        root.addWidget(all_card, 1)

        btns = QHBoxLayout()
        if self.asset_service is not None:
            open_btn = QPushButton("Open Selected Asset")
            open_btn.clicked.connect(self._open_selected_any)
            btns.addWidget(open_btn)
        btns.addStretch(1)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        btns.addWidget(close_btn)
        root.addLayout(btns)

    def reload(self) -> None:
        emp_id = int(self.employee["id"])
        assets = self.org.get_employee_assets(emp_id)
        hdds = [a for a in assets if is_external_hdd_asset(a)]
        self._all_assets = assets
        self._hdd_assets = hdds

        code = str(self.employee.get("employee_code") or "").strip() or "-"
        dept = str(self.employee.get("department_name") or "").strip() or "-"
        desig = str(self.employee.get("designation") or "").strip() or "-"
        status = str(self.employee.get("employment_status") or "").strip() or "Active"
        contact = " / ".join(
            x for x in (str(self.employee.get("phone") or "").strip(), str(self.employee.get("email") or "").strip()) if x
        ) or "-"
        self._meta_lbl.setText(
            f"Employee ID: {code}  •  Department: {dept}  •  Designation: {desig}  •  "
            f"Status: {status}  •  Contact: {contact}"
        )

        # Populate External Hard Disks table or empty state
        self._hdd_title_lbl.setText(f"External Hard Disks ({len(hdds)})")
        has_hdds = len(hdds) > 0
        self._hdd_empty_lbl.setVisible(not has_hdds)
        self.hdd_tbl.setVisible(has_hdds)
        self.hdd_tbl.setRowCount(len(hdds))
        for r, h in enumerate(hdds):
            vals = [
                h.get("asset_tag", ""),
                h.get("manufacturer", ""),
                h.get("model", ""),
                h.get("spec_capacity", ""),
                h.get("serial_number", ""),
                h.get("status", ""),
            ]
            for c, val in enumerate(vals):
                item = QTableWidgetItem(str(val or ""))
                if c == 0 and val:
                    item.setToolTip(f"{val} (Right-click to copy)")
                self.hdd_tbl.setItem(r, c, item)
        resize_asset_id_columns(self.hdd_tbl, id_columns=(0,), min_id_width=240, min_other_width=100)

        # Populate All Assigned Assets table
        self._all_title_lbl.setText(f"All Assigned Assets ({len(assets)})")
        self.all_tbl.setRowCount(len(assets))
        for r, a in enumerate(assets):
            cat = str(a.get("category_name") or "") + (
                f" / {a['subcategory_name']}" if a.get("subcategory_name") else ""
            )
            vals = [
                a.get("asset_tag", ""),
                cat,
                a.get("manufacturer", ""),
                a.get("model", ""),
                a.get("spec_capacity", ""),
                a.get("serial_number", ""),
                a.get("location_name", ""),
                a.get("status", ""),
            ]
            for c, val in enumerate(vals):
                item = QTableWidgetItem(str(val or ""))
                if c == 0 and val:
                    item.setToolTip(f"{val} (Right-click to copy)")
                self.all_tbl.setItem(r, c, item)
        resize_asset_id_columns(self.all_tbl, id_columns=(0,), min_id_width=240, min_other_width=100)

    def _open_selected_any(self) -> None:
        if self.hdd_tbl.isVisible() and self.hdd_tbl.hasFocus() and self.hdd_tbl.currentRow() >= 0:
            self._open_asset_from_table(self.hdd_tbl, self._hdd_assets)
            return
        if self.all_tbl.currentRow() >= 0:
            self._open_asset_from_table(self.all_tbl, self._all_assets)
            return
        if self.hdd_tbl.isVisible() and self.hdd_tbl.currentRow() >= 0:
            self._open_asset_from_table(self.hdd_tbl, self._hdd_assets)

    def _open_asset_from_table(self, table: QTableWidget, source: list[dict[str, Any]]) -> None:
        if self.asset_service is None:
            return
        row = table.currentRow()
        if row < 0 or row >= len(source):
            return
        aid = int(source[row]["id"])
        from app.ui.assets.asset_detail_dialog import AssetDetailDialog

        def _refresh_both() -> None:
            self.reload()
            if self.on_changed:
                self.on_changed()

        dlg = AssetDetailDialog(self.asset_service, aid, on_changed=_refresh_both, parent=self)
        dlg.exec()
