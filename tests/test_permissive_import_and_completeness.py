"""Tests for permissive CSV/Excel import, auto-categorization, incomplete assets, USER DETAIL handling, and dashboard counts."""

from __future__ import annotations

import csv
from pathlib import Path

from app.imports.column_mapper import guess_column_mapping
from app.imports.duplicate_detector import detect_duplicates
from app.imports.importer import TransactionalImporter
from app.imports.user_detail_parser import expand_user_detail_sheet, is_wide_allocation_sheet
from app.imports.validator import validate_mapped_rows
from app.imports.workbook_analyser import analyse_file, extract_sheet_table
from app.models.entities import AssetRecord
from app.services.dashboard_service import DashboardService


def _known_cats(svc) -> dict[str, str]:
    out: dict[str, str] = {}
    for c in svc.assets.list_categories():
        out[c["slug"].lower()] = c["slug"]
        out[c["name"].lower()] = c["slug"]
    return out


def test_permissive_csv_import_incomplete_assets_and_auto_categorization(app_env):
    """Covers scenarios 1, 2, 3, 4, 5, 9, 10, 12, 13."""
    svc = app_env["service"]
    csv_path = app_env["tmp"] / "mixed_assets.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Asset ID", "Serial Number", "Make", "Model", "Department", "Assigned Employee", "Remarks"])
        # 1. Complete asset
        w.writerow(["LAP-205", "SN-COMPLETE-1", "DELL", "Latitude 5440", "IT", "Alice One", ""])
        # 2. Asset without Asset ID (should get TMP-... pending ID and be retained!)
        w.writerow(["", "SN-NO-TAG-1", "HP", "LaserJet Pro M404", "HR", "", "Office printer"])
        # 3. Asset without serial number (retained as Incomplete!)
        w.writerow(["CPU-753", "", "LENOVO", "ThinkCentre M70q", "Finance", "", ""])
        # 4. Asset without department (retained as Incomplete!)
        w.writerow(["SCR-075", "SN-SCR-1", "CANON", "ScanJet Pro", "", "", ""])
        # 5. Asset with unknown/uncertain category (retained as Uncategorized / Needs Review!)
        w.writerow(["MISC-900", "SN-UNK-1", "ACME", "Widget X9", "Admin", "", ""])
        # 6. Duplicate Asset ID (already in file) -> flagged Duplicate Suspected
        w.writerow(["LAP-205", "SN-OTHER-1", "DELL", "Latitude 5440", "IT", "", ""])

    analysis = analyse_file(csv_path)
    headers, rows = extract_sheet_table(analysis.sheets[0])
    mapping = guess_column_mapping(headers, "mixed_assets")
    validated = validate_mapped_rows(
        headers=headers,
        rows=rows,
        mapping=mapping,
        default_category_slug="",
        known_categories=_known_cats(svc),
    )
    detect_duplicates(validated, set(), set())

    # Verify auto-categorization & permissive statuses (optional missing fields are valid, NOT Incomplete)
    assert validated[0].is_valid and validated[0].category_slug == "computers" and validated[0].subcategory_name == "Laptops"
    assert validated[0].completeness_status == "Complete"

    assert validated[1].is_valid and validated[1].is_tag_pending is True and validated[1].asset_tag.startswith("TMP-")
    assert validated[1].category_slug == "printing_scanning" and validated[1].subcategory_name == "Printers"
    assert validated[1].completeness_status == "Complete"

    assert validated[2].is_valid and validated[2].category_slug == "computers" and validated[2].subcategory_name == "Desktops / CPUs"
    assert validated[2].completeness_status == "Complete"

    assert validated[3].is_valid and validated[3].category_slug == "printing_scanning" and validated[3].subcategory_name == "Scanners"
    assert validated[3].completeness_status == "Complete"

    assert validated[4].is_valid and validated[4].category_slug == "uncategorized"
    assert validated[4].completeness_status == "Needs Review"

    assert not validated[5].is_valid and validated[5].import_status == "Duplicate Suspected"

    imp = TransactionalImporter(app_env["db"], app_env["paths"]).execute_import(
        source_file=csv_path,
        file_sha256=analysis.file_sha256,
        worksheet_name="mixed_assets",
        profile_id=None,
        profile_name="Permissive Test",
        category_slug="",
        validated_rows=validated,
    )
    assert imp["imported"] == 5

    # Scenario 10 & 13: Re-importing a duplicate serial number flags for review and preserves existing records
    csv2 = app_env["tmp"] / "dup_serial.csv"
    with csv2.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Asset ID", "Serial Number", "Make", "Model"])
        w.writerow(["UPS-009", "SN-COMPLETE-1", "APC", "Back-UPS 600VA"])
    a2 = analyse_file(csv2)
    h2, r2 = extract_sheet_table(a2.sheets[0])
    v2 = validate_mapped_rows(
        headers=h2, rows=r2, mapping=guess_column_mapping(h2), default_category_slug="", known_categories=_known_cats(svc),
    )
    existing_tags, existing_serials = svc.assets.get_existing_keys()
    findings = detect_duplicates(v2, existing_tags, existing_serials)
    assert any(f.duplicate_type == "DB_SERIAL" for f in findings)
    assert v2[0].import_status == "Duplicate Suspected" and v2[0].duplicate_action == "SKIP"

    # Dashboard counts match actual DB records
    dash = DashboardService(app_env["db"]).get_dashboard_data()
    assert dash["total_assets"] == 5
    assert dash["incomplete_assets"] == 0
    assert dash["needs_review_assets"] == 1


