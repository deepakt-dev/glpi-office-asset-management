"""13-stage Excel / CSV Import Wizard UI backed by workbook_analyser, column_mapper, validator, cleaner, duplicate_detector, and TransactionalImporter."""

from __future__ import annotations

import gc
import json
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.core.paths import AppPaths
from app.database.connection import DatabaseManager
from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.import_repo import ImportRepository
from app.database.repositories.settings_repo import SettingsRepository
from app.imports.cleaner import CleaningReport, analyse_and_propose_cleaning
from app.imports.column_mapper import (
    TARGET_FIELDS,
    apply_profile_mapping,
    compute_header_fingerprint,
    guess_category_from_sheet,
    guess_column_mapping,
    match_profile,
)
from app.imports.duplicate_detector import detect_duplicates
from app.imports.importer import TransactionalImporter
from app.imports.notes_sync import (
    NotesSyncPlan,
    NotesSyncUnsupportedFileError,
    analyse_notes_sync,
)
from app.imports.user_detail_parser import expand_user_detail_sheet, is_wide_allocation_sheet
from app.imports.validator import ValidatedImportRow, export_validation_errors, validate_mapped_rows
from app.imports.workbook_pipeline import (
    WorkbookPipelinePlan,
    analyse_workbook_pipeline,
    execute_workbook_pipeline,
)
from app.models.entities import compute_completeness_status
from app.ui.imports.notes_sync_dialog import NotesSyncDialog
from app.ui.widgets.remark_indicator import get_status_remark_indicator, make_status_remark_dot_icon
from app.imports.workbook_analyser import (
    EncryptedWorkbookError,
    InvalidWorkbookPasswordError,
    SheetMetadata,
    WorkbookAnalysis,
    analyse_file,
    extract_sheet_table,
)
from app.ui.imports.cleaning_review_dialog import CleaningReviewDialog


