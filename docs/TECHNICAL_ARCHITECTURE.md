# Technical Architecture — Independent Asset Manager

## 1. Runtime Separation (App Install vs. User Data)
- **Application Code / EXE:** `independent-asset-manager/` (or `dist/IndependentAssetManager/`)
- **Default User Data Directory (`%LOCALAPPDATA%\IndependentAssetManager\` on Windows, overridable via `IAM_DATA_DIR` for tests):**
  - `data/inventory.db` — SQLite 3 database (`PRAGMA foreign_keys = ON`, `journal_mode = WAL`)
  - `documents/` — SHA256-deduplicated/UUID-prefixed supporting attachments
  - `import_copies/` — Timestamped copies of imported XLSX/CSV workbooks
  - `backups/` — Verified timestamped ZIP archives (`inventory.db` via `sqlite3.backup()` + `documents/` + `manifest.json`)
  - `reports/` — Import validation error reports & cleaning workbooks
  - `exports/` — Generated XLSX, CSV, and ReportLab PDF reports
  - `logs/` — Rotating offline application log (`app.log`)

## 2. Layered Modular Architecture (`app/`)
- `app/core/`: App paths, settings manager, Qt Light/Dark/System QSS themes, logging.
- `app/database/`: Connection factory, schema migrations (`schema_migrations`), repositories (`AssetRepository`, `OrgRepository`, `ImportRepository`, `RepairRepository`, `AttachmentRepository`, `SettingsRepository`).
- `app/models/`: Typed Python dataclasses (`Asset`, `Employee`, `Department`, `Location`, `Assignment`, `RepairRecord`, `ImportProfile`, `CleaningProposal`, etc.).
- `app/services/`: Transactional business logic (`AssetService`, `AssignmentService`, `OrgService`, `BackupService`, `ReportService`, `SettingsService`).
- `app/imports/`: `workbook_analyser.py`, `column_mapper.py`, `validator.py`, `duplicate_detector.py`, `cleaner.py`, `gpt_sanitiser.py`, `importer.py`.
- `app/exports/`: `excel_exporter.py`, `csv_exporter.py`, `pdf_exporter.py`.
- `app/security/`: Path traversal guards, file extension/size checks, XLSM macro rejection, PII/key redaction helpers.
- `app/ui/`: PySide6 Qt Widgets modular views (`MainWindow`, `DashboardView`, `AssetListView`, `AssetFormDialog`, `AssetDetailDialog`, `EmployeesView`, `DepartmentsView`, `LocationsView`, `ImportWizardView`, `ImportHistoryView`, `CleaningReviewDialog`, `ReportsView`, `SettingsView`, `BackupView`).

## 3. Licensing Review (PySide6 & Dependencies)
- **PySide6 (Qt for Python):** Licensed under **LGPLv3 / GPLv2 / Commercial**. Dynamic bundling via PyInstaller (`--onedir` or `--onefile` without static Qt modifications, preserving Qt notices and allowing library replacement under LGPLv3 obligations) is compatible with internal organisational desktop distribution; include `THIRD_PARTY_NOTICES` / Qt LGPL notice in `README.md` and release bundle.
- **openpyxl:** MIT License
- **ReportLab:** BSD License
- **PyInstaller:** GPLv2 with Bootloader Exception (permits distributing commercial/closed/internal apps built with it)
- **pytest:** MIT License
