"""Automatic rule-based device categorization using IDs, models, descriptions, and sheet context."""

from __future__ import annotations

import re

from app.imports.column_mapper import guess_category_from_sheet

# Prefix patterns matched carefully at start of Asset ID (never blindly overriding explicit valid categories)
TAG_PREFIX_RULES: list[tuple[re.Pattern[str], str, str, str]] = [
    (re.compile(r"^(?:CPU|PC|DT|AIO)[-_ ]?\d+", re.I), "computers", "Desktops / CPUs", "Asset ID prefix (CPU/Desktop)"),
    (re.compile(r"^(?:LAP|NB|LT)[-_ ]?\d+", re.I), "computers", "Laptops", "Asset ID prefix (Laptop)"),
    (re.compile(r"^(?:PTR|PRT|PRN)[-_ ]?\d+", re.I), "printing_scanning", "Printers", "Asset ID prefix (Printer)"),
    (re.compile(r"^(?:SCR|SCN)[-_ ]?\d+", re.I), "printing_scanning", "Scanners", "Asset ID prefix (Scanner)"),
    (re.compile(r"^UPS[-_ ]?\d+", re.I), "power_equipment", "UPS", "Asset ID prefix (UPS)"),
    (re.compile(r"^(?:MON|LCD|LED|TFT)[-_ ]?\d+", re.I), "peripherals", "Monitors", "Asset ID prefix (Monitor)"),
    (re.compile(r"^KBD[-_ ]?\d+", re.I), "peripherals", "Keyboards", "Asset ID prefix (Keyboard)"),
    (re.compile(r"^MSE[-_ ]?\d+", re.I), "peripherals", "Mouse", "Asset ID prefix (Mouse)"),
    (re.compile(r"^(?:AAI[-_ ]?SR[-_ ]?)?(?:IT[-_ ]?)?(?:EXTERNAL[-_ ]?)?HDD[-_ ]?\d+", re.I), "storage_devices", "HDD", "Asset ID prefix (External HDD)"),
    (re.compile(r"^(?:AAI[-_ ]?SR[-_ ]?)?(?:IT[-_ ]?)?(?:EXTERNAL[-_ ]?)?SSD[-_ ]?\d+", re.I), "storage_devices", "SSD", "Asset ID prefix (External SSD)"),
    (re.compile(r"^(?:SW|NSW|CSW)[-_ ]?\d+", re.I), "networking", "Network Switches", "Asset ID prefix (Switch)"),
    (re.compile(r"^(?:RTR|RT)[-_ ]?\d+", re.I), "networking", "Routers", "Asset ID prefix (Router)"),
    (re.compile(r"^AP[-_ ]?\d+", re.I), "networking", "Access Points", "Asset ID prefix (Access Point)"),
    (re.compile(r"^(?:AAI[-_ ]?SR[-_ ]?)?(?:IT[-_ ]?)?TV[-_ ]?\d+", re.I), "peripherals", "TVs", "Asset ID pattern (TV)"),
    (re.compile(r"^AAI[-_ ]?SR[-_ ]?IT[-_ ]?IMP[-_ ]?FP", re.I), "other_equipment", "Miscellaneous Equipment", "Asset ID pattern (Fingerprint Scanner)"),
    (re.compile(r"^LAP[-_ ]?ADP", re.I), "peripherals", "Adapters", "Asset ID pattern (Laptop Adapter)"),
]

