# Excel Column Mapping Specification — Phase 0

**Source Workbook:** `NOVEMBER_INVENTORY_2026_current - Copy.xlsx`

---

## 1. Mapping Overview Across Primary Inventory Worksheets

| Source Sheet | Header Row | Target Category | Target Subcategory | Asset Tag Column | Serial Column | Make / Mfr | Model | Tech Specs / Extra Columns | Install / Purchase Date | Warranty Columns | Org / Remarks |
|---|---:|---|---|---|---|---|---|---|---|---|---|---|
| `CPU` | 1 | Desktop / CPU | — | `ASSET ID` | `CPU Sl No` | `Make` | `Model` | `Processor`, `Speed`, `Chipset`, `RAM`, `RAM Type`, `RAM SPEED`, `RAM Slots`, `HDD Size`, `HDD Make & Model`, `CD Drive`, `NIC`, `Speaker`, `Operating System`, `Office Suite` | `Install date` | `Warranty / AMC`, `Wrnty / AMA:WC date` | `Supplied By`, `Supply Order No`, `REMARKS` |
| `LAPTOP` | 1 | Laptops | — | `LAPTOP - ID` | `LAP Sl No` | `Make` | `Model` | `Processor`, `Speed`, `Chipset`, `RAM`, `RAM Type`, `RAM SPEED`, `RAM Slots`, `HDD Size`, `HDD Make & Model`, `CD Drive`, `DVD Drive`, `NIC`, `Speaker`, `Operating System`, `Office Suite` | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `Supplied By`, `Supply Order No`, `REMARKS` |
| `PTR` | 1 | Printers | — | `PTR  ID` | `PTR Sl No` | `MAKE` | `Model` | `Technology`, `TONER` | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `Supplied By`, `Supply Order No` |
| `SCR` | 1 | Scanners | — | `Scanner - ID` | `SCNR Sl No` | `Make` | `Model` | `Technology` | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `Supplied By`, `Supply Order No`, `REMARKS` |
| `UPS` | 1 | UPS | — | `UPS - ID` | `UPS Sl. No` | `Make` | `Model` | `Capacity`, `Technology` | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `Supplied By`, `Supply Order No`, `REMARK` |
| `SWITCH UPS` | 1 | UPS | — | `UPS - ID` | `UPS Sl. No` | `Make` | `Model` | `Capacity`, `Technology` | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `Supplied By`, `Supply Order No` |
| `MON` | 1 | Peripherals | Monitors | `MON - ID` | `MON SL No` | `Make` | `Model` | `Technology`, `DATA` | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `Supplied By`, `Supply Order No`, `REMARKS` |
| `KBD` | 1 | Peripherals | Keyboards | `KBD - ID` | `KBD Sl No` | `Make` | `Model` | — | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `Supplied By`, `Supply Order No`, `REMAKRS` |
| `MSE` | 1 | Peripherals | Mouse | `MSE - ID` | `MSE Sl. No` | `Make` | `Model` | `Technology` | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `Supplied By`, `Supply Order No` |
| `LAP MSE` | 1 | Peripherals | Mouse | `ASSET ID` | `SERIAL` | `MAKE` | `MODEL` | — | — | — | `USER` |
| `HDD` | 1 | Peripherals | External HDDs | `HDD  ID` | `SERIAL NUMBER` | `MAKE` | `MODEL` | `SIZE` | `Install date` | `Warranty / AMC`, `Wrnty / AMA:WC date` | `Supplied By`, `Supply Order No` |
| `IT ACCESS.` | 1 | Peripherals | Other peripherals | `IT ACCESS. ASSET ID` | `SERIAL NO` | `MAKE` | `MODEL` | — | — | — | Requires subcategory review per row (`TAB`, `FINGER PRINT`, `SPEAKER`, etc.) |
| `NETWORK SWITCHS ` | **2** | Networking Equipment | — | Col 0 (`S.NO` — needs generated/tag or col review) | `SERIAL NUMBER` | Col C (`MAKE` in r1) | `SWITCH DESCRIPTION` | `CONFIGURATION` (IP) | `Install date` (r1) | `Warranty / AMC`, `Wrnty / AMC date` | `LOCATION` |
| `ACCESS POINT ` | 1 | Networking Equipment | — | `ACCESS  ID` | `Sl No` | `Make` | `Model` | `Technology` | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `Supplied By`, `Supply Order No`, `REMARKS` |
| `CAMERA ` | 1 | Other Equipment | Cameras / NVR | `S.No` (no asset tag col) | `Serial Number` | `Make ` | `Model ` | `Material` (`NVR`/`DOME CAMERA`), `IP` | — | — | `Location`, `REMARKS` |
| `PROJECTORS` | 1 | Other Equipment | Projectors | `ASSET ID` (Col I) | `SERIAL NUMBER` | `MAKE` | `MODEL` | `ITEM`, `QUANTITY` | `DATE` / `PO DATE` | — | `LOCATION`, `Supplied By`, `Supply Order No` |
| `BIO MATRIC ` | 1 | Other Equipment | Biometric Devices | `ASSET ID` | `SL No` | `Make` | `Model` | `Technology` | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `DEPT`, `REMARKS`, `Supplied By`, `Supply Order No` |
| `PODIUM ` | 1 | Other Equipment | Podiums | `PODIUM - ID` | `SL No` | `Make` | `Model` | `Technology` | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `DEPT`, `REMARKS`, `Supplied By`, `Supply Order No` |
| `TV & SERVER` | **2** | Other Equipment | TV / Display | `ASSET ID` | `SERIAL NUMBER` | `MAKE` | `MODEL` | `LOCATION`, `USER NAME`, `DESGINATION` | `Install date` (r1) | `Warranty / AMC`, `Wrnty / AMC date` | `Supplied By`, `Supply Order No`, `REMAKRS` |
| `TAB` | **2** | Other Equipment | Tablets | None (`S.NO `) | `SERIAL NUMBER` | `MAKE` | `MODEL` | `METERIAL` (`TABLET`) | — | — | `DEPARTMENT` |
| `Sheet1` | 1 | Other Equipment | Tablets | `ASSET ID` | `SERIAL NUMBER` | `MAKE` | `MODEL` | `Technology` (`ANDROID`) | `Install date` | `Warranty / AMC`, `Wrnty / AMC date` | `REMARKS`, `Supplied By`, `Supply Order No` |

