# Project Status — Independent Asset Manager

**Last Updated:** 2026-12-07

Status definitions: `Planned` | `In progress` | `Implemented` | `Tested` | `Verified` | `Blocked`

---

## Phase & Module Tracker

| Phase / Module | Status | Notes |
|---|---|---|
| Phase 0 — Workspace & Excel Investigation | **Verified** | Audited `NOVEMBER_INVENTORY_2026_current - Copy.xlsx` (26 sheets incl. `Chart1`), `NOVEMBER_INVENTORY_2026_QA_VERIFIED.xlsx`, `NOVEMBER_INVENTORY_2026_CLEANING_REPORT_REVIEWED.xlsx`; created all 4 Phase 0 docs; tested real workbook in `test_real_org_workbook_analysis_if_present`. |
| Phase 1 — Foundation (`core`, `database`, `migrations`, `security`) | **Verified** | `.venv` created (Python 3.12.10); `openpyxl 3.1.5`, `reportlab 5.1.3`, `pyinstaller 6.22.3`, `pytest 9.2.0` installed; SQLite schema v1 + migrations + AppData paths tested. |
| Phase 2 — Desktop UI (`MainWindow`, sidebar, themes, dashboard, tables) | **Blocked (Dependency)** | All PySide6 UI code (`app/main.py`, `dashboard_widget.py`, `charts.py`, `themes.py`) implemented and syntax-checked (`compileall`), but `PySide6_Essentials` (`81.9 MB`) wheel download is currently blocked by ~4.3 KB/s network bandwidth (`ReadTimeoutError`). |
| Phase 3 — Inventory CRUD, Categories, Details & History | **Tested (Backend) / Implemented (UI)** | Backend `AssetRepository`, `AssetService`, 8 categories + 14 peripheral subcategories, tech specs, history, repairs, attachments tested & passing; UI dialogs syntax-checked pending `PySide6` install. |
| Phase 4 — Employees, Departments, Locations & Assignment Lifecycle | **Tested (Backend) / Implemented (UI)** | Employee/dept/location CRUD, non-destructive assign/transfer/return tested & passing; UI views syntax-checked pending `PySide6` install. |
| Phase 5 — Excel/CSV Import Engine & Reusable Profiles | **Verified (Backend) / Implemented (UI)** | `workbook_analyser.py`, `column_mapper.py`, `validator.py`, `duplicate_detector.py`, `importer.py` tested against synthetic + real 26-sheet workbook, leading zeros, ambiguous dates, Chartsheet/bloat handling, and mid-batch rollback; UI wizard syntax-checked pending `PySide6` install. |
| Phase 6 — Local Data Cleaning & Optional Manual GPT Review | **Verified (Backend) / Implemented (UI)** | `cleaner.py` & `gpt_sanitiser.py` tested (`Original_Data`, `Cleaned_Data`, `Change_Log`, `Needs_Review`, `Summary`, PII/license-key stripping & diff review); UI dialog syntax-checked pending `PySide6` install. |
| Phase 7 — Reports & Exports (XLSX, CSV, PDF via ReportLab) | **Verified (Backend) / Implemented (UI)** | All 20 reports tested against SQLite + XLSX/CSV/ReportLab PDF export verified; UI view syntax-checked pending `PySide6` install. |
| Phase 8 — Settings & Saved Views | **Verified (Backend) / Implemented (UI)** | Persistent `app_settings` + `saved_views` tested; UI view syntax-checked pending `PySide6` install. |
| Phase 9 — Backup & Restore | **Verified (Backend) / Implemented (UI)** | `BackupService` (SQLite Online Backup API + documents ZIP + SHA256 verification + pre-restore safety snapshot + restore validation) tested & passing; UI view syntax-checked pending `PySide6` install. |
| Phase 10 — Release, UI Tests & PyInstaller Windows EXE | **Blocked (Dependency)** | Waiting on `PySide6` installation (`4.3 KB/s` link) before running `tests/test_ui.py` and `scripts/build_exe.py`. |

## Installed Dependencies in `.venv`
- `openpyxl==3.1.5`
- `reportlab==5.1.3`
- `pyinstaller==6.22.3`
- `pytest==9.2.0`
- `PySide6_Essentials==6.12.1` + `shiboken6==6.12.1` — **Pending network bandwidth restoration**
