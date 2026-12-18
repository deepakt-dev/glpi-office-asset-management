"""Structured Asset Detail dialog: specs, warranty, org, attachments, lifecycle history, and repairs."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.models.entities import CATEGORY_SPEC_FIELDS
from app.services.asset_service import AssetService
from app.ui.assets.lifecycle_dialogs import AssignTransferDialog, ReturnAssetDialog
from app.ui.widgets.remark_indicator import get_status_remark_indicator


class AssetDetailDialog(QDialog):
    """Comprehensive asset inspection and lifecycle action dialog."""

    def __init__(
        self,
        service: AssetService,
        asset_id: int,
        on_changed: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.service = service
        self.asset_id = asset_id
        self.on_changed = on_changed
        self.resize(840, 620)
        self._build_ui()
        self.reload()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        hdr = QHBoxLayout()
        self._title_lbl = QLabel("Asset Details")
        self._title_lbl.setProperty("class", "PageTitle")
        self._title_lbl.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        hdr.addWidget(self._title_lbl, 1)

        self._btn_copy_id = QPushButton("Copy Asset ID")
        self._btn_copy_id.clicked.connect(self._copy_asset_id)

        self._btn_assign = QPushButton("Assign / Transfer")
        self._btn_assign.setProperty("primary", "true")
        self._btn_assign.clicked.connect(self._assign_or_transfer)

        self._btn_return = QPushButton("Return")
        self._btn_return.clicked.connect(self._return_asset)

        hdr.addWidget(self._btn_copy_id)
        hdr.addWidget(self._btn_assign)
        hdr.addWidget(self._btn_return)
        root.addLayout(hdr)

        self._tabs = QTabWidget()

        # Tab 1: Basic, Specs, Purchase, Warranty, Org
        self._tab_info = QWidget()
        self._info_layout = QHBoxLayout(self._tab_info)
        self._left_form = QFormLayout()
        self._right_form = QFormLayout()
        self._info_layout.addLayout(self._left_form, 1)
        self._info_layout.addLayout(self._right_form, 1)

        # Tab 2: Supporting Documents
        tab_docs = QWidget()
        dl = QVBoxLayout(tab_docs)
        doc_bar = QHBoxLayout()
        add_doc_btn = QPushButton("+ Attach Document")
        add_doc_btn.clicked.connect(self._attach_doc)
        open_doc_btn = QPushButton("Open Selected")
        open_doc_btn.clicked.connect(self._open_doc)
        doc_bar.addWidget(add_doc_btn)
        doc_bar.addWidget(open_doc_btn)
        doc_bar.addStretch(1)
        dl.addLayout(doc_bar)
        self._doc_tbl = QTableWidget(0, 5)
        self._doc_tbl.setHorizontalHeaderLabels(["ID", "Filename", "Size (bytes)", "Notes", "Uploaded At"])
        self._doc_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._doc_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        dl.addWidget(self._doc_tbl)

        # Tab 3: Assignment / Transfer / Return History
        tab_asg = QWidget()
        al = QVBoxLayout(tab_asg)
        self._asg_tbl = QTableWidget(0, 7)
        self._asg_tbl.setHorizontalHeaderLabels(["ID", "Employee", "Department", "Location", "Assigned Date", "Returned Date", "Condition / Notes"])
        self._asg_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._asg_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        al.addWidget(self._asg_tbl)

        # Tab 4: Historical Repair Records (shown read-only ONLY if historical rows exist)
        self._tab_rep = QWidget()
        rl = QVBoxLayout(self._tab_rep)
        self._rep_tbl = QTableWidget(0, 7)
        self._rep_tbl.setHorizontalHeaderLabels(["ID", "Reported", "Completed", "Vendor", "Cost", "Status", "Issue / Resolution"])
        self._rep_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._rep_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rl.addWidget(self._rep_tbl)

        # Tab 5: Full Audit Trail
        tab_hist = QWidget()
        hl = QVBoxLayout(tab_hist)
        self._hist_tbl = QTableWidget(0, 6)
        self._hist_tbl.setHorizontalHeaderLabels(["Timestamp", "Event", "Summary", "Old Value", "New Value", "Actor"])
        self._hist_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._hist_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        hl.addWidget(self._hist_tbl)

        # Tab 6: Dedicated Remarks & Excel Notes tab
        self._tab_remarks = QWidget()
        remlay = QVBoxLayout(self._tab_remarks)
        rem_scroll = QScrollArea()
        rem_scroll.setWidgetResizable(True)
        rem_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._rem_container = QWidget()
        self._rem_list_lay = QVBoxLayout(self._rem_container)
        self._rem_list_lay.setContentsMargins(6, 6, 6, 6)
        self._rem_list_lay.setSpacing(8)
        rem_scroll.setWidget(self._rem_container)
        remlay.addWidget(rem_scroll)

        self._tabs.addTab(self._tab_info, "Overview && Specifications")
        self._tabs.addTab(tab_docs, "Supporting Documents")
        self._tabs.addTab(tab_asg, "Assignments && Transfers")
        self._rep_tab_idx = self._tabs.addTab(self._tab_rep, "Historical Repairs (Read-Only)")
        self._tabs.setTabVisible(self._rep_tab_idx, False)
        self._tabs.addTab(tab_hist, "Audit History")
        self._rem_tab_idx = self._tabs.addTab(self._tab_remarks, "Remarks")
        root.addWidget(self._tabs)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        root.addWidget(close_btn)

    def _copy_asset_id(self) -> None:
        if not hasattr(self, "_asset") or not self._asset:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(str(self._asset.get("asset_tag") or ""))

    def _clear_form(self, form: QFormLayout) -> None:
        while form.rowCount():
            form.removeRow(0)

    def reload(self) -> None:
        asset = self.service.assets.get_asset(self.asset_id)
        if not asset:
            return
        self._asset = asset
        self.setWindowTitle(f"Asset Details — {asset['asset_tag']}")
        self._title_lbl.setText(f"{asset['asset_tag']}  •  {asset['category_name']} ({asset['status']})")
        self._btn_assign.setText("Transfer" if asset["assigned_employee_id"] else "Assign")

        self._clear_form(self._left_form)
        self._clear_form(self._right_form)

        left_items = [
            ("Asset ID:", asset["asset_tag"]),
            ("Category:", f"{asset['category_name']}" + (f" / {asset['subcategory_name']}" if asset["subcategory_name"] else "")),
            ("Manufacturer:", asset["manufacturer"] or "-"),
            ("Model:", asset["model"] or "-"),
            ("Serial Number:", asset["serial_number"] or "-"),
            ("Status:", asset["status"]),
            ("Department:", asset["department_name"] or "-"),
            ("Location:", asset["location_name"] or "-"),
            ("Assigned Employee:", asset["employee_name"] or "-"),
        ]
        for k, v in left_items:
            lbl = QLabel(str(v))
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
            self._left_form.addRow(f"<b>{k}</b>", lbl)

        # Short Overview Remarks preview (full collection lives in the dedicated Remarks tab)
        notes = self.service.assets.list_asset_remarks(self.asset_id)
        rem_text = str(asset.get("remarks") or "").strip()
        overview_txt = rem_text or (str(notes[0].get("note_text") or "").strip() if notes else "")
        ind = get_status_remark_indicator(str(asset.get("status") or ""), has_remark=bool(overview_txt or notes))
        if overview_txt:
            short_rem = overview_txt if len(overview_txt) <= 90 else overview_txt[:87] + "..."
            rem_wrap = QWidget()
            rlay = QHBoxLayout(rem_wrap)
            rlay.setContentsMargins(0, 0, 0, 0)
            rlay.setSpacing(6)
            if ind is not None:
                dot = QLabel()
                dot.setFixedSize(10, 10)
                dot.setStyleSheet(f"background-color: {ind[1]}; border-radius: 5px;")
                dot.setToolTip(f"Status indicator: {ind[2]}")
                rlay.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            txt_lbl = QLabel(short_rem)
            txt_lbl.setWordWrap(True)
            txt_lbl.setToolTip((f"[{ind[2]}] " if ind else "") + "See Remarks tab for complete notes")
            rlay.addWidget(txt_lbl, 1)
            self._left_form.addRow("<b>Remarks:</b>", rem_wrap)
        else:
            self._left_form.addRow("<b>Remarks:</b>", QLabel("-"))

        for k, v in [("Created:", asset["created_at"]), ("Last Updated:", asset["updated_at"])]:
            lbl = QLabel(str(v))
            lbl.setWordWrap(True)
            self._left_form.addRow(f"<b>{k}</b>", lbl)

        right_items = [
            ("Supplier:", asset["supplier_name"] or "-"),
            ("Supply Order No:", asset["supply_order_no"] or "-"),
            ("Purchase Date:", asset["purchase_date"] or "-"),
            ("Install Date:", asset["install_date"] or "-"),
            ("Purchase Value:", f"{asset['purchase_value']:.2f}" if asset["purchase_value"] is not None else "-"),
            ("Warranty Type:", asset["warranty_type"] or "-"),
            ("Warranty Start:", asset["warranty_start_date"] or "-"),
            ("Warranty Expiry:", asset["warranty_expiry_date"] or "-"),
        ]
        specs = json.loads(asset.get("specs_json") or "{}")
        spec_labels = dict(
            CATEGORY_SPEC_FIELDS.get(asset.get("subcategory_slug", ""))
            or CATEGORY_SPEC_FIELDS.get(asset["category_slug"], [])
        )
        for sk, sv in specs.items():
            right_items.append((spec_labels.get(sk, sk) + ":", str(sv)))
        for k, v in right_items:
            lbl = QLabel(str(v))
            lbl.setWordWrap(True)
            lbl.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.TextSelectableByKeyboard
            )
            self._right_form.addRow(f"<b>{k}</b>", lbl)

        # Documents
        docs = self.service.assets.list_attachments(self.asset_id)
        self._docs = docs
        self._doc_tbl.setRowCount(len(docs))
        for r, d in enumerate(docs):
            for c, v in enumerate([d["id"], d["original_filename"], d["file_size"], d["notes"], d["uploaded_at"]]):
                self._doc_tbl.setItem(r, c, QTableWidgetItem(str(v or "")))

        # Assignments
        asgs = self.service.assets.get_asset_assignments(self.asset_id)
        self._asg_tbl.setRowCount(len(asgs))
        for r, a in enumerate(asgs):
            cond = f"{a['return_condition']} {a['notes']}".strip()
            for c, v in enumerate([a["id"], a["employee_name"] or "-", a["department_name"] or "-", a["location_name"] or "-", a["assigned_date"], a["returned_date"] or ("Active" if a["is_active"] else "-"), cond]):
                self._asg_tbl.setItem(r, c, QTableWidgetItem(str(v)))

        # Historical Repairs (read-only, hidden unless historical rows exist)
        reps = self.service.assets.get_asset_repairs(self.asset_id)
        self._reps = reps
        self._tabs.setTabVisible(self._rep_tab_idx, len(reps) > 0)
        self._rep_tbl.setRowCount(len(reps))
        for r, rp in enumerate(reps):
            notes = rp["issue_description"] + (f" | Resolution: {rp['resolution_notes']}" if rp["resolution_notes"] else "")
            cost = f"{rp['repair_cost']:.2f}" if rp["repair_cost"] is not None else "-"
            for c, v in enumerate([rp["id"], rp["reported_date"], rp["completed_date"] or "-", rp["vendor_name"] or "-", cost, rp["repair_status"], notes]):
                self._rep_tbl.setItem(r, c, QTableWidgetItem(str(v)))

        # Audit history
        hist = self.service.assets.get_asset_history(self.asset_id)
        self._hist_tbl.setRowCount(len(hist))
        for r, h in enumerate(hist):
            for c, v in enumerate([h["event_date"], h["event_type"], h["summary"], h["old_value"], h["new_value"], h["actor"]]):
                self._hist_tbl.setItem(r, c, QTableWidgetItem(str(v or "")))

        # Dedicated Remarks & Excel Notes tab
        while self._rem_list_lay.count():
            item = self._rem_list_lay.takeAt(0)
            if item.widget():
                w = item.widget()
                w.hide()
                w.setParent(None)
                w.deleteLater()

        if not notes and rem_text:
            notes = [{
                "note_text": rem_text,
                "note_type": "remark",
                "source_workbook": "",
                "source_sheet": str(asset.get("source_sheet") or ""),
                "source_cell": "",
                "source_row": asset.get("source_row"),
            }]

        self._tabs.setTabText(self._rem_tab_idx, f"Remarks ({len(notes)})" if notes else "Remarks")
        if not notes:
            empty_lbl = QLabel("No remarks or notes available for this asset.")
            empty_lbl.setProperty("class", "PageSubtitle")
            empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._rem_list_lay.addWidget(empty_lbl)
        else:
            status_ind = get_status_remark_indicator(str(asset.get("status") or ""), has_remark=True)
            for n in notes:
                card = QFrame()
                card.setProperty("class", "Card")
                clay = QVBoxLayout(card)
                clay.setContentsMargins(12, 10, 12, 10)
                clay.setSpacing(6)

                top = QHBoxLayout()
                if status_ind is not None:
                    dot = QLabel()
                    dot.setFixedSize(10, 10)
                    dot.setStyleSheet(f"background-color: {status_ind[1]}; border-radius: 5px;")
                    dot.setToolTip(f"Status indicator: {status_ind[2]}")
                    top.addWidget(dot)

                ntype_map = {
                    "cell_comment": "Excel Note",
                    "threaded_comment": "Threaded Comment",
                    "remark": "Remarks Column",
                }
                ntype_lbl = ntype_map.get(str(n.get("note_type") or "remark"), "Remark")
                status_suffix = f"  <span style='opacity:0.8'>({status_ind[2]})</span>" if status_ind else ""
                hdr_lbl = QLabel(f"<b>{ntype_lbl} · {asset['asset_tag']}</b>{status_suffix}")
                if status_ind is not None:
                    hdr_lbl.setToolTip(f"Status indicator: {status_ind[2]}")
                top.addWidget(hdr_lbl, 1)
                clay.addLayout(top)

                if str(n.get("note_author") or "").strip():
                    auth_lbl = QLabel(f"Author: {n['note_author']}")
                    auth_lbl.setProperty("class", "PageSubtitle")
                    clay.addWidget(auth_lbl)

                body_lbl = QLabel(str(n.get("note_text") or ""))
                body_lbl.setWordWrap(True)
                body_lbl.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                clay.addWidget(body_lbl)

                src_parts = []
                if n.get("source_sheet"):
                    src_parts.append(str(n["source_sheet"]))
                if n.get("source_row"):
                    src_parts.append(f"Row {n['source_row']}")
                if n.get("source_cell"):
                    src_parts.append(f"Cell {n['source_cell']}")
                if n.get("source_workbook"):
                    src_parts.append(str(n["source_workbook"]))
                if src_parts:
                    src_lbl = QLabel("Source: " + " | ".join(src_parts))
                    src_lbl.setProperty("class", "PageSubtitle")
                    clay.addWidget(src_lbl)

                self._rem_list_lay.addWidget(card)
        self._rem_list_lay.addStretch(1)

    def _notify_changed(self) -> None:
        self.reload()
        if self.on_changed:
            self.on_changed()

    def _assign_or_transfer(self) -> None:
        dlg = AssignTransferDialog(
            self._asset["asset_tag"],
            self.service.org.list_employees(),
            self.service.org.list_departments(include_inactive=False),
            self.service.org.list_locations(include_inactive=False),
            is_transfer=bool(self._asset["assigned_employee_id"]),
            org_repo=self.service.org,
            parent=self,
        )
        if dlg.exec():
            vals = dlg.values()
            self.service.assign_asset(self.asset_id, **vals)
            self._notify_changed()

    def _return_asset(self) -> None:
        dlg = ReturnAssetDialog(
            self._asset["asset_tag"],
            self.service.org.list_locations(include_inactive=False),
            self.service.assets.list_statuses(),
            parent=self,
        )
        if dlg.exec():
            self.service.return_asset(self.asset_id, **dlg.values())
            self._notify_changed()

    def _register_repair(self) -> None:
        dlg = RepairDialog(self._asset["asset_tag"], parent=self)
        if dlg.exec():
            vals = dlg.values()
            if not vals["issue_description"]:
                QMessageBox.warning(self, "Validation", "Issue description is required.")
                return
            self.service.register_repair(self.asset_id, **vals)
            self._notify_changed()

    def _complete_repair(self) -> None:
        row = self._rep_tbl.currentRow()
        if row < 0 or row >= len(self._reps):
            QMessageBox.information(self, "Select Repair", "Please select an open repair record first.")
            return
        rep = self._reps[row]
        if rep["repair_status"] == "Completed":
            QMessageBox.information(self, "Already Completed", "Selected repair is already marked completed.")
            return
        notes, ok = QInputDialog.getText(self, "Complete Repair", "Resolution notes:")
        if ok:
            self.service.complete_repair(int(rep["id"]), notes or "Completed")
            self._notify_changed()

    def _attach_doc(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(self, "Select Supporting Document")
        if not fpath:
            return
        notes, _ = QInputDialog.getText(self, "Document Notes", "Optional description (invoice / handover / PO):")
        try:
            self.service.attach_document(self.asset_id, Path(fpath), notes=notes)
            self._notify_changed()
        except Exception as exc:
            QMessageBox.critical(self, "Attachment Failed", str(exc))

    def _open_doc(self) -> None:
        row = self._doc_tbl.currentRow()
        if row < 0 or row >= len(self._docs):
            return
        full_path = self.service.paths.resolve_attachment_path(str(self._docs[row]["stored_path"]))
        if full_path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(full_path)))
        else:
            QMessageBox.warning(self, "Missing File", f"Document not found at {full_path}")