---

## 2. Assignment & Reference Worksheets (Non-Master Hardware Tables)

| Sheet Name | Role | Linked Key Columns |
|---|---|---|
| `USER DETAIL` | Primary Staff Assignment & Desk Directory | `USER NAME`, `DESIG`, `DEPT`, `AAI / Contract`, `INTER COM`, `LOCATION`, `IP NUMBER`, `ASSET ID` (Desktop/Primary), `MONITOR ID`, `KEYBOARD ID`, `MOUSE ID`, `UPS ID`, `PTR-ID`, `SCANNER ID`, `LAPTOP ID`, `HARD DISK`, `TAB`, `PROJECTOR`, `TV` |
| `IP & MAC` | Network/Endpoint Metadata | `ASSET ID`, `AntiVirus`, `Host Name`, `IP Address`, `MAC Address`, `WIFI MAC`, `BLUETOOTH`, `ETHERNET`, plus `LAPTOP ID` block (Cols I–O) |
| `NW PTR IP` | Network Printer IPs | `ASSET ID`, `IP Address` |
| `WITH IT` | Store / Withdrawn Hardware Log | `SL:N0`, `WITHDRAWN FROM`, `DEPT`, `MODEL`, `ITEMS`, `CPU ID`, `MONITOR ID`, `KEYBOARD ID`, `MOUSE ID`, `UPS ID`, `PRINTER ID`, `SCANNER ID`, `LAP ID`, etc. |

---

## 3. Header Normalization Aliases Built Into Column Mapper

1. **Asset Tag Aliases:** `ASSET ID`, `LAPTOP - ID`, `PTR  ID`, `Scanner - ID`, `MON - ID`, `KBD - ID`, `MSE - ID`, `UPS - ID`, `HDD  ID`, `PODIUM - ID`, `ACCESS  ID`, `IT ACCESS. ASSET ID`
2. **Serial Number Aliases:** `CPU Sl No`, `LAP Sl No`, `PTR Sl No`, `SCNR Sl No`, `MON SL No` (only on `MON`, **not** `NETWORK SWITCHS`), `KBD Sl No`, `MSE Sl. No`, `UPS Sl. No`, `SL No`, `Sl No`, `SERIAL`, `SERIAL NO`, `SERIAL NUMBER`
3. **Remarks Typo Aliases:** `REMARKS`, `REMARK`, `REMAKRS`
4. **Warranty Date Typo Aliases:** `Wrnty / AMC date`, `Wrnty / AMA:WC date`
5. **Sensitive Fields Handling (for Sanitised / Optional GPT Cleaning):** `USER NAME`, `INTER COM`, `DESIG`, `MSO Key`, `Office Suite Key`, `Adobe Acrobat KEY` (license keys & PII must be strippable cleanly when generating a sanitised workbook).
