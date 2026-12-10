"""Versioned SQLite database migrations and reference data seeding."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Callable

from app.database.connection import DatabaseManager
from app.database.schema import SCHEMA_V1_SQL
from app.models.entities import (
    DEFAULT_CATEGORIES,
    DEFAULT_STATUSES,
    PERIPHERAL_SUBCATEGORIES,
    SUBCATEGORIES_BY_PARENT,
    V1_CATEGORIES,
)


def _header_fingerprint(headers: list[str]) -> str:
    norm = sorted({h.strip().lower() for h in headers if h and h.strip()})
    return hashlib.sha256("|".join(norm).encode("utf-8")).hexdigest()[:16]


def _seed_v1_reference_data(conn: sqlite3.Connection) -> None:
    """Seed initial v1 categories, statuses, settings, and org profiles."""
    for slug, name, has_sub, sort_order in V1_CATEGORIES:
        conn.execute(
            """
            INSERT OR IGNORE INTO asset_categories (slug, name, has_subcategories, is_system, sort_order, active)
            VALUES (?, ?, ?, 1, ?, 1)
            """,
            (slug, name, has_sub, sort_order),
        )

    periph_row = conn.execute("SELECT id FROM asset_categories WHERE slug = 'peripherals'").fetchone()
    if periph_row:
        pid = int(periph_row["id"])
        for sub_slug, sub_name in PERIPHERAL_SUBCATEGORIES:
            conn.execute(
                """
                INSERT OR IGNORE INTO asset_subcategories (category_id, slug, name, active)
                VALUES (?, ?, ?, 1)
                """,
                (pid, sub_slug, sub_name),
            )

    for status_name, color_hex in DEFAULT_STATUSES:
        conn.execute(
            """
            INSERT OR IGNORE INTO asset_statuses (name, color_hex, is_system, active)
            VALUES (?, ?, 1, 1)
            """,
            (status_name, color_hex),
        )

    default_settings = {
        "theme": "system",
        "retain_import_copies": "1",
        "default_asset_prefix": "AST",
        "warranty_alert_days": "60",
    }
    for k, v in default_settings.items():
        conn.execute(
            "INSERT OR IGNORE INTO app_settings (key, value) VALUES (?, ?)",
            (k, v),
        )

    builtin_profiles = [
        {
            "name": "Org Master - CPU Sheet",
            "description": "Desktop / CPU master worksheet (header row 1)",
            "worksheet_name": "CPU",
            "header_row": 1,
            "category_slug": "desktop_cpu",
            "subcategory_name": "",
            "mapping": {
                "ASSET ID": "asset_tag",
                "CPU Sl No": "serial_number",
                "Make": "manufacturer",
                "Model": "model",
                "Install date": "install_date",
                "Supplied By": "supplier",
                "Supply Order No": "supply_order_no",
                "Warranty / AMC": "warranty_type",
                "Wrnty / AMA:WC date": "warranty_expiry_date",
                "REMARKS": "remarks",
                "Processor": "spec.processor",
                "Speed": "spec.speed",
                "Chipset": "spec.chipset",
                "RAM": "spec.ram",
                "RAM Type": "spec.ram_type",
                "RAM SPEED": "spec.ram_speed",
                "RAM Slots": "spec.ram_slots",
                "HDD Size": "spec.storage_size",
                "HDD Make & Model": "spec.storage_model",
                "CD Drive": "spec.cd_drive",
                "NIC": "spec.nic",
                "Operating System": "spec.operating_system",
                "Office Suite": "spec.office_suite",
            },
        },
        {
            "name": "Org Master - LAPTOP Sheet",
            "description": "Laptops master worksheet (header row 1)",
            "worksheet_name": "LAPTOP",
            "header_row": 1,
            "category_slug": "laptops",
            "subcategory_name": "",
            "mapping": {
                "LAPTOP - ID": "asset_tag",
                "LAP Sl No": "serial_number",
                "Make": "manufacturer",
                "Model": "model",
                "Install date": "install_date",
                "Supplied By": "supplier",
                "Supply Order No": "supply_order_no",
                "Warranty / AMC": "warranty_type",
                "Wrnty / AMC date": "warranty_expiry_date",
                "REMARKS": "remarks",
                "Processor": "spec.processor",
                "Speed": "spec.speed",
                "Chipset": "spec.chipset",
                "RAM": "spec.ram",
                "RAM Type": "spec.ram_type",
                "RAM SPEED": "spec.ram_speed",
                "RAM Slots": "spec.ram_slots",
                "HDD Size": "spec.storage_size",
                "HDD Make & Model": "spec.storage_model",
                "DVD Drive": "spec.dvd_drive",
                "Operating System": "spec.operating_system",
                "Office Suite": "spec.office_suite",
            },
        },
        {
            "name": "Org Master - PTR (Printers)",
            "description": "Printers master worksheet",
            "worksheet_name": "PTR",
            "header_row": 1,
            "category_slug": "printers",
            "subcategory_name": "",
            "mapping": {
                "PTR  ID": "asset_tag",
                "PTR Sl No": "serial_number",
                "MAKE": "manufacturer",
                "Model": "model",
                "Technology": "spec.technology",
                "TONER": "spec.toner_model",
                "Install date": "install_date",
                "Supplied By": "supplier",
                "Supply Order No": "supply_order_no",
                "Warranty / AMC": "warranty_type",
                "Wrnty / AMC date": "warranty_expiry_date",
            },
        },
        {
            "name": "Org Master - SCR (Scanners)",
            "description": "Scanners master worksheet",
            "worksheet_name": "SCR",
            "header_row": 1,
            "category_slug": "scanners",
            "subcategory_name": "",
            "mapping": {
                "Scanner - ID": "asset_tag",
                "SCNR Sl No": "serial_number",
                "Make": "manufacturer",
                "Model": "model",
                "Technology": "spec.technology",
                "Install date": "install_date",
                "Supplied By": "supplier",
                "Supply Order No": "supply_order_no",
                "Warranty / AMC": "warranty_type",
                "Wrnty / AMC date": "warranty_expiry_date",
                "REMARKS": "remarks",
            },
        },
        {
            "name": "Org Master - UPS",
            "description": "Desktop UPS master worksheet",
            "worksheet_name": "UPS",
            "header_row": 1,
            "category_slug": "ups",
            "subcategory_name": "",
            "mapping": {
                "UPS - ID": "asset_tag",
                "UPS Sl. No": "serial_number",
                "Make": "manufacturer",
                "Model": "model",
                "Capacity": "spec.capacity_va",
                "Technology": "spec.technology",
                "Install date": "install_date",
                "Supplied By": "supplier",
                "Supply Order No": "supply_order_no",
                "Warranty / AMC": "warranty_type",
                "Wrnty / AMC date": "warranty_expiry_date",
                "REMARK": "remarks",
            },
        },
        {
            "name": "Org Master - MON (Monitors)",
            "description": "Monitors master worksheet -> Peripherals / Monitors",
            "worksheet_name": "MON",
            "header_row": 1,
            "category_slug": "peripherals",
            "subcategory_name": "Monitors",
            "mapping": {
                "MON - ID": "asset_tag",
                "MON SL No": "serial_number",
                "Make": "manufacturer",
                "Model": "model",
                "Technology": "spec.technology",
                "Install date": "install_date",
                "Supplied By": "supplier",
                "Supply Order No": "supply_order_no",
                "Warranty / AMC": "warranty_type",
                "Wrnty / AMC date": "warranty_expiry_date",
                "REMARKS": "remarks",
            },
        },
        {
            "name": "Org Master - KBD (Keyboards)",
            "description": "Keyboards master worksheet -> Peripherals / Keyboards",
            "worksheet_name": "KBD",
            "header_row": 1,
            "category_slug": "peripherals",
            "subcategory_name": "Keyboards",
            "mapping": {
                "KBD - ID": "asset_tag",
                "KBD Sl No": "serial_number",
                "Make": "manufacturer",
                "Model": "model",
                "Install date": "install_date",
                "Supplied By": "supplier",
                "Supply Order No": "supply_order_no",
                "Warranty / AMC": "warranty_type",
                "Wrnty / AMC date": "warranty_expiry_date",
                "REMAKRS": "remarks",
            },
        },
        {
            "name": "Org Master - MSE (Mouse)",
            "description": "Mouse master worksheet -> Peripherals / Mouse",
            "worksheet_name": "MSE",
            "header_row": 1,
            "category_slug": "peripherals",
            "subcategory_name": "Mouse",
            "mapping": {
                "MSE - ID": "asset_tag",
                "MSE Sl. No": "serial_number",
                "Make": "manufacturer",
                "Model": "model",
                "Technology": "spec.technology",
                "Install date": "install_date",
                "Supplied By": "supplier",
                "Supply Order No": "supply_order_no",
                "Warranty / AMC": "warranty_type",
                "Wrnty / AMC date": "warranty_expiry_date",
            },
        },
        {
            "name": "Org Master - HDD (External HDDs)",
            "description": "External Hard Drives -> Peripherals / External HDDs",
            "worksheet_name": "HDD",
            "header_row": 1,
            "category_slug": "peripherals",
            "subcategory_name": "External HDDs",
            "mapping": {
                "HDD  ID": "asset_tag",
                "SERIAL NUMBER": "serial_number",
                "MAKE": "manufacturer",
                "MODEL": "model",
                "SIZE": "spec.capacity_or_size",
                "Install date": "install_date",
                "Supplied By": "supplier",
                "Supply Order No": "supply_order_no",
                "Warranty / AMC": "warranty_type",
                "Wrnty / AMA:WC date": "warranty_expiry_date",
            },
        },
    ]

    for prof in builtin_profiles:
        fp = _header_fingerprint(list(prof["mapping"].keys()))
        conn.execute(
            """
            INSERT OR IGNORE INTO import_profiles
            (name, description, worksheet_name, header_row, category_slug, subcategory_name,
             column_mapping_json, transforms_json, date_format_rule, header_fingerprint)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'AUTO', ?)
            """,
            (
                prof["name"],
                prof["description"],
                prof["worksheet_name"],
                prof["header_row"],
                prof["category_slug"],
                prof["subcategory_name"],
                json.dumps(prof["mapping"]),
                json.dumps({"trim": True, "preserve_leading_zeros": True, "clear_placeholders": True}),
                fp,
            ),
        )


def _migration_v1(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_V1_SQL)
    _seed_v1_reference_data(conn)


def _get_or_create_subcat(conn: sqlite3.Connection, cat_id: int, sub_slug: str, sub_name: str) -> int:
    row = conn.execute(
        "SELECT id FROM asset_subcategories WHERE category_id = ? AND (slug = ? OR name = ? COLLATE NOCASE)",
        (cat_id, sub_slug, sub_name),
    ).fetchone()
    if row:
        sid = int(row["id"])
        conn.execute(
            "UPDATE asset_subcategories SET slug = ?, name = ?, active = 1 WHERE id = ?",
            (sub_slug, sub_name, sid),
        )
        return sid
    cur = conn.execute(
        "INSERT INTO asset_subcategories (category_id, slug, name, active) VALUES (?, ?, ?, 1)",
        (cat_id, sub_slug, sub_name),
    )
    return int(cur.lastrowid)


def _migration_v2(conn: sqlite3.Connection) -> None:
    """
    Migrate v1 flat categories into the 6-parent / 25-child expandable category hierarchy
    while preserving all assets, serial numbers, assignments, history, and attachments.
    """
    parent_ids: dict[str, int] = {}
    for slug, name, has_sub, sort_order in DEFAULT_CATEGORIES:
        existing = conn.execute("SELECT id FROM asset_categories WHERE slug = ?", (slug,)).fetchone()
        if existing:
            pid = int(existing["id"])
            conn.execute(
                "UPDATE asset_categories SET name = ?, has_subcategories = ?, sort_order = ?, active = 1 WHERE id = ?",
                (name, has_sub, sort_order, pid),
            )
        else:
            cur = conn.execute(
                "INSERT INTO asset_categories (slug, name, has_subcategories, is_system, sort_order, active) VALUES (?, ?, ?, 1, ?, 1)",
                (slug, name, has_sub, sort_order),
            )
            pid = int(cur.lastrowid)
        parent_ids[slug] = pid

    subcat_ids: dict[tuple[str, str], int] = {}
    for parent_slug, subs in SUBCATEGORIES_BY_PARENT.items():
        pid = parent_ids[parent_slug]
        for sub_slug, sub_name in subs:
            subcat_ids[(parent_slug, sub_slug)] = _get_or_create_subcat(conn, pid, sub_slug, sub_name)

    # 1. Migrate legacy v1 flat categories into parent + subcategory
    legacy_cat_map = {
        "laptops": ("computers", "laptops"),
        "desktop_cpu": ("computers", "desktops_cpus"),
        "printers": ("printing_scanning", "printers"),
        "scanners": ("printing_scanning", "scanners"),
        "ups": ("power_equipment", "ups"),
    }
    for old_slug, (new_parent, new_sub) in legacy_cat_map.items():
        old_row = conn.execute("SELECT id FROM asset_categories WHERE slug = ?", (old_slug,)).fetchone()
        if old_row:
            old_id = int(old_row["id"])
            new_pid = parent_ids[new_parent]
            new_sid = subcat_ids[(new_parent, new_sub)]
            conn.execute(
                "UPDATE assets SET category_id = ?, subcategory_id = ? WHERE category_id = ?",
                (new_pid, new_sid, old_id),
            )
            conn.execute("DELETE FROM asset_categories WHERE id = ?", (old_id,))

    # 2. Migrate External HDDs & External SSDs -> External HDDs / SSDs
    periph_pid = parent_ids["peripherals"]
    hdd_ssd_sid = subcat_ids[("peripherals", "external_hdds_ssds")]
    for old_sub in ("external_hdds", "external_ssds"):
        row = conn.execute(
            "SELECT id FROM asset_subcategories WHERE category_id = ? AND slug = ?",
            (periph_pid, old_sub),
        ).fetchone()
        if row:
            conn.execute("UPDATE assets SET subcategory_id = ? WHERE subcategory_id = ?", (hdd_ssd_sid, int(row["id"])))
            conn.execute("DELETE FROM asset_subcategories WHERE id = ?", (int(row["id"]),))

    # Ensure no peripheral asset has NULL subcategory_id
    conn.execute(
        "UPDATE assets SET subcategory_id = ? WHERE category_id = ? AND subcategory_id IS NULL",
        (subcat_ids[("peripherals", "other_peripherals")], periph_pid),
    )

    # 3. Ensure networking assets without subcategory map to Other Networking Equipment
    conn.execute(
        "UPDATE assets SET subcategory_id = ? WHERE category_id = ? AND subcategory_id IS NULL",
        (subcat_ids[("networking", "other_networking")], parent_ids["networking"]),
    )

    # 4. Migrate legacy Other Equipment subcategories into Miscellaneous Equipment (preserving subtype in specs_json)
    other_pid = parent_ids["other_equipment"]
    misc_sid = subcat_ids[("other_equipment", "miscellaneous_equipment")]
    old_other_subs = conn.execute(
        "SELECT id, slug, name FROM asset_subcategories WHERE category_id = ? AND slug != 'miscellaneous_equipment'",
        (other_pid,),
    ).fetchall()
    for os_row in old_other_subs:
        os_id = int(os_row["id"])
        os_name = str(os_row["name"])
        if os_row["slug"] != "other_misc":
            affected = conn.execute("SELECT id, specs_json FROM assets WHERE subcategory_id = ?", (os_id,)).fetchall()
            for arow in affected:
                try:
                    sp = json.loads(arow["specs_json"] or "{}")
                except Exception:
                    sp = {}
                if "equipment_type" not in sp:
                    sp["equipment_type"] = os_name
                    conn.execute("UPDATE assets SET specs_json = ? WHERE id = ?", (json.dumps(sp), int(arow["id"])))
        conn.execute("UPDATE assets SET subcategory_id = ? WHERE subcategory_id = ?", (misc_sid, os_id))
        conn.execute("DELETE FROM asset_subcategories WHERE id = ?", (os_id,))

    conn.execute(
        "UPDATE assets SET subcategory_id = ? WHERE category_id = ? AND subcategory_id IS NULL",
        (misc_sid, other_pid),
    )

    # 5. Update built-in import profiles to v2 category hierarchy
    profile_updates = [
        ("Org Master - CPU Sheet", "computers", "Desktops / CPUs"),
        ("Org Master - LAPTOP Sheet", "computers", "Laptops"),
        ("Org Master - PTR (Printers)", "printing_scanning", "Printers"),
        ("Org Master - SCR (Scanners)", "printing_scanning", "Scanners"),
        ("Org Master - UPS", "power_equipment", "UPS"),
        ("Org Master - HDD (External HDDs)", "peripherals", "External HDDs / SSDs"),
    ]
    for pname, cslug, sname in profile_updates:
        conn.execute(
            "UPDATE import_profiles SET category_slug = ?, subcategory_name = ? WHERE name = ?",
            (cslug, sname, pname),
        )


def _migration_v3(conn: sqlite3.Connection) -> None:
    """Add pending tag & completeness tracking plus Uncategorized category for permissive imports."""
    cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(assets)").fetchall()}
    if "is_tag_pending" not in cols:
        conn.execute("ALTER TABLE assets ADD COLUMN is_tag_pending INTEGER NOT NULL DEFAULT 0")
    if "completeness_status" not in cols:
        conn.execute("ALTER TABLE assets ADD COLUMN completeness_status TEXT NOT NULL DEFAULT 'Complete'")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_completeness ON assets(completeness_status, is_deleted)")

    # Ensure Uncategorized parent + child exist
    conn.execute(
        """
        INSERT OR IGNORE INTO asset_categories (slug, name, has_subcategories, sort_order, active)
        VALUES ('uncategorized', 'Uncategorized', 1, 7, 1)
        """
    )
    uncat_id = int(conn.execute("SELECT id FROM asset_categories WHERE slug = 'uncategorized'").fetchone()["id"])
    conn.execute(
        """
        INSERT OR IGNORE INTO asset_subcategories (category_id, slug, name, active)
        VALUES (?, 'uncategorized_review', 'Uncategorized / Needs Review', 1)
        """,
        (uncat_id,),
    )

    # Backfill completeness_status accurately for existing assets
    conn.execute(
        """
        UPDATE assets
        SET completeness_status = CASE
            WHEN category_id = ? THEN 'Needs Review'
            WHEN is_tag_pending = 1
              OR TRIM(serial_number) = ''
              OR TRIM(manufacturer) = ''
              OR TRIM(model) = ''
              OR department_id IS NULL THEN 'Incomplete'
            ELSE 'Complete'
        END
        WHERE is_deleted = 0
        """,
        (uncat_id,),
    )


def _migration_v4(conn: sqlite3.Connection) -> None:
    """Add unmatched_assignments table so USER DETAIL references to missing assets are retained for review."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS unmatched_assignments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_sheet TEXT NOT NULL DEFAULT 'USER DETAIL',
            source_row INTEGER,
            asset_tag_ref TEXT NOT NULL,
            expected_category_slug TEXT NOT NULL DEFAULT 'uncategorized',
            expected_subcategory_name TEXT NOT NULL DEFAULT '',
            employee_id INTEGER REFERENCES employees(id) ON DELETE SET NULL,
            employee_name TEXT NOT NULL DEFAULT '',
            employee_code TEXT NOT NULL DEFAULT '',
            designation TEXT NOT NULL DEFAULT '',
            department_name TEXT NOT NULL DEFAULT '',
            location_name TEXT NOT NULL DEFAULT '',
            ip_address TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Unmatched',
            resolved_asset_id INTEGER REFERENCES assets(id) ON DELETE SET NULL,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(source_sheet, source_row, asset_tag_ref)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_unmatched_status ON unmatched_assignments(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_unmatched_tag ON unmatched_assignments(asset_tag_ref COLLATE NOCASE)")


MIGRATIONS: list[tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "Initial relational schema, categories, subcategories, statuses, and built-in import profiles", _migration_v1),
    (2, "Hierarchical 6-parent / 25-child category architecture with non-destructive asset migration", _migration_v2),
    (3, "Uncategorized category, pending asset tags, and data completeness tracking", _migration_v3),
    (4, "Unmatched assignment references table for USER DETAIL review without false hardware", _migration_v4),
]


def run_migrations(db: DatabaseManager) -> int:
    """Apply all pending versioned migrations inside transactions; return final schema version."""
    with db.transaction() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                description TEXT NOT NULL,
                applied_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        applied = {
            int(r["version"])
            for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
        }
        for ver, desc, fn in MIGRATIONS:
            if ver not in applied:
                fn(conn)
                conn.execute(
                    "INSERT INTO schema_migrations (version, description) VALUES (?, ?)",
                    (ver, desc),
                )
        row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
        return int(row["v"] or 0)
