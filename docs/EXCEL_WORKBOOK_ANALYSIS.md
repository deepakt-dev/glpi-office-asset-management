# Excel Workbook Analysis — Phase 0 Investigation

**Date:** 2026-12-07  
**Application:** Independent Asset Manager  
**Source Workbooks Inspected:**
1. `C:\Users\deepa\OneDrive\Desktop\NOVEMBER_INVENTORY_2026_current - Copy.xlsx` (`814,860` bytes, `26` sheets — primary raw organisational workbook)
2. `C:\Users\deepa\Downloads\NOVEMBER_INVENTORY_2026_CLEANING_REPORT_REVIEWED.xlsx` (`512,469` bytes, `19` sheets — audit/review workbook)
3. `C:\Users\deepa\OneDrive\Desktop\GLPI\QA_Output\NOVEMBER_INVENTORY_2026_QA_VERIFIED.xlsx` (`651,429` bytes, `29` sheets — QA-verified workbook with 4 audit sheets appended)

> **Note:** `C:\Users\deepa\Downloads\NOVEMBER_INVENTORY_2026_CLEANED.xlsx` was previously inspected in earlier sessions but is no longer present at that path; the raw original (`NOVEMBER_INVENTORY_2026_current - Copy.xlsx`), QA verified copy (`NOVEMBER_INVENTORY_2026_QA_VERIFIED.xlsx`), and new cleaning review report (`NOVEMBER_INVENTORY_2026_CLEANING_REPORT_REVIEWED.xlsx`) were inspected directly.

---

## 1. Structural Summary of Raw Organisational Workbook

`NOVEMBER_INVENTORY_2026_current - Copy.xlsx` contains **1 Chartsheet (`Chart1`)** and **25 Worksheets** (`0` formulas across all worksheets; `0` formal Excel `ListObject` tables; `0` hidden columns; `3` sheets with hidden rows; `3` sheets with merged cells).

