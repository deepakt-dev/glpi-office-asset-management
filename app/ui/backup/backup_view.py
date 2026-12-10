"""Backup & Restore UI view backed by SQLite Online Backup API + SHA256 ZIP verification."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.backup_service import BackupService


class BackupRestoreView(QWidget):
    """Create, verify, and restore local SQLite + attachments backups."""

    def __init__(self, backup_service: BackupService, on_restored: Callable[[], None], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.service = backup_service
        self.on_restored = on_restored
        self._items: list[dict] = []
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        hdr = QHBoxLayout()
        tbox = QVBoxLayout()
        t = QLabel("Backup & Restore")
        t.setProperty("class", "PageTitle")
        sub = QLabel(f"Backup folder: {self.service.paths.backups_dir}")
        sub.setProperty("class", "PageSubtitle")
        tbox.addWidget(t)
        tbox.addWidget(sub)
        hdr.addLayout(tbox, 1)

        create_btn = QPushButton("Create Verified Backup Now")
        create_btn.setProperty("primary", "true")
        create_btn.clicked.connect(self._create_backup)
        verify_btn = QPushButton("Verify Selected Backup")
        verify_btn.clicked.connect(self._verify_selected)
        restore_btn = QPushButton("Restore Selected")
        restore_btn.setProperty("danger", "true")
        restore_btn.clicked.connect(self._restore_selected)
        restore_ext_btn = QPushButton("Restore From File...")
        restore_ext_btn.clicked.connect(self._restore_external)
        hdr.addWidget(create_btn)
        hdr.addWidget(verify_btn)
        hdr.addWidget(restore_btn)
        hdr.addWidget(restore_ext_btn)
        root.addLayout(hdr)

        self.tbl = QTableWidget(0, 4)
        self.tbl.setHorizontalHeaderLabels(["Backup File", "Created / Modified", "Size (bytes)", "Full Path"])
        self.tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        root.addWidget(self.tbl, 1)

    def refresh(self) -> None:
        items = self.service.list_backups()
        self._items = items
        self.tbl.setRowCount(len(items))
        for r, b in enumerate(items):
            for c, v in enumerate([b["filename"], b["modified_at"], b["size_bytes"], b["path"]]):
                self.tbl.setItem(r, c, QTableWidgetItem(str(v)))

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

    def _verify_selected(self) -> None:
        r = self.tbl.currentRow()
        if r < 0 or r >= len(self._items):
            return
        res = self.service.verify_backup(Path(self._items[r]["path"]))
        if res["ok"]:
            QMessageBox.information(self, "Backup Valid", f"Integrity check passed.\nAssets: {res['asset_count']} | Documents: {res['document_count']}")
        else:
            QMessageBox.critical(self, "Verification Failed", res["error"])

    def _do_restore(self, zip_path: Path) -> None:
        ans = QMessageBox.warning(
            self,
            "Confirm Restore",
            f"Restore database and documents from:\n{zip_path.name}?\n\nA safety backup of your current state will be created automatically first.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            res = self.service.restore_backup(zip_path)
            self.refresh()
            self.on_restored()
            QMessageBox.information(
                self,
                "Restore Complete",
                f"Restored {res['restored_assets']} asset(s).\nSafety backup saved at:\n{res['safety_backup']}",
            )
        except Exception as exc:
            QMessageBox.critical(self, "Restore Failed", str(exc))

    def _restore_selected(self) -> None:
        r = self.tbl.currentRow()
        if r < 0 or r >= len(self._items):
            return
        self._do_restore(Path(self._items[r]["path"]))

    def _restore_external(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(self, "Select Backup Archive", str(self.service.paths.backups_dir), "ZIP Archives (*.zip)")
        if fpath:
            self._do_restore(Path(fpath))
