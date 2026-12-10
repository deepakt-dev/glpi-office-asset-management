# Known Issues & Blockers — Independent Asset Manager

| ID | Area | Severity | Description & Status |
|---|---|---|---|
| KI-01 | Environment / PySide6 Install | **Blocker (Network)** | Current download speed to PyPI (`files.pythonhosted.org`) and Qt mirrors (`ftp.jaist.ac.jp`) dropped to `~2.6–4.3 KB/s` (`ReadTimeoutError`), blocking download of `PySide6_Essentials` (`81.9 MB`). Once normal internet speed resumes, run `.\.venv\Scripts\python.exe -m pip install PySide6`, then run `.\.venv\Scripts\python.exe -m pytest` and `.\.venv\Scripts\python.exe scripts\build_exe.py`. |
| KI-02 | Excel Chartsheet Bug (`openpyxl`) | **Resolved** | `openpyxl.reader.excel.ExcelReader.read_chartsheet()` raises `AttributeError: 'list' object has no attribute 'find'` on Chartsheets without drawing relationships; handled safely in `app/imports/workbook_analyser.py` and verified by pytest. |
| KI-03 | Multi-row & Stale Headers (`NETWORK SWITCHS `, `TV & SERVER`, `TAB`) | **Resolved** | Verified against real `NOVEMBER_INVENTORY_2026_current - Copy.xlsx` — `detect_header_row()` scores Row 2 cleanly while ignoring stale Row 1 `MON - ID` headers on switch sheets. |
| KI-04 | Organisational Duplicate IDs & Placeholders | **Guarded** | `NOVEMBER_INVENTORY_2026_current - Copy.xlsx` contains duplicate IDs (`MON-215`, `SWT-UPS-012`), truncated IDs (`UPS-`), composite IDs (`LAP-104 , LAP-184`), and non-serial strings (`NO ASSET`, `ALL IN ONE PC`); validator and duplicate detector block/flag these rather than silently merging. |
