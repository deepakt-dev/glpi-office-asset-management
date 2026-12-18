"""Comprehensive tests for full Asset ID visibility, optional fields without completeness blocking, and External HDD management."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import openpyxl
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from app.core.paths import resolve_app_paths
from app.imports.user_detail_parser import (
    expand_user_detail_sheet,
    normalize_hdd_alias_candidates,
    parse_hard_disk_cell,
)
from app.imports.workbook_analyser import analyse_file
from app.imports.workbook_pipeline import analyse_workbook_pipeline, execute_workbook_pipeline
from app.main import MainWindow
from app.models.entities import AssetRecord
from app.ui.employees.employee_detail_dialog import EmployeeDetailsDialog, is_external_hdd_asset


def _known_cats(svc) -> dict[str, str]:
    out: dict[str, str] = {}
    for c in svc.assets.list_categories():
        out[c["slug"].lower()] = c["slug"]
        out[c["name"].lower()] = c["slug"]
    return out


def test_long_asset_id_visibility_and_search_across_views(tmp_path: Path, monkeypatch):
    """Scenarios 1 & 2: Long Asset IDs render without ellipsis truncation and search cleanly."""
    monkeypatch.setenv("IAM_DATA_DIR", str(tmp_path / "ui_hdd_vis"))
    app = QApplication.instance() or QApplication([])
    win = MainWindow(paths=resolve_app_paths())
    try:
        svc = win.asset_service
        stor = svc.assets.get_category_by_slug("storage_devices")
        hdd_sub = next(s for s in svc.assets.list_subcategories(category_slug="storage_devices") if s["slug"] == "hdd")
        dept_id = svc.org.upsert_department("IT Department")
        emp_id = svc.org.upsert_employee("M MOHANKUMAR", employee_code="10011966", department_id=dept_id)

        long_tag = "AAI-SR-IT-EXTERNAL HDD-021"
        aid = svc.create_asset(
            AssetRecord(
                asset_tag=long_tag,
                category_id=int(stor["id"]),
                subcategory_id=int(hdd_sub["id"]),
                manufacturer="SEAGATE",
                model="STKM10004000",
                serial_number="NT1ACRZA",
                department_id=dept_id,
                assigned_employee_id=emp_id,
                status="Assigned",
                specs={"device_type": "External HDD", "capacity_or_size": "1 TB"},
            )
        )
        win._refresh_all_dependent_views()
        win.navigate("sub:storage_devices:hdd")
        app.processEvents()

        # Main inventory table Asset ID column must never use ellipsis and must stay wide enough
        inv = win.inventory_view
        assert inv.table.textElideMode() == Qt.TextElideMode.ElideNone
        assert inv.table.columnWidth(1) >= 240
        assert not inv.table.isColumnHidden(6)  # Capacity column auto-shown under Storage Devices -> HDD
        assert inv.table.rowCount() == 1
        assert inv.table.item(0, 1).text() == long_tag
        assert inv.table.item(0, 6).text() == "1 TB"

        # Completeness filter dropdown & Completeness KPI card removed from everyday UI
        assert not hasattr(inv, "comp_combo")
        assert "incomplete_assets" not in win._pages["dashboard"]._kpi_labels

        # Search by complete Asset ID & capacity
        inv.search_edit.setText(long_tag)
        inv.refresh()
        assert inv.table.rowCount() == 1 and inv.table.item(0, 1).text() == long_tag

        inv.search_edit.setText("1 TB")
        inv.refresh()
        assert inv.table.rowCount() == 1 and inv.table.item(0, 1).text() == long_tag

        # Employees table & Employee Details dialog show full Asset IDs without truncation
        emp = svc.org.list_employees(search="MOHANKUMAR")[0]
        dlg = EmployeeDetailsDialog(svc.org, emp, asset_service=svc)
        assert dlg.hdd_tbl.textElideMode() == Qt.TextElideMode.ElideNone
        assert dlg.hdd_tbl.columnWidth(0) >= 240
        assert dlg.hdd_tbl.rowCount() == 1
        assert dlg.hdd_tbl.item(0, 0).text() == long_tag
        assert dlg.hdd_tbl.item(0, 3).text() == "1 TB"
        dlg.close()
    finally:
        win.close()


def test_optional_employee_and_asset_fields_save_without_false_errors(app_env):
    """Scenarios 3 & 11: Blank optional fields save cleanly on employees and assets with zero false completeness blocks."""
    svc = app_env["service"]
    # Employee with NO optional info (no code, no department, no designation, no email, no phone)
    emp_id = svc.org.upsert_employee("Plain Employee")
    emp = next(e for e in svc.org.list_employees() if int(e["id"]) == emp_id)
    assert emp["full_name"] == "Plain Employee"
    assert emp["employee_code"] == ""
    assert emp["department_id"] is None

    # Asset with NO optional info (no serial, no mfr, no model, no dept, no purchase/warranty)
    stor = svc.assets.get_category_by_slug("storage_devices")
    hdd_sub = next(s for s in svc.assets.list_subcategories(category_slug="storage_devices") if s["slug"] == "hdd")
    aid = svc.create_asset(
        AssetRecord(
            asset_tag="AAI-SR-IT-EXTERNAL HDD-999",
            category_id=int(stor["id"]),
            subcategory_id=int(hdd_sub["id"]),
            status="Available",
        )
    )
    created = svc.assets.get_asset(aid)
    assert created is not None
    assert created["completeness_status"] == "Complete"
    assert created["serial_number"] == ""
    assert created["manufacturer"] == ""


def test_employee_zero_one_multi_hdd_and_lifecycle(tmp_path: Path, app_env, monkeypatch):
    """Scenarios 4, 5, 6, 7, 8: Employee Details handles 0, 1, and 4 HDDs plus assign/transfer/return/history."""
    svc = app_env["service"]
    _ = QApplication.instance() or QApplication([])
    stor = svc.assets.get_category_by_slug("storage_devices")
    hdd_sub = next(s for s in svc.assets.list_subcategories(category_slug="storage_devices") if s["slug"] == "hdd")
    d_it = svc.org.upsert_department("IT")
    emp0 = svc.org.upsert_employee("Zero HDD User", department_id=d_it)
    emp1 = svc.org.upsert_employee("One HDD User", department_id=d_it)
    emp4 = svc.org.upsert_employee("Multi HDD User", department_id=d_it)

    hids = []
    for n in range(1, 5):
        hids.append(
            svc.create_asset(
                AssetRecord(
                    asset_tag=f"AAI-SR-IT-EXTERNAL HDD-10{n}",
                    category_id=int(stor["id"]),
                    subcategory_id=int(hdd_sub["id"]),
                    manufacturer="TOSHIBA",
                    model="DTB410",
                    serial_number=f"SN-HDD-10{n}",
                    department_id=d_it,
                    status="Available",
                    specs={"device_type": "External HDD", "capacity_or_size": "1TB"},
                )
            )
        )

    # Zero HDD employee renders empty state without error
    e0_row = next(e for e in svc.org.list_employees() if int(e["id"]) == emp0)
    dlg0 = EmployeeDetailsDialog(svc.org, e0_row, asset_service=svc)
    assert dlg0.hdd_tbl.rowCount() == 0
    assert "No external hard disks" in dlg0._hdd_empty_lbl.text()
    assert not dlg0._hdd_empty_lbl.isHidden()
    assert dlg0.hdd_tbl.isHidden()
    dlg0.close()

    # Assign 1 HDD to emp1
    svc.assign_asset(hids[0], emp1, d_it, assigned_date="2026-12-10")
    e1_row = next(e for e in svc.org.list_employees() if int(e["id"]) == emp1)
    dlg1 = EmployeeDetailsDialog(svc.org, e1_row, asset_service=svc)
    assert dlg1.hdd_tbl.rowCount() == 1
    assert dlg1.hdd_tbl.item(0, 0).text() == "AAI-SR-IT-EXTERNAL HDD-101"
    dlg1.close()

    # Transfer that HDD to emp4 and assign 3 more -> emp4 displays all 4 HDDs!
    svc.assign_asset(hids[0], emp4, d_it, assigned_date="2026-12-12")
    for aid in hids[1:]:
        svc.assign_asset(aid, emp4, d_it, assigned_date="2026-12-12")

    e4_row = next(e for e in svc.org.list_employees() if int(e["id"]) == emp4)
    dlg4 = EmployeeDetailsDialog(svc.org, e4_row, asset_service=svc)
    assert dlg4.hdd_tbl.rowCount() == 4
    shown_tags = {dlg4.hdd_tbl.item(r, 0).text() for r in range(4)}
    assert shown_tags == {f"AAI-SR-IT-EXTERNAL HDD-10{n}" for n in range(1, 5)}
    assert len(svc.assets.get_asset_assignments(hids[0])) == 2
    dlg4.close()

    # Return one HDD individually
    svc.return_asset(hids[1], return_condition="Good", notes="Returned")
    assert svc.assets.get_asset(hids[1])["status"] == "Available"
    assert svc.assets.get_asset(hids[1])["assigned_employee_id"] is None
    assert len(svc.org.get_employee_assets(emp4)) == 3


def test_hdd_parser_aliases_multi_serial_and_no_duplicates(app_env):
    """Scenarios 9, 10, 12: Multi-ID & multi-serial HARD DISK cells parse and link without duplicating existing HDDs."""
    # Parser unit checks
    assert "AAI-SR-IT-EXTERNAL HDD-001" in normalize_hdd_alias_candidates("IT-HDD-001")
    assert "AAI-SR-IT-EXTERNAL HDD-021" in normalize_hdd_alias_candidates("AAI-SR-IT-HDD-021")

    anil_entries = parse_hard_disk_cell("SEAGATE 1TB - 5 No's(NAC5FX6E,NAC5Y2Z,NAC5K91B,NAC5FXFJ,NAC5KAN3)")
    assert len(anil_entries) == 5
    assert [e["serial_number"] for e in anil_entries] == ["NAC5FX6E", "NAC5Y2Z", "NAC5K91B", "NAC5FXFJ", "NAC5KAN3"]
    assert all(e["manufacturer"] == "SEAGATE" and e["capacity"] == "1TB" and e["tag"] == "" for e in anil_entries)

    multi_id_entries = parse_hard_disk_cell("IT-HDD-011 , IT-HDD-006 , IT-HDD-016, IT-HDD-019")
    assert [e["tag"] for e in multi_id_entries] == ["IT-HDD-011", "IT-HDD-006", "IT-HDD-016", "IT-HDD-019"]

    # End-to-end synthetic workbook combining HDD master sheet + USER DETAIL aliases + 5 multi-serial HDDs + LAPTOP sheet
    wb_path = app_env["tmp"] / "synth_hdd_org.xlsx"
    wb = openpyxl.Workbook()
    ws_hdd = wb.active
    ws_hdd.title = "HDD"
    ws_hdd.append(["HDD ID", "SERIAL NUMBER", "MAKE", "MODEL", "SIZE"])
    ws_hdd.append(["AAI-SR-IT-EXTERNAL HDD-006", "NA9J99SZ", "SEAGATE", "SRD00F1", "1TB"])
    ws_hdd.append(["AAI-SR-IT-EXTERNAL HDD-011", "90B1T1MHTRPG", "TOSHIBA", "DTB410", "1TB"])
    ws_hdd.append(["AAI-SR-IT-EXTERNAL HDD-021", "NT1ACRZA", "SEAGATE", "STKM10004000", "1 TB"])

    ws_lap = wb.create_sheet("LAPTOP")
    ws_lap.append(["LAPTOP ID", "SERIAL NUMBER", "MAKE", "MODEL"])
    ws_lap.append(["LAP-500", "SN-LAP-500", "DELL", "Latitude 5440"])

    ws_ud = wb.create_sheet("USER DETAIL")
    ws_ud.append(["S.NO", "USER NAME", "DESIG", "", "DEPT", "LOCATION", "LAPTOP ID", "HARD DISK"])
    ws_ud.append(["1", "VANDHANA S", "DEO", "1001", "DEO", "CONTRACT STAFF", "", "IT-HDD-011 , IT-HDD-006"])
    ws_ud.append(["2", "M MOHANKUMAR", "MGR", "10011966", "IT", "AAI STAFF", "LAP-500", "AAI-SR-IT-HDD-021"])
    ws_ud.append(["3", "ANIL CN", "AGM", "10019678", "VIGILANCE", "AAI STAFF", "", "SEAGATE 1TB - 5 No's(NAC5FX6E,NAC5Y2Z,NAC5K91B,NAC5FXFJ,NAC5KAN3)"])
    wb.save(wb_path)

    svc = app_env["service"]
    analysis = analyse_file(wb_path)
    plan = analyse_workbook_pipeline(
        analysis,
        known_categories=_known_cats(svc),
        existing_tags=set(),
        existing_serials=set(),
    )
    res = execute_workbook_pipeline(app_env["db"], app_env["paths"], plan, retain_source_copy=False)

    # Expect 3 master HDDs + 1 LAP-500 + 5 ANIL CN serial HDDs = 9 physical assets, ZERO duplicates!
    hdds = svc.assets.list_assets(category_slug="storage_devices", subcategory_slug="hdd")
    assert len(hdds) == 8
    assert res["unmatched_assignments"] == 0

    vandhana = svc.org.list_employees(search="VANDHANA")[0]
    v_hdds = [a for a in svc.org.get_employee_assets(int(vandhana["id"])) if is_external_hdd_asset(a)]
    assert {a["asset_tag"] for a in v_hdds} == {"AAI-SR-IT-EXTERNAL HDD-006", "AAI-SR-IT-EXTERNAL HDD-011"}

    mohan = svc.org.list_employees(search="MOHANKUMAR")[0]
    m_assets = svc.org.get_employee_assets(int(mohan["id"]))
    assert {a["asset_tag"] for a in m_assets} == {"LAP-500", "AAI-SR-IT-EXTERNAL HDD-021"}

    anil = svc.org.list_employees(search="ANIL CN")[0]
    a_hdds = [a for a in svc.org.get_employee_assets(int(anil["id"])) if is_external_hdd_asset(a)]
    assert len(a_hdds) == 5
    assert {a["serial_number"] for a in a_hdds} == {"NAC5FX6E", "NAC5Y2Z", "NAC5K91B", "NAC5FXFJ", "NAC5KAN3"}
    assert all(a["spec_capacity"] == "1TB" and a["manufacturer"] == "SEAGATE" for a in a_hdds)

    # Re-importing the same workbook again in Monthly Update mode must NOT duplicate existing HDDs!
    existing_tags, existing_serials = svc.assets.get_existing_keys()
    existing_by_tag = {
        str(a["asset_tag"]).strip().upper(): a
        for a in svc.assets.list_assets()
        if a.get("asset_tag")
    }
    plan2 = analyse_workbook_pipeline(
        analysis,
        known_categories=_known_cats(svc),
        existing_tags=existing_tags,
        existing_serials=existing_serials,
        existing_assets_by_tag=existing_by_tag,
        import_mode="Monthly Update",
    )
    res2 = execute_workbook_pipeline(app_env["db"], app_env["paths"], plan2, retain_source_copy=False)
    assert len(svc.assets.list_assets(category_slug="storage_devices", subcategory_slug="hdd")) == 8
    assert res2["new_assets"] == 0
