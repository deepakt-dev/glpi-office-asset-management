"""Import History batch & row-level audit browser."""

from __future__ import annotations

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from pathlib import Path

from app.database.repositories.import_repo import ImportRepository


class ImportHistoryView(QWidget):
    """Display past import batches and row-level outcomes."""

    def __init__(self, import_repo: ImportRepository, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.import_repo = import_repo
        self._batches: list[dict] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        t = QLabel("Import History")
        t.setProperty("class", "PageTitle")
        hdr.addWidget(t, 1)
        open_err_btn = QPushButton("Open Error Report")
        open_err_btn.clicked.connect(self._open_error_report)
        ref_btn = QPushButton("Refresh")
        ref_btn.clicked.connect(self.refresh)
        hdr.addWidget(open_err_btn)
        hdr.addWidget(ref_btn)
        root.addLayout(hdr)

        splitter = QSplitter(Qt.Orientation.Vertical)
        self.batch_tbl = QTableWidget(0, 9)
        self.batch_tbl.setHorizontalHeaderLabels(["Batch ID", "Date", "Filename", "Worksheet", "Profile", "Total", "Imported", "Skipped/Failed", "Status"])
        self.batch_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.batch_tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.batch_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.batch_tbl.itemSelectionChanged.connect(self._load_rows)
        splitter.addWidget(self.batch_tbl)

        self.rows_tbl = QTableWidget(0, 6)
        self.rows_tbl.setHorizontalHeaderLabels(["Source Row", "Asset ID", "Serial", "Action", "Status", "Message"])
        self.rows_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.rows_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        splitter.addWidget(self.rows_tbl)
        splitter.setSizes([280, 300])
        root.addWidget(splitter, 1)

    def refresh(self) -> None:
        batches = self.import_repo.list_batches()
        self._batches = batches
        self.batch_tbl.setRowCount(len(batches))
        for r, b in enumerate(batches):
            vals = [
                b["id"], b["imported_at"], b["original_filename"], b["worksheet_name"],
                b["profile_name"], b["total_rows"], b["imported_rows"],
                f"{b['skipped_rows']} / {b['failed_rows']}", b["status"],
            ]
            for c, v in enumerate(vals):
                self.batch_tbl.setItem(r, c, QTableWidgetItem(str(v or "")))
        self.rows_tbl.setRowCount(0)

    def _load_rows(self) -> None:
        r = self.batch_tbl.currentRow()
        if r < 0 or r >= len(self._batches):
            self.rows_tbl.setRowCount(0)
            return
        rows = self.import_repo.list_batch_rows(int(self._batches[r]["id"]))
        self.rows_tbl.setRowCount(len(rows))
        for ri, row in enumerate(rows):
            for c, v in enumerate([row["source_row_number"], row["asset_tag"], row["serial_number"], row["action_taken"], row["status"], row["message"]]):
                self.rows_tbl.setItem(ri, c, QTableWidgetItem(str(v or "")))

    def _open_error_report(self) -> None:
        r = self.batch_tbl.currentRow()
        if r < 0 or r >= len(self._batches):
            return
        p = self._batches[r].get("error_report_path") or ""
        if p and Path(p).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(p))
        else:
            QMessageBox.information(self, "No Report", "No error report was recorded for this batch.")