def test_incomplete_asset_edit_assign_and_transfer_without_tag_or_serial(app_env):
    """Covers scenarios 6, 7, 8: edit, assign, and transfer an incomplete asset lacking tag/serial."""
    svc = app_env["service"]
    comp_cat = svc.assets.get_category_by_slug("computers")
    lap_sub = next(s for s in svc.assets.list_subcategories(category_slug="computers") if s["slug"] == "laptops")

    # Create asset with NO asset_tag and NO serial_number
    aid = svc.create_asset(
        AssetRecord(
            asset_tag="",
            category_id=int(comp_cat["id"]),
            subcategory_id=int(lap_sub["id"]),
            manufacturer="DELL",
            model="Latitude 3420",
        )
    )
    created = svc.assets.get_asset(aid)
    assert created is not None
    assert created["asset_tag"].startswith("TMP-")
    assert created["is_tag_pending"] == 1
    assert created["completeness_status"] == "Complete"

    # Assign to a new employee using internal IDs
    d_it = svc.org.upsert_department("IT", code="IT")
    emp1 = svc.org.upsert_employee("Emp One", employee_code="E-101", department_id=d_it)
    emp2 = svc.org.upsert_employee("Emp Two", employee_code="E-102", department_id=d_it)

    svc.assign_asset(aid, employee_id=emp1, department_id=d_it, assigned_date="2026-12-01")
    assert svc.assets.get_asset(aid)["assigned_employee_id"] == emp1

    # Transfer to second employee
    svc.assign_asset(aid, employee_id=emp2, department_id=d_it, assigned_date="2026-12-05")
    assert svc.assets.get_asset(aid)["assigned_employee_id"] == emp2
    assert len(svc.assets.get_asset_assignments(aid)) == 2

    # Edit asset later to add business Asset ID & serial -> becomes Complete!
    svc.update_asset(
        AssetRecord(
            id=aid,
            asset_tag="LAP-888",
            category_id=int(comp_cat["id"]),
            subcategory_id=int(lap_sub["id"]),
            manufacturer="DELL",
            model="Latitude 3420",
            serial_number="SN-888",
            department_id=d_it,
            assigned_employee_id=emp2,
            status="Assigned",
        )
    )
    updated = svc.assets.get_asset(aid)
    assert updated["asset_tag"] == "LAP-888"
    assert updated["is_tag_pending"] == 0
    assert updated["completeness_status"] == "Complete"


def test_user_detail_wide_matrix_expansion_and_no_false_assets(app_env):
    """Covers scenario 11: USER DETAIL rows expand cleanly without false assets or duplicate employees."""
    headers = [
        "S.NO", "USER NAME", "DESIG", "", "DEPT", "LOCATION",
        "ASSET ID ", "MONITOR ID", "KEYBOARD ID", "MOUSE ID", "UPS ID", "LAPTOP ID",
    ]
    rows = [
        # Row 1: Repeated user with 2 devices + comma-separated KBD IDs
        (2, ["1", "SYNTHETIC USER A", "OFFICER", "EMP-9001", "IT Dept", "ADMIN-TF", "CPU-651", "MON-013", "KBD-651,IT-IMP-KBD-MSE-004", "", "UPS-651", "LAP-139"]),
        # Row 2: Same employee, second workstation (should NOT duplicate employee!)
        (3, ["2", "SYNTHETIC USER A", "OFFICER", "EMP-9001", "IT Dept", "ADMIN-TF", "CPU-491", "", "", "", "", ""]),
        # Row 3: Employee row with NO device IDs -> must NOT create a false physical asset!
        (4, ["3", "NO DEVICE USER", "CLERK", "10099999", "HR", "ADMIN-GF", "", "-", "NA", "", "", ""]),
    ]

    assert is_wide_allocation_sheet("USER DETAIL", headers) is True
    exp_headers, exp_rows, stats = expand_user_detail_sheet(headers, rows)
    assert stats["rows_without_devices"] == 1
    assert stats["expanded_devices"] == 7  # CPU-651, MON-013, KBD-651, IT-IMP-KBD-MSE-004, UPS-651, LAP-139, CPU-491

    svc = app_env["service"]
    validated = validate_mapped_rows(
        headers=exp_headers,
        rows=exp_rows,
        mapping=guess_column_mapping(exp_headers, "USER DETAIL"),
        default_category_slug="",
        known_categories=_known_cats(svc),
    )
    detect_duplicates(validated, set(), set())
    imp = TransactionalImporter(app_env["db"], app_env["paths"]).execute_import(
        source_file=app_env["tmp"] / "user_detail.xlsx",
        file_sha256="dummysha",
        worksheet_name="USER DETAIL",
        profile_id=None,
        profile_name="USER DETAIL Matrix",
        category_slug="",
        validated_rows=validated,
    )
    assert imp["imported"] == 7
    # Employee appears once, NOT twice!
    emps = [e for e in svc.org.list_employees() if e["full_name"] == "SYNTHETIC USER A"]
    assert len(emps) == 1
    # No false asset created for "NO DEVICE USER"
    assert all(a["employee_name"] != "NO DEVICE USER" for a in svc.assets.list_assets())


