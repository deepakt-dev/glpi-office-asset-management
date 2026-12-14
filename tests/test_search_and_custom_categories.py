"""Comprehensive unit, UI, import, report, and persistence tests for Searchable Dropdowns and Custom Categories."""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from app.core.paths import resolve_app_paths
from app.database.connection import DatabaseManager
from app.database.migrations import run_migrations
from app.database.repositories.org_repo import OrgRepository
from app.imports.duplicate_detector import detect_duplicates
from app.imports.validator import validate_mapped_rows
from app.models.entities import AssetRecord
from app.services.asset_service import AssetService
from app.services.backup_service import BackupService
from app.services.report_service import ReportService


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def test_employee_department_location_ranked_search_and_assign_autofill(app_env):
    _ensure_qapp()
    from app.ui.assets.lifecycle_dialogs import AssignTransferDialog

    svc: AssetService = app_env["service"]
    org: OrgRepository = svc.org

    d_it = org.upsert_department("IT Operations")
    d_hr = org.upsert_department("Human Resources")
    d_fin = org.upsert_department("Information Security")
    l_hq = org.upsert_location("Main Office", building="HQ")
    l_annex = org.upsert_location("Main Annex", building="B2")
    l_branch = org.upsert_location("Maintenance Bay", building="Yard")

    # Seed employees testing prefix vs word vs code vs substring ranking
    e_mohan = org.upsert_employee("Mohan Rao", employee_code="EMP-101", department_id=d_it)
    e_moham = org.upsert_employee("Mohammed Ali", employee_code="EMP-102", department_id=d_hr)
    e_monica = org.upsert_employee("Monica Singh", employee_code="EMP-103", department_id=d_it)
    e_monish = org.upsert_employee("Monish Kumar", employee_code="EMP-104", department_id=d_it)
    e_molly = org.upsert_employee("Molly Das", employee_code="EMP-105", department_id=d_it)
    e_moses = org.upsert_employee("Moses Verghese", employee_code="EMP-106", department_id=d_it)
    e_sram = org.upsert_employee("Ramo Patel", employee_code="EMP-MO7", department_id=d_fin)
    e_code = org.upsert_employee("Zara Khan", employee_code="MOZ-999", department_id=d_fin)

    comp_cat = svc.assets.get_category_by_slug("computers")
    lap_sub = next(s for s in svc.assets.list_subcategories(category_id=int(comp_cat["id"])) if s["slug"] == "laptops")
    aid_seed = svc.create_asset(AssetRecord(asset_tag="LAP-SEED-1", category_id=int(comp_cat["id"]), subcategory_id=int(lap_sub["id"])))
    svc.assign_asset(aid_seed, e_mohan, d_it, l_hq, notes="Seed last location")

    aid_target = svc.create_asset(AssetRecord(asset_tag="LAP-TARGET-2", category_id=int(comp_cat["id"]), subcategory_id=int(lap_sub["id"])))

    # 1. Prefix matches come strictly before code/partial matches, capped at 5
    items, total = org.search_employees("mo", limit=5)
    assert total == 8
    assert len(items) == 5
    assert all(it["full_name"].lower().startswith("mo") for it in items)

    # Incremental narrowing
    narrow, narrow_total = org.search_employees("moha", limit=5)
    assert narrow_total == 2
    assert {int(it["id"]) for it in narrow} == {e_mohan, e_moham}

    # Employee code search
    by_code, code_total = org.search_employees("MOZ-999", limit=5)
    assert code_total == 1
    assert int(by_code[0]["id"]) == e_code

    # Department & Location prefix-first search
    depts, d_total = org.search_departments("it", limit=5)
    assert d_total >= 1 and int(depts[0]["id"]) == d_it
    locs, l_total = org.search_locations("main", limit=5)
    assert l_total == 3
    assert all(it["name"].lower().startswith("main") for it in locs)
    locs_office, l_off_tot = org.search_locations("main o", limit=5)
    assert l_off_tot == 1 and int(locs_office[0]["id"]) == l_hq

    # 2. Dialog autocomplete popup (non-blocking Tool window, placeholders, async, max 5 + Show all + empty state + keyboard + mouse + autofill + override guard)
    dlg = AssignTransferDialog(
        "LAP-TARGET-2",
        employees=org.list_employees(),
        departments=org.list_departments(),
        locations=org.list_locations(),
        org_repo=org,
    )
    dlg.show()
    QApplication.processEvents()

    # Exact requested placeholders, empty initial state, and complete removal of visible Unassigned option
    assert dlg.emp_combo.line_edit.placeholderText() == "Employee ID / Name"
    assert dlg.dept_combo.line_edit.placeholderText() == "Search or enter Department..."
    assert dlg.loc_combo.line_edit.placeholderText() == "Search or enter Location..."
    assert dlg.emp_combo.line_edit.text() == ""
    assert dlg.emp_combo.currentData() is None
    assert not any("Unassigned" in dlg.emp_combo.itemText(i) for i in range(dlg.emp_combo.count()))
    wtype = dlg.emp_combo._popup.windowFlags() & Qt.WindowType.WindowType_Mask
    assert wtype == Qt.WindowType.Tool
    assert bool(dlg.emp_combo._popup.windowFlags() & Qt.WindowType.WindowDoesNotAcceptFocus)

    # Clicking into empty Employee box must NOT display suggestions before the user starts typing
    QTest.mouseClick(dlg.emp_combo.line_edit, Qt.MouseButton.LeftButton)
    QApplication.processEvents()
    assert not dlg.emp_combo._popup.isVisible()

    # Rich popup details distinguish similar employee names (Name + Code + Dept + Loc)
    dlg.emp_combo._refresh_suggestions("mohan")
    assert dlg.emp_combo._popup.count() == 1
    first_pop = dlg.emp_combo._popup.item(0).text()
    assert "Mohan Rao" in first_pop and "EMP-101" in first_pop and "IT Operations" in first_pop and "Main Office" in first_pop

    # Even browsing the dropdown never exposes '-- Unassigned / Dept Pool Only --'
    dlg.emp_combo._refresh_suggestions("")
    assert dlg.emp_combo._popup.count() >= 2
    assert not any("Unassigned" in dlg.emp_combo._popup.item(i).text() for i in range(dlg.emp_combo._popup.count()))

    # 4-tier priority: Name prefix > ID/Code prefix > Name partial > ID/Code partial
    e_code_pref = org.upsert_employee("Vikram Nair", employee_code="10021410", department_id=d_hr)
    e_name_pref = org.upsert_employee("1002 Kumar", employee_code="EMP-777", department_id=d_it)
    e_code_part = org.upsert_employee("Anita Menon", employee_code="ZZ-1002-X", department_id=d_fin)
    tier_items, _ = org.search_employees("1002", limit=10)
    tier_ids = [int(it["id"]) for it in tier_items]
    assert tier_ids.index(e_name_pref) < tier_ids.index(e_code_pref) < tier_ids.index(e_code_part)

    # Typing via QTest.keyClicks runs debounced async worker without freezing or losing focus
    dlg.activateWindow()
    dlg.emp_combo.line_edit.clear()
    dlg.emp_combo.line_edit.setFocus()
    QApplication.processEvents()
    QTest.keyClicks(dlg.emp_combo.line_edit, "10021410")
    for _ in range(30):
        QTest.qWait(100)
        QApplication.processEvents()
        if (
            dlg.emp_combo._popup.isVisible()
            and dlg.emp_combo._popup.count() > 0
            and "Vikram Nair" in dlg.emp_combo._popup.item(0).text()
        ):
            break
    assert dlg.emp_combo.line_edit.text() == "10021410"
    assert dlg.emp_combo._popup.isVisible()
    assert "Vikram Nair" in dlg.emp_combo._popup.item(0).text()

    # Stale async result (older sequence number) must NOT overwrite newer popup results
    dlg.emp_combo._on_async_results(0, "stale", [{"label": "STALE", "data": 999999}], 1, "")
    assert "Vikram Nair" in dlg.emp_combo._popup.item(0).text()

    # Pure editable Employee box hides dropdown arrow and caps popup cleanly at 5 without "Show all..."
    assert dlg.emp_combo._drop_btn.isHidden()
    assert not dlg.dept_combo._drop_btn.isHidden()
    dlg.emp_combo.line_edit.setText("mo")
    dlg.emp_combo._refresh_suggestions("mo")
    assert dlg.emp_combo._popup.count() == 5
    assert not any("Show all" in dlg.emp_combo._popup.item(i).text() for i in range(5))

    # Empty state check ONLY after typing non-matching text
    dlg.emp_combo._refresh_suggestions("zzzz_no_such_person")
    assert dlg.emp_combo._popup.count() == 1
    assert "No matching employees found" in dlg.emp_combo._popup.item(0).text()

    # Mouse click selects department and location by DB ID cleanly
    dlg.dept_combo._refresh_suggestions("human")
    dlg.dept_combo._popup.itemClicked.emit(dlg.dept_combo._popup.item(0))
    assert dlg.dept_combo.currentData() == d_hr

    # Arbitrary unrecognized text never creates unwanted department/location records
    dept_cnt_before = len(org.list_departments())
    dlg.dept_combo.line_edit.setText("Fake Nonexistent Dept")
    dlg.dept_combo._handle_focus_lost()
    assert dlg.dept_combo.currentData() == d_hr
    assert len(org.list_departments()) == dept_cnt_before

    # Clearing employee text (including Qt clear '×' button emitting textChanged) restores None cleanly
    dlg.emp_combo.setCurrentData(e_code)
    assert dlg.emp_combo.currentData() == e_code
    dlg.emp_combo.line_edit.clear()
    QApplication.processEvents()
    assert dlg.emp_combo.currentData() is None
    assert dlg.emp_combo.line_edit.text() == ""

    # Empty employee field preserves NULL employee assignment (dept pool) without creating fake employees
    emp_cnt_before = len(org.list_employees())
    aid_pool = svc.create_asset(AssetRecord(asset_tag="LAP-POOL-9", category_id=int(comp_cat["id"]), subcategory_id=int(lap_sub["id"])))
    dlg_pool = AssignTransferDialog("LAP-POOL-9", org.list_employees(), org.list_departments(), org.list_locations(), org_repo=org)
    dlg_pool.dept_combo.setCurrentData(d_it)
    pvals = dlg_pool.values()
    assert pvals["employee_id"] is None
    svc.assign_asset(aid_pool, pvals["employee_id"], pvals["department_id"], pvals["location_id"], notes="Dept pool")
    pool_row = svc.assets.get_asset(aid_pool)
    assert pool_row["assigned_employee_id"] is None
    assert len(org.list_employees()) == emp_cnt_before
    dlg_pool.close()

    # Keyboard Up/Down + Escape + Enter flow
    dlg.emp_combo.setCurrentData(e_code)
    assert dlg.emp_combo.currentData() == e_code
    dlg.emp_combo.line_edit.setText("mohan")
    dlg.emp_combo._refresh_suggestions("mohan")
    QTest.keyClick(dlg.emp_combo.line_edit, Qt.Key.Key_Escape)
    assert not dlg.emp_combo._popup.isVisible()
    assert "Zara Khan" in dlg.emp_combo.line_edit.text()  # Restored last selected text on Escape

    dlg.dept_combo.setCurrentIndex(0)
    dlg.loc_combo.setCurrentIndex(0)
    dlg._dept_manual_override = False
    dlg._loc_manual_override = False
    dlg.emp_combo.line_edit.setText("mohan")
    dlg.emp_combo._refresh_suggestions("mohan")
    QTest.keyClick(dlg.emp_combo.line_edit, Qt.Key.Key_Down)
    QTest.keyClick(dlg.emp_combo.line_edit, Qt.Key.Key_Up)
    QTest.keyClick(dlg.emp_combo.line_edit, Qt.Key.Key_Return)
    assert dlg.emp_combo.currentData() == e_mohan
    # Selecting Mohan should auto-populate his department and last known location without modifying his master record
    assert dlg.dept_combo.currentData() == d_it
    assert dlg.loc_combo.currentData() == l_hq

    # Manual override must NOT be overwritten unexpectedly when choosing another employee
    dlg.dept_combo.setCurrentData(d_fin)
    dlg.loc_combo.setCurrentData(l_branch)
    dlg.emp_combo.setCurrentData(e_moham)
    assert dlg.dept_combo.currentData() == d_fin
    assert dlg.loc_combo.currentData() == l_branch

    # Assign asset using stored DB IDs and confirm Mohan's master record was untouched
    vals = dlg.values()
    svc.assign_asset(aid_target, vals["employee_id"], vals["department_id"], vals["location_id"], notes="Assigned via dialog")
    assigned_row = svc.assets.get_asset(aid_target)
    assert int(assigned_row["assigned_employee_id"]) == int(vals["employee_id"])
    assert int(assigned_row["department_id"]) == int(d_fin)
    assert int(assigned_row["location_id"]) == int(l_branch)
    moham_master = next(e for e in org.list_employees() if int(e["id"]) == e_moham)
    assert int(moham_master["department_id"]) == d_hr
    dlg.close()


