"""Import History batch & row-level audit browser."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.database.repositories.import_repo import ImportRepository
from app.services.undo_service import ImportUndoService, UndoPlan

STATUS_COLORS = {
    "Completed": "#22c55e",
    "Completed with Warnings": "#eab308",
    "Pending": "#3b82f6",
    "Undo In Progress": "#f97316",
    "Undone": "#94a3b8",
    "Partially Undone": "#eab308",
    "Undo Blocked": "#ef4444",
    "Failed": "#ef4444",
    "Rejected": "#ef4444",
}


class _UndoPreviewDialog(QDialog):
    """Preview safe reversals and conflicts before executing Undo Import."""

    def __init__(self, plan: UndoPlan, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.plan = plan
        self.selected_mode: str = ""  # 'full' | 'selective'
        self.setWindowTitle(f"Undo Import Preview — Batch #{plan.batch['id']}")
        self.resize(760, 520)
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        b = self.plan.batch
        hdr = QLabel(
            f"<b>Undo Preview: Batch #{b['id']} — {b['original_filename']}</b><br>"
            f"Imported: {b['imported_at']}  •  Mode: {b.get('import_mode') or 'Full Import'}"
        )
        hdr.setWordWrap(True)
        lay.addWidget(hdr)

        warn = QFrame()
        warn.setProperty("class", "Card")
        wl = QVBoxLayout(warn)
        wl.setContentsMargins(12, 10, 12, 10)
        summary_lines = [
            f"• Newly created assets to remove: {self.plan.assets_to_remove}",
            f"• Existing assets to restore field-by-field: {self.plan.assets_to_restore}",
            f"• Newly created employees to remove: {self.plan.employees_to_remove}",
            f"• Assignments to restore / reverse: {self.plan.assignments_to_restore}",
            f"• Remarks / Notes to remove or restore: {self.plan.remarks_to_restore}",
            f"• Other lookup/reference records to reverse: {self.plan.other_to_restore}",
            f"<b>Safe changes: {self.plan.safe_count}  |  Conflicting records blocking full undo: {self.plan.conflict_count}</b>",
        ]
        lbl = QLabel("<br>".join(summary_lines))
        lbl.setWordWrap(True)
        wl.addWidget(lbl)
        lay.addWidget(warn)

        if self.plan.conflicts:
            clbl = QLabel(
                "<b>Conflicting Records Requiring Review (automatic full Undo is unsafe and blocked):</b>"
            )
            clbl.setStyleSheet("color: #ef4444;")
            lay.addWidget(clbl)
            tbl = QTableWidget(len(self.plan.conflicts), 5)
            tbl.setHorizontalHeaderLabels(["Record", "Field", "Expected (Imported)", "Actual (Current DB)", "Reason"])
            tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            for i, c in enumerate(self.plan.conflicts):
                for j, val in enumerate([c.label, c.field, c.expected_value, c.actual_value, c.reason]):
                    tbl.setItem(i, j, QTableWidgetItem(str(val or "")))
            lay.addWidget(tbl, 1)
        else:
            note = QLabel(
                "A verified SQLite backup will be created automatically before reversal. "
                "Your original spreadsheet file on disk will not be deleted."
            )
            note.setWordWrap(True)
            note.setProperty("class", "PageSubtitle")
            lay.addWidget(note, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        if self.plan.can_full_undo:
            ok_btn = QPushButton("Confirm Full Undo")
            ok_btn.setProperty("primary", "true")
            ok_btn.clicked.connect(lambda: self._accept_mode("full"))
            btns.addWidget(ok_btn)
        elif self.plan.can_selective_undo:
            sel_btn = QPushButton("Reverse Safe Records Only (Partial Undo)")
            sel_btn.setStyleSheet("background-color: #b45309; color: white; font-weight: 600; padding: 6px 12px;")
            sel_btn.clicked.connect(lambda: self._accept_mode("selective"))
            btns.addWidget(sel_btn)

        lay.addLayout(btns)
        cancel_btn.setFocus()

    def _accept_mode(self, mode: str) -> None:
        self.selected_mode = mode
        self.accept()


class ImportHistoryView(QWidget):
    """Display past import batches, details, row outcomes, and safe Undo controls."""

    def __init__(
        self,
        import_repo: ImportRepository,
        undo_service: ImportUndoService | None = None,
        on_undo_completed: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.import_repo = import_repo
        self.undo_service = undo_service
        self.on_undo_completed = on_undo_completed
        self._batches: list[dict] = []
        self._batch_by_id: dict[int, dict[str, Any]] = {}
        self._row_action_buttons: dict[int, QPushButton] = {}
        self._active_batch_ops: set[int] = set()
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        t = QLabel("Import History")
        t.setProperty("class", "PageTitle")
        hdr.addWidget(t, 1)
        self._details_btn = QPushButton("View Details")
        self._details_btn.clicked.connect(self._view_details)
        self._undo_btn = QPushButton("Undo Import...")
        self._undo_btn.setEnabled(self.undo_service is not None)
        self._undo_btn.clicked.connect(self._undo_import)
        self._undo_rep_btn = QPushButton("View Undo Report")
        self._undo_rep_btn.clicked.connect(self._view_undo_report)
        open_err_btn = QPushButton("Open Error Report")
        open_err_btn.clicked.connect(self._open_error_report)
        ref_btn = QPushButton("Refresh")
        ref_btn.clicked.connect(self.refresh)
        hdr.addWidget(self._details_btn)
        hdr.addWidget(self._undo_btn)
        hdr.addWidget(self._undo_rep_btn)
        hdr.addWidget(open_err_btn)
        hdr.addWidget(ref_btn)
        root.addLayout(hdr)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.batch_tbl = QTableWidget(0, 13)
        self.batch_tbl.setHorizontalHeaderLabels([
            "Batch ID", "Date & Time", "Filename", "Import Mode", "Total",
            "New", "Updated", "Assign Chg", "Dups Skipped", "Incomplete", "Rejected", "Status",
            "Actions",
        ])
        hdr_view = self.batch_tbl.horizontalHeader()
        for col in range(12):
            hdr_view.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        hdr_view.setSectionResizeMode(12, QHeaderView.ResizeMode.Fixed)
        self.batch_tbl.setColumnWidth(12, 136)
        self.batch_tbl.verticalHeader().setDefaultSectionSize(36)
        self.batch_tbl.setSortingEnabled(True)
        self.batch_tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.batch_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.batch_tbl.itemSelectionChanged.connect(self._load_rows)
        splitter.addWidget(self.batch_tbl)

        self.rows_tbl = QTableWidget(0, 6)
        self.rows_tbl.setHorizontalHeaderLabels(["Source Row", "Asset ID", "Serial", "Action", "Status", "Message"])
        from app.ui.widgets.table_helpers import configure_asset_id_table, install_asset_id_copy_menu
        configure_asset_id_table(self.rows_tbl, id_columns=(1,), min_id_width=235, min_other_width=105)
        install_asset_id_copy_menu(self.rows_tbl, id_column=1)
        self.rows_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        splitter.addWidget(self.rows_tbl)
        splitter.setSizes([280, 300])
        root.addWidget(splitter, 1)

    def refresh(self) -> None:
        batches = self.import_repo.list_batches()
        self._batches = batches
        self._batch_by_id = {int(b["id"]): b for b in batches}
        self._row_action_buttons.clear()

        was_sorting = self.batch_tbl.isSortingEnabled()
        self.batch_tbl.setSortingEnabled(False)
        try:
            for prev_r in range(self.batch_tbl.rowCount()):
                prev_w = self.batch_tbl.cellWidget(prev_r, 12)
                if prev_w is not None:
                    self.batch_tbl.removeCellWidget(prev_r, 12)
                    prev_w.hide()
                    prev_w.setParent(None)
                    prev_w.deleteLater()
            self.batch_tbl.setRowCount(0)
            self.batch_tbl.setRowCount(len(batches))
            for r, b in enumerate(batches):
                bid = int(b["id"])
                vals = [
                    bid,
                    b["imported_at"],
                    b["original_filename"],
                    b.get("import_mode") or "Full Import",
                    b["total_rows"],
                    b.get("new_assets_count") if b.get("new_assets_count") is not None else b["imported_rows"],
                    b.get("updated_assets_count", 0),
                    b.get("assignments_changed_count", 0),
                    b["skipped_rows"],
                    b.get("incomplete_count", 0),
                    b["failed_rows"],
                    b["status"],
                ]
                for c, v in enumerate(vals):
                    if isinstance(v, int):
                        item = QTableWidgetItem()
                        item.setData(Qt.ItemDataRole.DisplayRole, v)
                    else:
                        item = QTableWidgetItem(str(v if v is not None else ""))
                    if c == 0:
                        item.setData(Qt.ItemDataRole.UserRole, bid)
                    if c == 11:
                        col = STATUS_COLORS.get(str(v or ""))
                        if col:
                            item.setForeground(QColor(col))
                    self.batch_tbl.setItem(r, c, item)

                act_item = QTableWidgetItem("")
                act_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.batch_tbl.setItem(r, 12, act_item)

                policy = self.import_repo.classify_batch_action(b)
                btn = QPushButton(policy["label"])
                btn.setToolTip(policy["tooltip"])
                btn.setEnabled(bool(policy["enabled"]))
                btn.setCursor(
                    Qt.CursorShape.PointingHandCursor if policy["enabled"] else Qt.CursorShape.ArrowCursor
                )
                if policy.get("danger"):
                    btn.setProperty("danger", "true")
                    btn.setStyleSheet(
                        "QPushButton { background-color: #dc2626; color: #ffffff; border: 1px solid #b91c1c; "
                        "border-radius: 5px; padding: 3px 10px; font-size: 11px; font-weight: 600; }"
                        "QPushButton:hover { background-color: #b91c1c; }"
                        "QPushButton:disabled { background-color: #64748b; border-color: #475569; }"
                    )
                else:
                    btn.setStyleSheet("padding: 3px 8px; font-size: 11px; opacity: 0.72;")

                if policy["action"] == "undo":
                    if self.undo_service is None:
                        btn.setEnabled(False)
                        btn.setToolTip("Undo service is not configured.")
                    else:
                        btn.clicked.connect(lambda _=False, target_id=bid: self._on_row_undo_clicked(target_id))
                elif policy["action"] == "delete":
                    btn.clicked.connect(lambda _=False, target_id=bid: self._on_row_delete_clicked(target_id))

                wrap = QWidget()
                wlay = QHBoxLayout(wrap)
                wlay.setContentsMargins(6, 3, 6, 3)
                wlay.setSpacing(0)
                wlay.addWidget(btn)
                self.batch_tbl.setCellWidget(r, 12, wrap)
                self._row_action_buttons[bid] = btn
        finally:
            self.batch_tbl.setSortingEnabled(was_sorting)

        self.rows_tbl.setRowCount(0)

    def row_action_button(self, batch_id: int) -> QPushButton | None:
        """Return the context-specific Actions column button for the given Batch ID."""
        return self._row_action_buttons.get(int(batch_id))

    def _select_row_by_batch_id(self, batch_id: int) -> None:
        for r in range(self.batch_tbl.rowCount()):
            id_item = self.batch_tbl.item(r, 0)
            if id_item is not None and id_item.data(Qt.ItemDataRole.UserRole) == batch_id:
                self.batch_tbl.selectRow(r)
                self._load_rows()
                break

    def select_batch(self, batch_id: int) -> None:
        self.refresh()
        self._select_row_by_batch_id(batch_id)

    def _current_batch(self) -> dict[str, Any] | None:
        r = self.batch_tbl.currentRow()
        if r < 0 or r >= self.batch_tbl.rowCount():
            return None
        id_item = self.batch_tbl.item(r, 0)
        if id_item is None:
            return None
        bid = id_item.data(Qt.ItemDataRole.UserRole)
        if bid is None:
            try:
                bid = int(id_item.text())
            except ValueError:
                return None
        return self._batch_by_id.get(int(bid))

    def _load_rows(self) -> None:
        b = self._current_batch()
        if not b:
            self.rows_tbl.setRowCount(0)
            return
        rows = self.import_repo.list_batch_rows(int(b["id"]))
        self.rows_tbl.setRowCount(len(rows))
        for ri, row in enumerate(rows):
            for c, v in enumerate([row["source_row_number"], row["asset_tag"], row["serial_number"], row["action_taken"], row["status"], row["message"]]):
                self.rows_tbl.setItem(ri, c, QTableWidgetItem(str(v or "")))
        from app.ui.widgets.table_helpers import resize_asset_id_columns
        resize_asset_id_columns(self.rows_tbl, id_columns=(1,), min_id_width=235, min_other_width=95)

    def _view_details(self) -> None:
        b = self._current_batch()
        if not b:
            QMessageBox.information(self, "Select Batch", "Please select an import batch first.")
            return
        bid = int(b["id"])
        journal = self.import_repo.list_batch_journal(bid)
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Import Batch #{bid} Details")
        dlg.resize(620, 420)
        lay = QVBoxLayout(dlg)
        txt = QTextEdit()
        txt.setReadOnly(True)
        lines = [
            f"Batch ID: {bid}",
            f"Filename: {b['original_filename']}",
            f"Imported At: {b['imported_at']}",
            f"Import Mode: {b.get('import_mode') or 'Full Import'}",
            f"Status: {b['status']}",
            f"File SHA-256: {b.get('file_sha256') or '-'}",
            f"Normalized Content Fingerprint: {b.get('content_fingerprint') or '-'}",
            f"Worksheet(s): {b.get('worksheet_name') or '-'}",
            f"Total Rows: {b['total_rows']} | New: {b.get('new_assets_count', b['imported_rows'])} | Updated: {b.get('updated_assets_count', 0)}",
            f"Change Journal Entries: {len(journal)}",
            f"Undone At: {b.get('undone_at') or '-'}",
        ]
        txt.setPlainText("\n".join(lines))
        lay.addWidget(txt, 1)
        ok_b = QPushButton("Close")
        ok_b.clicked.connect(dlg.accept)
        lay.addWidget(ok_b, 0, Qt.AlignmentFlag.AlignRight)
        dlg.exec()

    def _undo_import(self) -> None:
        if not self.undo_service:
            QMessageBox.information(self, "Unavailable", "Undo service is not configured.")
            return
        b = self._current_batch()
        if not b:
            QMessageBox.information(self, "Select Batch", "Please select an import batch to undo.")
            return
        self._undo_batch_by_id(int(b["id"]))

    def _on_row_undo_clicked(self, batch_id: int) -> None:
        self._select_row_by_batch_id(batch_id)
        self._undo_batch_by_id(batch_id)

    def _on_row_delete_clicked(self, batch_id: int) -> None:
        self._select_row_by_batch_id(batch_id)
        self._delete_batch_history_by_id(batch_id)

    def _undo_batch_by_id(self, bid: int) -> None:
        if not self.undo_service:
            QMessageBox.information(self, "Unavailable", "Undo service is not configured.")
            return
        if bid in self._active_batch_ops:
            return
        b = self._batch_by_id.get(bid) or self.import_repo.get_batch(bid)
        if not b:
            QMessageBox.warning(self, "Batch Not Found", f"Import batch #{bid} could not be found.")
            self.refresh()
            return

        policy = self.import_repo.classify_batch_action(b)
        if policy["action"] != "undo":
            QMessageBox.information(self, "Undo Not Available", policy["tooltip"])
            return

        self._active_batch_ops.add(bid)
        row_btn = self._row_action_buttons.get(bid)
        if row_btn is not None:
            row_btn.setEnabled(False)
        try:
            try:
                plan = self.undo_service.analyse_undo(bid)
            except Exception as exc:
                QMessageBox.critical(self, "Undo Analysis Failed", str(exc))
                return
            if not plan.eligible:
                QMessageBox.information(self, "Undo Not Available", plan.ineligible_reason)
                return

            dlg = _UndoPreviewDialog(plan, parent=self)
            if not dlg.exec() or not dlg.selected_mode:
                return

            allow_sel = dlg.selected_mode == "selective"
            confirm_msg = (
                f"Are you sure you want to permanently reverse {plan.safe_count} SAFE record change(s) from Batch #{bid} "
                f"('{b['original_filename']}')?\n"
                f"({plan.conflict_count} conflicting record(s) will remain untouched and Batch #{bid} will be marked 'Partially Undone'.)"
                if allow_sel
                else f"Are you sure you want to undo Batch #{bid} ('{b['original_filename']}')?\n"
                f"Safe changes to reverse: {plan.safe_count} "
                f"(Assets removed: {plan.assets_to_remove}, restored: {plan.assets_to_restore}, "
                f"Employees: {plan.employees_to_remove}, Assignments: {plan.assignments_to_restore}, Remarks: {plan.remarks_to_restore}).\n"
                f"A verified SQLite backup will be created automatically first."
            )
            ans = QMessageBox.warning(
                self,
                "Confirm Undo Import",
                confirm_msg,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return

            try:
                res = self.undo_service.execute_undo(bid, allow_selective=allow_sel)
                c = res["counts"]
                QMessageBox.information(
                    self,
                    "Undo Completed",
                    f"Batch #{bid} status: {res['status']}\n"
                    f"• Assets Removed: {c['assets_removed']}\n"
                    f"• Assets Restored: {c['assets_restored']}\n"
                    f"• Employees Removed: {c['employees_removed']}\n"
                    f"• Assignments Restored: {c['assignments_restored']}\n"
                    f"• Remarks Reversed: {c['remarks_restored']}\n"
                    f"• Verified Pre-Undo Backup: {res['backup_path']}",
                )
                self.select_batch(bid)
                if self.on_undo_completed:
                    self.on_undo_completed()
            except Exception as exc:
                self.select_batch(bid)
                QMessageBox.critical(self, "Undo Failed / Rolled Back", str(exc))
        finally:
            self._active_batch_ops.discard(bid)
            cur_btn = self._row_action_buttons.get(bid)
            if cur_btn is not None and bid in self._batch_by_id:
                cur_policy = self.import_repo.classify_batch_action(self._batch_by_id[bid])
                cur_btn.setEnabled(bool(cur_policy["enabled"]) and (cur_policy["action"] != "undo" or self.undo_service is not None))

    def _delete_batch_history_by_id(self, bid: int) -> None:
        if bid in self._active_batch_ops:
            return
        b = self._batch_by_id.get(bid) or self.import_repo.get_batch(bid)
        if not b:
            QMessageBox.warning(self, "Batch Not Found", f"Import batch #{bid} could not be found.")
            self.refresh()
            return
        policy = self.import_repo.classify_batch_action(b)
        if policy["action"] != "delete":
            QMessageBox.information(self, "Delete Not Allowed", policy["tooltip"])
            return

        self._active_batch_ops.add(bid)
        row_btn = self._row_action_buttons.get(bid)
        if row_btn is not None:
            row_btn.setEnabled(False)
        try:
            ans = QMessageBox.question(
                self,
                "Confirm Delete Import History Entry",
                f"Remove {b['status']} Batch #{bid} ('{b['original_filename']}') from Import History?\n\n"
                f"• Status: {b['status']}  |  Total Rows: {b['total_rows']}  |  Rejected/Failed: {b['failed_rows']}\n"
                f"• Safety Guarantee: Zero assets, employees, or assignments will be affected.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            try:
                self.import_repo.delete_non_committed_batch(bid)
            except Exception as exc:
                QMessageBox.critical(self, "Delete Failed", str(exc))
                return
            self.refresh()
            QMessageBox.information(
                self,
                "History Entry Removed",
                f"{b['status']} Batch #{bid} ('{b['original_filename']}') was removed from Import History.",
            )
        finally:
            self._active_batch_ops.discard(bid)
            cur_btn = self._row_action_buttons.get(bid)
            if cur_btn is not None and bid in self._batch_by_id:
                cur_policy = self.import_repo.classify_batch_action(self._batch_by_id[bid])
                cur_btn.setEnabled(bool(cur_policy["enabled"]))

    def _view_undo_report(self) -> None:
        b = self._current_batch()
        if not b:
            QMessageBox.information(self, "Select Batch", "Please select an import batch first.")
            return
        raw = str(b.get("undo_report_json") or "{}")
        try:
            rep = json.loads(raw)
        except Exception:
            rep = {}
        if not rep:
            QMessageBox.information(self, "No Undo Report", "This batch has no Undo or conflict report yet.")
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Undo Report — Batch #{b['id']}")
        dlg.resize(620, 420)
        lay = QVBoxLayout(dlg)
        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText(json.dumps(rep, indent=2))
        lay.addWidget(txt, 1)
        ok_b = QPushButton("Close")
        ok_b.clicked.connect(dlg.accept)
        lay.addWidget(ok_b, 0, Qt.AlignmentFlag.AlignRight)
        dlg.exec()

    def _open_error_report(self) -> None:
        b = self._current_batch()
        if not b:
            return
        p = b.get("error_report_path") or ""
        if p and Path(p).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))
        else:
            QMessageBox.information(self, "No Report", "No error report was recorded for this batch.")
