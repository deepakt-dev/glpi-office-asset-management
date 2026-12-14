"""Recovery preview and inspection dialogs for Single/Multi Import Recovery, Legacy Analysis, and Backup Restore."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.services.recovery_service import LegacyRecoveryReport, MultiUndoPlan


class MultiUndoPreviewDialog(QDialog):
    """Display consolidated reverse-chronological recovery preview for multiple selected import batches."""

    def __init__(self, plan: MultiUndoPlan, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.plan = plan
        self.confirmed_partial: bool = False
        self.setWindowTitle(f"Multi-Import Recovery Preview ({len(plan.ordered_batches)} Batches)")
        self.resize(840, 580)
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 14, 16, 14)
        root.setSpacing(10)

        order_txt = "  →  ".join(
            f"Batch #{b['id']} ({b['original_filename']})" for b in self.plan.ordered_batches
        )
        hdr = QLabel(
            "<b>Consolidated Multi-Import Recovery Preview (Newest → Oldest Order)</b><br>"
            f"Execution sequence: {order_txt}"
        )
        hdr.setWordWrap(True)
        root.addWidget(hdr)

        card = QFrame()
        card.setProperty("class", "Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 10, 12, 10)
        summary = [
            f"• Selected Batches: {len(self.plan.ordered_batches)}  (Reversible cleanly: {len(self.plan.safe_batch_ids)} | Blocked/Ineligible: {len(self.plan.blocked_batch_ids)})",
            f"• Assets to Remove (newly created by selected imports): {self.plan.assets_to_remove}",
            f"• Assets to Restore (field-level): {self.plan.assets_to_restore}",
            f"• Newly Created Employees to Remove: {self.plan.employees_to_remove}",
            f"• Assignments to Reverse / Restore: {self.plan.assignments_to_restore}",
            f"• Remarks / Notes to Restore: {self.plan.remarks_to_restore}",
            f"• Unrelated Inventory Assets Preserved Untouched (estimate): {self.plan.unaffected_assets_estimate}",
            f"<b>Conflicts Detected: {self.plan.total_conflicts}</b>",
        ]
        lbl = QLabel("<br>".join(summary))
        lbl.setWordWrap(True)
        cl.addWidget(lbl)
        root.addWidget(card)

        if self.plan.ineligible_notes:
            in_lbl = QLabel("<b>Limitations / Ineligible Batches:</b><br>" + "<br>".join(self.plan.ineligible_notes))
            in_lbl.setWordWrap(True)
            in_lbl.setStyleSheet("color: #eab308;")
            root.addWidget(in_lbl)

        if self.plan.conflicts:
            clbl = QLabel("<b>Conflicting Records / Dependencies Detected:</b>")
            clbl.setStyleSheet("color: #ef4444;")
            root.addWidget(clbl)
            tbl = QTableWidget(len(self.plan.conflicts), 5)
            tbl.setHorizontalHeaderLabels(["Batch", "Record", "Field", "Expected vs Actual", "Reason"])
            tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
            for i, c in enumerate(self.plan.conflicts):
                cmp_txt = f"{c['expected_value']} -> {c['actual_value']}" if (c["expected_value"] or c["actual_value"]) else "-"
                for j, v in enumerate([f"#{c['batch_id']}", c["label"], c["field"], cmp_txt, c["reason"]]):
                    tbl.setItem(i, j, QTableWidgetItem(str(v)))
            root.addWidget(tbl, 1)
        else:
            note = QLabel(
                "One verified SQLite safety backup will be created automatically before reversing any batch. "
                "Existing import history and change journals will be preserved."
            )
            note.setWordWrap(True)
            note.setProperty("class", "PageSubtitle")
            root.addWidget(note, 1)

        btns = QHBoxLayout()
        btns.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        btns.addWidget(cancel_btn)

        if self.plan.can_reverse_all:
            ok_btn = QPushButton("Undo Selected Imports")
            ok_btn.setProperty("danger", "true")
            ok_btn.clicked.connect(self._accept_all)
            btns.addWidget(ok_btn)
        elif self.plan.safe_batch_ids:
            part_btn = QPushButton(f"Reverse Only {len(self.plan.safe_batch_ids)} Safe Batch(es)")
            part_btn.setStyleSheet("background-color: #b45309; color: white; font-weight: 600; padding: 6px 12px;")
            part_btn.clicked.connect(self._accept_partial)
            btns.addWidget(part_btn)

        root.addLayout(btns)
        cancel_btn.setFocus()

    def _accept_all(self) -> None:
        self.confirmed_partial = False
        self.accept()

    def _accept_partial(self) -> None:
        self.confirmed_partial = True
        self.accept()


class LegacyRecoveryDialog(QDialog):
    """Display evidence-based pre-import snapshot comparison for legacy batches lacking Change Journal."""

    def __init__(self, report: LegacyRecoveryReport, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.report = report
        self.setWindowTitle(f"Legacy Import Recovery Analysis — Batch #{report.batch['id']}")
        self.resize(740, 500)
        self._build_ui()

    def _build_ui(self) -> None:
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        b = self.report.batch
        hdr = QLabel(f"<b>Legacy Batch #{b['id']} — {b['original_filename']}</b><br>Imported: {b['imported_at']}")
        hdr.setWordWrap(True)
        lay.addWidget(hdr)

        warn = QLabel(self.report.summary)
        warn.setWordWrap(True)
        warn.setStyleSheet("color: #eab308;")
        lay.addWidget(warn)

        txt = QTextEdit()
        txt.setReadOnly(True)
        lines = [
            f"Targeted Automated Reversal Allowed: {'Yes' if self.report.can_targeted_recovery else 'No (Blocked Safely)'}",
            f"Pre-Import Verified Backups Found: {len(self.report.pre_import_backups)}",
            f"Post-Import Verified Backups Found: {len(self.report.post_import_backups)}",
        ]
        if self.report.recommended_backup_name:
            lines.append(f"Closest Pre-Import Backup: {self.report.recommended_backup_name}")
        if self.report.comparison:
            lines.append("\nPre-Import Snapshot vs Current Database Comparison:")
            lines.append(json.dumps(self.report.comparison, indent=2))
        txt.setPlainText("\n".join(lines))
        lay.addWidget(txt, 1)

        ok_btn = QPushButton("Close")
        ok_btn.clicked.connect(self.accept)
        lay.addWidget(ok_btn, 0, Qt.AlignmentFlag.AlignRight)


class BackupDetailsRestoreDialog(QDialog):
    """Show verified backup details & explicit replace-state warning before Restore Database."""

    def __init__(
        self,
        zip_path: Path,
        info: dict[str, Any],
        *,
        for_restore: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(
            f"Confirm Database Restore — {zip_path.name}" if for_restore else f"Backup Details — {zip_path.name}"
        )
        self.resize(620, 420)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        if not info.get("ok"):
            err = QLabel(f"<b>Verification Failed:</b> {info.get('error', 'Unknown error')}")
            err.setStyleSheet("color: #ef4444;")
            err.setWordWrap(True)
            lay.addWidget(err)
        else:
            details = [
                f"<b>Backup File:</b> {zip_path.name}",
                f"<b>Backup Date & Time:</b> {info.get('created_at') or '-'}",
                f"<b>Reason:</b> {info.get('reason') or '-'}",
                f"<b>Database Schema Version:</b> v{info.get('schema_version') or '?'} ({info.get('compatibility_note') or ''})",
                f"<b>Assets:</b> {info.get('asset_count', 0)}  |  <b>Employees:</b> {info.get('employee_count', 0)}",
                f"<b>Assignments:</b> {info.get('assignment_count', 0)}  |  <b>Remarks/Notes:</b> {info.get('remark_count', 0)}  |  <b>Documents:</b> {info.get('document_count', 0)}",
                f"<b>Archive Path:</b> {zip_path}",
            ]
            lbl = QLabel("<br>".join(details))
            lbl.setWordWrap(True)
            lay.addWidget(lbl)

            if for_restore:
                warn_box = QFrame()
                warn_box.setProperty("class", "Card")
                wl = QVBoxLayout(warn_box)
                wlbl = QLabel(
                    "<b>WARNING — Full Database Replace:</b><br>"
                    "Restoring this backup will <b>replace the entire current inventory database state</b> "
                    "and managed supporting documents, including any changes made after this backup's date.<br><br>"
                    "An automatic verified safety backup of your current database will be created first."
                )
                wlbl.setStyleSheet("color: #ef4444;")
                wlbl.setWordWrap(True)
                wl.addWidget(wlbl)
                lay.addWidget(warn_box)

        lay.addStretch(1)
        btns = QHBoxLayout()
        btns.addStretch(1)
        close_btn = QPushButton("Cancel" if for_restore else "Close")
        close_btn.clicked.connect(self.reject)
        btns.addWidget(close_btn)

        if for_restore and info.get("ok") and info.get("compatible", True):
            go_btn = QPushButton("Restore Database")
            go_btn.setProperty("danger", "true")
            go_btn.clicked.connect(self.accept)
            btns.addWidget(go_btn)

        lay.addLayout(btns)
        close_btn.setFocus()