| # | Sheet Name | Type / State | Used Range (`dimensions`) | Data Rows (Non-Empty) | Blank Rows | Trailing/Blank Cols | Header Row | Notes & Structural Quirks |
|---:|---|---|---|---:|---:|---:|---:|---|
| 1 | `Chart1` | Chartsheet (`visible`) | N/A | N/A | N/A | N/A | N/A | **Must be skipped safely** (`isinstance(ws, Worksheet)`) during workbook parsing |
| 2 | `USER DETAIL` | Worksheet (`visible`) | `A1:BE678` | 674 | 3 | 24 | Row 1 | Mixed staff-to-hardware assignment directory (CPU, MON, KBD, MSE, UPS, PTR, SCR, LAPTOP, HDD, TAB, etc.) |
| 3 | `IP & MAC` | Worksheet (`visible`) | `A1:O742` | 729 | 12 | 0 | Row 1 | Network identity sheet (`ASSET ID` + `LAPTOP ID` side-by-side in cols A–H and I–O) |
| 4 | `NW PTR IP` | Worksheet (`visible`) | `A1:J54` | 52 | 1 | 6 | Row 1 | Network printer IP table (`ASSET ID`, `IP Address`) |
| 5 | `CPU` | Worksheet (`visible`) | `A1:AD846` | 752 | 93 | 0 | Row 1 | Master Desktop/CPU registry (29 populated cols incl. OS, MSO/Office/Adobe keys) |
| 6 | `MON` | Worksheet (`visible`) | `A1:AD773` | 765 | 7 | 18 | Row 1 | Master Monitor registry (note AIO PCs have `'ALL IN ONE PC'` in `MON SL No`) |
| 7 | `KBD` | Worksheet (`visible`) | `A1:U767` | 754 | 12 | 8 | Row 1 | Master Keyboard registry (header typo `REMAKRS`) |
| 8 | `MSE` | Worksheet (`visible`) | `A1:S759` | 757 | 1 | 6 | Row 1 | Master Mouse registry |
| 9 | `UPS` | Worksheet (`visible`) | `A1:W777` | 773 | 3 | 10 | Row 1 | Master Desktop UPS registry |
| 10 | `CAMERA ` | Worksheet (`visible`) | `A1:J89` | 61 | 27 | 0 | Row 1 | **Trailing space** in name; **39 hidden rows**; tracks NVR + Dome Cameras |
| 11 | `PTR` | Worksheet (`visible`) | `A1:L378` | 376 | 1 | 0 | Row 1 | Master Printer registry |
| 12 | `SCR` | Worksheet (`visible`) | `A1:R162` | 153 | 8 | 7 | Row 1 | Master Scanner registry |
| 13 | `LAPTOP` | Worksheet (`visible`) | `A1:VAP224` | 217 | 6 | **14,883** | Row 1 | **Extreme column bloat** (`max_column=14914`, col 1..30 real data); duplicate `LAPTOP - ID` header at col X |
| 14 | `LAP MSE` | Worksheet (`visible`) | `A1:I44` | 41 | 2 | 0 | Row 1 | Laptop Mouse inventory (`cols B, C` empty headers) |
| 15 | `SWITCH UPS` | Worksheet (`visible`) | `A1:M29` | 27 | 1 | 0 | Row 1 | **24 hidden rows**; Switch/Server Rack UPS (`SWT-UPS-*`, `AAI-SR-ACDM-UPS-*`, `AAI-SR-IT-VW -UPS-*`) |
| 16 | `IT ACCESS.` | Worksheet (`visible`) | `A1:D54` | 41 | 12 | 0 | Row 1 | Mixed IT accessories (Tablets, Fingerprint scanners, External speakers, etc.) |
| 17 | `HDD` | Worksheet (`visible`) | `A1:K22` | 21 | 0 | 0 | Row 1 | External Hard Drives (`HDD  ID`, `SERIAL NUMBER`, `SIZE`) |
| 18 | `TV & SERVER` | Worksheet (`visible`) | `A1:O59` | 58 | 0 | 1 | **Row 2** | **Banner in Row 1 (`TV -LIST`)** + merged cell; real column headers start on **Row 2** |
| 19 | `NETWORK SWITCHS ` | Worksheet (`visible`) | `A1:O56` | 53 | 2 | 1 | **Row 2** | **Trailing space**; **26 merged cells**; Row 1 has stale copy-pasted headers (`MON - ID`, `MON SL No`); real headers on **Row 2** |
| 20 | `TAB` | Worksheet (`visible`) | `A1:F72` | 61 | 10 | 0 | **Row 2** | **2 merged cells**; Row 1 is banner `TABLET DETAILS`; Row 2 header (`METERIAL` typo) |
| 21 | `WITH IT` | Worksheet (`visible`) | `A1:AC635` | 632 | 2 | 3 | Row 1 | Stock/withdrawn tracking sheet (many cross-references to asset IDs) |
| 22 | `Sheet1` | Worksheet (`visible`) | `A1:N60` | 59 | 0 | 0 | Row 1 | Unnamed sheet holding 59 Lenovo `TB-X304L` Android Tablets (`AAI-SR-IT-TAB-*`) |
| 23 | `PODIUM ` | Worksheet (`visible`) | `A1:M6` | 5 | 0 | 0 | Row 1 | Trailing space in name (`PODIUM - ID`) |
| 24 | `BIO MATRIC ` | Worksheet (`visible`) | `A1:M164` | 163 | 0 | 0 | Row 1 | Trailing space; **142 hidden rows**; Biometric attendance devices |
| 25 | `PROJECTORS` | Worksheet (`visible`) | `A1:M11` | 9 | 1 | 1 | Row 1 | Projector inventory (`ASSET ID` in col I, col 0 is `S.NO`) |
| 26 | `ACCESS POINT ` | Worksheet (`visible`) | `A1:K15` | 14 | 0 | 0 | Row 1 | Trailing space; Cisco Access Points (`AAI-SR-IT-AP-*`) |

---

## 2. Key Architectural Implications for Independent Asset Manager

1. **Worksheet Type Guard:** Workbooks may contain `Chartsheet` objects (`Chart1`). The analyser must filter strictly to data worksheets (`Worksheet` / `hasattr(ws, "iter_rows")`).
2. **Column Bloat Protection (`LAPTOP` `A1:VAP224`):** Workbook scanning must trim empty trailing columns early and cap/detect the true populated column span instead of iterating 14,914 empty columns per row.
3. **Configurable Header Row Detection:** While 22 worksheets use Row 1 headers, `TV & SERVER`, `NETWORK SWITCHS `, and `TAB` use **Row 2** (with Row 1 containing merged banner titles or stale copied headers). Automatic header detection must score candidate rows 1–5 cleanly.
4. **Separated Master Registry vs. Assignment Sheet:** `USER DETAIL` is an assignment directory linking an employee/location/department to multiple asset IDs on a single row (`CPU`, `MONITOR`, `KEYBOARD`, `MOUSE`, `UPS`, `PRINTER`, `SCANNER`, `LAPTOP`). Importing `USER DETAIL` directly as hardware creates false categorisations unless imported strictly as assignments or linked against master hardware sheets.
5. **Leading-Zero & String ID Preservation:** IDs (`CPU-001`, `SCR-075`, `01`, etc.) and numeric-looking serial numbers must always be handled as strings so leading zeros and formatting are preserved.