TEXT_KEYWORD_RULES: list[tuple[re.Pattern[str], str, str, str]] = [
    (re.compile(r"\b(laptop|notebook|latitude|thinkpad|probook|elitebook|inspiron|vostro|macbook|pavilion\s*1[345])\b", re.I), "computers", "Laptops", "Model/description keyword (Laptop)"),
    (re.compile(r"\b(desktop|optiplex|prodesk|elitedesk|thinkcentre|veriton|all[\s-]*in[\s-]*one|workstation|tower\s*pc|mini\s*pc)\b", re.I), "computers", "Desktops / CPUs", "Model/description keyword (Desktop/CPU)"),
    (re.compile(r"\b(printer|laserjet|inkjet|ecotank|deskjet|officejet|imageclass|mfp|plotter|pixma)\b", re.I), "printing_scanning", "Printers", "Model/description keyword (Printer)"),
    (re.compile(r"\b(scanner|scanjet|lide|dr-c\d+|fi-\d+|adf\s*scanner|flatbed)\b", re.I), "printing_scanning", "Scanners", "Model/description keyword (Scanner)"),
    (re.compile(r"\b(ups|uninterruptible|kva|\d+\s*va\b|apc\s*back|luminous\s*ups|bpe\s*ups)\b", re.I), "power_equipment", "UPS", "Model/description keyword (UPS)"),
    (re.compile(r"\b(?:smart\s*tv|led\s*tv|qled\s*tv|oled\s*tv|android\s*tv|television|bravia)\b", re.I), "peripherals", "TVs", "Model/description keyword (TV)"),
    (re.compile(r"\b(monitor|display|22\"|24\"|27\"|v226hql|p2219h|e2216h)\b", re.I), "peripherals", "Monitors", "Model/description keyword (Monitor)"),
    (re.compile(r"\b(keyboard|kbd)\b", re.I), "peripherals", "Keyboards", "Model/description keyword (Keyboard)"),
    (re.compile(r"\b(mouse|optical\s*mouse|wireless\s*mouse)\b", re.I), "peripherals", "Mouse", "Model/description keyword (Mouse)"),
    (re.compile(r"\b(webcam|web\s*camera)\b", re.I), "peripherals", "Webcams", "Model/description keyword (Webcam)"),
    (re.compile(r"\b(headset|headphone)\b", re.I), "peripherals", "Headsets", "Model/description keyword (Headset)"),
    (re.compile(r"\b(speaker|speakers)\b", re.I), "peripherals", "Speakers", "Model/description keyword (Speakers)"),
    (re.compile(r"\b(docking|dock)\b", re.I), "peripherals", "Docking Stations", "Model/description keyword (Docking Station)"),
    (re.compile(r"\b(adapter|charger)\b", re.I), "peripherals", "Adapters", "Model/description keyword (Adapter)"),
    (re.compile(r"\b(external\s*ssd|nvme\s*ssd|portable\s*ssd)\b", re.I), "storage_devices", "SSD", "Model/description keyword (SSD)"),
    (re.compile(r"\b(external\s*hdd|external\s*hard\s*disk|hard\s*disk|portable\s*drive)\b", re.I), "storage_devices", "HDD", "Model/description keyword (HDD)"),
    (re.compile(r"\b(?:seagate|western\s*digital|wd\s*elements|my\s*book|toshiba)\b.*\b(?:\d+\s*(?:tb|gb)|hdd)\b", re.I), "storage_devices", "HDD", "External HDD brand/capacity pattern"),
    (re.compile(r"\b(switch|2930f|catalyst|poe\s*switch)\b", re.I), "networking", "Network Switches", "Model/description keyword (Switch)"),
    (re.compile(r"\b(router|gateway)\b", re.I), "networking", "Routers", "Model/description keyword (Router)"),
    (re.compile(r"\b(access\s*point|aruba\s*ap|unifi)\b", re.I), "networking", "Access Points", "Model/description keyword (Access Point)"),
    (re.compile(r"\b(projector|biometric|fingerprint|podium|camera|tablet)\b", re.I), "other_equipment", "Miscellaneous Equipment", "Model/description keyword (Other Equipment)"),
]

CATEGORY_ALIAS_MAP: dict[str, tuple[str, str]] = {
    "desktop": ("computers", "Desktops / CPUs"),
    "desktop / cpu": ("computers", "Desktops / CPUs"),
    "desktops / cpus": ("computers", "Desktops / CPUs"),
    "cpu": ("computers", "Desktops / CPUs"),
    "laptop": ("computers", "Laptops"),
    "laptops": ("computers", "Laptops"),
    "computers": ("computers", ""),
    "printer": ("printing_scanning", "Printers"),
    "printers": ("printing_scanning", "Printers"),
    "scanner": ("printing_scanning", "Scanners"),
    "scanners": ("printing_scanning", "Scanners"),
    "printing & scanning": ("printing_scanning", ""),
    "ups": ("power_equipment", "UPS"),
    "power equipment": ("power_equipment", "UPS"),
    "monitor": ("peripherals", "Monitors"),
    "monitors": ("peripherals", "Monitors"),
    "keyboard": ("peripherals", "Keyboards"),
    "keyboards": ("peripherals", "Keyboards"),
    "mouse": ("peripherals", "Mouse"),
    "tv": ("peripherals", "TVs"),
    "tvs": ("peripherals", "TVs"),
    "television": ("peripherals", "TVs"),
    "televisions": ("peripherals", "TVs"),
    "smart tv": ("peripherals", "TVs"),
    "smart tvs": ("peripherals", "TVs"),
    "peripherals": ("peripherals", ""),
    "network equipment": ("networking", "Other Networking Equipment"),
    "networking equipment": ("networking", "Other Networking Equipment"),
    "networking": ("networking", "Other Networking Equipment"),
    "other equipment": ("other_equipment", "Miscellaneous Equipment"),
    "storage devices": ("storage_devices", ""),
    "external hard disk": ("storage_devices", "HDD"),
    "external hard disk (hdd)": ("storage_devices", "HDD"),
    "hdd": ("storage_devices", "HDD"),
    "uncategorized": ("uncategorized", "Uncategorized / Needs Review"),
}


