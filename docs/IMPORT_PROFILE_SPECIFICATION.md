# Import Profile Specification — Phase 0

This specification defines reusable import profiles used by `app/imports/` so recurring organisational workbooks do not require manual re-mapping every time.

---

## 1. Profile Data Model (`import_profiles` SQLite Table)

Each saved profile stores:
- `name`: Unique human-readable profile name (e.g., `"Org Master - CPU Sheet"`, `"Org Master - LAPTOP Sheet"`)
- `worksheet_name`: Expected worksheet name (trimmed comparison supported for trailing-space tabs like `'CAMERA '`, `'ACCESS POINT '`)
- `header_row`: 1-based header row index (`1` for standard sheets; `2` for `TV & SERVER`, `NETWORK SWITCHS `, `TAB`)
- `category_slug`: Target main category (`laptops`, `desktop_cpu`, `printers`, `scanners`, `ups`, `peripherals`, `networking`, `other_equipment`)
- `subcategory_name`: Optional target subcategory (e.g., `Monitors`, `Keyboards`, `Mouse`, `External HDDs`, `Projectors`, `Biometric Devices`, `Podiums`, `Tablets`, `Cameras / NVR`)
- `column_mapping_json`: JSON dict `{source_column_header: target_field_name}`
- `transforms_json`: Safe normalization rules (trim whitespace, collapse spaces, preserve leading zeros, treat placeholder serials as empty)
- `date_format_rule`: Supported date interpretation order (`ISO_YMD`, `DMY_SLASH`, `DMY_DASH`, `EXCEL_SERIAL`)
- `header_fingerprint`: Sorted SHA256 hash of normalized headers so known sheets are auto-recognised automatically even when renamed.

---

## 2. Built-in Pre-Configured Organisational Profiles

The application seeds default reusable profiles matching the verified workbook templates:

1. **Desktop / CPU Master (`CPU`)** — `header_row=1`, `category=desktop_cpu`, maps `ASSET ID`, `CPU Sl No`, `Make`, `Model`, `Install date`, `Supplied By`, `Supply Order No`, `Warranty / AMC`, `Wrnty / AMA:WC date`, `REMARKS`, plus tech specs (`Processor`, `Speed`, `Chipset`, `RAM`, `RAM Type`, `RAM SPEED`, `RAM Slots`, `HDD Size`, `HDD Make & Model`, `Operating System`, `Office Suite`).
2. **Laptop Master (`LAPTOP`)** — `header_row=1`, `category=laptops`, maps `LAPTOP - ID`, `LAP Sl No`, `Make`, `Model`, specs, `Install date`, `Warranty / AMC`, `Wrnty / AMC date`, `REMARKS`.
3. **Printer Master (`PTR`)** — `header_row=1`, `category=printers`, maps `PTR  ID`, `PTR Sl No`, `MAKE`, `Model`, `Technology`, `TONER`, `Install date`, warranty/supplier fields.
4. **Scanner Master (`SCR`)** — `header_row=1`, `category=scanners`, maps `Scanner - ID`, `SCNR Sl No`, `Make`, `Model`, `Technology`, `Install date`, warranty/supplier/remarks fields.
5. **UPS Master (`UPS` / `SWITCH UPS`)** — `header_row=1`, `category=ups`, maps `UPS - ID`, `UPS Sl. No`, `Make`, `Model`, `Capacity`, `Technology`, `Install date`, warranty/supplier/remark fields.
6. **Peripheral Subcategory Profiles (`MON`, `KBD`, `MSE`, `LAP MSE`, `HDD`)** — maps each sheet into `peripherals` with the exact corresponding subcategory (`Monitors`, `Keyboards`, `Mouse`, `External HDDs`).
7. **Networking Profiles (`ACCESS POINT `, `NETWORK SWITCHS `)** — `header_row=1` for `ACCESS POINT `, `header_row=2` for `NETWORK SWITCHS `, maps into `networking`.
8. **Other Equipment Profiles (`PROJECTORS`, `BIO MATRIC `, `PODIUM `, `TV & SERVER`, `CAMERA `, `TAB`, `Sheet1`)** — `header_row=2` for `TV & SERVER` and `TAB`, `header_row=1` for others.
9. **Employee Assignment Sheet (`USER DETAIL`)** — Guarded profile! Recognises multi-hardware assignment sheets and warns the operator **not** to import `USER DETAIL` as a single hardware category; instead maps Employee (`USER NAME`, `DESIG`, `DEPT`, `INTER COM`), Location (`LOCATION`), and links primary/secondary Asset IDs (`ASSET ID`, `MONITOR ID`, `KEYBOARD ID`, `MOUSE ID`, `UPS ID`, `PTR-ID`, `SCANNER ID`, `LAPTOP ID`) to already-imported assets.

---

## 3. Mandatory Validation & Safety Rules

- **Leading-Zero Preservation:** Cell values in ID and Serial Number columns are coerced to stripped strings without numeric float casting (`123.0` is never emitted).
- **Placeholder Filtering:** Known non-serial placeholders (`NO ASSET`, `NO SERIAL NUMBER`, `ALL IN ONE PC`, `NO MONITOR`, `NO MON - SERVER`, `-`, `NA`, `N/A`, `NIL`) are flagged for review or cleared rather than stored as false duplicate serials.
- **Multi-ID Rejection:** Composite cells containing `,` or `;` (e.g. `LAP-104 , LAP-184`) are rejected from direct single-asset import and routed to **Needs Review**.
- **Ambiguous Date Guard:** Dates such as `03/04/2025` when ambiguous or non-date strings (`LMK-012`, `NO DETAILS`, `WARRANTY`) fail validation cleanly and appear in the row-level error report rather than being guessed.
- **Transactional Execution:** Entire batch import runs inside a single SQLite `BEGIN IMMEDIATE ... COMMIT` transaction; any unhandled write error triggers full `ROLLBACK`.
