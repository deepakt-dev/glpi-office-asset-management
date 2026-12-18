"""Parser for wide employee-allocation matrices such as USER DETAIL without creating false assets."""

from __future__ import annotations

import re
from typing import Any

from app.imports.categorizer import auto_categorize_asset

# Known device-ID columns in wide USER DETAIL / seat-allocation sheets:
# normalized header -> (default category_slug, default subcategory_name)
USER_DETAIL_DEVICE_COLUMNS: dict[str, tuple[str, str]] = {
    "asset id": ("computers", "Desktops / CPUs"),
    "cpu id": ("computers", "Desktops / CPUs"),
    "monitor id": ("peripherals", "Monitors"),
    "keyboard id": ("peripherals", "Keyboards"),
    "mouse id": ("peripherals", "Mouse"),
    "ups id": ("power_equipment", "UPS"),
    "ptr-id": ("printing_scanning", "Printers"),
    "ptr id": ("printing_scanning", "Printers"),
    "printer id": ("printing_scanning", "Printers"),
    "scanner id": ("printing_scanning", "Scanners"),
    "laptop id": ("computers", "Laptops"),
    "lap id": ("computers", "Laptops"),
    "laptop adapter": ("peripherals", "Adapters"),
    "lap mouse": ("peripherals", "Mouse"),
    "usb hub": ("peripherals", "Other Peripherals"),
    "web camera": ("peripherals", "Webcams"),
    "hard disk": ("storage_devices", "HDD"),
    "speakers": ("peripherals", "Speakers"),
    "headset": ("peripherals", "Headsets"),
    "finger print scanner": ("other_equipment", "Miscellaneous Equipment"),
    "tab": ("other_equipment", "Miscellaneous Equipment"),
    "projector": ("other_equipment", "Miscellaneous Equipment"),
    "tv": ("peripherals", "TVs"),
    "tvs": ("peripherals", "TVs"),
}

IGNORED_CELL_VALUES = {
    "", "-", "--", "na", "n/a", "nil", "nill", "none", "no", "av", "no asset",
    "not available", "available", "spare", "wifi",
}


def is_wide_allocation_sheet(sheet_name: str, headers: list[str]) -> bool:
    """Detect wide employee-to-multiple-assets sheets like USER DETAIL or WITH IT."""
    norm_headers = {re.sub(r"\s+", " ", (h or "").strip().lower()) for h in headers if h}
    device_cols = norm_headers & set(USER_DETAIL_DEVICE_COLUMNS.keys())
    has_user_col = any(h in norm_headers for h in ("user name", "employee name", "assigned employee", "withdrawn from"))
    sn = sheet_name.strip().lower()
    return ("user detail" in sn and len(device_cols) >= 2) or (
        "with it" in sn and len(device_cols) >= 2
    ) or (has_user_col and len(device_cols) >= 4)


_HDD_ALIAS_RE = re.compile(
    r"^(?:AAI[-_ ]?SR[-_ ]?)?(?:IT[-_ ]?)?(?:EXTERNAL[-_ ]?)?HDD[-_ ]?(\d{2,4})$",
    re.I,
)
_HDD_SERIAL_GROUP_RE = re.compile(r"^(.*?)\(\s*([A-Z0-9,\s/-]+)\s*\)\s*$", re.I)
_HDD_BRAND_RE = re.compile(
    r"\b(WESTERN\s+DIGITAL|SEAGATE|TOSHIBA|TRANSCEND|SANDISK|SAMSUNG|LENOVO|DELL|WD)\b",
    re.I,
)
_HDD_CAP_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*(TB|GB)\b", re.I)


def normalize_hdd_alias_candidates(tag: str) -> list[str]:
    """Return canonical HDD Asset ID candidates for shortened USER DETAIL tags like IT-HDD-001 or AAI-SR-IT-HDD-021."""
    clean = (tag or "").strip()
    if not clean:
        return []
    out: list[str] = [clean.upper()]
    m = _HDD_ALIAS_RE.match(clean)
    if m:
        num = m.group(1)
        nums = [num.zfill(3), num] if len(num) < 3 else [num]
        for n in nums:
            for fmt in (
                f"AAI-SR-IT-EXTERNAL HDD-{n}",
                f"AAI-SR-IT-HDD-{n}",
                f"IT-HDD-{n}",
                f"HDD-{n}",
            ):
                u = fmt.upper()
                if u not in out:
                    out.append(u)
    return out


def parse_hard_disk_cell(raw: str) -> list[dict[str, str]]:
    """
    Parse HARD DISK cells in USER DETAIL cleanly without breaking multi-serial descriptions:
    - 'IT-HDD-011 , IT-HDD-006' -> 2 asset ID references
    - \"SEAGATE 1TB - 5 No's(NAC5FX6E,NAC5Y2Z,...)\" -> 5 individual serial-identified HDD entries
    """
    raw_s = (raw or "").strip()
    if not raw_s or raw_s.lower() in IGNORED_CELL_VALUES:
        return []

    m_group = _HDD_SERIAL_GROUP_RE.match(raw_s)
    if m_group:
        prefix = m_group.group(1).strip()
        inner = m_group.group(2).strip()
        serials = [
            s.strip().upper()
            for s in re.split(r"[,;/\s]+", inner)
            if s and s.strip() and len(s.strip()) >= 5 and any(ch.isdigit() for ch in s) and any(ch.isalpha() for ch in s)
        ]
        if serials:
            bm = _HDD_BRAND_RE.search(prefix)
            mfr = re.sub(r"\s+", " ", bm.group(1).upper()) if bm else ""
            if mfr == "WD":
                mfr = "WESTERN DIGITAL"
            cm = _HDD_CAP_RE.search(prefix)
            cap = f"{cm.group(1)}{cm.group(2).upper()}" if cm else ""
            return [
                {
                    "tag": "",
                    "serial_number": sn,
                    "manufacturer": mfr,
                    "capacity": cap,
                    "raw_source": raw_s,
                }
                for sn in serials
            ]

    return [
        {
            "tag": t,
            "serial_number": "",
            "manufacturer": "",
            "capacity": "",
            "raw_source": raw_s,
        }
        for t in _split_multi_tags(raw_s)
    ]


