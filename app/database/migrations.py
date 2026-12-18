"""Versioned SQLite database migrations and reference data seeding."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import TYPE_CHECKING, Callable

from app.database.connection import DatabaseManager
from app.database.schema import SCHEMA_V1_SQL
from app.models.entities import (
    DEFAULT_CATEGORIES,
    DEFAULT_STATUSES,
    PERIPHERAL_SUBCATEGORIES,
    SUBCATEGORIES_BY_PARENT,
    V1_CATEGORIES,
)

if TYPE_CHECKING:
    from app.core.paths import AppPaths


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
    hdd_ssd_sid = subcat_ids.get(("peripherals", "external_hdds_ssds")) or _get_or_create_subcat(
        conn, periph_pid, "external_hdds_ssds", "External HDDs / SSDs"
    )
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


def _migration_v5(conn: sqlite3.Connection) -> None:
    """Add Monthly Update/Full Import batch columns, Storage Devices (HDD/SSD), and backup retention setting."""
    bcols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(import_batches)").fetchall()}
    for col, ddl in [
        ("import_mode", "TEXT NOT NULL DEFAULT 'Full Import'"),
        ("new_assets_count", "INTEGER NOT NULL DEFAULT 0"),
        ("updated_assets_count", "INTEGER NOT NULL DEFAULT 0"),
        ("assignments_changed_count", "INTEGER NOT NULL DEFAULT 0"),
        ("incomplete_count", "INTEGER NOT NULL DEFAULT 0"),
    ]:
        if col not in bcols:
            conn.execute(f"ALTER TABLE import_batches ADD COLUMN {col} {ddl}")

    conn.execute(
        """
        INSERT OR IGNORE INTO asset_categories (slug, name, has_subcategories, sort_order, active)
        VALUES ('storage_devices', 'Storage Devices', 1, 4, 1)
        """
    )
    stor_id = int(conn.execute("SELECT id FROM asset_categories WHERE slug = 'storage_devices'").fetchone()["id"])
    conn.execute(
        "INSERT OR IGNORE INTO asset_subcategories (category_id, slug, name, active) VALUES (?, 'hdd', 'HDD', 1)",
        (stor_id,),
    )
    conn.execute(
        "INSERT OR IGNORE INTO asset_subcategories (category_id, slug, name, active) VALUES (?, 'ssd', 'SSD', 1)",
        (stor_id,),
    )
    hdd_id = int(conn.execute("SELECT id FROM asset_subcategories WHERE category_id = ? AND slug = 'hdd'", (stor_id,)).fetchone()["id"])
    ssd_id = int(conn.execute("SELECT id FROM asset_subcategories WHERE category_id = ? AND slug = 'ssd'", (stor_id,)).fetchone()["id"])

    # Migrate existing external_hdds_ssds assets cleanly into Storage Devices -> HDD / SSD
    old_sub = conn.execute(
        "SELECT id FROM asset_subcategories WHERE slug = 'external_hdds_ssds'"
    ).fetchone()
    if old_sub:
        old_sub_id = int(old_sub["id"])
        rows = conn.execute(
            "SELECT id, asset_tag, model, remarks, specs_json FROM assets WHERE subcategory_id = ?",
            (old_sub_id,),
        ).fetchall()
        for r in rows:
            blob = f"{r['asset_tag']} {r['model']} {r['remarks']} {r['specs_json']}".lower()
            target_sub = ssd_id if "ssd" in blob else hdd_id
            conn.execute(
                "UPDATE assets SET category_id = ?, subcategory_id = ? WHERE id = ?",
                (stor_id, target_sub, int(r["id"])),
            )
        conn.execute("DELETE FROM asset_subcategories WHERE id = ?", (old_sub_id,))

    # Update sort orders & built-in HDD import profile
    for slug, order in [("networking", 5), ("power_equipment", 6), ("other_equipment", 7), ("uncategorized", 8)]:
        conn.execute("UPDATE asset_categories SET sort_order = ? WHERE slug = ?", (order, slug))
    conn.execute(
        "UPDATE import_profiles SET category_slug = 'storage_devices', subcategory_name = 'HDD' WHERE name = 'Org Master - HDD (External HDDs)'"
    )
    conn.execute(
        "INSERT OR IGNORE INTO app_settings (key, value) VALUES ('backup_retention_count', '10')"
    )


def _migration_v6(conn: sqlite3.Connection) -> None:
    """Deactivate Under Repair status in UI dropdowns (preserving records) and add remark color/source columns."""
    acols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(assets)").fetchall()}
    if "remark_color" not in acols:
        conn.execute("ALTER TABLE assets ADD COLUMN remark_color TEXT NOT NULL DEFAULT ''")
    if "remark_source" not in acols:
        conn.execute("ALTER TABLE assets ADD COLUMN remark_source TEXT NOT NULL DEFAULT ''")

    # Remove 'Under Repair' from active status dropdowns without deleting historical data
    conn.execute("UPDATE asset_statuses SET active = 0 WHERE name = 'Under Repair'")

    # Flag any existing 'Under Repair' assets for operator status decision without auto-converting them
    conn.execute(
        """
        UPDATE assets
        SET completeness_status = 'Needs Review'
        WHERE status = 'Under Repair' AND is_deleted = 0
        """
    )


def _migration_v7(conn: sqlite3.Connection) -> None:
    """Add asset_remarks table for multi-note & Excel cell-comment storage with full traceability."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS asset_remarks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
            note_text TEXT NOT NULL,
            note_color TEXT NOT NULL DEFAULT 'neutral',
            note_type TEXT NOT NULL DEFAULT 'remark',
            source_workbook TEXT NOT NULL DEFAULT '',
            source_sheet TEXT NOT NULL DEFAULT '',
            source_cell TEXT NOT NULL DEFAULT '',
            source_row INTEGER,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(asset_id, note_text, source_sheet, source_cell)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_asset_remarks_asset ON asset_remarks(asset_id, id DESC)")

    # Backfill existing non-empty asset remarks without losing anything
    rows = conn.execute(
        """
        SELECT id, remarks, remark_color, remark_source, source_sheet, source_row
        FROM assets
        WHERE TRIM(remarks) != '' AND is_deleted = 0
        """
    ).fetchall()
    for r in rows:
        src = str(r["remark_source"] or "")
        wb_name = src.split("|", 1)[0].strip() if "|" in src else ""
        conn.execute(
            """
            INSERT OR IGNORE INTO asset_remarks (
                asset_id, note_text, note_color, note_type, source_workbook, source_sheet, source_cell, source_row
            ) VALUES (?, ?, ?, 'remark', ?, ?, '', ?)
            """,
            (
                int(r["id"]),
                str(r["remarks"]).strip(),
                str(r["remark_color"] or "neutral") or "neutral",
                wb_name,
                str(r["source_sheet"] or ""),
                r["source_row"],
            ),
        )


