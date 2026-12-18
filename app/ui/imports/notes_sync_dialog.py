"""Preview and confirmation dialog for Notes-Only Excel synchronisation."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QStandardItem, QStandardItemModel
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QGridLayout,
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
from app.database.connection import DatabaseManager
from app.imports.notes_sync import NotesSyncItem, NotesSyncPlan, execute_notes_sync
from app.services.backup_service import BackupError


class NotesSyncDialog(QDialog):
    """Show Excel Notes dry-run inspection summary, unmatched review controls, and safe commit action."""

    def __init__(
        self,
        db: DatabaseManager,
        paths: AppPaths,
        plan: NotesSyncPlan,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.paths = paths
        self.plan = plan
        self.sync_result: dict[str, Any] | None = None
        self._resolution_combos: dict[int, QComboBox] = {}
        self._active_assets_choices: list[tuple[int, str]] = self._load_active_asset_choices()

        self.setWindowTitle(f"Synchronise Excel Notes — {plan.filename}")
        self.resize(1060, 680)
        self._build_ui()

    def _load_active_asset_choices(self) -> list[tuple[int, str]]:
        with self.db.read_conn() as conn:
            rows = conn.execute(
                """
                SELECT id, asset_tag, manufacturer, model, serial_number
                FROM assets
                WHERE is_deleted = 0
                ORDER BY asset_tag COLLATE NOCASE ASC
                """
            ).fetchall()
        choices: list[tuple[int, str]] = []
        for r in rows:
            parts = [str(r["asset_tag"])]
            model_info = " ".join(x for x in [str(r["manufacturer"] or ""), str(r["model"] or "")] if x).strip()
            if model_info:
                parts.append(model_info)
            if r["serial_number"]:
                parts.append(f"SN: {r['serial_number']}")
            choices.append((int(r["id"]), "  |  ".join(parts)))
        return choices

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        hdr = QLabel(f"Excel Notes Synchronisation Preview — {self.plan.filename}")
        hdr.setProperty("class", "PageTitle")
        root.addWidget(hdr)

        sub = QLabel(
            "Notes-Only mode updates only Excel cell Notes and Threaded Comments on existing assets. "
            "Hardware records, statuses, assignments, employees, and existing ordinary remarks are preserved untouched."
        )
        sub.setWordWrap(True)
        sub.setProperty("class", "PageSubtitle")
        root.addWidget(sub)

        # Summary KPI cards
        grid = QGridLayout()
        grid.setSpacing(8)
        cards = [
            ("Total Notes Found", str(self.plan.total_notes_found), ""),
            ("Matched to Assets", str(self.plan.matched_notes), ""),
            ("New Notes to Sync", str(self.plan.new_notes), "#16a34a" if self.plan.new_notes else ""),
            ("Updated Notes", str(self.plan.updated_notes), "#d97706" if self.plan.updated_notes else ""),
            ("Already Synchronised", str(self.plan.already_synced_notes), ""),
            ("Unmatched Notes", str(self.plan.unmatched_notes), "#d97706" if self.plan.unmatched_notes else ""),
            ("Duplicate Notes", str(self.plan.duplicate_notes), ""),
            ("Unsupported Notes", str(self.plan.unsupported_notes), ""),
        ]
        for idx, (label, val, accent) in enumerate(cards):
            card = QFrame()
            card.setProperty("class", "StatCard")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(10, 8, 10, 8)
            cl.setSpacing(2)
            v_lbl = QLabel(val)
            v_lbl.setProperty("class", "StatValue")
            if accent:
                v_lbl.setStyleSheet(f"color: {accent};")
            t_lbl = QLabel(label)
            t_lbl.setProperty("class", "StatLabel")
            cl.addWidget(v_lbl)
            cl.addWidget(t_lbl)
            grid.addWidget(card, idx // 4, idx % 4)
        root.addLayout(grid)

        self._tabs = QTabWidget()

        # Tab 1: Matched / New / Updated / Already Synced / Duplicate Notes
        tab_matched = QWidget()
        mlay = QVBoxLayout(tab_matched)
        fbar = QHBoxLayout()
        fbar.addWidget(QLabel("Filter Status:"))
        self._filter_combo = QComboBox()
        for label, key in [
            ("All Matched Notes", "ALL"),
            ("New Notes to Synchronise", "NEW"),
            ("Updated Notes", "UPDATED"),
            ("Already Synchronised", "ALREADY_SYNCED"),
            ("Duplicate Notes", "DUPLICATE"),
        ]:
            self._filter_combo.addItem(label, key)
        self._filter_combo.currentIndexChanged.connect(lambda _: self._populate_matched_table())
        fbar.addWidget(self._filter_combo)
        fbar.addStretch(1)
        mlay.addLayout(fbar)

        self._matched_tbl = QTableWidget(0, 7)
        self._matched_tbl.setHorizontalHeaderLabels(
            ["Sync Status", "Asset ID", "Asset Details", "Type", "Author", "Source", "Note Text"]
        )
        from app.ui.widgets.table_helpers import configure_asset_id_table
        configure_asset_id_table(self._matched_tbl, id_columns=(1,), min_id_width=235, min_other_width=110, stretch_last=True)
        self._matched_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        mlay.addWidget(self._matched_tbl)
        self._tabs.addTab(tab_matched, f"Matched Notes ({self.plan.matched_notes})")

        # Tab 2: Unmatched Notes Review
        tab_unmatched = QWidget()
        ulay = QVBoxLayout(tab_unmatched)
        u_info = QLabel(
            "Notes below could not be matched automatically to an existing asset without guessing. "
            "Leave as '-- Skip --' or choose the exact Target Asset to include them in this sync."
        )
        u_info.setWordWrap(True)
        u_info.setProperty("class", "PageSubtitle")
        ulay.addWidget(u_info)

        self._unmatched_tbl = QTableWidget(0, 7)
        self._unmatched_tbl.setHorizontalHeaderLabels(
            ["Worksheet", "Cell", "Cell Value", "Author", "Note Text", "Reason", "Target Asset"]
        )
        self._unmatched_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self._unmatched_tbl.horizontalHeader().setStretchLastSection(True)
        self._unmatched_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        ulay.addWidget(self._unmatched_tbl)
        self._tabs.addTab(tab_unmatched, f"Unmatched Notes Review ({self.plan.unmatched_notes})")

        root.addWidget(self._tabs, 1)

        # Bottom action buttons
        btns = QHBoxLayout()
        self._action_hint = QLabel("")
        self._action_hint.setProperty("class", "PageSubtitle")
        btns.addWidget(self._action_hint, 1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.reject)
        self._sync_btn = QPushButton("Confirm && Synchronise Notes")
        self._sync_btn.setProperty("primary", "true")
        self._sync_btn.clicked.connect(self._run_sync)
        btns.addWidget(cancel_btn)
        btns.addWidget(self._sync_btn)
        root.addLayout(btns)

        self._populate_matched_table()
        self._populate_unmatched_table()
        self._update_sync_button()

    def _populate_matched_table(self) -> None:
        fkey = str(self._filter_combo.currentData() or "ALL")
        matched_items: list[NotesSyncItem] = [
            it
            for it in self.plan.items
            if it.sync_status != "UNMATCHED" and (fkey == "ALL" or it.sync_status == fkey)
        ]
        self._matched_tbl.setRowCount(len(matched_items))
        status_labels = {
            "NEW": "New",
            "UPDATED": "Updated",
            "ALREADY_SYNCED": "Already Synced",
            "DUPLICATE": "Duplicate",
        }
        type_labels = {
            "cell_comment": "Excel Note",
            "threaded_comment": "Threaded Comment",
        }
        for row_idx, it in enumerate(matched_items):
            note_disp = it.note_text if it.sync_status != "UPDATED" else f"[Updated] {it.note_text}"
            vals = [
                status_labels.get(it.sync_status, it.sync_status),
                it.matched_asset_tag,
                it.matched_asset_label or "-",
                type_labels.get(it.note_type, it.note_type),
                it.note_author or "-",
                f"{it.source_sheet}!{it.source_cell}",
                note_disp,
            ]
            for col_idx, val in enumerate(vals):
                cell_item = QTableWidgetItem(str(val))
                if col_idx == 6 and it.sync_status == "UPDATED" and it.existing_note_text:
                    cell_item.setToolTip(f"Previous text:\n{it.existing_note_text}\n\nNew text:\n{it.note_text}")
                else:
                    cell_item.setToolTip(str(val))
                self._matched_tbl.setItem(row_idx, col_idx, cell_item)
        from app.ui.widgets.table_helpers import resize_asset_id_columns
        resize_asset_id_columns(self._matched_tbl, id_columns=(1,), min_id_width=235, min_other_width=105)

    def _populate_unmatched_table(self) -> None:
        unmatched_items = [it for it in self.plan.items if it.sync_status == "UNMATCHED"]
        self._unmatched_tbl.setRowCount(len(unmatched_items))
        self._resolution_combos.clear()
        if not unmatched_items:
            return

        model = QStandardItemModel(self)
        skip_item = QStandardItem("-- Skip (Leave Unmatched) --")
        skip_item.setData(None, Qt.ItemDataRole.UserRole)
        model.appendRow(skip_item)
        for aid, lbl in self._active_assets_choices:
            it_row = QStandardItem(lbl)
            it_row.setData(aid, Qt.ItemDataRole.UserRole)
            model.appendRow(it_row)
        self._shared_asset_model = model

        for row_idx, it in enumerate(unmatched_items):
            vals = [
                it.source_sheet,
                it.source_cell,
                it.cell_value or "-",
                it.note_author or "-",
                it.note_text,
                it.reason,
            ]
            for col_idx, val in enumerate(vals):
                item_w = QTableWidgetItem(str(val))
                item_w.setToolTip(str(val))
                self._unmatched_tbl.setItem(row_idx, col_idx, item_w)

            combo = QComboBox()
            combo.setModel(model)
            combo.setEditable(True)
            combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            combo.setCurrentIndex(0)
            comp = combo.completer()
            if comp is not None:
                comp.setFilterMode(Qt.MatchFlag.MatchContains)
                comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
            combo.currentIndexChanged.connect(self._update_sync_button)
            self._unmatched_tbl.setCellWidget(row_idx, 6, combo)
            self._resolution_combos[it.note_id] = combo

    def _collect_resolutions(self) -> dict[int, int]:
        out: dict[int, int] = {}
        for note_id, combo in self._resolution_combos.items():
            idx = combo.currentIndex()
            aid = combo.itemData(idx) if idx >= 0 else None
            if isinstance(aid, int) and aid > 0:
                out[note_id] = aid
        return out

    def _update_sync_button(self) -> None:
        resolved = len(self._collect_resolutions())
        total_write = self.plan.new_notes + self.plan.updated_notes + resolved
        self._sync_btn.setEnabled(total_write > 0)
        if total_write == 0:
            self._action_hint.setText(
                "No new or updated notes to synchronise (all matched notes are already up to date)."
            )
        else:
            self._action_hint.setText(
                f"Ready to synchronise {total_write} note(s) "
                f"(New: {self.plan.new_notes}, Updated: {self.plan.updated_notes}, "
                f"Resolved Unmatched: {resolved}). Automatic verified backup runs first."
            )

    def _run_sync(self) -> None:
        resolutions = self._collect_resolutions()
        try:
            self.sync_result = execute_notes_sync(
                self.db,
                self.paths,
                self.plan,
                unmatched_resolutions=resolutions,
                create_auto_backup=True,
                retain_source_copy=False,
            )
        except BackupError as exc:
            QMessageBox.critical(self, "Safety Backup Failed", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "Notes Synchronisation Failed", str(exc))
            return
        self.accept()
