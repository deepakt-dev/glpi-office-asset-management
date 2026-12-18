"""Typed domain models and category/spec definitions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

PERIPHERAL_SUBCATEGORIES = [
    ("monitors", "Monitors"),
    ("keyboards", "Keyboards"),
    ("mouse", "Mouse"),
    ("headsets", "Headsets"),
    ("speakers", "Speakers"),
    ("webcams", "Webcams"),
    ("docking_stations", "Docking Stations"),
    ("adapters", "Adapters"),
    ("pen_drives", "Pen Drives"),
    ("network_accessories", "Network Accessories"),
    ("cables", "Cables"),
    ("tvs", "TVs"),
    ("other_peripherals", "Other Peripherals"),
]

STORAGE_SUBCATEGORIES = [
    ("hdd", "HDD"),
    ("ssd", "SSD"),
]

OTHER_EQUIPMENT_SUBCATEGORIES = [
    ("miscellaneous_equipment", "Miscellaneous Equipment"),
]

COMPUTERS_SUBCATEGORIES = [
    ("laptops", "Laptops"),
    ("desktops_cpus", "Desktops / CPUs"),
]

PRINTING_SCANNING_SUBCATEGORIES = [
    ("printers", "Printers"),
    ("scanners", "Scanners"),
]

NETWORKING_SUBCATEGORIES = [
    ("network_switches", "Network Switches"),
    ("routers", "Routers"),
    ("access_points", "Access Points"),
    ("network_controllers", "Network Controllers"),
    ("other_networking", "Other Networking Equipment"),
]

POWER_EQUIPMENT_SUBCATEGORIES = [
    ("ups", "UPS"),
    ("other_power", "Other Power Equipment"),
]

UNCATEGORIZED_SUBCATEGORIES = [
    ("uncategorized_review", "Uncategorized / Needs Review"),
]

SUBCATEGORIES_BY_PARENT: dict[str, list[tuple[str, str]]] = {
    "computers": COMPUTERS_SUBCATEGORIES,
    "printing_scanning": PRINTING_SCANNING_SUBCATEGORIES,
    "peripherals": PERIPHERAL_SUBCATEGORIES,
    "storage_devices": STORAGE_SUBCATEGORIES,
    "networking": NETWORKING_SUBCATEGORIES,
    "power_equipment": POWER_EQUIPMENT_SUBCATEGORIES,
    "other_equipment": OTHER_EQUIPMENT_SUBCATEGORIES,
    "uncategorized": UNCATEGORIZED_SUBCATEGORIES,
}

# Final 8-parent category hierarchy (v5 adds Storage Devices -> HDD / SSD)
DEFAULT_CATEGORIES = [
    ("computers", "Computers", 1, 1),
    ("printing_scanning", "Printing & Scanning", 1, 2),
    ("peripherals", "Peripherals", 1, 3),
    ("storage_devices", "Storage Devices", 1, 4),
    ("networking", "Networking Equipment", 1, 5),
    ("power_equipment", "Power Equipment", 1, 6),
    ("other_equipment", "Other Equipment", 1, 7),
    ("uncategorized", "Uncategorized", 1, 8),
]

COMPLETENESS_STATUSES = (
    "Complete",
    "Incomplete",
    "Needs Review",
    "Unmatched",
    "Duplicate Suspected",
)

# Legacy v1 categories preserved only for v1->v2 migration compatibility
V1_CATEGORIES = [
    ("laptops", "Laptops", 0, 1),
    ("desktop_cpu", "Desktop / CPU", 0, 2),
    ("printers", "Printers", 0, 3),
    ("scanners", "Scanners", 0, 4),
    ("ups", "UPS", 0, 5),
    ("peripherals", "Peripherals", 1, 6),
    ("networking", "Networking Equipment", 0, 7),
    ("other_equipment", "Other Equipment", 1, 8),
]

DEFAULT_STATUSES = [
    ("Available", "#16a34a"),
    ("Assigned", "#2563eb"),
    ("Under Repair", "#d97706"),
    ("Retired", "#64748b"),
    ("Lost", "#dc2626"),
]

# Category-specific technical specification fields (prevents laptop specs leaking onto printers/UPS)
CATEGORY_SPEC_FIELDS: dict[str, list[tuple[str, str]]] = {
    "laptops": [
        ("processor", "Processor"),
        ("speed", "Clock Speed"),
        ("chipset", "Chipset"),
        ("ram", "RAM"),
        ("ram_type", "RAM Type"),
        ("ram_speed", "RAM Speed"),
        ("ram_slots", "RAM Slots"),
        ("storage_size", "Storage Size"),
        ("storage_model", "HDD / SSD Make & Model"),
        ("dvd_drive", "Optical Drive"),
        ("operating_system", "Operating System"),
        ("office_suite", "Office Suite"),
        ("host_name", "Host Name"),
        ("ip_address", "IP Address"),
        ("mac_address", "Ethernet / Wi-Fi MAC"),
    ],
    "desktops_cpus": [
        ("form_factor", "Form Factor (Desktop / AIO)"),
        ("processor", "Processor"),
        ("speed", "Clock Speed"),
        ("chipset", "Chipset"),
        ("ram", "RAM"),
        ("ram_type", "RAM Type"),
        ("ram_speed", "RAM Speed"),
        ("ram_slots", "RAM Slots"),
        ("storage_size", "HDD / SSD Size"),
        ("storage_model", "HDD / SSD Make & Model"),
        ("cd_drive", "CD / DVD Drive"),
        ("nic", "NIC"),
        ("operating_system", "Operating System"),
        ("office_suite", "Office Suite"),
        ("host_name", "Host Name"),
        ("ip_address", "IP Address"),
        ("mac_address", "MAC Address"),
    ],
    "computers": [
        ("form_factor", "Form Factor (Laptop / Desktop / AIO)"),
        ("processor", "Processor"),
        ("speed", "Clock Speed"),
        ("chipset", "Chipset"),
        ("ram", "RAM"),
        ("ram_type", "RAM Type"),
        ("ram_speed", "RAM Speed"),
        ("ram_slots", "RAM Slots"),
        ("storage_size", "Storage Size"),
        ("storage_model", "HDD / SSD Make & Model"),
        ("operating_system", "Operating System"),
        ("office_suite", "Office Suite"),
        ("host_name", "Host Name"),
        ("ip_address", "IP Address"),
        ("mac_address", "MAC Address"),
    ],
    "printers": [
        ("technology", "Print Technology (Laser / Inkjet / Thermal)"),
        ("toner_model", "Toner / Cartridge Model"),
        ("ip_address", "Network Printer IP"),
        ("duplex_network", "Connectivity / Duplex"),
    ],
    "scanners": [
        ("technology", "Scanner Technology (Flatbed / ADF)"),
        ("connectivity", "Connectivity (USB / Network)"),
    ],
    "printing_scanning": [
        ("technology", "Print / Scan Technology"),
        ("toner_model", "Toner / Cartridge Model (if Printer)"),
        ("connectivity", "Connectivity / Network IP"),
    ],
    "ups": [
        ("capacity_va", "Capacity (VA / KVA)"),
        ("technology", "UPS Topology (Line Interactive / Online)"),
        ("battery_details", "Battery Details"),
    ],
    "other_power": [
        ("capacity_va", "Capacity (VA / KVA / Watts)"),
        ("technology", "Power Technology"),
    ],
    "power_equipment": [
        ("capacity_va", "Capacity (VA / KVA)"),
        ("technology", "Topology / Technology"),
        ("battery_details", "Battery Details"),
    ],
    "peripherals": [
        ("technology", "Technology / Interface"),
        ("capacity_or_size", "Size / Screen / Capacity"),
    ],
    "tvs": [
        ("technology", "Display Technology (LED / Smart TV / Signage)"),
        ("capacity_or_size", "Screen Size (e.g. 43\", 55\", 65\")"),
        ("connectivity", "Connectivity (HDMI / Wi-Fi / LAN)"),
    ],
    "storage_devices": [
        ("device_type", "Device Type (External HDD / SSD)"),
        ("capacity_or_size", "Storage Capacity (e.g. 500 GB, 1 TB, 2 TB)"),
        ("connectivity", "Interface (USB 3.0 / USB-C)"),
    ],
    "hdd": [
        ("device_type", "Device Type (External HDD / Portable Drive)"),
        ("capacity_or_size", "Storage Capacity (e.g. 500 GB, 1 TB, 2 TB)"),
        ("connectivity", "Interface (USB 3.0 / USB-C)"),
    ],
    "ssd": [
        ("device_type", "Device Type (External SSD / Portable Drive)"),
        ("capacity_or_size", "Storage Capacity (e.g. 500 GB, 1 TB, 2 TB)"),
        ("connectivity", "Interface (USB 3.0 / USB-C)"),
    ],
    "networking": [
        ("device_role", "Role (Switch / Access Point / Router)"),
        ("ip_address", "Management IP"),
        ("port_count", "Ports / PoE Info"),
        ("technology", "Technology / Standard"),
    ],
    "other_equipment": [
        ("technology", "Technology / Type"),
        ("ip_address", "IP Address (if networked)"),
    ],
}


@dataclass
class AssetRecord:
    """In-memory representation of a database asset row."""

    id: int | None = None
    asset_tag: str = ""
    category_id: int = 0
    subcategory_id: int | None = None
    manufacturer: str = ""
    model: str = ""
    serial_number: str = ""
    status: str = "Available"
    department_id: int | None = None
    location_id: int | None = None
    assigned_employee_id: int | None = None
    supplier_id: int | None = None
    supply_order_no: str = ""
    purchase_date: str = ""
    install_date: str = ""
    purchase_value: float | None = None
    warranty_start_date: str = ""
    warranty_expiry_date: str = ""
    warranty_type: str = ""
    specs: dict[str, Any] = field(default_factory=dict)
    remarks: str = ""
    source_sheet: str = ""
    source_row: int | None = None
    is_tag_pending: bool = False
    completeness_status: str = "Complete"
    remark_color: str = ""  # '', 'green', 'red', 'blue', 'neutral'
    remark_source: str = ""


def compute_completeness_status(
    *,
    is_tag_pending: bool = False,
    asset_tag: str = "",
    serial_number: str = "",
    manufacturer: str = "",
    model: str = "",
    category_slug: str = "",
    department_present: bool = True,
    needs_review: bool = False,
    unmatched: bool = False,
    duplicate_suspected: bool = False,
) -> str:
    """Compute actionable review status without penalizing optional blank fields."""
    if duplicate_suspected:
        return "Duplicate Suspected"
    if unmatched:
        return "Unmatched"
    if needs_review or category_slug == "uncategorized":
        return "Needs Review"
    return "Complete"
