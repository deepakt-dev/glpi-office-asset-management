# Independent Asset Manager

Standalone, offline-first Windows IT Asset Management desktop application built with Python 3.12, PySide6 (Qt Widgets), SQLite, openpyxl, CSV, ReportLab, and PyInstaller.

## Key Capabilities
- **100% Offline Desktop App:** No browser, server, internet connection, cloud sync, or telemetry.
- **Data Separation:** Application binaries stay separate from user data stored in `%LOCALAPPDATA%\IndependentAssetManager\` (`data/`, `documents/`, `import_copies/`, `backups/`, `reports/`, `exports/`, `logs/`).
- **8 Inventory Categories + Peripherals Subcategories:** Laptops, Desktop / CPU, Printers, Scanners, UPS, Peripherals (14 configurable subcategories), Networking Equipment, and Other Equipment.
- **Full Assignment & Repair Lifecycle:** Track employees, departments, locations, assignments, returns, transfers, and repairs with immutable historical logs.
- **Excel / CSV Import & Local Cleaning Engine:** Multi-step wizard, reusable profiles, Chartsheet/blank-column handling, leading-zero preservation, duplicate detection, interactive cleaning comparison, cleaned workbook export, and optional manual sanitised workbook workflow.
- **Reports & Backup:** Live-filtered XLSX, CSV, and ReportLab PDF exports; SQLite Online Backup API + attachments ZIP backup with SHA256 verification and pre-restore safety snapshot.

## Running from Source
```powershell
.\.venv\Scripts\python.exe -m app.main
```

## Running Automated Tests
```powershell
.\.venv\Scripts\python.exe -m pytest
```

## Packaging Windows Executable (PyInstaller)
```powershell
.\.venv\Scripts\python.exe scripts\build_exe.py
```

## Licensing Notice
- **PySide6 / Qt:** Distributed under LGPLv3 obligations (dynamic Qt libraries retained alongside the executable; no static Qt modifications).
- **openpyxl / pytest:** MIT License. **ReportLab:** BSD License. **PyInstaller:** GPLv2 with Bootloader Exception.