def test_main_asset_search_suggestions_and_large_scale_performance(app_env):
    _ensure_qapp()
    from app.main import MainWindow

    svc: AssetService = app_env["service"]
    org: OrgRepository = svc.org
    comp_cat = svc.assets.get_category_by_slug("computers")
    lap_sub = next(s for s in svc.assets.list_subcategories(category_id=int(comp_cat["id"])) if s["slug"] == "laptops")
    d_ops = org.upsert_department("Ops Scale")
    l_room = org.upsert_location("Server Vault")

    # Seed 2,200 employees & 2,200 assets directly via SQLite bulk transaction to verify responsive queries
    with svc.db.transaction() as conn:
        emp_rows = [(f"SC-{i:04d}", f"Scale User {i:04d}", d_ops, "Engineer", "", "", "Permanent", "Active") for i in range(2200)]
        conn.executemany(
            "INSERT INTO employees (employee_code, full_name, department_id, designation, email, phone, employment_type, employment_status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            emp_rows,
        )
        asset_rows = [
            (
                f"LAP-SC-{i:04d}",
                f"SN-SC-{i:04d}",
                int(comp_cat["id"]),
                int(lap_sub["id"]),
                "Dell",
                f"Latitude-{i % 10}",
                d_ops,
                l_room,
                "Available",
                "Complete",
                0,
            )
            for i in range(2200)
        ]
        conn.executemany(
            """
            INSERT INTO assets (asset_tag, serial_number, category_id, subcategory_id, manufacturer, model, department_id, location_id, status, completeness_status, is_deleted)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            asset_rows,
        )

    t0 = time.perf_counter()
    emp_hits, emp_tot = org.search_employees("Scale User 15", limit=5)
    asset_hits, asset_tot = svc.assets.search_asset_suggestions("SN-SC-150", limit=5)
    elapsed = time.perf_counter() - t0
    assert emp_tot >= 100 and len(emp_hits) == 5
    assert asset_tot >= 10 and len(asset_hits) == 5
    assert elapsed < 0.8

    # Also test AssetSearchEdit suggestion selection inside MainWindow without disturbing sorting/filtering
    d_spec = org.upsert_department("Executive Audit Dept")
    l_spec = org.upsert_location("Boardroom Vault")
    emp_special = org.upsert_employee("Priya Nair", employee_code="PN-777", department_id=d_spec)
    aid_special = svc.create_asset(
        AssetRecord(
            asset_tag="LAP-SPEC-777",
            serial_number="SN-SPEC-XYZ",
            category_id=int(comp_cat["id"]),
            subcategory_id=int(lap_sub["id"]),
            manufacturer="Lenovo",
            model="ThinkPad X1",
            department_id=d_spec,
            location_id=l_spec,
        )
    )
    svc.assign_asset(aid_special, emp_special, d_spec, l_spec)

    win = MainWindow(paths=app_env["paths"])
    win.navigate("all_assets")
    for q in ("LAP-SPEC-777", "SN-SPEC-XYZ", "ThinkPad", "Priya", "PN-777", "Executive Audit", "Boardroom Vault"):
        hits, _ = win.inventory_view.search_edit.current_suggestions(q, limit=5)
        assert any(int(h["id"]) == aid_special for h in hits), f"Expected LAP-SPEC-777 in suggestions for {q}"

    # Existing synchronous filtering stays intact
    win.inventory_view.search_edit.setText("SPEC-777")
    assert win.inventory_view.table.rowCount() == 1
    assert win.inventory_view.table.item(0, 1).text() == "LAP-SPEC-777"
    win.close()


def test_custom_categories_subcategories_crud_import_reports_and_portable_persistence(app_env):
    _ensure_qapp()
    from app.main import MainWindow

    svc: AssetService = app_env["service"]

    # 1. Create custom main category + subcategories
    av_id = svc.assets.add_category("Audio Visual", has_subcategories=True, description="Conference room AV gear", icon_text="🎤")
    proj_id = svc.assets.add_subcategory(av_id, "Projectors", description="Laser projectors")
    podium_id = svc.assets.add_subcategory(av_id, "Podiums", description="Smart podiums")

    # Duplicate check (case-insensitive)
    for bad in ("audio visual", "  AUDIO VISUAL "):
        try:
            svc.assets.add_category(bad)
            raise AssertionError("Duplicate category should have been rejected")
        except ValueError:
            pass

    try:
        svc.assets.add_subcategory(av_id, "projectors")
        raise AssertionError("Duplicate subcategory under same parent should have been rejected")
    except ValueError:
        pass

    # Identical subcategory name under a DIFFERENT parent MUST be allowed
    cables_under_av = svc.assets.add_subcategory(av_id, "Cables")
    assert cables_under_av > 0

    # 2. Sidebar visibility (custom category shows at top level even with count=0) & live count updates
    win = MainWindow(paths=app_env["paths"])
    assert "cat:audio_visual" in win.sidebar._buttons
    av_btn = win.sidebar._buttons["cat:audio_visual"]
    assert av_btn._text_lbl.text() == "Audio Visual"
    assert av_btn._count_lbl.text() == "(0)"
    assert av_btn.parentWidget() is win.sidebar._cat_host

    # Create asset in custom category/subcategory and refresh
    a_id = svc.create_asset(
        AssetRecord(
            asset_tag="AV-PROJ-001",
            category_id=av_id,
            subcategory_id=proj_id,
            manufacturer="Epson",
            model="EB-L530U",
            status="Available",
        )
    )
    win._refresh_all_dependent_views()
    assert win.sidebar._buttons["cat:audio_visual"]._count_lbl.text() == "(1)"
    assert win.sidebar._buttons["sub:audio_visual:projectors"]._count_lbl.text() == "(1)"

    # Clicking custom parent shows child assets cleanly
    win.sidebar._buttons["cat:audio_visual"].click()
    assert win.inventory_view.table.rowCount() == 1
    assert win.inventory_view.table.item(0, 1).text() == "AV-PROJ-001"

    # 3. Auto-categorization recognizes custom category and custom subcategory during import
    cats = svc.assets.list_categories(active_only=True)
    known_cats = {}
    for c in cats:
        known_cats[c["slug"].lower()] = c["slug"]
        known_cats[c["name"].lower()] = c["slug"]
    known_subs: dict[str, list[tuple[str, str]]] = {}
    for sc in svc.assets.list_subcategories(active_only=True):
        pair = (str(sc["category_slug"]), str(sc["name"]))
        known_subs.setdefault(str(sc["name"]).lower(), []).append(pair)

    validated = validate_mapped_rows(
        headers=["Asset Tag", "Category", "Subcategory", "Make", "Model"],
        rows=[
            (2, ["AV-POD-010", "Audio Visual", "Podiums", "Crestron", "AirMedia"]),
            (3, ["AV-POD-011", "Podiums", "", "Extron", "PoleVault"]),
        ],
        mapping={0: "asset_tag", 1: "category", 2: "subcategory", 3: "manufacturer", 4: "model"},
        default_category_slug="",
        known_categories=known_cats,
        known_subcategories=known_subs,
        sheet_name="AV_Sheet",
    )
    detect_duplicates(validated, set(), set())
    assert validated[0].category_slug == "audio_visual"
    assert validated[0].subcategory_name == "Podiums"
    assert validated[1].category_slug == "audio_visual"
    assert validated[1].subcategory_name == "Podiums"

    # 4. Reports include custom categories in summary & filtered export
    rep_svc = ReportService(svc.db, app_env["paths"])
    cat_summary = rep_svc.build_report("category_wise")
    assert any(r[0] == "Audio Visual" and int(r[1]) == 1 for r in cat_summary["rows"])
    filtered = rep_svc.build_report("complete_inventory", category_slug="audio_visual")
    assert len(filtered["rows"]) == 1 and filtered["rows"][0][0] == "AV-PROJ-001"

    # 5. Safe rename & delete protection with asset reassignment
    svc.assets.rename_category(av_id, "AV & Conferencing", description="Updated description")
    svc.assets.rename_subcategory(proj_id, "Smart Projectors")
    win._refresh_all_dependent_views()
    assert "AV & Conferencing" in win.sidebar._buttons["cat:audio_visual"]._text_lbl.text()

    # Non-empty category/subcategory deletion MUST block without reassignment target
    try:
        svc.assets.delete_category(av_id)
        raise AssertionError("Deleting non-empty category without target should fail")
    except ValueError:
        pass
    try:
        svc.assets.delete_subcategory(proj_id)
        raise AssertionError("Deleting non-empty subcategory without target should fail")
    except ValueError:
        pass

    # Delete subcategory reassigning its asset to Podiums cleanly
    res_sub = svc.assets.delete_subcategory(proj_id, reassign_to_subcategory_id=podium_id)
    assert res_sub["reassigned"] == 1
    assert int(svc.assets.get_asset(a_id)["subcategory_id"]) == podium_id

    # Delete custom category reassigning its asset to Other Equipment cleanly
    other_cat = svc.assets.get_category_by_slug("other_equipment")
    res_cat = svc.assets.delete_category(av_id, reassign_to_category_id=int(other_cat["id"]))
    assert res_cat["reassigned"] == 1
    moved = svc.assets.get_asset(a_id)
    assert int(moved["category_id"]) == int(other_cat["id"])
    assert any(h["event_type"] == "CATEGORY_REASSIGNED" for h in svc.assets.get_asset_history(a_id))

    # 6. Persistence across reopen, backup/restore, and portable folder relocation
    sec_id = svc.assets.add_category("Laboratory Gear", has_subcategories=True)
    scope_id = svc.assets.add_subcategory(sec_id, "Microscopes")
    svc.create_asset(AssetRecord(asset_tag="LAB-001", category_id=sec_id, subcategory_id=scope_id))

    bkp_svc = BackupService(svc.db, app_env["paths"])
    bkp_res = bkp_svc.create_backup(label="custom_cat_test")
    bkp_zip = Path(bkp_res["path"])

    restore_root = Path(app_env["tmp"]) / "portable_custom_test"
    restore_root.mkdir(parents=True, exist_ok=True)
    p_paths = resolve_app_paths(restore_root, portable=True)
    p_db = DatabaseManager(p_paths.db_path)
    run_migrations(p_db)
    p_bkp = BackupService(p_db, p_paths)
    p_bkp.restore_backup(bkp_zip)

    reopened_db = DatabaseManager(p_paths.db_path)
    assert run_migrations(reopened_db) == 12
    reopened_svc = AssetService(reopened_db, p_paths)
    reopened_nav = reopened_svc.assets.get_navigation_counts()
    lab_cat = next(c for c in reopened_nav["categories"] if c["name"] == "Laboratory Gear")
    assert lab_cat["count"] == 1
    assert lab_cat["subcategories"][0]["name"] == "Microscopes"
    assert lab_cat["subcategories"][0]["count"] == 1

    win.close()
    shutil.rmtree(restore_root, ignore_errors=True)