def test_real_org_workbook_end_to_end_pipeline_and_cpu651_consistency(app_env):
    """Test NOVEMBER_INVENTORY_2026_current - Copy.xlsx end-to-end against isolated test SQLite DB."""
    import os
    from app.imports.validator import export_validation_errors
    from app.imports.workbook_pipeline import analyse_workbook_pipeline, execute_workbook_pipeline

    real_wb = Path(r"C:\Users\deepa\OneDrive\Desktop\NOVEMBER_INVENTORY_2026_current - Copy.xlsx")
    if not real_wb.exists():
        return

    svc = app_env["service"]
    try:
        analysis = analyse_file(real_wb)
    except PermissionError:
        import pytest
        pytest.skip("Desktop workbook is currently locked by another application (e.g. Excel)")

    # 1. Verify CPU-651 consistency in Preview, Validation, and Error Report on USER DETAIL
    ud_sheet = next(s for s in analysis.sheets if s.name == "USER DETAIL")
    raw_h, raw_r = extract_sheet_table(ud_sheet, header_row=ud_sheet.suggested_header_row)
    exp_h, exp_r, ustats = expand_user_detail_sheet(raw_h, raw_r)
    assert ustats["source_rows"] == 674
    assert any(cells[0] == "CPU-651" for _, cells in exp_r)

    ud_val = validate_mapped_rows(
        headers=exp_h,
        rows=exp_r,
        mapping=guess_column_mapping(exp_h, "USER DETAIL"),
        default_category_slug="",
        known_categories=_known_cats(svc),
    )
    cpu651_rows = [r for r in ud_val if r.asset_tag == "CPU-651"]
    assert len(cpu651_rows) == 1
    assert cpu651_rows[0].is_valid and not cpu651_rows[0].errors and not cpu651_rows[0].warnings
    err_csv = app_env["tmp"] / "ud_err_check.csv"
    export_validation_errors(err_csv, "USER DETAIL", ud_val)
    with err_csv.open("r", encoding="utf-8-sig") as f:
        err_rows = list(csv.reader(f))
    # CPU-651 has valid ID & category and missing optional serial must NOT trigger false errors/warnings
    assert not any(len(r) >= 3 and r[2] == "CPU-651" for r in err_rows)

    # 2. Run full automatic whole-workbook pipeline
    plan = analyse_workbook_pipeline(
        analysis,
        known_categories=_known_cats(svc),
        existing_tags=set(),
        existing_serials=set(),
    )
    assert plan.total_physical_importable > 3000
    assert plan.total_assignments_matched > 1000
    assert plan.unique_employees > 100

    res = execute_workbook_pipeline(app_env["db"], app_env["paths"], plan, retain_source_copy=False)
    assert res["imported_assets"] == plan.total_physical_importable

    # Verify CPU-651 exists ONCE as a physical Computer/Desktop and is matched to an employee
    cpu651 = svc.assets.list_assets(search="CPU-651")
    assert any(a["asset_tag"] == "CPU-651" and bool(a["employee_name"]) for a in cpu651)

    # Verify Dashboard counts match actual DB physical asset count (not inflated by 674 USER DETAIL rows!)
    dash = DashboardService(app_env["db"]).get_dashboard_data()
    assert dash["total_assets"] == res["imported_assets"]
    assert svc.assets.count_unmatched_assignments("Unmatched") == res["unmatched_assignments"]

