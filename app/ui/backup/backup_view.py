"""Database Recovery Center & Backup/Restore UI backed by BackupService, UndoService, and RecoveryService."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.database.repositories.import_repo import ImportRepository
from app.services.backup_service import BackupService
from app.services.recovery_service import RecoveryService
from app.ui.backup.recovery_dialogs import (
    BackupDetailsRestoreDialog,
    LegacyRecoveryDialog,
    MultiUndoPreviewDialog,
)
from app.ui.imports.import_history_view import STATUS_COLORS, _UndoPreviewDialog


class BackupRestoreView(QWidget):
    """Database Recovery Center with three simple sections: Import Recovery, Database Backups, Recovery History."""

    def __init__(
        self,
        backup_service: BackupService,
        on_restored: Callable[[], None],
        recovery_service: RecoveryService | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.service = backup_service
        self.on_restored = on_restored
        self.recovery = recovery_service or RecoveryService(backup_service.db, backup_service.paths, backup_service)
        self.import_repo: ImportRepository = self.recovery.imports
        self._backup_items: list[dict[str, Any]] = []
        self._batch_by_id: dict[int, dict[str, Any]] = {}
        self._rec_hist_items: list[dict[str, Any]] = []
        self._row_buttons: dict[int, QPushButton] = {}
        self._active_ops: set[int] = set()
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        t = QLabel("Database Recovery Center")
        t.setProperty("class", "PageTitle")
        sub = QLabel(f"Backup & Recovery Folder: {self.service.paths.backups_dir}")
        sub.setProperty("class", "PageSubtitle")
        root.addWidget(t)
        root.addWidget(sub)

        self.tabs = QTabWidget()

        # ---- Section 1: Import Recovery ----
        tab_imp = QWidget()
        ilay = QVBoxLayout(tab_imp)
        ibar = QHBoxLayout()
        self.btn_undo_single = QPushButton("Undo Import")
        self.btn_undo_single.setProperty("danger", "true")
        self.btn_undo_single.clicked.connect(self._undo_selected_single)
        self.btn_undo_multi = QPushButton("Undo Selected Imports")
        self.btn_undo_multi.setProperty("danger", "true")
        self.btn_undo_multi.clicked.connect(self._undo_checked_multi)
        self.btn_legacy_inspect = QPushButton("Inspect Legacy Recovery")
        self.btn_legacy_inspect.clicked.connect(self._inspect_legacy_selected)
        self.btn_imp_details = QPushButton("View Details")
        self.btn_imp_details.clicked.connect(self._view_batch_details)
        self.btn_imp_undo_rep = QPushButton("View Undo Report")
        self.btn_imp_undo_rep.clicked.connect(self._view_undo_report)
        self.btn_imp_del = QPushButton("Delete History")
        self.btn_imp_del.clicked.connect(self._delete_selected_history)
        btn_imp_ref = QPushButton("Refresh")
        btn_imp_ref.clicked.connect(self.refresh)
        for w in (
            self.btn_undo_single,
            self.btn_undo_multi,
            self.btn_legacy_inspect,
            self.btn_imp_details,
            self.btn_imp_undo_rep,
            self.btn_imp_del,
            btn_imp_ref,
        ):
            ibar.addWidget(w)
        ibar.addStretch(1)
        ilay.addLayout(ibar)

        self.import_rec_tbl = QTableWidget(0, 11)
        self.import_rec_tbl.setHorizontalHeaderLabels([
            "Select", "Batch ID", "Filename", "Import Date & Time", "Import Mode",
            "Status", "Added", "Updated", "Skipped", "Rejected", "Action",
        ])
        ihdr = self.import_rec_tbl.horizontalHeader()
        ihdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        self.import_rec_tbl.setColumnWidth(0, 56)
        for col in range(1, 10):
            ihdr.setSectionResizeMode(col, QHeaderView.ResizeMode.Stretch)
        ihdr.setSectionResizeMode(10, QHeaderView.ResizeMode.Fixed)
        self.import_rec_tbl.setColumnWidth(10, 138)
        self.import_rec_tbl.verticalHeader().setDefaultSectionSize(36)
        self.import_rec_tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.import_rec_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        ilay.addWidget(self.import_rec_tbl, 1)
        self.tabs.addTab(tab_imp, "Import Recovery")

        # ---- Section 2: Database Backups ----
        tab_bkp = QWidget()
        blay = QVBoxLayout(tab_bkp)
        bbar = QHBoxLayout()
        create_btn = QPushButton("Create Verified Backup Now")
        create_btn.setProperty("primary", "true")
        create_btn.clicked.connect(self._create_backup)
        details_btn = QPushButton("View Backup Details")
        details_btn.clicked.connect(self._view_backup_details)
        restore_btn = QPushButton("Restore Database")
        restore_btn.setProperty("danger", "true")
        restore_btn.clicked.connect(self._restore_selected)
        restore_ext_btn = QPushButton("Restore From File...")
        restore_ext_btn.clicked.connect(self._restore_external)
        ref_bkp_btn = QPushButton("Refresh")
        ref_bkp_btn.clicked.connect(self.refresh)
        for w in (create_btn, details_btn, restore_btn, restore_ext_btn, ref_bkp_btn):
            bbar.addWidget(w)
        bbar.addStretch(1)
        blay.addLayout(bbar)

        self.backups_tbl = QTableWidget(0, 8)
        self.tbl = self.backups_tbl  # Backward compatibility alias
        self.backups_tbl.setHorizontalHeaderLabels([
            "Backup File", "Date & Time", "Reason", "Schema",
            "Assets", "Employees", "Verification Status", "Full Path",
        ])
        self.backups_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.backups_tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.backups_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        blay.addWidget(self.backups_tbl, 1)
        self.tabs.addTab(tab_bkp, "Database Backups")

        # ---- Section 3: Recovery History ----
        tab_hist = QWidget()
        hlay = QVBoxLayout(tab_hist)
        hbar = QHBoxLayout()
        view_rec_btn = QPushButton("View Recovery History")
        view_rec_btn.clicked.connect(self._view_recovery_details)
        ref_rec_btn = QPushButton("Refresh")
        ref_rec_btn.clicked.connect(self.refresh)
        hbar.addWidget(view_rec_btn)
        hbar.addWidget(ref_rec_btn)
        hbar.addStretch(1)
        hlay.addLayout(hbar)

        self.rec_hist_tbl = QTableWidget(0, 7)
        self.rec_hist_tbl.setHorizontalHeaderLabels([
            "Recovery Date & Time", "Recovery Type", "Source Import / Backup",
            "Records Affected", "Outcome", "Conflicts", "Safety Backup",
        ])
        self.rec_hist_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rec_hist_tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.rec_hist_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        hlay.addWidget(self.rec_hist_tbl, 1)
        self.tabs.addTab(tab_hist, "Recovery History")

        root.addWidget(self.tabs, 1)

    def refresh(self) -> None:
        self._refresh_import_recovery()
        self._refresh_backups()
        self._refresh_recovery_history()

    def _refresh_import_recovery(self) -> None:
        batches = self.import_repo.list_batches()
        self._batch_by_id = {int(b["id"]): b for b in batches}
        self._row_buttons.clear()

        for prev_r in range(self.import_rec_tbl.rowCount()):
            prev_w = self.import_rec_tbl.cellWidget(prev_r, 10)
            if prev_w is not None:
                self.import_rec_tbl.removeCellWidget(prev_r, 10)
                prev_w.hide()
                prev_w.setParent(None)
                prev_w.deleteLater()

        self.import_rec_tbl.setRowCount(0)
        self.import_rec_tbl.setRowCount(len(batches))
        for r, b in enumerate(batches):
            bid = int(b["id"])
            policy = self.import_repo.classify_batch_action(b)

            chk_item = QTableWidgetItem()
            chk_item.setData(Qt.ItemDataRole.UserRole, bid)
            if policy["action"] == "undo":
                chk_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
                chk_item.setCheckState(Qt.CheckState.Unchecked)
            else:
                chk_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            self.import_rec_tbl.setItem(r, 0, chk_item)

            added_val = b.get("new_assets_count") if b.get("new_assets_count") is not None else b["imported_rows"]
            vals = [
                bid,
                b["original_filename"],
                b["imported_at"],
                b.get("import_mode") or "Full Import",
                b["status"],
                added_val,
                b.get("updated_assets_count", 0),
                b["skipped_rows"],
                b["failed_rows"],
            ]
            for idx, v in enumerate(vals, start=1):
                it = QTableWidgetItem(str(v if v is not None else ""))
                if idx == 1:
                    it.setData(Qt.ItemDataRole.UserRole, bid)
                if idx == 5:
                    col = STATUS_COLORS.get(str(v or ""))
                    if col:
                        it.setForeground(QColor(col))
                self.import_rec_tbl.setItem(r, idx, it)

            btn = QPushButton(policy["label"])
            btn.setToolTip(policy["tooltip"])
            btn.setEnabled(bool(policy["enabled"]))
            if policy.get("danger"):
                btn.setProperty("danger", "true")
                btn.setStyleSheet(
                    "QPushButton { background-color: #dc2626; color: #ffffff; border: 1px solid #b91c1c; "
                    "border-radius: 5px; padding: 3px 8px; font-size: 11px; font-weight: 600; }"
                    "QPushButton:hover { background-color: #b91c1c; }"
                    "QPushButton:disabled { background-color: #64748b; border-color: #475569; }"
                )
            else:
                btn.setStyleSheet("padding: 3px 8px; font-size: 11px; opacity: 0.75;")

            if policy["action"] == "undo":
                btn.clicked.connect(lambda _=False, target_id=bid: self._run_single_undo(target_id))
            elif policy["action"] == "delete":
                btn.clicked.connect(lambda _=False, target_id=bid: self._delete_history_by_id(target_id))

            wrap = QWidget()
            wlay = QHBoxLayout(wrap)
            wlay.setContentsMargins(6, 3, 6, 3)
            wlay.setSpacing(0)
            wlay.addWidget(btn)
            self.import_rec_tbl.setCellWidget(r, 10, wrap)
            self._row_buttons[bid] = btn

    def _refresh_backups(self) -> None:
        items = self.recovery.list_verified_backups()
        self._backup_items = items
        self.backups_tbl.setRowCount(len(items))
        for r, b in enumerate(items):
            sch_txt = f"v{b['schema_version']}" if b.get("schema_version") else "-"
            vals = [
                b["filename"],
                b["created_at"],
                b["reason"],
                sch_txt,
                b["asset_count"] if b["asset_count"] is not None else "-",
                b["employee_count"] if b["employee_count"] is not None else "-",
                b["verification_status"],
                b["path"],
            ]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v))
                if c == 6:
                    it.setForeground(QColor("#22c55e" if b["verified"] else "#ef4444"))
                self.backups_tbl.setItem(r, c, it)

    def _refresh_recovery_history(self) -> None:
        rows = self.recovery.list_recovery_history()
        self._rec_hist_items = rows
        self.rec_hist_tbl.setRowCount(len(rows))
        for r, h in enumerate(rows):
            safety_name = Path(str(h.get("safety_backup_path") or "")).name if h.get("safety_backup_path") else "-"
            vals = [
                h["recovery_at"],
                h["recovery_type"],
                h["source_summary"],
                h["records_affected"],
                h["outcome"],
                h["conflicts_count"],
                safety_name,
            ]
            for c, v in enumerate(vals):
                it = QTableWidgetItem(str(v if v is not None else ""))
                if c == 4:
                    out_s = str(v or "")
                    if out_s in ("Undone", "Restored"):
                        it.setForeground(QColor("#22c55e"))
                    elif out_s in ("Partially Undone", "Comparison Ready"):
                        it.setForeground(QColor("#eab308"))
                    elif out_s in ("Blocked", "Failed"):
                        it.setForeground(QColor("#ef4444"))
                self.rec_hist_tbl.setItem(r, c, it)

    def _selected_batch(self) -> dict[str, Any] | None:
        r = self.import_rec_tbl.currentRow()
        if r < 0 or r >= self.import_rec_tbl.rowCount():
            return None
        id_item = self.import_rec_tbl.item(r, 1)
        if id_item is None:
            return None
        bid = id_item.data(Qt.ItemDataRole.UserRole)
        return self._batch_by_id.get(int(bid)) if bid is not None else None

    def checked_batch_ids(self) -> list[int]:
        out: list[int] = []
        for r in range(self.import_rec_tbl.rowCount()):
            chk = self.import_rec_tbl.item(r, 0)
            if chk is not None and chk.checkState() == Qt.CheckState.Checked:
                bid = chk.data(Qt.ItemDataRole.UserRole)
                if bid is not None:
                    out.append(int(bid))
        return out

    def _undo_selected_single(self) -> None:
        b = self._selected_batch()
        if not b:
            QMessageBox.information(self, "Select Batch", "Please select an import batch first.")
            return
        self._run_single_undo(int(b["id"]))

    def _run_single_undo(self, bid: int) -> None:
        if bid in self._active_ops:
            return
        b = self._batch_by_id.get(bid) or self.import_repo.get_batch(bid)
        if not b:
            self.refresh()
            return
        policy = self.import_repo.classify_batch_action(b)
        if policy["action"] != "undo":
            QMessageBox.information(self, "Undo Not Available", policy["tooltip"])
            return

        self._active_ops.add(bid)
        btn = self._row_buttons.get(bid)
        if btn:
            btn.setEnabled(False)
        try:
            plan = self.recovery.analyse_single_undo(bid)
            if not plan.eligible:
                QMessageBox.information(self, "Undo Not Available", plan.ineligible_reason)
                return

            dlg = _UndoPreviewDialog(plan, parent=self)
            if not dlg.exec() or not dlg.selected_mode:
                return
            allow_sel = dlg.selected_mode == "selective"
            msg = (
                f"Reverse {plan.safe_count} SAFE record change(s) from Batch #{bid} ('{b['original_filename']}')?\n"
                f"({plan.conflict_count} conflict(s) will remain untouched.)"
                if allow_sel
                else f"Undo Batch #{bid} ('{b['original_filename']}')?\n"
                f"Safe changes: {plan.safe_count}. A verified SQLite safety backup will be created first."
            )
            if (
                QMessageBox.warning(
                    self,
                    "Confirm Undo Import",
                    msg,
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                    QMessageBox.StandardButton.Cancel,
                )
                != QMessageBox.StandardButton.Yes
            ):
                return

            res = self.recovery.execute_single_undo(bid, allow_selective=allow_sel)
            c = res["counts"]
            self.refresh()
            self.on_restored()
            QMessageBox.information(
                self,
                "Recovery Complete",
                f"Batch #{bid} status: {res['status']}\n"
                f"• Assets Removed: {c['assets_removed']} | Restored: {c['assets_restored']}\n"
                f"• Employees Removed: {c['employees_removed']} | Assignments Restored: {c['assignments_restored']}\n"
                f"• Safety Backup: {res['backup_path']}",
            )
        except Exception as exc:
            self.refresh()
            QMessageBox.critical(self, "Undo Failed / Blocked", str(exc))
        finally:
            self._active_ops.discard(bid)

    def _undo_checked_multi(self) -> None:
        bids = self.checked_batch_ids()
        if len(bids) < 2:
            QMessageBox.information(
                self,
                "Select Multiple Imports",
                "Tick the checkbox in the 'Select' column for two or more reversible imports to undo in sequence.",
            )
            return
        try:
            plan = self.recovery.analyse_multi_undo(bids)
        except Exception as exc:
            QMessageBox.critical(self, "Multi-Import Analysis Failed", str(exc))
            return

        dlg = MultiUndoPreviewDialog(plan, parent=self)
        if not dlg.exec():
            return

        try:
            res = self.recovery.execute_multi_undo(bids, allow_partial_batches=dlg.confirmed_partial)
            self.refresh()
            self.on_restored()
            QMessageBox.information(
                self,
                "Multi-Import Recovery Complete",
                f"Outcome: {res['outcome']}\n"
                f"• Reversed Batches: {', '.join(f'#{i}' for i in res['reversed_batches']) or 'None'}\n"
                f"• Records Affected: {res['records_affected']}\n"
                f"• Safety Backup: {res['backup_path']}",
            )
        except Exception as exc:
            self.refresh()
            QMessageBox.critical(self, "Multi-Import Recovery Failed", str(exc))

    def _inspect_legacy_selected(self) -> None:
        b = self._selected_batch()
        if not b:
            QMessageBox.information(self, "Select Batch", "Please select a batch row first.")
            return
        try:
            rep = self.recovery.analyse_legacy_batch(int(b["id"]))
            self.refresh()
            LegacyRecoveryDialog(rep, parent=self).exec()
        except Exception as exc:
            QMessageBox.critical(self, "Legacy Analysis Failed", str(exc))

    def _view_batch_details(self) -> None:
        b = self._selected_batch()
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
        txt.setPlainText(
            "\n".join([
                f"Batch ID: {bid}",
                f"Filename: {b['original_filename']}",
                f"Imported At: {b['imported_at']}",
                f"Import Mode: {b.get('import_mode') or 'Full Import'}",
                f"Status: {b['status']}",
                f"Total Rows: {b['total_rows']} | New: {b.get('new_assets_count', b['imported_rows'])} | Updated: {b.get('updated_assets_count', 0)}",
                f"Change Journal Entries: {len(journal)}",
                f"Undone At: {b.get('undone_at') or '-'}",
            ])
        )
        lay.addWidget(txt, 1)
        ok_b = QPushButton("Close")
        ok_b.clicked.connect(dlg.accept)
        lay.addWidget(ok_b, 0, Qt.AlignmentFlag.AlignRight)
        dlg.exec()

    def _view_undo_report(self) -> None:
        b = self._selected_batch()
        if not b:
            QMessageBox.information(self, "Select Batch", "Please select an import batch first.")
            return
        try:
            rep = json.loads(str(b.get("undo_report_json") or "{}"))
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

    def _delete_selected_history(self) -> None:
        b = self._selected_batch()
        if not b:
            QMessageBox.information(self, "Select Batch", "Please select a batch entry first.")
            return
        self._delete_history_by_id(int(b["id"]))

    def _delete_history_by_id(self, bid: int) -> None:
        if bid in self._active_ops:
            return
        b = self._batch_by_id.get(bid) or self.import_repo.get_batch(bid)
        if not b:
            self.refresh()
            return
        policy = self.import_repo.classify_batch_action(b)
        if policy["action"] != "delete":
            QMessageBox.information(self, "Delete History Not Allowed", policy["tooltip"])
            return
        self._active_ops.add(bid)
        try:
            ans = QMessageBox.question(
                self,
                "Confirm Delete History",
                f"Remove {b['status']} Batch #{bid} ('{b['original_filename']}') from Import History?\n"
                "Zero assets, employees, or assignments will be affected.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return
            self.import_repo.delete_non_committed_batch(bid)
            self.refresh()
            QMessageBox.information(self, "History Removed", f"Removed {b['status']} Batch #{bid} from Import History.")
        except Exception as exc:
            QMessageBox.critical(self, "Delete Failed", str(exc))
        finally:
            self._active_ops.discard(bid)

    def _create_backup(self) -> None:
        lbl, ok = QInputDialog.getText(self, "Create Backup", "Optional backup label:", text="manual")
        if not ok:
            return
        try:
            res = self.service.create_backup(label=lbl or "manual")
            self.refresh()
            QMessageBox.information(
                self,
                "Backup Verified",
                f"Created and verified backup:\n{res['filename']}\nAssets: {res['asset_count']} | Documents: {res['document_count']}",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Backup Failed", str(exc))

    def _selected_backup_path(self) -> Path | None:
        r = self.backups_tbl.currentRow()
        if r < 0 or r >= len(self._backup_items):
            return None
        return Path(self._backup_items[r]["path"])

    def _view_backup_details(self) -> None:
        zp = self._selected_backup_path()
        if not zp:
            QMessageBox.information(self, "Select Backup", "Please select a backup from the list first.")
            return
        info = self.recovery.inspect_backup_details(zp)
        BackupDetailsRestoreDialog(zp, info, for_restore=False, parent=self).exec()

    def _do_restore(self, zip_path: Path) -> None:
        info = self.recovery.inspect_backup_details(zip_path)
        dlg = BackupDetailsRestoreDialog(zip_path, info, for_restore=True, parent=self)
        if not dlg.exec():
            return
        try:
            res = self.recovery.restore_database(zip_path)
            self.refresh()
            self.on_restored()
            QMessageBox.information(
                self,
                "Restore Complete",
                f"Restored {res['restored_assets']} asset(s) and {res.get('restored_employees', 0)} employee(s) "
                f"(Schema v{res.get('schema_version', '?')}).\nSafety backup saved at:\n{res['safety_backup']}",
            )
        except Exception as exc:
            self.refresh()
            QMessageBox.critical(self, "Restore Failed", str(exc))

    def _restore_selected(self) -> None:
        zp = self._selected_backup_path()
        if not zp:
            QMessageBox.information(self, "Select Backup", "Please select a backup to restore first.")
            return
        self._do_restore(zp)

    def _restore_external(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(
            self, "Select Backup Archive", str(self.service.paths.backups_dir), "ZIP Archives (*.zip)"
        )
        if fpath:
            self._do_restore(Path(fpath))

    def _view_recovery_details(self) -> None:
        r = self.rec_hist_tbl.currentRow()
        if r < 0 or r >= len(self._rec_hist_items):
            QMessageBox.information(self, "Select Entry", "Select a Recovery History row to inspect its full details.")
            return
        h = self._rec_hist_items[r]
        dlg = QDialog(self)
        dlg.setWindowTitle(f"Recovery Event #{h['id']} — {h['recovery_type']}")
        dlg.resize(620, 420)
        lay = QVBoxLayout(dlg)
        txt = QTextEdit()
        txt.setReadOnly(True)
        txt.setPlainText(json.dumps(h, indent=2, default=str))
        lay.addWidget(txt, 1)
        ok_b = QPushButton("Close")
        ok_b.clicked.connect(dlg.accept)
        lay.addWidget(ok_b, 0, Qt.AlignmentFlag.AlignRight)
        dlg.exec()
