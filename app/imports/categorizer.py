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
    (re.compile(r"^(?:HDD|SSD)[-_ ]?\d+", re.I), "peripherals", "External HDDs / SSDs", "Asset ID prefix (External Storage)"),
    (re.compile(r"^(?:SW|NSW|CSW)[-_ ]?\d+", re.I), "networking", "Network Switches", "Asset ID prefix (Switch)"),
    (re.compile(r"^(?:RTR|RT)[-_ ]?\d+", re.I), "networking", "Routers", "Asset ID prefix (Router)"),
    (re.compile(r"^AP[-_ ]?\d+", re.I), "networking", "Access Points", "Asset ID prefix (Access Point)"),
    (re.compile(r"^AAI[-_ ]?SR[-_ ]?IT[-_ ]?TV", re.I), "other_equipment", "Miscellaneous Equipment", "Asset ID pattern (TV)"),
    (re.compile(r"^AAI[-_ ]?SR[-_ ]?IT[-_ ]?IMP[-_ ]?FP", re.I), "other_equipment", "Miscellaneous Equipment", "Asset ID pattern (Fingerprint Scanner)"),
    (re.compile(r"^LAP[-_ ]?ADP", re.I), "peripherals", "Adapters", "Asset ID pattern (Laptop Adapter)"),
]

TEXT_KEYWORD_RULES: list[tuple[re.Pattern[str], str, str, str]] = [
    (re.compile(r"\b(laptop|notebook|latitude|thinkpad|probook|elitebook|inspiron|vostro|macbook|pavilion\s*1[345])\b", re.I), "computers", "Laptops", "Model/description keyword (Laptop)"),
    (re.compile(r"\b(desktop|optiplex|prodesk|elitedesk|thinkcentre|veriton|all[\s-]*in[\s-]*one|workstation|tower\s*pc|mini\s*pc)\b", re.I), "computers", "Desktops / CPUs", "Model/description keyword (Desktop/CPU)"),
    (re.compile(r"\b(printer|laserjet|inkjet|ecotank|deskjet|officejet|imageclass|mfp|plotter|pixma)\b", re.I), "printing_scanning", "Printers", "Model/description keyword (Printer)"),
    (re.compile(r"\b(scanner|scanjet|lide|dr-c\d+|fi-\d+|adf\s*scanner|flatbed)\b", re.I), "printing_scanning", "Scanners", "Model/description keyword (Scanner)"),
    (re.compile(r"\b(ups|uninterruptible|kva|\d+\s*va\b|apc\s*back|luminous\s*ups|bpe\s*ups)\b", re.I), "power_equipment", "UPS", "Model/description keyword (UPS)"),
    (re.compile(r"\b(monitor|display|22\"|24\"|27\"|v226hql|p2219h|e2216h)\b", re.I), "peripherals", "Monitors", "Model/description keyword (Monitor)"),
    (re.compile(r"\b(keyboard|kbd)\b", re.I), "peripherals", "Keyboards", "Model/description keyword (Keyboard)"),
    (re.compile(r"\b(mouse|optical\s*mouse|wireless\s*mouse)\b", re.I), "peripherals", "Mouse", "Model/description keyword (Mouse)"),
    (re.compile(r"\b(webcam|web\s*camera)\b", re.I), "peripherals", "Webcams", "Model/description keyword (Webcam)"),
    (re.compile(r"\b(headset|headphone)\b", re.I), "peripherals", "Headsets", "Model/description keyword (Headset)"),
    (re.compile(r"\b(speaker|speakers)\b", re.I), "peripherals", "Speakers", "Model/description keyword (Speakers)"),
    (re.compile(r"\b(docking|dock)\b", re.I), "peripherals", "Docking Stations", "Model/description keyword (Docking Station)"),
    (re.compile(r"\b(adapter|charger)\b", re.I), "peripherals", "Adapters", "Model/description keyword (Adapter)"),
    (re.compile(r"\b(external\s*hdd|external\s*ssd|hard\s*disk|portable\s*drive)\b", re.I), "peripherals", "External HDDs / SSDs", "Model/description keyword (External Storage)"),
    (re.compile(r"\b(switch|2930f|catalyst|poe\s*switch)\b", re.I), "networking", "Network Switches", "Model/description keyword (Switch)"),
    (re.compile(r"\b(router|gateway)\b", re.I), "networking", "Routers", "Model/description keyword (Router)"),
    (re.compile(r"\b(access\s*point|aruba\s*ap|unifi)\b", re.I), "networking", "Access Points", "Model/description keyword (Access Point)"),
    (re.compile(r"\b(projector|biometric|fingerprint|podium|camera|smart\s*tv|television|tablet)\b", re.I), "other_equipment", "Miscellaneous Equipment", "Model/description keyword (Other Equipment)"),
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
    "peripherals": ("peripherals", ""),
    "network equipment": ("networking", "Other Networking Equipment"),
    "networking equipment": ("networking", "Other Networking Equipment"),
    "networking": ("networking", "Other Networking Equipment"),
    "other equipment": ("other_equipment", "Miscellaneous Equipment"),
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
) -> tuple[str, str, str]:
    """
    Determine (category_slug, subcategory_name, reason) using all reliable signals.
    Never rejects an asset simply because category is unknown; falls back to 'uncategorized'.
    """
    kc = known_categories or {}

    # 1. Explicit mapped category
    ec = explicit_category.strip().lower()
    if ec:
        if ec in CATEGORY_ALIAS_MAP:
            c_slug, s_name = CATEGORY_ALIAS_MAP[ec]
            return (c_slug, explicit_subcategory.strip() or s_name, f"Mapped category '{explicit_category}'")
        if ec in kc:
            return (kc[ec], explicit_subcategory.strip(), f"Mapped category '{explicit_category}'")

    # 2. Explicit default category selected by operator (except empty / uncategorized)
    if default_category_slug and default_category_slug != "uncategorized":
        return (default_category_slug, explicit_subcategory.strip() or default_subcategory_name, "Operator/profile category")

    # 3. Asset ID pattern
    tag_s = asset_tag.strip()
    if tag_s and not tag_s.upper().startswith("TMP-"):
        for rx, c_slug, s_name, reason in TAG_PREFIX_RULES:
            if rx.search(tag_s):
                return (c_slug, explicit_subcategory.strip() or s_name, reason)

    # 4. Manufacturer / Model / Remarks description keywords
    combined = " ".join(x for x in (manufacturer, model, remarks) if x and x.strip())
    if combined:
        for rx, c_slug, s_name, reason in TEXT_KEYWORD_RULES:
            if rx.search(combined):
                return (c_slug, explicit_subcategory.strip() or s_name, reason)

    # 5. Dedicated single-device worksheet name (never blindly classify USER DETAIL)
    if sheet_name:
        s_cat, s_sub = guess_category_from_sheet(sheet_name)
        if s_cat:
            return (s_cat, explicit_subcategory.strip() or s_sub, f"Dedicated worksheet '{sheet_name}'")

    # 6. Safe fallback
    return ("uncategorized", "Uncategorized / Needs Review", "Uncertain category — flagged for review")
