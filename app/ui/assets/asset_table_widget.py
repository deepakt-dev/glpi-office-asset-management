"""Reusable Asset Inventory Table view supporting search, filtering, column customization, and bulk actions."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMenu,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.exports.csv_exporter import export_to_csv
from app.services.asset_service import AssetService
from app.ui.assets.asset_detail_dialog import AssetDetailDialog
from app.ui.assets.asset_form_dialog import AssetFormDialog
from app.ui.assets.lifecycle_dialogs import AssignTransferDialog, BulkStatusDialog, ReturnAssetDialog
from app.ui.widgets.remark_indicator import get_status_remark_indicator, make_status_remark_dot_icon
from app.ui.widgets.searchable_combo import AssetSearchEdit
from app.ui.widgets.table_helpers import (
    configure_asset_id_table,
    install_asset_id_copy_menu,
    resize_asset_id_columns,
)

BASE_COLUMNS = [
    ("id", "DB ID", False),
    ("asset_tag", "Asset ID", True),
    ("category_name", "Category", True),
    ("subcategory_name", "Subcategory", True),
    ("manufacturer", "Manufacturer", True),
    ("model", "Model", True),
    ("spec_capacity", "Capacity", False),
    ("serial_number", "Serial Number", True),
    ("status", "Status", True),
    ("department_name", "Department", True),
    ("location_name", "Location", True),
    ("employee_name", "Assigned Employee", True),
    ("remarks", "Remarks", True),
    ("warranty_expiry_date", "Warranty Expiry", True),
    ("updated_at", "Last Updated", False),
]


class AssetTableView(QWidget):
    """Configurable asset inventory browser with category/subcategory context, search, filters, and bulk tools."""

    def __init__(
        self,
        service: AssetService,
        page_key: str,
        title: str,
        subtitle: str,
        category_slug: str = "",
        on_data_changed: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.service = service
        self.page_key = page_key
        self.category_slug = category_slug
        self.subcategory_id: int | None = None
        self.subcategory_slug: str = ""
        self.on_data_changed = on_data_changed
        self._rows: list[dict[str, Any]] = []
        self._build_ui(title, subtitle)

    def _build_ui(self, title: str, subtitle: str) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        # Header
        hdr = QHBoxLayout()
        tbox = QVBoxLayout()
        self._title_lbl = QLabel(title)
        self._title_lbl.setProperty("class", "PageTitle")
        self._subtitle_lbl = QLabel(subtitle)
        self._subtitle_lbl.setProperty("class", "PageSubtitle")
        tbox.addWidget(self._title_lbl)
        tbox.addWidget(self._subtitle_lbl)
        hdr.addLayout(tbox, 1)

        add_btn = QPushButton("+ Add Asset")
        add_btn.setProperty("primary", "true")
        add_btn.clicked.connect(self.add_asset)
        hdr.addWidget(add_btn)
        root.addLayout(hdr)

        # Filter bar
        fbar = QHBoxLayout()
        self.search_edit = AssetSearchEdit("Search Asset ID, serial, make, model, employee, code, dept, location...")
        self.search_edit.set_query_fn(self._search_suggestions)
        self.search_edit.suggestionActivated.connect(self._on_suggestion_selected)
        self.search_edit.textChanged.connect(lambda _: self.refresh())
        fbar.addWidget(self.search_edit, 2)

        self.subcat_combo = QComboBox()
        self.subcat_combo.currentIndexChanged.connect(lambda _: self.refresh())
        fbar.addWidget(self.subcat_combo)
        if not self.category_slug or self.subcategory_id is not None:
            self.subcat_combo.hide()

        self.status_combo = QComboBox()
        self.status_combo.currentIndexChanged.connect(lambda _: self.refresh())
        fbar.addWidget(self.status_combo)

        self.dept_combo = QComboBox()
        self.dept_combo.currentIndexChanged.connect(lambda _: self.refresh())
        fbar.addWidget(self.dept_combo)

        self.emp_combo = QComboBox()
        self.emp_combo.currentIndexChanged.connect(lambda _: self.refresh())
        fbar.addWidget(self.emp_combo)

        self._needs_review_only = False

        cols_btn = QPushButton("Columns")
        cols_btn.clicked.connect(self._show_column_menu)
        fbar.addWidget(cols_btn)

        save_view_btn = QPushButton("Save Layout")
        save_view_btn.clicked.connect(self._save_layout)
        fbar.addWidget(save_view_btn)

        root.addLayout(fbar)

        # Action bar
        abar = QHBoxLayout()
        self._count_lbl = QLabel("0 records")
        self._count_lbl.setStyleSheet("font-weight: 600;")
        abar.addWidget(self._count_lbl)
        abar.addStretch(1)

        for label, cb, is_danger in [
            ("View Details", self._view_selected, False),
            ("Edit", self._edit_selected, False),
            ("Assign / Transfer", self._assign_selected, False),
            ("Return", self._return_selected, False),
            ("Bulk Status", self._bulk_status, False),
            ("Export CSV", self._export_selected_or_all, False),
            ("Delete", self._delete_selected, True),
        ]:
            b = QPushButton(label)
            if is_danger:
                b.setProperty("danger", "true")
            b.clicked.connect(cb)
            abar.addWidget(b)
        root.addLayout(abar)

        # Table
        self.table = QTableWidget(0, len(BASE_COLUMNS))
        self.table.setHorizontalHeaderLabels([lbl for _, lbl, _ in BASE_COLUMNS])
        self.table.setAlternatingRowColors(True)
        self.table.setSortingEnabled(True)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        configure_asset_id_table(self.table, id_columns=(1,), min_id_width=240, min_other_width=120, stretch_last=False)
        self.table.horizontalHeader().setSectionsMovable(True)
        install_asset_id_copy_menu(self.table, id_column=1)
        self.table.doubleClicked.connect(lambda _: self._view_selected())
        root.addWidget(self.table, 1)

        self._apply_default_visibility()
        self._load_saved_layout()

    def set_category_context(
        self,
        category_slug: str = "",
        category_name: str = "",
        subcategory_id: int | None = None,
        subcategory_name: str = "",
        subcategory_slug: str = "",
    ) -> None:
        """Switch the active category/subcategory filter while preserving user's search, status, and department filters."""
        self.category_slug = category_slug
        self.subcategory_id = subcategory_id
        self.subcategory_slug = subcategory_slug
        self._needs_review_only = False

        if not category_slug:
            self._title_lbl.setText("All Assets")
            self._subtitle_lbl.setText("Complete organization hardware inventory across all categories.")
        elif subcategory_id is not None:
            self._title_lbl.setText(f"{category_name} › {subcategory_name}")
            self._subtitle_lbl.setText(f"Hardware records under {category_name} → {subcategory_name}.")
        else:
            self._title_lbl.setText(category_name or category_slug)
            self._subtitle_lbl.setText(f"All {category_name or category_slug} records across every subcategory.")

        self.subcat_combo.setVisible(bool(category_slug) and subcategory_id is None)
        self.reload_filters()
        self._apply_default_visibility()
        self._load_saved_layout()
        self.refresh()

    def _apply_default_visibility(self) -> None:
        for idx, (key, _, default_vis) in enumerate(BASE_COLUMNS):
            vis = default_vis
            if key == "category_name" and self.category_slug != "":
                vis = False
            if key == "subcategory_name" and self.subcategory_id is not None:
                vis = False
            if key == "spec_capacity":
                vis = (
                    self.category_slug in ("storage_devices", "power_equipment")
                    or self.subcategory_slug in ("hdd", "ssd", "ups")
                )
            self.table.setColumnHidden(idx, not vis)
            self.table.setColumnWidth(idx, 240 if key == "asset_tag" else 135)

    def _load_saved_layout(self) -> None:
        from app.database.repositories.settings_repo import SettingsRepository

        cfg = SettingsRepository(self.service.db).get_view("default", self.page_key)
        if not cfg:
            return
        hidden = set(cfg.get("hidden_columns", []))
        visible_saved = set(cfg.get("visible_columns", []))
        is_cap_ctx = (
            self.category_slug in ("storage_devices", "power_equipment")
            or self.subcategory_slug in ("hdd", "ssd", "ups")
        )
        for idx, (key, _, _) in enumerate(BASE_COLUMNS):
            if key == "asset_tag":
                self.table.setColumnHidden(idx, False)
            elif key == "spec_capacity" and is_cap_ctx:
                self.table.setColumnHidden(idx, "spec_capacity" in hidden and "spec_capacity" not in visible_saved)
            elif key in hidden:
                self.table.setColumnHidden(idx, True)
            elif visible_saved:
                self.table.setColumnHidden(idx, key not in visible_saved)
        widths = cfg.get("widths", {})
        for idx, (key, _, _) in enumerate(BASE_COLUMNS):
            if key in widths:
                w = int(widths[key])
                if key == "asset_tag":
                    w = max(240, w)
                self.table.setColumnWidth(idx, w)

    def _save_layout(self) -> None:
        from app.database.repositories.settings_repo import SettingsRepository

        visible = [BASE_COLUMNS[i][0] for i in range(len(BASE_COLUMNS)) if not self.table.isColumnHidden(i)]
        hidden = [BASE_COLUMNS[i][0] for i in range(len(BASE_COLUMNS)) if self.table.isColumnHidden(i)]
        widths = {BASE_COLUMNS[i][0]: self.table.columnWidth(i) for i in range(len(BASE_COLUMNS))}
        SettingsRepository(self.service.db).save_view(
            "default",
            self.page_key,
            {"visible_columns": visible, "hidden_columns": hidden, "widths": widths},
        )
        QMessageBox.information(self, "Layout Saved", "Column visibility and widths saved locally.")

    def _show_column_menu(self) -> None:
        menu = QMenu(self)
        for idx, (_, label, _) in enumerate(BASE_COLUMNS):
            act = QAction(label, menu, checkable=True)
            act.setChecked(not self.table.isColumnHidden(idx))
            act.toggled.connect(lambda checked, i=idx: self.table.setColumnHidden(i, not checked))
            menu.addAction(act)
        menu.exec(self.mapToGlobal(self.sender().pos()))

    def reload_filters(self) -> None:
        # Preserve current selections while refreshing filter dropdowns
        cur_status = self.status_combo.currentData()
        cur_dept = self.dept_combo.currentData()
        cur_emp = self.emp_combo.currentData()
        cur_sub = self.subcat_combo.currentData()

        self.status_combo.blockSignals(True)
        self.status_combo.clear()
        self.status_combo.addItem("All Statuses", "")
        for s in self.service.assets.list_statuses():
            self.status_combo.addItem(s["name"], s["name"])
        if cur_status:
            i = self.status_combo.findData(cur_status)
            if i >= 0:
                self.status_combo.setCurrentIndex(i)
        self.status_combo.blockSignals(False)

        self.dept_combo.blockSignals(True)
        self.dept_combo.clear()
        self.dept_combo.addItem("All Departments", None)
        for d in self.service.org.list_departments(include_inactive=False):
            self.dept_combo.addItem(d["name"], int(d["id"]))
        if cur_dept is not None:
            i = self.dept_combo.findData(cur_dept)
            if i >= 0:
                self.dept_combo.setCurrentIndex(i)
        self.dept_combo.blockSignals(False)

        self.emp_combo.blockSignals(True)
        self.emp_combo.clear()
        self.emp_combo.addItem("All Employees", None)
        for e in self.service.org.list_employees():
            self.emp_combo.addItem(e["full_name"], int(e["id"]))
        if cur_emp is not None:
            i = self.emp_combo.findData(cur_emp)
            if i >= 0:
                self.emp_combo.setCurrentIndex(i)
        self.emp_combo.blockSignals(False)

        self.subcat_combo.blockSignals(True)
        self.subcat_combo.clear()
        self.subcat_combo.addItem("All Subcategories", None)
        if self.category_slug:
            for sc in self.service.assets.list_subcategories(category_slug=self.category_slug):
                self.subcat_combo.addItem(sc["name"], int(sc["id"]))
            if cur_sub is not None:
                i = self.subcat_combo.findData(cur_sub)
                if i >= 0:
                    self.subcat_combo.setCurrentIndex(i)
        self.subcat_combo.blockSignals(False)

    def refresh(self) -> None:
        if self.status_combo.count() == 0:
            self.reload_filters()
        active_subcat_id = (
            self.subcategory_id
            if self.subcategory_id is not None
            else (self.subcat_combo.currentData() if self.category_slug else None)
        )
        rows = self.service.assets.list_assets(
            category_slug=self.category_slug,
            subcategory_id=active_subcat_id,
            status=self.status_combo.currentData() or "",
            department_id=self.dept_combo.currentData(),
            assigned_employee_id=self.emp_combo.currentData(),
            completeness_status="Needs Review" if getattr(self, "_needs_review_only", False) else "",
            search=self.search_edit.text(),
        )
        self._rows = rows
        self._count_lbl.setText(f"{len(rows)} asset(s)")

        self.table.setSortingEnabled(False)
        self.table.setRowCount(len(rows))
        for r_idx, row in enumerate(rows):
            for c_idx, (key, _, _) in enumerate(BASE_COLUMNS):
                raw_val = str(row.get(key) or "")
                if key == "remarks":
                    note_txt = raw_val.strip() or str(row.get("first_remark_note") or "").strip()
                    has_rem = bool(note_txt) or int(row.get("remark_note_count") or 0) > 0
                    if has_rem:
                        snippet = note_txt.replace("\n", " ")
                        if len(snippet) > 42:
                            snippet = snippet[:39] + "..."
                        item = QTableWidgetItem(snippet)
                        ind = get_status_remark_indicator(str(row.get("status") or ""), has_remark=True)
                        if ind is not None:
                            icon = make_status_remark_dot_icon(str(row.get("status") or ""), has_remark=True)
                            if icon is not None:
                                item.setIcon(icon)
                            item.setToolTip(f"[{ind[2]}] {note_txt}")
                        else:
                            item.setToolTip(note_txt)
                    else:
                        item = QTableWidgetItem("")
                else:
                    item = QTableWidgetItem(raw_val)
                    if key == "asset_tag" and raw_val:
                        item.setToolTip(f"{raw_val} (Right-click to copy)")
                if key == "id":
                    item.setData(Qt.ItemDataRole.UserRole, int(row["id"]))
                self.table.setItem(r_idx, c_idx, item)
        self.table.setSortingEnabled(True)
        resize_asset_id_columns(self.table, id_columns=(1,), min_id_width=240, min_other_width=115, max_other_width=220)

    def _selected_asset_ids(self) -> list[int]:
        ids: list[int] = []
        seen = set()
        for idx in self.table.selectionModel().selectedRows():
            item = self.table.item(idx.row(), 0)
            if item:
                aid = int(item.data(Qt.ItemDataRole.UserRole) or item.text())
                if aid not in seen:
                    seen.add(aid)
                    ids.append(aid)
        return ids

    def _emit_changed(self) -> None:
        self.reload_filters()
        self.refresh()
        if self.on_data_changed:
            self.on_data_changed()

    def add_asset(self) -> None:
        default_sub_id = (
            self.subcategory_id
            if self.subcategory_id is not None
            else (self.subcat_combo.currentData() if self.category_slug else None)
        )
        dlg = AssetFormDialog(
            self.service,
            default_category_slug=self.category_slug or "computers",
            default_subcategory_id=default_sub_id,
            parent=self,
        )
        if dlg.exec():
            self._emit_changed()

    def _view_selected(self) -> None:
        ids = self._selected_asset_ids()
        if not ids:
            return
        dlg = AssetDetailDialog(self.service, ids[0], on_changed=self._emit_changed, parent=self)
        dlg.exec()

    def _edit_selected(self) -> None:
        ids = self._selected_asset_ids()
        if not ids:
            QMessageBox.information(self, "Select Asset", "Please select an asset row to edit.")
            return
        asset = self.service.assets.get_asset(ids[0])
        if not asset:
            return
        dlg = AssetFormDialog(self.service, existing=asset, parent=self)
        if dlg.exec():
            self._emit_changed()

    def _search_suggestions(self, query: str, limit: int | None) -> tuple[list[dict[str, Any]], int]:
        active_subcat_id = (
            self.subcategory_id
            if self.subcategory_id is not None
            else (self.subcat_combo.currentData() if self.category_slug else None)
        )
        return self.service.assets.search_asset_suggestions(
            query,
            category_slug=self.category_slug,
            subcategory_id=active_subcat_id,
            limit=limit,
        )

    def _on_suggestion_selected(self, asset_id: int) -> None:
        self.refresh()
        target_row = -1
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it and int(it.data(Qt.ItemDataRole.UserRole) or it.text() or 0) == asset_id:
                target_row = r
                break
        if target_row >= 0:
            self.table.selectRow(target_row)
        dlg = AssetDetailDialog(self.service, asset_id, on_changed=self._emit_changed, parent=self)
        dlg.exec()

    def _assign_selected(self) -> None:
        ids = self._selected_asset_ids()
        if not ids:
            return
        asset = self.service.assets.get_asset(ids[0])
        if not asset:
            return
        dlg = AssignTransferDialog(
            asset["asset_tag"],
            self.service.org.list_employees(),
            self.service.org.list_departments(include_inactive=False),
            self.service.org.list_locations(include_inactive=False),
            is_transfer=bool(asset["assigned_employee_id"]),
            org_repo=self.service.org,
            parent=self,
        )
        if dlg.exec():
            self.service.assign_asset(ids[0], **dlg.values())
            self._emit_changed()

    def _return_selected(self) -> None:
        ids = self._selected_asset_ids()
        if not ids:
            return
        asset = self.service.assets.get_asset(ids[0])
        if not asset:
            return
        dlg = ReturnAssetDialog(
            asset["asset_tag"],
            self.service.org.list_locations(include_inactive=False),
            self.service.assets.list_statuses(),
            parent=self,
        )
        if dlg.exec():
            self.service.return_asset(ids[0], **dlg.values())
            self._emit_changed()

    def _repair_selected(self) -> None:
        ids = self._selected_asset_ids()
        if not ids:
            return
        asset = self.service.assets.get_asset(ids[0])
        if not asset:
            return
        dlg = RepairDialog(asset["asset_tag"], parent=self)
        if dlg.exec():
            vals = dlg.values()
            if vals["issue_description"]:
                self.service.register_repair(ids[0], **vals)
                self._emit_changed()

    def _bulk_status(self) -> None:
        ids = self._selected_asset_ids()
        if not ids:
            QMessageBox.information(self, "Select Rows", "Select one or more rows first.")
            return
        dlg = BulkStatusDialog(len(ids), self.service.assets.list_statuses(), parent=self)
        if dlg.exec():
            self.service.bulk_update_status(ids, dlg.status_combo.currentText())
            self._emit_changed()

    def _delete_selected(self) -> None:
        ids = self._selected_asset_ids()
        if not ids:
            return
        ans = QMessageBox.question(
            self,
            "Confirm Delete",
            f"Remove {len(ids)} selected asset(s) from active inventory? (Audit history is retained.)",
        )
        if ans == QMessageBox.StandardButton.Yes:
            self.service.delete_assets(ids)
            self._emit_changed()

    def _export_selected_or_all(self) -> None:
        sel_ids = set(self._selected_asset_ids())
        target_rows = [r for r in self._rows if (not sel_ids or int(r["id"]) in sel_ids)]
        if not target_rows:
            QMessageBox.information(self, "No Data", "No rows to export.")
            return
        fpath, _ = QFileDialog.getSaveFileName(self, "Export CSV", str(self.service.paths.exports_dir / f"{self.page_key}.csv"), "CSV Files (*.csv)")
        if not fpath:
            return
        headers = [lbl for _, lbl, _ in BASE_COLUMNS[1:]]
        keys = [k for k, _, _ in BASE_COLUMNS[1:]]
        data = [[r.get(k, "") for k in keys] for r in target_rows]
        export_to_csv(Path(fpath), headers, data)
        QMessageBox.information(self, "Exported", f"Exported {len(data)} record(s) to {fpath}")