def _split_multi_tags(raw: str) -> list[str]:
    parts = [p.strip() for p in re.split(r"[,;/|]+", raw) if p and p.strip()]
    out: list[str] = []
    for p in parts:
        pl = p.lower()
        if pl in IGNORED_CELL_VALUES:
            continue
        # Must look like an asset/device identifier (contains letters+digits or hyphen), not plain prose
        if len(p) >= 3 and any(ch.isdigit() for ch in p):
            out.append(p)
    return out


def expand_user_detail_sheet(
    headers: list[str],
    rows: list[tuple[int, list[str]]],
) -> tuple[list[str], list[tuple[int, list[str]]], dict[str, int]]:
    """
    Convert a wide USER DETAIL sheet into clean per-device rows while ignoring rows
    that have no physical device IDs (preventing false physical assets).
    Returns (normalized_headers, normalized_rows, stats).
    """
    norm_h = [re.sub(r"\s+", " ", (h or "").strip().lower()) for h in headers]

    def _find_col(*names: str) -> int | None:
        for i, h in enumerate(norm_h):
            if h in names:
                return i
        return None

    idx_user = _find_col("user name", "employee name", "assigned employee", "user")
    idx_desig = _find_col("desig", "designation", "desgination")
    idx_dept = _find_col("dept", "department")
    idx_loc = _find_col("location", "floor")
    idx_ip = _find_col("ip number", "ip address", "ip")
    # Employee code column in USER DETAIL is immediately after DESIG (often headerless col 3)
    idx_emp_code = _find_col("emp code", "employee code", "emp id", "employee id")
    if idx_emp_code is None and idx_desig is not None and idx_desig + 1 < len(norm_h) and not norm_h[idx_desig + 1]:
        idx_emp_code = idx_desig + 1

    device_indices: list[tuple[int, str, str]] = []
    for i, h in enumerate(norm_h):
        if h in USER_DETAIL_DEVICE_COLUMNS:
            c_slug, s_name = USER_DETAIL_DEVICE_COLUMNS[h]
            device_indices.append((i, c_slug, s_name))

    out_headers = [
        "Asset ID",
        "Category",
        "Subcategory",
        "Assigned Employee",
        "Employee Code",
        "Designation",
        "Department",
        "Location",
        "IP Address",
        "Remarks",
        "Serial Number",
        "Manufacturer",
        "Capacity",
    ]
    out_rows: list[tuple[int, list[str]]] = []
    stats = {"source_rows": len(rows), "rows_without_devices": 0, "expanded_devices": 0}

    for row_num, cells in rows:
        def _val(i: int | None) -> str:
            if i is None or i >= len(cells):
                return ""
            return (cells[i] or "").strip()

        user_name = _val(idx_user)
        desig = _val(idx_desig)
        emp_code = _val(idx_emp_code)
        dept = _val(idx_dept)
        loc = _val(idx_loc)
        ip = _val(idx_ip)
        if ip.upper() in ("WIFI", "NA", "-"):
            ip = ""

        row_device_count = 0
        for col_i, col_cat, col_sub in device_indices:
            raw_cell = _val(col_i)
            hdr_name = norm_h[col_i]
            if hdr_name == "hard disk":
                entries = parse_hard_disk_cell(raw_cell)
            else:
                entries = [
                    {
                        "tag": t,
                        "serial_number": "",
                        "manufacturer": "",
                        "capacity": "",
                        "raw_source": raw_cell,
                    }
                    for t in _split_multi_tags(raw_cell)
                ]
            for ent in entries:
                tag = ent["tag"]
                sn = ent["serial_number"]
                mfr = ent["manufacturer"]
                cap = ent["capacity"]
                if tag:
                    c_slug, s_name, _ = auto_categorize_asset(
                        asset_tag=tag,
                        manufacturer=mfr,
                        default_category_slug=col_cat,
                        default_subcategory_name=col_sub,
                    )
                else:
                    c_slug, s_name = col_cat, col_sub
                out_rows.append(
                    (
                        row_num,
                        [
                            tag,
                            c_slug,
                            s_name,
                            user_name,
                            emp_code,
                            desig,
                            dept,
                            loc,
                            ip,
                            f"Allocated via USER DETAIL row {row_num} ({hdr_name})",
                            sn,
                            mfr,
                            cap,
                        ],
                    )
                )
                row_device_count += 1
                stats["expanded_devices"] += 1

        if row_device_count == 0:
            stats["rows_without_devices"] += 1

    return out_headers, out_rows, stats