def auto_categorize_asset(
    *,
    explicit_category: str = "",
    explicit_subcategory: str = "",
    asset_tag: str = "",
    manufacturer: str = "",
    model: str = "",
    remarks: str = "",
    sheet_name: str = "",
    default_category_slug: str = "",
    default_subcategory_name: str = "",
    known_categories: dict[str, str] | None = None,
    known_subcategories: dict[str, list[tuple[str, str]]] | None = None,
) -> tuple[str, str, str]:
    """
    Determine (category_slug, subcategory_name, reason) using all reliable signals.
    Supports both built-in rules and user-created custom categories/subcategories from SQLite.
    Never rejects an asset simply because category is unknown; falls back to 'uncategorized'.
    """
    kc = known_categories or {}
    ks = known_subcategories or {}

    def _resolve_sub(sub_text: str, preferred_cat: str = "") -> tuple[str, str] | None:
        key = sub_text.strip().lower()
        if not key or key not in ks:
            return None
        matches = ks[key]
        if preferred_cat:
            for c_slug, c_sub in matches:
                if c_slug == preferred_cat:
                    return (c_slug, c_sub)
        if len(matches) == 1:
            return matches[0]
        return matches[0] if not preferred_cat else None

    # 1. Explicit mapped category / subcategory
    ec = explicit_category.strip().lower()
    es = explicit_subcategory.strip()
    if ec:
        # Prefer custom/active DB category match when not overridden or matching exact name/slug
        if ec in kc:
            target_slug = kc[ec]
            sub_match = _resolve_sub(es, target_slug)
            resolved_sub = sub_match[1] if sub_match else es
            return (target_slug, resolved_sub, f"Mapped category '{explicit_category}'")
        if ec in CATEGORY_ALIAS_MAP:
            c_slug, s_name = CATEGORY_ALIAS_MAP[ec]
            sub_match = _resolve_sub(es, c_slug)
            resolved_sub = sub_match[1] if sub_match else (es or s_name)
            return (c_slug, resolved_sub, f"Mapped category '{explicit_category}'")
        # Check if explicit Category column actually named a custom/known subcategory (e.g., "Podiums")
        sub_from_cat = _resolve_sub(explicit_category, default_category_slug)
        if sub_from_cat:
            return (sub_from_cat[0], sub_from_cat[1], f"Matched subcategory '{explicit_category}'")

    if es:
        sub_only = _resolve_sub(es, default_category_slug)
        if sub_only:
            return (sub_only[0], sub_only[1], f"Matched subcategory '{es}'")

    # 2. Explicit default category selected by operator (except empty / uncategorized)
    if default_category_slug and default_category_slug != "uncategorized":
        sub_match = _resolve_sub(es, default_category_slug)
        resolved_sub = sub_match[1] if sub_match else (es or default_subcategory_name)
        return (default_category_slug, resolved_sub, "Operator/profile category")

    # 3. Asset ID pattern
    tag_s = asset_tag.strip()
    if tag_s and not tag_s.upper().startswith("TMP-"):
        for rx, c_slug, s_name, reason in TAG_PREFIX_RULES:
            if rx.search(tag_s):
                return (c_slug, es or s_name, reason)

    # 4. Manufacturer / Model / Remarks description keywords
    combined = " ".join(x for x in (manufacturer, model, remarks) if x and x.strip())
    if combined:
        for rx, c_slug, s_name, reason in TEXT_KEYWORD_RULES:
            if rx.search(combined):
                return (c_slug, es or s_name, reason)

    # 5. Dedicated single-device worksheet name (never blindly classify USER DETAIL)
    if sheet_name:
        sn_low = sheet_name.strip().lower()
        if sn_low in kc and kc[sn_low] != "uncategorized":
            return (kc[sn_low], es, f"Dedicated worksheet '{sheet_name}'")
        sub_from_sheet = _resolve_sub(sheet_name)
        if sub_from_sheet:
            return (sub_from_sheet[0], sub_from_sheet[1], f"Worksheet subcategory '{sheet_name}'")
        s_cat, s_sub = guess_category_from_sheet(sheet_name)
        if s_cat:
            return (s_cat, es or s_sub, f"Dedicated worksheet '{sheet_name}'")

    # 6. Safe fallback
    return ("uncategorized", "Uncategorized / Needs Review", "Uncertain category — flagged for review")
