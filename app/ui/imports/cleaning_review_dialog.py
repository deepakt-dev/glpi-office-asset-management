"""Interactive Local Data Cleaning comparison + Optional Manual GPT Sanitised Workbook review."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.paths import AppPaths
from app.imports.cleaner import CleaningReport, apply_accepted_proposals, export_cleaned_workbook
from app.imports.gpt_sanitiser import compare_returned_cleaned_xlsx, create_sanitised_workbook


class CleaningReviewDialog(QDialog):
    """Review proposed data-cleaning corrections, accept/reject selectively, export cleaned XLSX, or review optional manual GPT XLSX."""

    def __init__(
        self,
        report: CleaningReport,
        sheet_title: str,
        paths: AppPaths,
        existing_asset_tags: set[str],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.report = report
        self.sheet_title = sheet_title
        self.paths = paths
        self.existing_asset_tags = existing_asset_tags
        self.exported_cleaning_path = ""

        self.setWindowTitle(f"Local Data Cleaning & Review — {sheet_title}")
        self.resize(960, 640)
        self._build_ui()
        self._populate()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)

        hdr = QLabel(
            f"Found {len(self.report.proposals)} proposed cell normalisation(s) and "
            f"{len(self.report.needs_review_rows)} row(s) needing manual verification. "
            "Original values are preserved unless accepted."
        )
        hdr.setWordWrap(True)
        root.addWidget(hdr)

        tabs = QTabWidget()

        # Tab 1: Comparison Table
        tab_comp = QWidget()
        cl = QVBoxLayout(tab_comp)
        bar = QHBoxLayout()
        for label, cb in [
            ("Accept Safe Auto Corrections", self._accept_safe_auto),
            ("Accept Selected", lambda: self._set_selected_decision(True)),
            ("Reject Selected", lambda: self._set_selected_decision(False)),
            ("Export Cleaned Workbook (.xlsx)", self._export_cleaned),
        ]:
            b = QPushButton(label)
            b.clicked.connect(cb)
            bar.addWidget(b)
        bar.addStretch(1)
        cl.addLayout(bar)

        self._prop_tbl = QTableWidget(0, 7)
        self._prop_tbl.setHorizontalHeaderLabels(["Row", "Field", "Original", "Proposed value", "Result", "Decision", "Reason"])
        self._prop_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._prop_tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._prop_tbl.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)
        self._prop_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        cl.addWidget(self._prop_tbl)

        # Tab 2: Needs Review
        tab_rev = QWidget()
        rl = QVBoxLayout(tab_rev)
        self._rev_tbl = QTableWidget(0, 4)
        self._rev_tbl.setHorizontalHeaderLabels(["Source Row", "Field", "Issue", "Evidence"])
        self._rev_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._rev_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        rl.addWidget(self._rev_tbl)

        # Tab 3: Optional Manual GPT Workflow (100% offline / manual user control)
        tab_gpt = QWidget()
        gl = QVBoxLayout(tab_gpt)
        note = QLabel(
            "Optional Offline-Safe Manual Review Workflow:\n"
            "1. Export a local sanitised workbook (optionally stripping employee names, contact details, and license keys).\n"
            "2. You may manually upload that sanitised file to ChatGPT outside this app — nothing is ever sent automatically.\n"
            "3. Load the returned XLSX below to compare every suggested edit against Original_Data and existing database IDs."
        )
        note.setWordWrap(True)
        gl.addWidget(note)

        self._strip_pii_chk = QCheckBox("Strip sensitive columns (User Name, Designation, Intercom/Phone, Software License Keys)")
        self._strip_pii_chk.setChecked(True)
        gl.addWidget(self._strip_pii_chk)

        gbtns = QHBoxLayout()
        exp_san_btn = QPushButton("1. Export Sanitised Workbook (.xlsx)")
        exp_san_btn.clicked.connect(self._export_sanitised)
        cmp_btn = QPushButton("2. Compare Returned Cleaned XLSX...")
        cmp_btn.clicked.connect(self._compare_returned_gpt)
        gbtns.addWidget(exp_san_btn)
        gbtns.addWidget(cmp_btn)
        gbtns.addStretch(1)
        gl.addLayout(gbtns)

        self._gpt_tbl = QTableWidget(0, 5)
        self._gpt_tbl.setHorizontalHeaderLabels(["Source Row", "Field", "Original", "Returned Value", "Classification"])
        self._gpt_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._gpt_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        gl.addWidget(self._gpt_tbl)

        tabs.addTab(tab_comp, f"Cleaning Comparison ({len(self.report.proposals)})")
        tabs.addTab(tab_rev, f"Needs Review ({len(self.report.needs_review_rows)})")
        tabs.addTab(tab_gpt, "Optional Manual External Review")
        root.addWidget(tabs, 1)

        bot = QHBoxLayout()
        bot.addStretch(1)
        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        cont_btn = QPushButton("Apply Accepted Decisions && Continue to Import")
        cont_btn.setProperty("primary", "true")
        cont_btn.clicked.connect(self._continue)
        bot.addWidget(cancel_btn)
        bot.addWidget(cont_btn)
        root.addLayout(bot)

    def _populate(self) -> None:
        props = self.report.proposals
        self._prop_tbl.setRowCount(len(props))
        for r, p in enumerate(props):
            dec = "Accepted" if p.accepted is True else ("Rejected" if p.accepted is False else "Pending")
            vals = [p.source_row, p.field_name, p.original_value, p.proposed_value, p.result, dec, p.reason]
            for c, v in enumerate(vals):
                self._prop_tbl.setItem(r, c, QTableWidgetItem(str(v)))

        revs = self.report.needs_review_rows
        self._rev_tbl.setRowCount(len(revs))
        for r, nr in enumerate(revs):
            for c, v in enumerate([nr["source_row"], nr["field"], nr["issue"], nr["evidence"]]):
                self._rev_tbl.setItem(r, c, QTableWidgetItem(str(v)))

    def _accept_safe_auto(self) -> None:
        for p in self.report.proposals:
            if p.safe_auto:
                p.accepted = True
        self._populate()

    def _set_selected_decision(self, accept: bool) -> None:
        rows = {idx.row() for idx in self._prop_tbl.selectionModel().selectedRows()}
        for r in rows:
            if 0 <= r < len(self.report.proposals):
                self.report.proposals[r].accepted = accept
        self._populate()

    def _export_cleaned(self) -> None:
        apply_accepted_proposals(self.report)
        fpath, _ = QFileDialog.getSaveFileName(
            self,
            "Save Cleaned Workbook",
            str(self.paths.reports_dir / f"cleaned_{self.sheet_title.strip() or 'sheet'}.xlsx"),
            "Excel Workbook (*.xlsx)",
        )
        if not fpath:
            return
        export_cleaned_workbook(Path(fpath), self.report, sheet_title=self.sheet_title)
        self.exported_cleaning_path = fpath
        QMessageBox.information(
            self,
            "Cleaned Workbook Saved",
            f"Saved Original_Data, Cleaned_Data, Change_Log, Needs_Review, and Summary to:\n{fpath}",
        )

    def _export_sanitised(self) -> None:
        fpath, _ = QFileDialog.getSaveFileName(
            self,
            "Export Sanitised Workbook",
            str(self.paths.exports_dir / f"sanitised_{self.sheet_title.strip() or 'sheet'}.xlsx"),
            "Excel Workbook (*.xlsx)",
        )
        if not fpath:
            return
        res = create_sanitised_workbook(
            Path(fpath),
            self.report.headers,
            self.report.original_rows,
            strip_sensitive_columns=self._strip_pii_chk.isChecked(),
        )
        QMessageBox.information(
            self,
            "Sanitised Workbook Created",
            f"Exported {res['row_count']} rows.\nStripped columns: {', '.join(res['stripped_headers']) or 'None'}",
        )

    def _compare_returned_gpt(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(self, "Select Returned Cleaned XLSX", str(self.paths.exports_dir), "Excel (*.xlsx)")
        if not fpath:
            return
        diffs = compare_returned_cleaned_xlsx(
            Path(fpath),
            self.report.headers,
            self.report.original_rows,
            self.existing_asset_tags,
        )
        self._gpt_tbl.setRowCount(len(diffs))
        for r, d in enumerate(diffs):
            for c, v in enumerate([d["source_row"], d["field"], d["original"], d["returned"], d["classification"]]):
                self._gpt_tbl.setItem(r, c, QTableWidgetItem(str(v)))

    def _continue(self) -> None:
        apply_accepted_proposals(self.report)
        self.accept()