def _migration_v8(conn: sqlite3.Connection) -> None:
    """Add note_author to asset_remarks so Excel Note and Threaded Comment authors are preserved."""
    cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(asset_remarks)").fetchall()}
    if "note_author" not in cols:
        conn.execute("ALTER TABLE asset_remarks ADD COLUMN note_author TEXT NOT NULL DEFAULT ''")


def _migration_v9(conn: sqlite3.Connection) -> None:
    """Add normalized content fingerprint, undo metadata on import_batches, and import_change_journal."""
    cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(import_batches)").fetchall()}
    if "content_fingerprint" not in cols:
        conn.execute("ALTER TABLE import_batches ADD COLUMN content_fingerprint TEXT NOT NULL DEFAULT ''")
    if "undone_at" not in cols:
        conn.execute("ALTER TABLE import_batches ADD COLUMN undone_at TEXT NOT NULL DEFAULT ''")
    if "undo_report_json" not in cols:
        conn.execute("ALTER TABLE import_batches ADD COLUMN undo_report_json TEXT NOT NULL DEFAULT '{}'")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS import_change_journal (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            batch_id INTEGER NOT NULL REFERENCES import_batches(id) ON DELETE CASCADE,
            seq INTEGER NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id INTEGER NOT NULL,
            action_type TEXT NOT NULL,
            changed_fields_json TEXT NOT NULL DEFAULT '[]',
            before_state_json TEXT NOT NULL DEFAULT '{}',
            after_state_json TEXT NOT NULL DEFAULT '{}',
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_journal_batch ON import_change_journal(batch_id, seq)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_journal_entity ON import_change_journal(entity_type, entity_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_batches_sha ON import_batches(file_sha256)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_batches_content_fp ON import_batches(content_fingerprint)")


def _migration_v10(conn: sqlite3.Connection) -> None:
    cat_cols = {row[1] for row in conn.execute("PRAGMA table_info(asset_categories)").fetchall()}
    if "description" not in cat_cols:
        conn.execute("ALTER TABLE asset_categories ADD COLUMN description TEXT NOT NULL DEFAULT ''")
    if "icon_text" not in cat_cols:
        conn.execute("ALTER TABLE asset_categories ADD COLUMN icon_text TEXT NOT NULL DEFAULT ''")

    sub_cols = {row[1] for row in conn.execute("PRAGMA table_info(asset_subcategories)").fetchall()}
    if "description" not in sub_cols:
        conn.execute("ALTER TABLE asset_subcategories ADD COLUMN description TEXT NOT NULL DEFAULT ''")


def _note_fingerprint(note_text: str, note_author: str = "") -> str:
    norm_text = " ".join((note_text or "").strip().split())
    norm_author = (note_author or "").strip().lower()
    return hashlib.sha256(f"{norm_text}|{norm_author}".encode("utf-8")).hexdigest()[:24]


def _migration_v11(conn: sqlite3.Connection) -> None:
    """Add Excel Note synchronisation metadata columns to asset_remarks safely."""
    cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(asset_remarks)").fetchall()}
    if "note_fingerprint" not in cols:
        conn.execute("ALTER TABLE asset_remarks ADD COLUMN note_fingerprint TEXT NOT NULL DEFAULT ''")
    if "source_identity" not in cols:
        conn.execute("ALTER TABLE asset_remarks ADD COLUMN source_identity TEXT NOT NULL DEFAULT ''")
    if "previous_note_text" not in cols:
        conn.execute("ALTER TABLE asset_remarks ADD COLUMN previous_note_text TEXT NOT NULL DEFAULT ''")
    if "synced_at" not in cols:
        conn.execute("ALTER TABLE asset_remarks ADD COLUMN synced_at TEXT NOT NULL DEFAULT ''")

    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_asset_remarks_source
        ON asset_remarks(asset_id, source_identity, note_type)
        """
    )

    existing = conn.execute(
        """
        SELECT id, note_text, note_author, source_sheet, source_cell, note_type,
               note_fingerprint, source_identity
        FROM asset_remarks
        """
    ).fetchall()
    for row in existing:
        fp = str(row["note_fingerprint"] or "").strip() or _note_fingerprint(
            str(row["note_text"] or ""), str(row["note_author"] or "")
        )
        sheet = str(row["source_sheet"] or "").strip()
        cell = str(row["source_cell"] or "").strip().upper()
        ntype = str(row["note_type"] or "remark").strip()
        src_id = str(row["source_identity"] or "").strip() or f"{sheet}|{cell}|{ntype}"
        conn.execute(
            """
            UPDATE asset_remarks
            SET note_fingerprint = ?, source_identity = ?
            WHERE id = ?
            """,
            (fp, src_id, int(row["id"])),
        )


def _migration_v12(conn: sqlite3.Connection) -> None:
    """Add dedicated recovery_history table separate from ordinary import_batches."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS recovery_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            recovery_at TEXT NOT NULL DEFAULT (datetime('now')),
            recovery_type TEXT NOT NULL,
            source_summary TEXT NOT NULL DEFAULT '',
            source_batch_ids_json TEXT NOT NULL DEFAULT '[]',
            source_backup_file TEXT NOT NULL DEFAULT '',
            safety_backup_path TEXT NOT NULL DEFAULT '',
            records_affected INTEGER NOT NULL DEFAULT 0,
            outcome TEXT NOT NULL DEFAULT '',
            conflicts_count INTEGER NOT NULL DEFAULT 0,
            details_json TEXT NOT NULL DEFAULT '{}',
            actor TEXT NOT NULL DEFAULT 'Local Operator'
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_recovery_history_at
        ON recovery_history(id DESC, recovery_at DESC)
        """
    )


MIGRATIONS: list[tuple[int, str, Callable[[sqlite3.Connection], None]]] = [
    (1, "Initial relational schema, categories, subcategories, statuses, and built-in import profiles", _migration_v1),
    (2, "Hierarchical 6-parent / 25-child category architecture with non-destructive asset migration", _migration_v2),
    (3, "Uncategorized category, pending asset tags, and data completeness tracking", _migration_v3),
    (4, "Unmatched assignment references table for USER DETAIL review without false hardware", _migration_v4),
    (5, "Monthly Update/Full Import history columns, Storage Devices (HDD/SSD), and backup retention", _migration_v5),
    (6, "Deactivate Under Repair UI status safely and add remark_color/remark_source traceability", _migration_v6),
    (7, "Add asset_remarks table for multi-note & Excel cell-comment traceability", _migration_v7),
    (8, "Add note_author column to asset_remarks for Excel Note & Threaded Comment author attribution", _migration_v8),
    (9, "Add import_change_journal, duplicate content fingerprints, and Undo metadata on import_batches", _migration_v9),
    (10, "Add optional description and icon_text metadata columns to categories and subcategories", _migration_v10),
    (11, "Add Excel Note synchronisation fingerprints, source identity, and update history on asset_remarks", _migration_v11),
    (12, "Add dedicated recovery_history table for Database Recovery Center auditability", _migration_v12),
]

CURRENT_SCHEMA_VERSION: int = MIGRATIONS[-1][0]


def _infer_backup_paths(db_path: Path) -> "AppPaths":
    """Resolve safe local AppPaths matching the target database directory."""
    from app.core.paths import AppPaths

    data_dir = db_path.parent
    is_lower_data = data_dir.name.lower() == "data"
    root = data_dir.parent if is_lower_data else data_dir
    if data_dir.name == "Data":
        return AppPaths(
            root=root,
            data_dir=data_dir,
            db_path=db_path,
            documents_dir=data_dir / "attachments",
            import_copies_dir=data_dir / "import_history" / "copies",
            backups_dir=root / "Backups",
            reports_dir=root / "reports",
            exports_dir=root / "exports",
            logs_dir=root / "logs",
            config_dir=data_dir / "configuration",
            is_portable=True,
        )
    return AppPaths(
        root=root,
        data_dir=data_dir,
        db_path=db_path,
        documents_dir=root / "documents",
        import_copies_dir=root / "import_copies",
        backups_dir=root / "backups",
        reports_dir=root / "reports",
        exports_dir=root / "exports",
        logs_dir=root / "logs",
    )


def _inspect_pending_migrations(db: DatabaseManager) -> tuple[bool, int, list[int]]:
    """Return (has_existing_tables, current_version, pending_versions) without altering schema."""
    if not db.db_path.exists() or db.db_path.stat().st_size == 0:
        return False, 0, [ver for ver, _, _ in MIGRATIONS]
    with db.read_conn() as conn:
        tables = {
            str(r[0])
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        if not tables:
            return False, 0, [ver for ver, _, _ in MIGRATIONS]
        applied: set[int] = set()
        if "schema_migrations" in tables:
            applied = {
                int(r["version"])
                for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
        cur_ver = max(applied) if applied else 0
        pending = [ver for ver, _, _ in MIGRATIONS if ver not in applied]
        return True, cur_ver, pending


def run_migrations(
    db: DatabaseManager,
    *,
    paths: "AppPaths | None" = None,
    auto_backup: bool = True,
) -> int:
    """
    Apply all pending versioned migrations inside transactions; return final schema version.

    When upgrading an existing database with pending migrations and ``auto_backup=True``,
    creates and verifies a SQLite-safe pre-migration backup first and aborts on backup failure.
    """
    has_existing, cur_ver, pending = _inspect_pending_migrations(db)
    if has_existing and pending and auto_backup:
        from app.services.backup_service import BackupError, BackupService

        eff_paths = paths if paths is not None and paths.db_path == db.db_path else _infer_backup_paths(db.db_path)
        target_ver = max(pending)
        try:
            BackupService(db, eff_paths).create_backup(
                label=f"pre_migration_v{cur_ver}_to_v{target_ver}",
                apply_retention=False,
                reason=f"Automatic pre-migration backup (v{cur_ver} -> v{target_ver})",
            )
        except Exception as exc:
            if isinstance(exc, BackupError):
                raise
            raise BackupError(
                f"Schema migration v{cur_ver} -> v{target_ver} was cancelled because "
                f"its safety backup could not be created/verified: {exc}"
            ) from exc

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
        # Ensure built-in Peripherals -> TVs subcategory exists cleanly without altering existing asset rows
        periph_row = conn.execute("SELECT id FROM asset_categories WHERE slug = 'peripherals'").fetchone()
        if periph_row:
            pid = int(periph_row["id"])
            existing_tv = conn.execute(
                "SELECT id FROM asset_subcategories WHERE category_id = ? AND (slug = 'tvs' OR LOWER(name) IN ('tvs', 'tv'))",
                (pid,),
            ).fetchone()
            if not existing_tv:
                conn.execute(
                    "INSERT OR IGNORE INTO asset_subcategories (category_id, slug, name, active) VALUES (?, 'tvs', 'TVs', 1)",
                    (pid,),
                )
        row = conn.execute("SELECT MAX(version) AS v FROM schema_migrations").fetchone()
        return int(row["v"] or 0)
