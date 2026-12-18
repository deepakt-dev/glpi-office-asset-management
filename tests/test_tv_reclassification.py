"""Tests for Peripherals -> TVs subcategory, TV auto-categorization, and safe DB reclassification."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from app.core.paths import resolve_app_paths
from app.imports.categorizer import auto_categorize_asset
from app.imports.column_mapper import guess_category_from_sheet
from app.imports.user_detail_parser import expand_user_detail_sheet
from app.main import MainWindow
from app.models.entities import AssetRecord
from scripts.reclassify_tvs import apply_tv_reclassification, preview_tv_reclassification


def test_tv_future_auto_categorization_and_no_false_monitor_or_printer_hits():
    # Confirmed TV Asset IDs -> Peripherals -> TVs
    cat, sub, _ = auto_categorize_asset(asset_tag="AAI-SR-IT-TV-032", manufacturer="VIEWSONIC", model="IFP9850-4")
    assert (cat, sub) == ("peripherals", "TVs")

    cat2, sub2, _ = auto_categorize_asset(asset_tag="TV-009", manufacturer="LG", model="55UR640S9TD")
    assert (cat2, sub2) == ("peripherals", "TVs")

    cat3, sub3, _ = auto_categorize_asset(asset_tag="AST-100", manufacturer="SONY", model="BRAVIA Smart TV 65")
    assert (cat3, sub3) == ("peripherals", "TVs")

    # Dedicated TV sheet vs mixed 'TV & SERVER' sheet
    assert guess_category_from_sheet("TV") == ("peripherals", "TVs")
    assert guess_category_from_sheet("TV & SERVER") == ("", "")

    # USER DETAIL TV column -> Peripherals -> TVs
    exp_h, exp_r, _ = expand_user_detail_sheet(
        ["USER NAME", "DEPT", "TV", "MONITOR ID"],
        [(2, ["JOHN", "IT", "AAI-SR-IT-TV-010", "MON-010"])],
    )
    assert exp_r[0][1][0] == "AAI-SR-IT-TV-010" and exp_r[0][1][1] == "peripherals" and exp_r[0][1][2] == "TVs"
    assert exp_r[1][1][0] == "MON-010" and exp_r[1][1][1] == "peripherals" and exp_r[1][1][2] == "Monitors"

    # Non-TV devices (Monitor, Display without TV, TVSE Printer, TVS Keyboard, Projector) must NOT become TVs
    m_cat, m_sub, _ = auto_categorize_asset(asset_tag="MON-050", manufacturer="DELL", model="24\" LED Monitor Display")
    assert (m_cat, m_sub) == ("peripherals", "Monitors")

    p_cat, p_sub, _ = auto_categorize_asset(asset_tag="PTR-365", manufacturer="TVSE", model="BLAZE MD-30ANW")
    assert (p_cat, p_sub) == ("printing_scanning", "Printers")

    k_cat, k_sub, _ = auto_categorize_asset(asset_tag="KBD-270", manufacturer="TVS", model="TVSGOLD")
    assert (k_cat, k_sub) == ("peripherals", "Keyboards")

    proj_cat, proj_sub, _ = auto_categorize_asset(asset_tag="PROJ-01", manufacturer="EPSON", model="EB-X49 Projector")
    assert (proj_cat, proj_sub) == ("other_equipment", "Miscellaneous Equipment")

    disp_cat, disp_sub, _ = auto_categorize_asset(asset_tag="UNK-001", manufacturer="ACME", model="Large Display Unit")
    assert disp_sub != "TVs"

    unc_cat, _, _ = auto_categorize_asset(asset_tag="UNK-002", manufacturer="ACME", model="Control Panel Box")
    assert unc_cat == "uncategorized"


def test_tv_reclassification_preserves_all_asset_relationships_and_counts(tmp_path: Path, app_env, monkeypatch):
    svc = app_env["service"]
    db = app_env["db"]
    other_cat = svc.assets.get_category_by_slug("other_equipment")
    misc_sub = next(s for s in svc.assets.list_subcategories(category_slug="other_equipment") if s["slug"] == "miscellaneous_equipment")
    periph_cat = svc.assets.get_category_by_slug("peripherals")
    mon_sub = next(s for s in svc.assets.list_subcategories(category_slug="peripherals") if s["slug"] == "monitors")

    dept_id = svc.org.upsert_department("Admin")
    loc_id = svc.org.upsert_location("Conference Hall")
    emp_id = svc.org.upsert_employee("RAMESH YADAV", employee_code="100555", department_id=dept_id)

    # Seed 2 misclassified TVs under Other Equipment -> Miscellaneous Equipment, 1 Projector, 1 Monitor, 1 TVSE Printer
    tv1 = svc.create_asset(
        AssetRecord(
            asset_tag="AAI-SR-IT-TV-032",
            category_id=int(other_cat["id"]),
            subcategory_id=int(misc_sub["id"]),
            manufacturer="VIEWSONIC",
            model="IFP9850-4",
            serial_number="WX724145101A",
            department_id=dept_id,
            location_id=loc_id,
            assigned_employee_id=emp_id,
            status="Assigned",
            remarks="Conference wall TV",
            source_sheet="TV & SERVER",
            source_row=34,
        )
    )
    tv2 = svc.create_asset(
        AssetRecord(
            asset_tag="AAI-SR-IT-TV-001",
            category_id=int(other_cat["id"]),
            subcategory_id=int(misc_sub["id"]),
            manufacturer="SONY",
            model="KD-75X9400E",
            serial_number="3000356",
            status="Available",
            source_sheet="TV & SERVER",
            source_row=3,
        )
    )
    svc.assign_asset(tv1, emp_id, dept_id, loc_id, notes="TV installed")
    proj_id = svc.create_asset(
        AssetRecord(
            asset_tag="AAI-SR-IT-PROJ-001",
            category_id=int(other_cat["id"]),
            subcategory_id=int(misc_sub["id"]),
            manufacturer="EPSON",
            model="EB-X49",
            serial_number="PROJ-SN-1",
            source_sheet="PROJECTORS",
        )
    )
    mon_id = svc.create_asset(
        AssetRecord(
            asset_tag="MON-001",
            category_id=int(periph_cat["id"]),
            subcategory_id=int(mon_sub["id"]),
            manufacturer="DELL",
            model="P2219H",
            serial_number="MON-SN-1",
            source_sheet="MON",
        )
    )

    with db.transaction() as conn:
        svc.assets.add_asset_remark_in_tx(
            conn,
            asset_id=tv1,
            note_text="TV installed in Hall",
            note_type="cell_comment",
            note_author="user",
            source_sheet="TV & SERVER",
            source_cell="B34",
            source_row=34,
        )

    pre_asg_cnt = len(svc.assets.get_asset_assignments(tv1))
    pre_rem_cnt = len(svc.assets.list_asset_remarks(tv1))

    plan = preview_tv_reclassification(app_env["paths"].db_path)
    assert plan["confirmed_count"] == 2
    assert {x["asset_tag"] for x in plan["confirmed_assets"]} == {"AAI-SR-IT-TV-032", "AAI-SR-IT-TV-001"}

    res = apply_tv_reclassification(app_env["paths"].db_path, paths=app_env["paths"], create_backup=True)
    assert res["moved_count"] == 2
    assert res["before"]["total_assets"] == res["after"]["total_assets"] == 4
    assert res["after"]["tvs_subcategory"] == 2
    assert res["after"]["other_equipment"] == 1  # Projector remained!
    assert res["after"]["monitors_subcategory"] == 1  # Monitor remained!
    assert res["integrity_check"] == "ok" and res["fk_violations"] == 0

    # Verify original TV relationships preserved
    moved = svc.assets.get_asset(tv1)
    assert moved["category_slug"] == "peripherals" and moved["subcategory_slug"] == "tvs"
    assert moved["serial_number"] == "WX724145101A"
    assert moved["assigned_employee_id"] == emp_id
    assert moved["department_id"] == dept_id
    assert moved["location_id"] == loc_id
    assert len(svc.assets.get_asset_assignments(tv1)) == pre_asg_cnt
    assert len(svc.assets.list_asset_remarks(tv1)) == pre_rem_cnt

    # Verify UI sidebar & table show TVs cleanly under Peripherals
    monkeypatch.setenv("IAM_DATA_DIR", str(app_env["paths"].root))
    _ = QApplication.instance() or QApplication([])
    win = MainWindow(paths=app_env["paths"])
    try:
        win.navigate("sub:peripherals:tvs")
        assert win.inventory_view.table.rowCount() == 2
    finally:
        win.close()
