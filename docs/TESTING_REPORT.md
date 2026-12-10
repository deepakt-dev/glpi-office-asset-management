# Testing Report — Independent Asset Manager

**Last Run:** 2026-12-07 (after final code edit)

## Automated Test Results (`pytest`)

- **Executed:** `tests/test_database_and_assets.py`, `tests/test_lifecycle.py`, `tests/test_imports_and_cleaning.py`, `tests/test_exports_and_backup.py`
- **Result:** **12 passed, 0 failed** in `10.34s` (verified after latest edit; re-run with `compileall` confirming zero syntax errors across `app/`, `tests/`, `scripts/`).
- **Blocked / Not Yet Run:** `tests/test_ui.py` (2 UI tests requiring `PySide6`, blocked on `PySide6_Essentials` 81.9 MB download at ~4.3 KB/s).

| Test File | Test Case | Status | Verified Behaviour |
|---|---|---|---|
| `tests/test_database_and_assets.py` | `test_migrations_and_reference_seeds` | **Passed** | Schema v1, 8 categories, 14 peripheral subcategories, 5 statuses, idempotent re-run |
| `tests/test_database_and_assets.py` | `test_asset_crud_unique_tag_and_category_separation` | **Passed** | Unique `asset_tag` enforcement, category/subcategory isolation, leading-zero serial `"000456"`, live SQLite dashboard counts |
| `tests/test_database_and_assets.py` | `test_preference_persistence_and_saved_views` | **Passed** | Persistent theme, alert window, saved table layouts |
| `tests/test_lifecycle.py` | `test_assignment_transfer_return_preserves_history` | **Passed** | Employees, departments, locations, assignment -> transfer -> return preserving all prior `assignments` rows |
| `tests/test_lifecycle.py` | `test_repairs_and_attachments` | **Passed** | Open/complete repair lifecycle + SHA256 supporting document attachment storage |
| `tests/test_imports_and_cleaning.py` | `test_xlsm_macro_rejection` | **Passed** | Rejects `.xlsm` workbooks safely without execution |
| `tests/test_imports_and_cleaning.py` | `test_workbook_analysis_mapping_and_validation` | **Passed** | Empty Chartsheet handling, Row 2 header detection, leading-zero preservation (`000101`, `009911`), ambiguous `03/04/2025` rejection, duplicate/missing Asset ID detection |
| `tests/test_imports_and_cleaning.py` | `test_cleaning_engine_and_gpt_sanitiser` | **Passed** | Whitespace/manufacturer normalization, preserved original data, 5-sheet cleaned workbook, PII & license-key stripping (`USER NAME`, `MSO Key`), diff classification |
| `tests/test_imports_and_cleaning.py` | `test_transactional_import_and_rollback` | **Passed** | Mid-batch failure rolls back 100% of inserted rows; valid retry commits cleanly |
| `tests/test_imports_and_cleaning.py` | `test_real_org_workbook_analysis_if_present` | **Passed** | Real `NOVEMBER_INVENTORY_2026_current - Copy.xlsx` (`Chart1` skipped, 25 worksheets analysed, `USER DETAIL` mixed warning, Row 2 headers on `TV & SERVER`/`TAB`/`NETWORK SWITCHS `, `LAPTOP` 217 rows trimmed cleanly) |
| `tests/test_exports_and_backup.py` | `test_exports_xlsx_csv_pdf` | **Passed** | All 20 SQLite reports + CSV, XLSX, and ReportLab PDF generation |
| `tests/test_exports_and_backup.py` | `test_backup_verify_and_restore` | **Passed** | SQLite Online Backup + documents ZIP + SHA256 verify + pre-restore safety backup + restore verification |
| `tests/test_ui.py` | `test_mainwindow_all_views_and_themes`, `test_real_org_workbook_analysis_if_present` | **Not Run (Blocked)** | Blocked on `PySide6` installation (`4.3 KB/s` internet speed to `files.pythonhosted.org`) |
