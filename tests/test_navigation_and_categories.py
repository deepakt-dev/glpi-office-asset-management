"""Tests for v2 category hierarchy, v1->v2 migration, live SQLite counts, and Option A sidebar navigation."""

from __future__ import annotations

import json
import os
from pathlib import Path
import sqlite3
import pytest

from app.core.paths import AppPaths
from app.database.connection import DatabaseManager
from app.database.migrations import _migration_v1, run_migrations
from app.database.repositories.asset_repo import AssetRepository
from app.models.entities import AssetRecord, DEFAULT_CATEGORIES, SUBCATEGORIES_BY_PARENT
from app.services.report_service import ReportService


def test_v1_to_v2_migration_preserves_all_assets_and_relations(tmp_path: Path):
    db_path = tmp_path / "v1_upgrade.db"
    db = DatabaseManager(db_path)

    # Bootstrap an authentic v1 database with assets across old categories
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
        _migration_v1(conn)
        conn.execute("INSERT INTO schema_migrations (version, description) VALUES (1, 'v1_initial_schema')")

        def _cat_id(slug: str) -> int:
            return int(conn.execute("SELECT id FROM asset_categories WHERE slug=?", (slug,)).fetchone()[0])

        def _sub_id(cat_id: int, name: str) -> int:
            return int(
                conn.execute(
                    "SELECT id FROM asset_subcategories WHERE category_id=? AND name=?",
                    (cat_id, name),
                ).fetchone()[0]
            )

        # Seed org + employee + attachment to prove FK preservation
        conn.execute("INSERT INTO departments (name, code) VALUES ('IT', 'IT')")
        dept_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        conn.execute("INSERT INTO employees (full_name, employee_code, department_id) VALUES ('Alice Tester', 'E-01', ?)", (dept_id,))
        emp_id = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])

        c_lap = _cat_id("laptops")
        c_cpu = _cat_id("desktop_cpu")
        c_prt = _cat_id("printers")
        c_scr = _cat_id("scanners")
        c_ups = _cat_id("ups")
        c_per = _cat_id("peripherals")
        c_net = _cat_id("networking")
        c_oth = _cat_id("other_equipment")

        # Simulate authentic pre-v2 subcategories ("External HDDs" & "External SSDs" separated)
        conn.execute("INSERT OR IGNORE INTO asset_subcategories (category_id, slug, name) VALUES (?, 'external_hdds', 'External HDDs')", (c_per,))
        conn.execute("INSERT OR IGNORE INTO asset_subcategories (category_id, slug, name) VALUES (?, 'external_ssds', 'External SSDs')", (c_per,))
        conn.execute("INSERT OR IGNORE INTO asset_subcategories (category_id, slug, name) VALUES (?, 'projectors', 'Projectors')", (c_oth,))
        s_hdd = _sub_id(c_per, "External HDDs")
        s_ssd = _sub_id(c_per, "External SSDs")
        s_proj = _sub_id(c_oth, "Projectors")

        rows = [
            ("LAP-001", c_lap, None, "DELL", "Latitude", "SN-L1", "Assigned", emp_id, dept_id, "{}"),
            ("CPU-001", c_cpu, None, "HP", "ProDesk", "SN-C1", "Available", None, None, "{}"),
            ("PTR-001", c_prt, None, "EPSON", "M200", "SN-P1", "Available", None, None, "{}"),
            ("SCR-001", c_scr, None, "CANON", "LiDE", "SN-S1", "Available", None, None, "{}"),
            ("UPS-001", c_ups, None, "APC", "600VA", "SN-U1", "Available", None, None, "{}"),
            ("HDD-001", c_per, s_hdd, "WD", "Elements", "SN-H1", "Available", None, None, "{}"),
            ("SSD-001", c_per, s_ssd, "SAMSUNG", "T7", "SN-D1", "Available", None, None, "{}"),
            ("NET-001", c_net, None, "ARUBA", "2930F", "SN-N1", "Available", None, None, "{}"),
            ("PRJ-001", c_oth, s_proj, "EPSON", "EB-X06", "SN-J1", "Available", None, None, "{}"),
        ]
        for tag, cid, sid, mfr, mdl, sn, st, eid, did, sp in rows:
            conn.execute(
                """
                INSERT INTO assets (asset_tag, category_id, subcategory_id, manufacturer, model,
                                    serial_number, status, assigned_employee_id, department_id, specs_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (tag, cid, sid, mfr, mdl, sn, st, eid, did, sp),
            )
        lap_aid = int(conn.execute("SELECT id FROM assets WHERE asset_tag='LAP-001'").fetchone()[0])
        conn.execute(
            "INSERT INTO assignments (asset_id, employee_id, department_id, assigned_date, is_active) VALUES (?, ?, ?, '2026-11-01', 1)",
            (lap_aid, emp_id, dept_id),
        )
        conn.execute(
            "INSERT INTO asset_history (asset_id, event_type, summary) VALUES (?, 'ASSIGNED', 'Issued')",
            (lap_aid,),
        )

    # Run v2..v12 migrations
    ver = run_migrations(db)
    assert ver == 12
    assert run_migrations(db) == 12  # idempotent

    repo = AssetRepository(db)
    all_assets = repo.list_assets()
    assert len(all_assets) == 9  # zero records lost or duplicated

    by_tag = {a["asset_tag"]: a for a in all_assets}
    assert by_tag["LAP-001"]["category_slug"] == "computers"
    assert by_tag["LAP-001"]["subcategory_name"] == "Laptops"
    assert by_tag["LAP-001"]["employee_name"] == "Alice Tester"
    assert by_tag["CPU-001"]["category_slug"] == "computers"
    assert by_tag["CPU-001"]["subcategory_name"] == "Desktops / CPUs"
    assert by_tag["PTR-001"]["category_slug"] == "printing_scanning"
    assert by_tag["PTR-001"]["subcategory_name"] == "Printers"
    assert by_tag["SCR-001"]["category_slug"] == "printing_scanning"
    assert by_tag["SCR-001"]["subcategory_name"] == "Scanners"
    assert by_tag["UPS-001"]["category_slug"] == "power_equipment"
    assert by_tag["UPS-001"]["subcategory_name"] == "UPS"
    assert by_tag["HDD-001"]["category_slug"] == "storage_devices"
    assert by_tag["HDD-001"]["subcategory_name"] == "HDD"
    assert by_tag["SSD-001"]["category_slug"] == "storage_devices"
    assert by_tag["SSD-001"]["subcategory_name"] == "SSD"
    assert by_tag["NET-001"]["subcategory_name"] == "Other Networking Equipment"
    assert by_tag["PRJ-001"]["subcategory_name"] == "Miscellaneous Equipment"
    assert json.loads(by_tag["PRJ-001"]["specs_json"])["equipment_type"] == "Projectors"

    # Obsolete v1 categories removed
    assert {c["slug"] for c in repo.list_categories()} == {c[0] for c in DEFAULT_CATEGORIES}


def test_live_navigation_counts_and_parent_child_filtering(app_env):
    svc = app_env["service"]
    repo = svc.assets

    # Empty DB: all counts 0
    counts0 = repo.get_navigation_counts()
    assert counts0["total_assets"] == 0
    assert len(counts0["categories"]) == len(DEFAULT_CATEGORIES)
    for cat in counts0["categories"]:
        assert cat["count"] == 0
        expected_subs = [name for _, name in SUBCATEGORIES_BY_PARENT[cat["slug"]]]
        assert [s["name"] for s in cat["subcategories"]] == expected_subs
        assert all(s["count"] == 0 for s in cat["subcategories"])

    comp_cat = repo.get_category_by_slug("computers")
    lap_sub = next(s for s in repo.list_subcategories(category_slug="computers") if s["slug"] == "laptops")
    cpu_sub = next(s for s in repo.list_subcategories(category_slug="computers") if s["slug"] == "desktops_cpus")
    prt_cat = repo.get_category_by_slug("printing_scanning")
    prt_sub = next(s for s in repo.list_subcategories(category_slug="printing_scanning") if s["slug"] == "printers")

    aid_lap = svc.create_asset(AssetRecord(asset_tag="NAV-LAP-1", category_id=int(comp_cat["id"]), subcategory_id=int(lap_sub["id"])))
    aid_cpu = svc.create_asset(AssetRecord(asset_tag="NAV-CPU-1", category_id=int(comp_cat["id"]), subcategory_id=int(cpu_sub["id"])))
    aid_prt = svc.create_asset(AssetRecord(asset_tag="NAV-PTR-1", category_id=int(prt_cat["id"]), subcategory_id=int(prt_sub["id"])))

    counts1 = repo.get_navigation_counts()
    assert counts1["total_assets"] == 3
    by_slug = {c["slug"]: c for c in counts1["categories"]}
    assert by_slug["computers"]["count"] == 2
    assert sum(s["count"] for s in by_slug["computers"]["subcategories"]) == 2
    assert by_slug["printing_scanning"]["count"] == 1
    assert by_slug["peripherals"]["count"] == 0

    # Parent filter returns both Laptops & Desktops / CPUs
    assert {a["asset_tag"] for a in repo.list_assets(category_slug="computers")} == {"NAV-LAP-1", "NAV-CPU-1"}
    # Child filter returns exact subcategory
    assert [a["asset_tag"] for a in repo.list_assets(category_slug="computers", subcategory_id=int(lap_sub["id"]))] == ["NAV-LAP-1"]
    assert [a["asset_tag"] for a in repo.list_assets(category_slug="computers", subcategory_slug="desktops_cpus")] == ["NAV-CPU-1"]

    # Edit category/subcategory updates counts immediately
    svc.update_asset(AssetRecord(id=aid_cpu, asset_tag="NAV-CPU-1", category_id=int(prt_cat["id"]), subcategory_id=int(prt_sub["id"])))
    counts2 = repo.get_navigation_counts()
    by_slug2 = {c["slug"]: c for c in counts2["categories"]}
    assert by_slug2["computers"]["count"] == 1
    assert by_slug2["printing_scanning"]["count"] == 2

    # Delete updates counts immediately
    svc.delete_assets([aid_lap, aid_prt])
    counts3 = repo.get_navigation_counts()
    assert counts3["total_assets"] == 1

    # ReportService v2 filters work accurately
    rep_svc = ReportService(app_env["db"], app_env["paths"])
    printers_rep = rep_svc.build_report("printers")
    assert [r[0] for r in printers_rep["rows"]] == ["NAV-CPU-1"]


def test_sidebar_option_a_and_mainwindow_ui(app_env):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from app.main import MainWindow

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    win = MainWindow(paths=app_env["paths"])
    try:
        sb = win.sidebar
        # Parent starts collapsed
        assert sb.is_expanded("computers") is False

        # Option A: Clicking parent expands it AND immediately navigates to combined Computers view
        sb.select_programmatically("cat:computers", emit=True)
        assert sb.is_expanded("computers") is True
        assert sb.active_id() == "cat:computers"
        assert win.stack.currentWidget() is win.inventory_view
        assert win.inventory_view.category_slug == "computers"
        assert win.inventory_view.subcategory_id is None

        # Expanded state persists when navigating elsewhere (e.g. Dashboard / Reports)
        win.navigate("dashboard")
        assert sb.is_expanded("computers") is True
        assert sb.active_id() == "dashboard"

        # Clicking Computers again collapses it and still navigates to Computers
        sb.select_programmatically("cat:computers", emit=True)
        assert sb.is_expanded("computers") is False
        assert win.inventory_view.category_slug == "computers"

        # User search filter is preserved when switching between All Assets and Categories
        win.inventory_view.search_edit.setText("SYN")
        win.navigate("all_assets")
        assert win.inventory_view.category_slug == ""
        assert win.inventory_view.search_edit.text() == "SYN"

        # Theme compatibility
        win.apply_theme("light")
        win.apply_theme("dark")
        assert "SidebarScroll" in app.styleSheet()
    finally:
        win.close()
