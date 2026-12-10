# Data Quality Report — Organisational Excel Workbooks (Phase 0)

**Primary Raw File Audited:** `C:\Users\deepa\OneDrive\Desktop\NOVEMBER_INVENTORY_2026_current - Copy.xlsx`

---

## 1. Structural & Formatting Findings

| Defect Category | Observed Scope & Examples |
|---|---|
| **Non-data Chartsheet** | Sheet `Chart1` is a Chartsheet (`max_row`/`row_dimensions` not applicable). |
| **Extreme Empty Column Span** | `LAPTOP` sheet spans `A1:VAP224` (`14,883` trailing empty columns), slowing naive sheet scans unless trimmed early. |
| **Hidden Rows** | `BIO MATRIC ` (`142` hidden rows of `163`), `CAMERA ` (`39` hidden rows), `SWITCH UPS` (`24` hidden rows). |
| **Merged Cells** | `NETWORK SWITCHS ` (`26` merged ranges), `TAB` (`2`), `TV & SERVER` (`1`). |
| **Multi-row / Mismatched Headers** | `TV & SERVER` & `TAB` have banner titles in Row 1 and headers in Row 2; `NETWORK SWITCHS ` has stale `MON - ID` / `MON SL No` labels in Row 1 and real headers in Row 2. |
| **Leading / Trailing Whitespace** | Present extensively across sheets (`CPU`: `909` cells, `LAPTOP`: `303`, `USER DETAIL`: `231`, `WITH IT`: `216`, `KBD`: `207`, `PTR`: `162`, `MON`: `133`, `UPS`: `131`, `MSE`: `106`), plus sheet names themselves (`'CAMERA '`, `'NETWORK SWITCHS '`, `'PODIUM '`, `'BIO MATRIC '`, `'ACCESS POINT '`). |
| **Embedded Line Breaks** | `KBD` (`16` cells), `CPU` (`15`), `MSE` (`15`), `MON` (`12`). |
| **Header Spelling Typos** | `REMAKRS` (`KBD`, `TV & SERVER`), `Wrnty / AMA:WC date` (`CPU`, `HDD`), `METERIAL` (`TAB`), `DESGINATION` (`TV & SERVER`), `SWITCHS` (`NETWORK SWITCHS `). |

---

## 2. Data Integrity & Consistency Findings

1. **Duplicate / Non-Unique Identifiers:**
   - `MON`: Duplicate IDs (`MON-215` ×2, `MON-652` ×2, `MON-653` ×2) and placeholder/location text in ID column (`KURNOOL AIRPORT` ×2, `PHYSICAL DAMAGE` ×2).
   - `UPS`: Truncated placeholder ID `'UPS-'` appears `6` times; `KURNOOL AIRPORT` ×2.
   - `SWITCH UPS`: `SWT-UPS-012` appears twice (`row 13` complete record; `row 18` orphan ID only).
   - `LAP MSE`: `LAP-MSE-004` appears twice (with duplicate serial `8906108612881`).
   - `USER DETAIL`: Contains multi-asset composite IDs in single cells (e.g., `LAP-104 , LAP-184`, `PTR-103, PTR-045`, `ACDM-UPS-001 , ACDM-UPS-002 , ACDM-UPS-003 , ACDM-UPS-004`, `S-UPS-010 , S-UPS-005`, `S-UPS-008 , S-UPS-007`, `LAP-041 , LAP-084 ,LAP-035`, `PTR-161, PTR-276`).
   - `USER DETAIL` vs `CPU` Master Gap: `CPU-748`..`CPU-753` appear in `USER DETAIL` (rows 673–678) without corresponding master records in `CPU`.
   - `USER DETAIL` vs `SWITCH UPS` Alias Mismatch: `USER DETAIL` writes `S-UPS-001`..`S-UPS-011` and `ACDM-UPS-001`..`004` whereas `SWITCH UPS` stores `SWT-UPS-001`..`015` and `AAI-SR-ACDM-UPS-01`..`05`.

2. **Placeholder Text in Serial / ID / Date Columns:**
   - Serial columns contain non-serial strings such as `'ALL IN ONE PC'`, `'NO ASSET'` (`40` times in `UPS`, `3` in `KBD`, `4` in `MSE`), `'NO MON - SERVER'` (`6`), `'NO SERIAL  NUMBER'` (`2`), `'SERVER'` (`6`), `'NO MONITOR'` (`2`), `'PHYSICAL DAMAGE'`.
   - Date fields occasionally contain strings like `'NO DETAILS'`, `'WARRANTY'`, or shifted IDs (`LMK-012` in `KBD` date column, as previously logged in QA).

3. **Manufacturer Spelling & Case Inconsistencies:**
   - `DELL` vs `Dell` vs `DELL All In One` vs `DELL LAPTOP`
   - `ACER` vs `Acer` vs `ACER All in one` vs `Acer LAPTOP` vs `ACER LAPTOP`
   - `HP` vs `HP All In One` vs `HP LAPTOP`
   - `LENOVO` vs `LENOVA` / `LENOVA LAPTOP`
   - `ZEBRONICS` vs `ZEBRONIC`
   - `MICROTEK` vs `Microtek` vs `MICROTECH`
   - `NUMERIC` vs `Numeric`
   - `TVS` vs `TVSE`

4. **Department / Status Conflation:**
   - `WITH IT` (`GODOWN`, `DEO`, `AGM`) and `BIO MATRIC ` (`WITH IT`, `IT`, `ADMIN G-FLOOR`) mix physical storage location (`WITH IT`, `GODOWN`), job designations (`AGM`, `JGM`, `DGM`, `DEO`), and airport names (`TRICHY`, `MADURAI`, `HYDBERABAD` typo) inside the `DEPT` column.
   - Hardware master sheets lack an explicit `Status` column; operational status clues (`GODOWN`, `WITH IT`, `FAULTY`, `WRITE OFF`, `NOT BOOT`, `WORKING (DISPLAY BROKEN)`) are buried inside `REMARKS`, `DATA`, or `USER NAME`.
   - Department case/punctuation variants appear across `USER DETAIL` (`ENGG-CIVIL` vs `Engg-Elect`, `F & A` vs `F&A`).

5. **Security / Sensitivity Notice:**
   - `CPU` and `LAPTOP` contain software license key columns (`MSO Key`, `Office Suite Key`, `Adobe Acrobat KEY`).
   - `USER DETAIL` contains employee names, designations, staff IDs, and internal intercom numbers.
   - Any export for external/manual GPT cleaning **must** offer stripping PII and license keys first.