class ImportWizardView(QWidget):
    """Complete interactive Excel/CSV import wizard."""

    def __init__(
        self,
        db: DatabaseManager,
        paths: AppPaths,
        on_import_completed: Callable[[], None] | None = None,
        on_view_previous_import: Callable[[int], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.db = db
        self.paths = paths
        self.on_import_completed = on_import_completed
        self.on_view_previous_import = on_view_previous_import
        self.assets_repo = AssetRepository(db)
        self.import_repo = ImportRepository(db)
        self.settings_repo = SettingsRepository(db)
        self.importer = TransactionalImporter(db, paths)

        self._analysis: WorkbookAnalysis | None = None
        self._current_sheet: SheetMetadata | None = None
        self._headers: list[str] = []
        self._data_rows: list[tuple[int, list[str]]] = []
        self._mapping_combos: list[QComboBox] = []
        self._validated_rows: list[ValidatedImportRow] = []
        self._last_cleaning_path = ""
        self._active_profile_id: int | None = None
        self._active_profile_name = ""

        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(10)

        t = QLabel("Import Excel / CSV Inventory")
        t.setProperty("class", "PageTitle")
        sub = QLabel("Safe offline workbook analysis, reusable profiles, local data cleaning, duplicate detection & transactional import")
        sub.setProperty("class", "PageSubtitle")
        root.addWidget(t)
        root.addWidget(sub)

        # Stage 1: Import Mode + Prominent Upload Inventory button
        fbar = QHBoxLayout()
        fbar.addWidget(QLabel("Import Mode:"))
        self.mode_combo = QComboBox()
        self.mode_combo.addItem("Monthly Update (Compare & Update)", "Monthly Update")
        self.mode_combo.addItem("Full Import (Complete Workbook)", "Full Import")
        self.mode_combo.currentIndexChanged.connect(self._on_mode_changed)
        fbar.addWidget(self.mode_combo)

        self._snapshot_chk = QCheckBox("Complete Snapshot (flag missing)")
        self._snapshot_chk.setToolTip("When checked in Monthly Update mode, assets absent from this file are flagged for review only (never deleted).")
        fbar.addWidget(self._snapshot_chk)

        self.file_edit = QLineEdit()
        self.file_edit.setReadOnly(True)
        self.file_edit.setPlaceholderText("Select a .xlsx or .csv file (.xlsm macros are blocked)...")
        browse_btn = QPushButton("Upload Inventory...")
        browse_btn.setProperty("primary", "true")
        browse_btn.clicked.connect(self._browse_file)
        self._remove_btn = QPushButton("Remove File")
        self._remove_btn.setToolTip("Clear the pending file, preview, and temporary workbook data without modifying the database.")
        self._remove_btn.setEnabled(False)
        self._remove_btn.clicked.connect(self.clear_pending_upload)
        self._sync_notes_btn = QPushButton("Sync Excel Notes...")
        self._sync_notes_btn.setToolTip(
            "Synchronise Excel cell Notes and Threaded Comments into existing assets without reimporting inventory."
        )
        self._sync_notes_btn.clicked.connect(self._sync_excel_notes)
        fbar.addWidget(self.file_edit, 1)
        fbar.addWidget(browse_btn)
        fbar.addWidget(self._remove_btn)
        fbar.addWidget(self._sync_notes_btn)
        root.addLayout(fbar)

        self._warn_lbl = QLabel("")
        self._warn_lbl.setWordWrap(True)
        self._warn_lbl.setStyleSheet("color: #b45309; font-weight: 600;")
        root.addWidget(self._warn_lbl)

        # Stage 2-6: Sheet, Header row, Category, Profile, Date rule
        cbar = QHBoxLayout()
        cbar.addWidget(QLabel("Worksheet:"))
        self.sheet_combo = QComboBox()
        self.sheet_combo.currentIndexChanged.connect(self._on_sheet_changed)
        cbar.addWidget(self.sheet_combo, 1)

        cbar.addWidget(QLabel("Header Row:"))
        self.hdr_spin = QSpinBox()
        self.hdr_spin.setRange(1, 20)
        self.hdr_spin.valueChanged.connect(self._reload_sheet_table)
        cbar.addWidget(self.hdr_spin)

        cbar.addWidget(QLabel("Category:"))
        self.cat_combo = QComboBox()
        self.cat_combo.currentIndexChanged.connect(self._on_category_changed)
        cbar.addWidget(self.cat_combo, 1)

        cbar.addWidget(QLabel("Subcategory:"))
        self.subcat_combo = QComboBox()
        cbar.addWidget(self.subcat_combo)

        cbar.addWidget(QLabel("Dates:"))
        self.date_rule_combo = QComboBox()
        self.date_rule_combo.addItems(["AUTO", "DMY", "MDY"])
        cbar.addWidget(self.date_rule_combo)
        root.addLayout(cbar)

        # Profiles bar
        pbar = QHBoxLayout()
        pbar.addWidget(QLabel("Saved Profile:"))
        self.profile_combo = QComboBox()
        pbar.addWidget(self.profile_combo, 1)
        apply_prof_btn = QPushButton("Apply Selected Profile")
        apply_prof_btn.clicked.connect(self._apply_selected_profile)
        save_prof_btn = QPushButton("Save Current Mapping as Profile")
        save_prof_btn.clicked.connect(self._save_profile)
        clean_btn = QPushButton("Local Data Cleaning Review...")
        clean_btn.clicked.connect(self._open_cleaning_review)
        val_btn = QPushButton("Validate && Detect Duplicates")
        val_btn.clicked.connect(self._validate_and_preview)
        self._auto_import_btn = QPushButton("Confirm && Import Safe Records")
        self._auto_import_btn.setProperty("primary", "true")
        self._auto_import_btn.setEnabled(False)
        self._auto_import_btn.clicked.connect(self._execute_whole_workbook_import)
        pbar.addWidget(apply_prof_btn)
        pbar.addWidget(save_prof_btn)
        pbar.addWidget(clean_btn)
        pbar.addWidget(val_btn)
        pbar.addWidget(self._auto_import_btn)
        root.addLayout(pbar)

        # Tabs: Data Preview | Column Mapping | Validation & Import Summary
        self._tabs = QTabWidget()

        # Preview Tab
        tab_prev = QWidget()
        pl = QVBoxLayout(tab_prev)
        self._prev_tbl = QTableWidget(0, 0)
        from app.ui.widgets.table_helpers import configure_asset_id_table, install_asset_id_copy_menu
        configure_asset_id_table(self._prev_tbl, id_columns=(0,), min_id_width=235, min_other_width=115)
        self._prev_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        pl.addWidget(self._prev_tbl)

        # Mapping Tab
        tab_map = QWidget()
        ml = QVBoxLayout(tab_map)
        self._map_tbl = QTableWidget(0, 3)
        self._map_tbl.setHorizontalHeaderLabels(["Spreadsheet Column", "Sample Data (First 2 Rows)", "Map to Independent Asset Manager Field"])
        self._map_tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self._map_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        ml.addWidget(self._map_tbl)

        # Validation & Confirmation Tab
        tab_val = QWidget()
        vl = QVBoxLayout(tab_val)
        v_top = QHBoxLayout()
        self._summary_lbl = QLabel("Run 'Validate & Detect Duplicates' to review ready and flagged rows before importing.")
        self._summary_lbl.setStyleSheet("font-weight: 700;")
        v_top.addWidget(self._summary_lbl, 1)
        self._val_filter_combo = QComboBox()
        for f_lbl in [
            "All Rows",
            "Ready to Import",
            "Needs Review",
            "Duplicate Suspected",
            "Already Exists",
            "Rejected",
        ]:
            self._val_filter_combo.addItem(f_lbl, f_lbl)
        self._val_filter_combo.currentIndexChanged.connect(lambda _: self._render_validation_table())
        v_top.addWidget(QLabel("Filter:"))
        v_top.addWidget(self._val_filter_combo)
        vl.addLayout(v_top)

        self._val_tbl = QTableWidget(0, 14)
        self._val_tbl.setHorizontalHeaderLabels([
            "Row", "Asset ID", "Device Category", "Manufacturer", "Model", "Serial Number",
            "Employee", "Department", "Location", "Review Status", "Import Status",
            "Conflict Action", "Remarks", "Warnings / Errors",
        ])
        from app.ui.widgets.table_helpers import configure_asset_id_table, install_asset_id_copy_menu
        configure_asset_id_table(self._val_tbl, id_columns=(1,), min_id_width=235, min_other_width=110, stretch_last=True)
        install_asset_id_copy_menu(self._val_tbl, id_column=1)
        self._val_tbl.setEditTriggers(QTableWidget.EditTrigger.DoubleClicked | QTableWidget.EditTrigger.EditKeyPressed)
        self._val_tbl.itemChanged.connect(self._on_val_item_changed)
        vl.addWidget(self._val_tbl, 1)

        imp_bar = QHBoxLayout()
        self._retain_chk = QCheckBox("Retain local copy of source file in AppData import_copies")
        self._retain_chk.setChecked(False)
        imp_bar.addWidget(self._retain_chk)
        imp_bar.addStretch(1)
        err_btn = QPushButton("Export Row-Level Error Report (CSV)")
        err_btn.clicked.connect(self._export_errors)
        self._confirm_btn = QPushButton("Confirm && Execute Transactional Import")
        self._confirm_btn.setProperty("primary", "true")
        self._confirm_btn.setEnabled(False)
        self._confirm_btn.clicked.connect(self._execute_import)
        imp_bar.addWidget(err_btn)
        imp_bar.addWidget(self._confirm_btn)
        vl.addLayout(imp_bar)

        self._tabs.addTab(tab_map, "1. Column Mapping")
        self._tabs.addTab(tab_prev, "2. Data Preview")
        self._tabs.addTab(tab_val, "3. Validation, Duplicates && Confirm Import")
        root.addWidget(self._tabs, 1)

        self.refresh_reference_lists()

    def refresh_reference_lists(self) -> None:
        self.cat_combo.blockSignals(True)
        self.cat_combo.clear()
        self.cat_combo.addItem("-- Select Category --", "")
        for c in self.assets_repo.list_categories():
            self.cat_combo.addItem(c["name"], c["slug"])
        self.cat_combo.blockSignals(False)

        self.profile_combo.clear()
        self.profile_combo.addItem("-- Auto / Custom Mapping --", None)
        for p in self.import_repo.list_profiles():
            self.profile_combo.addItem(p["name"], p)

    def _on_category_changed(self) -> None:
        slug = self.cat_combo.currentData() or ""
        self.subcat_combo.clear()
        self.subcat_combo.addItem("-- None / From Column --", "")
        if slug:
            for sc in self.assets_repo.list_subcategories(category_slug=slug):
                self.subcat_combo.addItem(sc["name"], sc["name"])

    def _browse_file(self) -> None:
        fpath, _ = QFileDialog.getOpenFileName(
            self,
            "Select Inventory Workbook or CSV",
            "",
            "Supported Spreadsheets (*.xlsx *.csv);;All Files (*)",
        )
        if not fpath:
            return
        self.load_workbook(Path(fpath))

    def _on_mode_changed(self) -> None:
        is_monthly = (self.mode_combo.currentData() == "Monthly Update")
        self._snapshot_chk.setVisible(is_monthly)
        if self._analysis is not None:
            self._recompute_workbook_plan()

    def clear_pending_upload(self) -> None:
        """
        Safely remove a pending upload before commit: clear selected file, previews,
        validation rows, temporary workbook data, and decrypted references without touching SQLite.
        """
        self._analysis = None
        self._workbook_plan = None
        self._current_sheet = None
        self._headers = []
        self._data_rows = []
        self._validated_rows = []
        self._mapping_combos.clear()
        self._active_profile_id = None
        self._active_profile_name = ""
        self._last_cleaning_path = ""

        self.file_edit.clear()
        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        self.sheet_combo.blockSignals(False)
        self._prev_tbl.setRowCount(0)
        self._prev_tbl.setColumnCount(0)
        self._map_tbl.setRowCount(0)
        self._val_tbl.setRowCount(0)
        self._warn_lbl.setText("")
        self._summary_lbl.setText("Run 'Validate & Detect Duplicates' to review ready, incomplete, and flagged rows before importing.")
        self._confirm_btn.setEnabled(False)
        self._auto_import_btn.setEnabled(False)
        self._remove_btn.setEnabled(False)
        gc.collect()

    def _confirm_duplicate_upload(self, matches: dict[str, Any], filename: str) -> str:
        """
        Warn user when an uploaded file matches a previously imported SHA-256 or normalized content fingerprint.
        Returns 'continue' | 'cancel' | 'view:<batch_id>'.
        """
        exact = matches.get("exact_matches") or []
        content = matches.get("content_matches") or []
        prev = exact[0] if exact else content[0]
        is_exact = bool(exact)

        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Duplicate Upload Detected" if is_exact else "Similar Workbook Content Detected")

        prev_status = str(prev.get("status") or "")
        undone_note = ""
        if prev_status in ("Undone", "Partially Undone"):
            undone_note = f"\nNote: Previous import was {prev_status} ({prev.get('undone_at') or ''}). Re-importing requires explicit confirmation."

        kind_txt = (
            "An identical file (exact SHA-256 fingerprint match, including renamed copies) was already uploaded:"
            if is_exact
            else "A file with identical normalized sheet content (different file metadata/formatting) was previously imported:"
        )
        box.setText(
            f"{kind_txt}\n\n"
            f"• Uploaded File: {filename}\n"
            f"• Previous Filename: {prev.get('original_filename', '')}\n"
            f"• Previous Import Date & Time: {prev.get('imported_at', '')}\n"
            f"• Previous Import Mode: {prev.get('import_mode') or 'Full Import'}\n"
            f"• Previous Status: {prev_status}"
            f"{undone_note}"
        )
        btn_view = box.addButton("View Previous Import", QMessageBox.ButtonRole.ActionRole)
        btn_cancel = box.addButton("Cancel Upload", QMessageBox.ButtonRole.RejectRole)
        btn_continue = box.addButton("Continue Intentionally", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(btn_cancel)
        box.exec()

        clicked = box.clickedButton()
        if clicked is btn_view:
            return f"view:{int(prev['id'])}"
        if clicked is btn_continue:
            return "continue"
        return "cancel"

    def load_workbook(
        self, path: Path, password: str | None = None, *, skip_duplicate_prompt: bool = False
    ) -> None:
        pwd = password
        analysis: WorkbookAnalysis | None = None
        while True:
            try:
                analysis = analyse_file(path, password=pwd)
                break
            except EncryptedWorkbookError:
                entered, ok = QInputDialog.getText(
                    self,
                    "Encrypted Excel Workbook",
                    f"'{path.name}' is password-protected.\nEnter the file-opening password (never saved):",
                    QLineEdit.EchoMode.Password,
                )
                if not ok:
                    return
                pwd = entered
            except InvalidWorkbookPasswordError as exc:
                QMessageBox.warning(self, "Incorrect Password", str(exc))
                entered, ok = QInputDialog.getText(
                    self,
                    "Retry Workbook Password",
                    f"Incorrect password for '{path.name}'.\nPlease re-enter password:",
                    QLineEdit.EchoMode.Password,
                )
                if not ok:
                    return
                pwd = entered
            except Exception as exc:
                QMessageBox.critical(self, "File Validation Error", str(exc))
                return

        assert analysis is not None
        pwd = None  # Never keep workbook password in memory beyond analysis

        if not skip_duplicate_prompt:
            matches = self.import_repo.find_previous_uploads(
                analysis.file_sha256, analysis.content_fingerprint
            )
            if matches["exact_matches"] or matches["content_matches"]:
                choice = self._confirm_duplicate_upload(matches, path.name)
                if choice == "cancel":
                    analysis = None
                    self.clear_pending_upload()
                    return
                if choice.startswith("view:"):
                    bid = int(choice.split(":", 1)[1])
                    analysis = None
                    self.clear_pending_upload()
                    if self.on_view_previous_import:
                        self.on_view_previous_import(bid)
                    return

        self._analysis = analysis
        self.file_edit.setText(str(path))
        self._validated_rows.clear()
        self._confirm_btn.setEnabled(False)
        self._remove_btn.setEnabled(True)

        self.sheet_combo.blockSignals(True)
        self.sheet_combo.clear()
        for s in analysis.sheets:
            self.sheet_combo.addItem(f"{s.name} ({s.total_non_empty_rows} rows)", s)
        self.sheet_combo.blockSignals(False)
        if analysis.sheets:
            self._on_sheet_changed()

        self._recompute_workbook_plan()

    def _known_category_maps(self) -> tuple[dict[str, str], dict[str, list[tuple[str, str]]]]:
        cats = self.assets_repo.list_categories(active_only=True)
        known_cats: dict[str, str] = {}
        for c in cats:
            known_cats[c["slug"].lower()] = c["slug"]
            known_cats[c["name"].lower()] = c["slug"]
        known_subs: dict[str, list[tuple[str, str]]] = {}
        for sc in self.assets_repo.list_subcategories(active_only=True):
            pair = (str(sc["category_slug"]), str(sc["name"]))
            known_subs.setdefault(str(sc["name"]).strip().lower(), []).append(pair)
            known_subs.setdefault(str(sc["slug"]).strip().lower(), []).append(pair)
        return known_cats, known_subs

    def _recompute_workbook_plan(self) -> None:
        if not self._analysis:
            return
        known_cats, known_subs = self._known_category_maps()
        existing_tags, existing_serials = self.assets_repo.get_existing_keys()
        existing_by_tag = {
            str(a["asset_tag"]).strip().upper(): a
            for a in self.assets_repo.list_assets()
            if a.get("asset_tag")
        }
        mode = self.mode_combo.currentData() or "Full Import"
        plan = analyse_workbook_pipeline(
            self._analysis,
            known_categories=known_cats,
            known_subcategories=known_subs,
            existing_tags=existing_tags,
            existing_serials=existing_serials,
            existing_assets_by_tag=existing_by_tag,
            import_mode=mode,
            is_complete_snapshot=(mode == "Monthly Update" and self._snapshot_chk.isChecked()),
            date_rule=self.date_rule_combo.currentText(),
        )
        self._workbook_plan: WorkbookPipelinePlan | None = plan
        self._auto_import_btn.setEnabled(
            plan.total_physical_importable > 0
            or plan.total_assignments_matched > 0
            or plan.total_notes_to_sync > 0
        )
        snap_msg = (
            f" • Missing from snapshot: {len(plan.missing_from_snapshot_tags)}"
            if plan.missing_from_snapshot_tags
            else ""
        )
        self._warn_lbl.setText(
            f"[{mode}] Auto-Analysed {len(self._analysis.sheets)} sheet(s): "
            f"New: {plan.total_new_assets} • Updated: {plan.total_updated_assets} • "
            f"Notes/Comments: {plan.total_notes_to_sync} • "
            f"Uncategorized: {plan.total_uncategorized} • "
            f"Employees: {plan.unique_employees} • Matched Assign: {plan.total_assignments_matched} • "
            f"Unmatched Refs: {plan.total_assignments_unmatched} • Dups Skipped: {plan.total_duplicates_skipped} • "
            f"Rejected: {plan.total_rejected_rows}{snap_msg}"
        )

    def _on_sheet_changed(self) -> None:
        s: SheetMetadata | None = self.sheet_combo.currentData()
        if not s:
            return
        self._current_sheet = s
        self.hdr_spin.blockSignals(True)
        self.hdr_spin.setValue(s.suggested_header_row)
        self.hdr_spin.blockSignals(False)
        self._warn_lbl.setText(s.warning)
        self._reload_sheet_table()

    def _reload_sheet_table(self) -> None:
        if not self._current_sheet:
            return
        headers, rows = extract_sheet_table(self._current_sheet, header_row=self.hdr_spin.value())
        if is_wide_allocation_sheet(self._current_sheet.name, headers):
            headers, rows, ustats = expand_user_detail_sheet(headers, rows)
            self._warn_lbl.setText(
                f"Wide allocation sheet detected: expanded {ustats['expanded_devices']} assigned device(s) "
                f"from {ustats['source_rows']} row(s); skipped {ustats['rows_without_devices']} row(s) with no device IDs."
            )
        self._headers = headers
        self._data_rows = rows
        self._last_cleaning_path = ""

        # Check saved profile match first
        profiles = self.import_repo.list_profiles()
        matched = match_profile(profiles, self._current_sheet.name, headers)
        if matched and not self._current_sheet.is_mixed_assignment_sheet:
            self._active_profile_id = int(matched["id"])
            self._active_profile_name = matched["name"]
            idx = self.cat_combo.findData(matched["category_slug"])
            if idx >= 0:
                self.cat_combo.setCurrentIndex(idx)
            if matched["subcategory_name"]:
                sidx = self.subcat_combo.findData(matched["subcategory_name"])
                if sidx >= 0:
                    self.subcat_combo.setCurrentIndex(sidx)
            mapping = apply_profile_mapping(matched, headers)
        else:
            self._active_profile_id = None
            self._active_profile_name = ""
            cat_slug, sub_name = ("", "") if self._current_sheet.is_mixed_assignment_sheet else guess_category_from_sheet(self._current_sheet.name)
            idx = self.cat_combo.findData(cat_slug)
            self.cat_combo.setCurrentIndex(idx if idx >= 0 else 0)
            if sub_name:
                sidx = self.subcat_combo.findData(sub_name)
                if sidx >= 0:
                    self.subcat_combo.setCurrentIndex(sidx)
            mapping = guess_column_mapping(headers, self._current_sheet.name)

        self._render_mapping_and_preview(headers, rows, mapping)

    def _render_mapping_and_preview(self, headers: list[str], rows: list[tuple[int, list[str]]], mapping: dict[int, str]) -> None:
        self._mapping_combos.clear()
        self._map_tbl.setRowCount(len(headers))
        for idx, h in enumerate(headers):
            self._map_tbl.setItem(idx, 0, QTableWidgetItem(h or f"(Column {idx + 1})"))
            samples = " · ".join(r[1][idx] for r in rows[:2] if idx < len(r[1]) and r[1][idx])
            self._map_tbl.setItem(idx, 1, QTableWidgetItem(samples[:120]))
            cb = QComboBox()
            for fk, flbl in TARGET_FIELDS:
                cb.addItem(flbl, fk)
            sel = cb.findData(mapping.get(idx, ""))
            cb.setCurrentIndex(sel if sel >= 0 else 0)
            self._map_tbl.setCellWidget(idx, 2, cb)
            self._mapping_combos.append(cb)

        preview_rows = rows[:40]
        self._prev_tbl.setColumnCount(len(headers))
        self._prev_tbl.setHorizontalHeaderLabels([h or f"C{i+1}" for i, h in enumerate(headers)])
        self._prev_tbl.setRowCount(len(preview_rows))
        for r, (_, cells) in enumerate(preview_rows):
            for c, val in enumerate(cells):
                self._prev_tbl.setItem(r, c, QTableWidgetItem(val))
        from app.ui.widgets.table_helpers import resize_asset_id_columns
        id_prev_cols = tuple(i for i, h in enumerate(headers) if "id" in (h or "").lower() or "asset" in (h or "").lower())
        resize_asset_id_columns(self._prev_tbl, id_columns=id_prev_cols or (0,), min_id_width=235, min_other_width=110)

    def _current_mapping(self) -> dict[int, str]:
        return {i: (cb.currentData() or "") for i, cb in enumerate(self._mapping_combos)}

    def _apply_selected_profile(self) -> None:
        prof = self.profile_combo.currentData()
        if not prof or not self._headers:
            return
        self._active_profile_id = int(prof["id"])
        self._active_profile_name = prof["name"]
        idx = self.cat_combo.findData(prof["category_slug"])
        if idx >= 0:
            self.cat_combo.setCurrentIndex(idx)
        mapping = apply_profile_mapping(prof, self._headers)
        self._render_mapping_and_preview(self._headers, self._data_rows, mapping)

    def _save_profile(self) -> None:
        if not self._headers:
            return
        name, ok = QInputDialog.getText(self, "Save Import Profile", "Profile name:")
        if not ok or not name.strip():
            return
        col_map = {
            self._headers[i]: fld
            for i, fld in self._current_mapping().items()
            if fld and i < len(self._headers) and self._headers[i]
        }
        pid = self.import_repo.save_profile(
            name=name.strip(),
            worksheet_name=self._current_sheet.name if self._current_sheet else "",
            header_row=self.hdr_spin.value(),
            category_slug=self.cat_combo.currentData() or "",
            subcategory_name=self.subcat_combo.currentData() or "",
            column_mapping=col_map,
            date_format_rule=self.date_rule_combo.currentText(),
            header_fingerprint=compute_header_fingerprint(self._headers),
        )
        self._active_profile_id = pid
        self._active_profile_name = name.strip()
        self.refresh_reference_lists()
        QMessageBox.information(self, "Profile Saved", f"Import profile '{name.strip()}' saved for reuse.")

    def _open_cleaning_review(self) -> None:
        if not self._data_rows:
            QMessageBox.information(self, "No Data", "Load a workbook first.")
            return
        rep: CleaningReport = analyse_and_propose_cleaning(
            self._headers,
            self._data_rows,
            self._current_mapping(),
            date_rule=self.date_rule_combo.currentText(),
        )
        existing_tags, _ = self.assets_repo.get_existing_keys()
        dlg = CleaningReviewDialog(
            rep,
            self._current_sheet.name if self._current_sheet else "Sheet",
            self.paths,
            existing_tags,
            parent=self,
        )
        if dlg.exec():
            self._data_rows = rep.cleaned_rows
            self._last_cleaning_path = dlg.exported_cleaning_path
            self._render_mapping_and_preview(self._headers, self._data_rows, self._current_mapping())
            QMessageBox.information(self, "Cleaning Applied", "Accepted cleaning updates are now loaded for validation.")

    def _validate_and_preview(self) -> None:
        if not self._analysis or not self._data_rows:
            QMessageBox.warning(self, "No File", "Please select a workbook and worksheet first.")
            return
        known_cats, known_subs = self._known_category_maps()

        validated = validate_mapped_rows(
            headers=self._headers,
            rows=self._data_rows,
            mapping=self._current_mapping(),
            default_category_slug=self.cat_combo.currentData() or "",
            default_subcategory_name=self.subcat_combo.currentData() or "",
            known_categories=known_cats,
            known_subcategories=known_subs,
            date_rule=self.date_rule_combo.currentText(),
            sheet_name=self._current_sheet.name if self._current_sheet else "",
            cell_styles=self._current_sheet.cell_styles if self._current_sheet else None,
            cell_notes_map=self._current_sheet.cell_notes_map if self._current_sheet else None,
        )
        existing_tags, existing_serials = self.assets_repo.get_existing_keys()
        existing_tag_serials = {
            str(a["asset_tag"]).strip().upper(): str(a["serial_number"] or "").strip().upper()
            for a in self.assets_repo.list_assets()
            if a.get("asset_tag")
        }
        detect_duplicates(validated, existing_tags, existing_serials, existing_tag_serials=existing_tag_serials)
        self._validated_rows = validated

        self._update_validation_summary()
        self._render_validation_table()
        self._tabs.setCurrentIndex(2)

    def _update_validation_summary(self) -> None:
        total = len(self._validated_rows)
        importable = sum(1 for r in self._validated_rows if r.is_valid and r.duplicate_action != "SKIP")
        rev_cnt = sum(1 for r in self._validated_rows if r.import_status == "Needs Review")
        dup_cnt = sum(1 for r in self._validated_rows if r.import_status in ("Duplicate Suspected", "Already Exists"))
        rej_cnt = sum(1 for r in self._validated_rows if not r.is_valid)
        self._summary_lbl.setText(
            f"Total: {total}  |  Will Import: {importable} (Needs Review: {rev_cnt})  |  "
            f"Conflicts/Existing: {dup_cnt}  |  Rejected: {rej_cnt}"
        )
        self._confirm_btn.setEnabled(importable > 0)

    def _render_validation_table(self) -> None:
        filt = self._val_filter_combo.currentData() or "All Rows"
        visible = [
            r for r in self._validated_rows
            if filt == "All Rows" or r.import_status == filt
        ]
        cats = self.assets_repo.list_categories(active_only=True)
        self._val_tbl.blockSignals(True)
        self._val_tbl.setRowCount(len(visible))
        editable_cols = {1, 3, 4, 5, 6, 7, 8}
        for row_idx, r in enumerate(visible):
            vals = {
                0: str(r.source_row_number),
                1: r.asset_tag,
                3: r.manufacturer,
                4: r.model,
                5: r.serial_number,
                6: r.assigned_employee,
                7: r.department,
                8: r.location,
                9: "OK" if r.completeness_status == "Complete" else r.completeness_status,
                10: r.import_status,
                13: "; ".join(r.errors + r.warnings),
            }
            for col_idx, txt in vals.items():
                item = QTableWidgetItem(txt)
                if col_idx == 0:
                    item.setData(Qt.ItemDataRole.UserRole, id(r))
                if col_idx not in editable_cols:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self._val_tbl.setItem(row_idx, col_idx, item)

            # Remarks & Excel Notes: status-based Green (Available) / Red (Assigned/Retired) dot only when text/note exists
            rem_txt = r.remarks.strip()
            note_cnt = len(r.cell_notes)
            has_rem = bool(rem_txt or note_cnt)
            disp = (rem_txt[:36] + ("..." if len(rem_txt) > 36 else "")) if rem_txt else ""
            if note_cnt > 1:
                disp = f"{disp} (+{note_cnt - 1})" if disp else f"({note_cnt} Notes)"
            rem_item = QTableWidgetItem(disp)
            if has_rem:
                ind = get_status_remark_indicator(r.status, has_remark=True)
                if ind is not None:
                    icon = make_status_remark_dot_icon(r.status, has_remark=True)
                    if icon is not None:
                        rem_item.setIcon(icon)
                tip_lines = [f"[{ind[2]}]"] if ind else []
                for cn in r.cell_notes:
                    auth = f" ({cn['note_author']})" if cn.get("note_author") else ""
                    tip_lines.append(f"{cn.get('source_cell', '')}{auth}: {cn.get('note_text', '')}")
                if not r.cell_notes and rem_txt:
                    tip_lines.append(rem_txt)
                rem_item.setToolTip("\n".join(tip_lines))
            rem_item.setFlags(rem_item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            self._val_tbl.setItem(row_idx, 12, rem_item)

            # Inline Category Dropdown
            cat_cb = QComboBox()
            for c in cats:
                cat_cb.addItem(c["name"], c["slug"])
            c_idx = cat_cb.findData(r.category_slug)
            if c_idx >= 0:
                cat_cb.setCurrentIndex(c_idx)
            cat_cb.currentIndexChanged.connect(lambda _=0, rec=r, cb=cat_cb: self._on_val_cat_changed(rec, cb))
            self._val_tbl.setCellWidget(row_idx, 2, cat_cb)

            # Inline Conflict / Import Action Dropdown
            act_cb = QComboBox()
            act_cb.addItem("Import", "IMPORT")
            act_cb.addItem("Skip", "SKIP")
            act_cb.addItem("Update Empty Fields", "UPDATE_MISSING")
            a_idx = act_cb.findData(r.duplicate_action)
            if a_idx >= 0:
                act_cb.setCurrentIndex(a_idx)
            act_cb.currentIndexChanged.connect(lambda _=0, rec=r, cb=act_cb: self._on_val_action_changed(rec, cb))
            self._val_tbl.setCellWidget(row_idx, 11, act_cb)

        self._val_tbl.blockSignals(False)
        from app.ui.widgets.table_helpers import resize_asset_id_columns
        resize_asset_id_columns(self._val_tbl, id_columns=(1,), min_id_width=235, min_other_width=105)

    def _find_validated_by_item_row(self, table_row: int) -> ValidatedImportRow | None:
        id_item = self._val_tbl.item(table_row, 0)
        if not id_item:
            return None
        target_obj_id = id_item.data(Qt.ItemDataRole.UserRole)
        for r in self._validated_rows:
            if id(r) == target_obj_id:
                return r
        return None

    def _on_val_item_changed(self, item: QTableWidgetItem) -> None:
        rec = self._find_validated_by_item_row(item.row())
        if rec is None:
            return
        col = item.column()
        txt = item.text().strip()
        if col == 1:
            rec.asset_tag = txt
            rec.is_tag_pending = not bool(txt) or txt.upper().startswith("TMP-")
        elif col == 3:
            rec.manufacturer = txt
        elif col == 4:
            rec.model = txt
        elif col == 5:
            rec.serial_number = txt
        elif col == 6:
            rec.assigned_employee = txt
        elif col == 7:
            rec.department = txt
        elif col == 8:
            rec.location = txt
        rec.completeness_status = compute_completeness_status(
            is_tag_pending=rec.is_tag_pending,
            asset_tag=rec.asset_tag,
            serial_number=rec.serial_number,
            manufacturer=rec.manufacturer,
            model=rec.model,
            category_slug=rec.category_slug,
            department_present=bool(rec.department),
            needs_review=(rec.category_slug == "uncategorized"),
            duplicate_suspected=(rec.import_status == "Duplicate Suspected"),
        )
        self._update_validation_summary()

    def _on_val_cat_changed(self, rec: ValidatedImportRow, cb: QComboBox) -> None:
        rec.category_slug = cb.currentData() or "uncategorized"
        if rec.category_slug != "uncategorized" and rec.import_status == "Needs Review":
            rec.completeness_status = compute_completeness_status(
                is_tag_pending=rec.is_tag_pending,
                asset_tag=rec.asset_tag,
                serial_number=rec.serial_number,
                manufacturer=rec.manufacturer,
                model=rec.model,
                category_slug=rec.category_slug,
                department_present=bool(rec.department),
            )
            rec.import_status = "Ready to Import"
        self._update_validation_summary()

    def _on_val_action_changed(self, rec: ValidatedImportRow, cb: QComboBox) -> None:
        rec.duplicate_action = cb.currentData() or "SKIP"
        self._update_validation_summary()

    def _export_errors(self) -> None:
        if not self._validated_rows:
            return
        fpath, _ = QFileDialog.getSaveFileName(
            self,
            "Save Row-Level Error Report",
            str(self.paths.reports_dir / f"import_errors_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"),
            "CSV Files (*.csv)",
        )
        if not fpath:
            return
        export_validation_errors(Path(fpath), self._current_sheet.name if self._current_sheet else "Sheet", self._validated_rows)
        QMessageBox.information(self, "Error Report Saved", f"Saved error report to:\n{fpath}")

    def _execute_import(self) -> None:
        if not self._analysis or not self._validated_rows:
            return
        valid_cnt = sum(1 for r in self._validated_rows if r.is_valid and r.duplicate_action != "SKIP")
        rej_cnt = len(self._validated_rows) - valid_cnt
        ans = QMessageBox.question(
            self,
            "Confirm Transactional Import",
            f"Import/update {valid_cnt} asset(s) into SQLite? ({rej_cnt} skipped/rejected rows will be logged.)",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return

        try:
            res = self.importer.execute_import(
                source_file=self._analysis.file_path,
                file_sha256=self._analysis.file_sha256,
                worksheet_name=self._current_sheet.name if self._current_sheet else "",
                profile_id=self._active_profile_id,
                profile_name=self._active_profile_name or "Custom Mapping",
                category_slug=self.cat_combo.currentData() or "",
                validated_rows=self._validated_rows,
                retain_source_copy=self._retain_chk.isChecked(),
                cleaning_report_path=self._last_cleaning_path,
                content_fingerprint=self._analysis.content_fingerprint,
            )
            self._confirm_btn.setEnabled(False)
            QMessageBox.information(
                self,
                "Import Complete",
                f"Batch #{res['batch_id']} completed.\n"
                f"Imported: {res['imported']}  |  Duplicates Skipped: {res['skipped']}  |  Failed: {res['failed']}\n"
                + (f"Error Report: {res['error_report_path']}" if res["error_report_path"] else ""),
            )
            if self.on_import_completed:
                self.on_import_completed()
        except Exception as exc:
            QMessageBox.critical(self, "Import Rolled Back", f"Import failed and rolled back cleanly:\n{exc}")

    def _execute_whole_workbook_import(self) -> None:
        plan = getattr(self, "_workbook_plan", None)
        if not plan:
            return
        ans = QMessageBox.question(
            self,
            "Confirm Automatic Whole-Workbook Import",
            f"Import entire workbook '{plan.analysis.file_path.name}'?\n\n"
            f"• Physical Assets to Import: {plan.total_physical_importable} "
            f"(Uncategorized: {plan.total_uncategorized})\n"
            f"• Employees Detected: {plan.unique_employees}\n"
            f"• USER DETAIL Assignments Matched: {plan.total_assignments_matched}\n"
            f"• Unmatched References Retained for Review: {plan.total_assignments_unmatched}\n"
            f"• Exact Duplicates Safely Skipped: {plan.total_duplicates_skipped}\n"
            f"• Excel Notes / Comments to Sync: {plan.total_notes_to_sync}\n"
            f"• IP / MAC Enrichment Matches: {plan.total_enrichment_matched}",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            res = execute_workbook_pipeline(
                self.db,
                self.paths,
                plan,
                retain_source_copy=self._retain_chk.isChecked(),
            )
            self._auto_import_btn.setEnabled(False)
            QMessageBox.information(
                self,
                "Whole-Workbook Import Complete",
                f"Batch #{res['batch_id']} committed.\n"
                f"• Physical Assets Imported: {res['imported_assets']}\n"
                f"• Existing Assets Updated: {res.get('updated_assets', 0)}\n"
                f"• Excel Notes / Comments Synced: {res.get('notes_synced', 0)}\n"
                f"• Assignments Matched: {res['matched_assignments']}\n"
                f"• Unmatched Refs Retained: {res['unmatched_assignments']}\n"
                f"• IP/MAC Enriched: {res['enriched_assets']}\n"
                f"• Duplicates Skipped: {res['duplicates_skipped']}",
            )
            if self.on_import_completed:
                self.on_import_completed()
        except Exception as exc:
            QMessageBox.critical(self, "Workbook Import Rolled Back", f"Import failed and rolled back cleanly:\n{exc}")

    def _sync_excel_notes(self) -> None:
        """Let the user choose a .xlsx workbook (or use current pending .xlsx) and sync Excel Notes only."""
        default_dir = ""
        cur_txt = self.file_edit.text().strip()
        if cur_txt:
            cur_p = Path(cur_txt)
            if cur_p.exists():
                default_dir = str(cur_p)
        fpath, _ = QFileDialog.getOpenFileName(
            self,
            "Select Excel Workbook for Notes Synchronisation",
            default_dir,
            "Excel Workbooks (*.xlsx);;All Files (*)",
        )
        if not fpath:
            return
        self.open_notes_sync_for_file(Path(fpath))

    def open_notes_sync_for_file(self, path: Path, password: str | None = None) -> dict[str, Any] | None:
        """Inspect an .xlsx file for cell Notes/Comments and show preview/confirm dialog."""
        pwd = password
        plan: NotesSyncPlan | None = None
        while True:
            try:
                plan = analyse_notes_sync(path, self.db, password=pwd)
                break
            except NotesSyncUnsupportedFileError as exc:
                QMessageBox.information(self, "Excel Notes Sync Not Available", str(exc))
                return None
            except EncryptedWorkbookError:
                entered, ok = QInputDialog.getText(
                    self,
                    "Encrypted Excel Workbook",
                    f"'{path.name}' is password-protected.\nEnter the file-opening password (never saved):",
                    QLineEdit.EchoMode.Password,
                )
                if not ok:
                    return None
                pwd = entered
            except InvalidWorkbookPasswordError as exc:
                QMessageBox.warning(self, "Incorrect Password", str(exc))
                entered, ok = QInputDialog.getText(
                    self,
                    "Retry Workbook Password",
                    f"Incorrect password for '{path.name}'.\nPlease re-enter password:",
                    QLineEdit.EchoMode.Password,
                )
                if not ok:
                    return None
                pwd = entered
            except Exception as exc:
                QMessageBox.critical(self, "Excel Notes Inspection Failed", str(exc))
                return None

        assert plan is not None
        pwd = None

        dlg = NotesSyncDialog(self.db, self.paths, plan, parent=self)
        if dlg.exec() != dlg.DialogCode.Accepted or not dlg.sync_result:
            return None

        res = dlg.sync_result
        QMessageBox.information(
            self,
            "Excel Notes Synchronised",
            f"Notes synchronisation completed for {res['filename']}.\n"
            f"• Total Notes Found: {res['total_notes_found']}\n"
            f"• New Notes Synchronised: {res['notes_inserted']}\n"
            f"• Updated Notes: {res['notes_updated']}\n"
            f"• Duplicate / Already Synced Skipped: {res['notes_skipped_duplicates']}\n"
            f"• Unmatched Notes Skipped: {res['notes_unmatched_skipped']}",
        )
        if self.on_import_completed:
            self.on_import_completed()
        return res
