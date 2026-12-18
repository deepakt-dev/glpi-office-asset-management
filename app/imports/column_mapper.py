"""Column mapping, category inference, and import profile matching."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

TARGET_FIELDS: list[tuple[str, str]] = [
    ("", "-- Ignore Column --"),
    ("asset_tag", "Asset ID / Tag *"),
    ("category", "Category"),
    ("subcategory", "Subcategory"),
    ("manufacturer", "Manufacturer / Make"),
    ("model", "Model"),
    ("serial_number", "Serial Number"),
    ("status", "Status"),
    ("department", "Department"),
    ("location", "Location"),
    ("assigned_employee", "Assigned Employee"),
    ("employee_code", "Employee Code"),
    ("designation", "Employee Designation"),
    ("supplier", "Supplier / Vendor"),
    ("supply_order_no", "Supply Order No"),
    ("purchase_date", "Purchase Date"),
    ("install_date", "Install Date"),
    ("purchase_value", "Purchase Value"),
    ("warranty_type", "Warranty / AMC Type"),
    ("warranty_start_date", "Warranty Start Date"),
    ("warranty_expiry_date", "Warranty / AMC Expiry Date"),
    ("remarks", "Remarks / Notes"),
    ("spec.processor", "Spec: Processor"),
    ("spec.speed", "Spec: Clock Speed"),
    ("spec.chipset", "Spec: Chipset"),
    ("spec.ram", "Spec: RAM"),
    ("spec.ram_type", "Spec: RAM Type"),
    ("spec.ram_speed", "Spec: RAM Speed"),
    ("spec.ram_slots", "Spec: RAM Slots"),
    ("spec.storage_size", "Spec: Storage Size"),
    ("spec.storage_model", "Spec: Storage Make & Model"),
    ("spec.operating_system", "Spec: Operating System"),
    ("spec.office_suite", "Spec: Office Suite"),
    ("spec.technology", "Spec: Technology"),
    ("spec.toner_model", "Spec: Toner Model"),
    ("spec.capacity_va", "Spec: UPS Capacity (VA)"),
    ("spec.capacity_or_size", "Spec: Size / Capacity"),
    ("spec.ip_address", "Spec: IP Address"),
    ("spec.host_name", "Spec: Host Name"),
    ("spec.mac_address", "Spec: MAC Address"),
]


def compute_header_fingerprint(headers: list[str]) -> str:
    norm = sorted({h.strip().lower() for h in headers if h and h.strip()})
    return hashlib.sha256("|".join(norm).encode("utf-8")).hexdigest()[:16]


def guess_category_from_sheet(sheet_name: str) -> tuple[str, str]:
    """Guess (category_slug, subcategory_name) strictly from dedicated worksheet name."""
    sn = sheet_name.strip().lower()
    if sn in ("laptop", "laptops"):
        return ("computers", "Laptops")
    if sn in ("cpu", "desktop", "desktops", "desktops / cpus"):
        return ("computers", "Desktops / CPUs")
    if sn in ("computers",):
        return ("computers", "")
    if sn in ("ptr", "printer", "printers"):
        return ("printing_scanning", "Printers")
    if sn in ("scr", "scanner", "scanners"):
        return ("printing_scanning", "Scanners")
    if sn in ("ups", "switch ups"):
        return ("power_equipment", "UPS")
    if sn in ("mon", "monitor", "monitors"):
        return ("peripherals", "Monitors")
    if sn in ("kbd", "keyboard", "keyboards"):
        return ("peripherals", "Keyboards")
    if sn in ("mse", "lap mse", "mouse"):
        return ("peripherals", "Mouse")
    if sn == "hdd":
        return ("storage_devices", "HDD")
    if sn == "ssd":
        return ("storage_devices", "SSD")
    if sn in ("it access.",):
        return ("peripherals", "Other Peripherals")
    if "switch" in sn:
        return ("networking", "Network Switches")
    if "access point" in sn:
        return ("networking", "Access Points")
    if "router" in sn:
        return ("networking", "Routers")
    if sn in ("tv", "tvs", "tv list", "tv -list", "television", "televisions", "smart tv", "smart tvs"):
        return ("peripherals", "TVs")
    if sn in ("tv & server", "tv and server"):
        # Mixed TV/Server register: let row-level Asset ID / description categorize TVs vs servers cleanly
        return ("", "")
    if any(k in sn for k in ("projector", "bio", "podium", "camera")) or sn in ("tab", "sheet1"):
        return ("other_equipment", "Miscellaneous Equipment")
    return ("", "")


def guess_column_mapping(headers: list[str], sheet_name: str = "") -> dict[int, str]:
    """Map spreadsheet column indices to target Asset Manager fields safely."""
    sn = sheet_name.strip().lower()
    mapping: dict[int, str] = {}
    used_targets: set[str] = set()

    has_primary_asset_id = any(
        re.search(r"^(asset\s*id|inventory\s*id|asset\s*tag|it\s*access\.\s*asset\s*id)$", h.strip(), re.I)
        for h in headers if h
    )

    for idx, raw_h in enumerate(headers):
        h = (raw_h or "").strip()
        hl = re.sub(r"\s+", " ", h.lower())
        target = ""
        if not hl:
            mapping[idx] = ""
            continue

        # Asset ID detection (never overwrite already mapped asset_tag!)
        if "asset_tag" not in used_targets:
            if re.search(r"asset\s*id|asset\s*tag", hl):
                target = "asset_tag"
            elif not has_primary_asset_id and re.search(r"\b(laptop|ptr|scanner|ups|mon|kbd|mse|hdd|podium|access)\s*[- ]*\s*id\b", hl):
                target = "asset_tag"

        if not target:
            # Handle NETWORK SWITCHS quirk where col D is wrongly labeled 'MON SL No'
            if "switch" in sn and hl == "mon sl no":
                target = "model"
            elif hl in ("serial", "serial no", "serial number", "sl no", "sl. no") or re.search(
                r"\b(cpu|lap|ptr|scnr|mon|kbd|mse|ups)\s*sl\.?\s*no\b", hl
            ):
                target = "serial_number"
            elif hl in ("make", "manufacturer", "brand"):
                target = "manufacturer"
            elif hl in ("model", "switch description"):
                target = "model"
            elif hl == "category":
                target = "category"
            elif hl in ("subcategory", "material", "meterial", "item"):
                target = "subcategory"
            elif hl in ("status", "state"):
                target = "status"
            elif "dept" in hl or "department" in hl:
                target = "department"
            elif "location" in hl or hl == "floor":
                target = "location"
            elif hl in (
                "employee code", "emp code", "emp. code", "employee id", "emp id",
                "emp. id", "staff id", "staff code", "personnel number", "personnel no",
            ):
                target = "employee_code"
            elif hl in ("user", "user name", "assigned user", "assigned employee", "employee name"):
                target = "assigned_employee"
            elif hl in ("desig", "designation", "desgination"):
                target = "designation"
            elif "supplied by" in hl or hl == "supplier" or hl == "vendor":
                target = "supplier"
            elif "supply order" in hl or "order no" in hl:
                target = "supply_order_no"
            elif "purchase date" in hl or "po date" in hl:
                target = "purchase_date"
            elif "install date" in hl or hl == "date":
                target = "install_date"
            elif "value" in hl or "price" in hl or "cost" in hl:
                target = "purchase_value"
            elif hl == "warranty / amc":
                target = "warranty_type"
            elif "wrnty" in hl or "warranty" in hl or "amc date" in hl:
                target = "warranty_expiry_date"
            elif hl in ("remarks", "remark", "remakrs", "notes"):
                target = "remarks"
            elif hl == "processor":
                target = "spec.processor"
            elif hl == "speed":
                target = "spec.speed"
            elif hl == "chipset":
                target = "spec.chipset"
            elif hl == "ram":
                target = "spec.ram"
            elif hl == "ram type":
                target = "spec.ram_type"
            elif hl == "ram speed":
                target = "spec.ram_speed"
            elif hl == "ram slots":
                target = "spec.ram_slots"
            elif hl in ("hdd size", "size"):
                target = "spec.storage_size" if hl == "hdd size" else "spec.capacity_or_size"
            elif hl == "hdd make & model":
                target = "spec.storage_model"
            elif hl == "operating system":
                target = "spec.operating_system"
            elif hl == "office suite":
                target = "spec.office_suite"
            elif hl == "technology":
                target = "spec.technology"
            elif hl == "toner":
                target = "spec.toner_model"
            elif hl in ("storage capacity", "disk capacity"):
                target = "spec.capacity_or_size"
            elif hl == "capacity":
                sn_l = sheet_name.strip().lower()
                target = "spec.capacity_or_size" if sn_l in ("hdd", "ssd", "storage devices", "user detail") else "spec.capacity_va"
            elif hl in ("ip", "ip address", "ip number", "configuration"):
                target = "spec.ip_address"
            elif hl == "host name":
                target = "spec.host_name"
            elif hl == "mac address":
                target = "spec.mac_address"

        if target and target in used_targets:
            target = ""
        if target:
            used_targets.add(target)
        mapping[idx] = target

    return mapping


def match_profile(
    profiles: list[dict[str, Any]],
    sheet_name: str,
    headers: list[str],
) -> dict[str, Any] | None:
    """Find best matching saved import profile by fingerprint or trimmed worksheet name."""
    fp = compute_header_fingerprint(headers)
    clean_sn = sheet_name.strip().lower()
    for p in profiles:
        if p.get("header_fingerprint") and p["header_fingerprint"] == fp:
            return p
    for p in profiles:
        if (p.get("worksheet_name") or "").strip().lower() == clean_sn and clean_sn != "":
            return p
    return None


def apply_profile_mapping(profile: dict[str, Any], headers: list[str]) -> dict[int, str]:
    """Resolve a saved profile's {header_name: target_field} map onto current sheet column indices."""
    saved: dict[str, str] = json.loads(profile.get("column_mapping_json") or "{}")
    saved_norm = {k.strip().lower(): v for k, v in saved.items()}
    mapping: dict[int, str] = {}
    for idx, h in enumerate(headers):
        clean = (h or "").strip()
        if clean in saved:
            mapping[idx] = saved[clean]
        elif clean.lower() in saved_norm:
            mapping[idx] = saved_norm[clean.lower()]
        else:
            mapping[idx] = ""
    return mapping
