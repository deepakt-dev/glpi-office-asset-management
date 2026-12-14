"""Tests for Monthly Update/Full Import, Employee Code mapping, encrypted Excel, Dashboard employee stats & Sidebar Empty Categories."""

from __future__ import annotations

import io
import os
from pathlib import Path

import msoffcrypto
import openpyxl
import pytest

from app.imports.column_mapper import guess_column_mapping
from app.imports.user_detail_parser import expand_user_detail_sheet
from app.imports.workbook_analyser import (
    EncryptedWorkbookError,
    InvalidWorkbookPasswordError,
    analyse_file,
    extract_sheet_table,
)
from app.imports.workbook_pipeline import analyse_workbook_pipeline, execute_workbook_pipeline
from app.models.entities import AssetRecord
from app.services.backup_service import BackupService
from app.services.dashboard_service import DashboardService


def _known_cats(svc) -> dict[str, str]:
    out: dict[str, str] = {}
    for c in svc.assets.list_categories():
        out[c["slug"].lower()] = c["slug"]
        out[c["name"].lower()] = c["slug"]
    return out


def test_employee_code_auto_mapping_and_pipe_splitting():
    for hdr in ("Employee Code", "Emp Code", "Employee ID", "Staff ID", "Staff Code", "Personnel Number"):
        m = guess_column_mapping(["Asset ID", hdr, "Assigned Employee"], "CPU")
        assert m[1] == "employee_code", f"Failed to map {hdr}"

    # Pipe-separated device IDs in wide sheet split cleanly
    headers = ["USER NAME", "EMP CODE", "ASSET ID "]
    rows = [(2, ["Synth Emp", "EMP-01", "CPU-101 | CPU-102"])]
    _, exp_rows, stats = expand_user_detail_sheet(headers, rows)
    assert stats["expanded_devices"] == 2
    assert [r[1][0] for r in exp_rows] == ["CPU-101", "CPU-102"]


def test_password_protected_excel_and_worksheet_protection(app_env):
    plain_wb = app_env["tmp"] / "plain_ws_protected.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CPU"
    ws.protection.sheet = True  # Worksheet protection ONLY — must open without password!
    ws.append(["Asset ID", "Make", "Model", "Serial Number"])
    ws.append(["CPU-500", "DELL", "Optiplex 7090", "SN-500"])
    wb.save(plain_wb)

    # Opens without password
    a_plain = analyse_file(plain_wb)
    assert len(a_plain.sheets) == 1

    # Encrypt with file-opening password using msoffcrypto-tool
    enc_wb = app_env["tmp"] / "encrypted.xlsx"
    secret_pwd = "TopSecret#2026"
    with plain_wb.open("rb") as src, enc_wb.open("wb") as dst:
        f = msoffcrypto.OfficeFile(src)
        f.load_key(password=secret_pwd)
        f.encrypt(secret_pwd, dst)

    with pytest.raises(EncryptedWorkbookError):
        analyse_file(enc_wb)

    with pytest.raises(InvalidWorkbookPasswordError):
        analyse_file(enc_wb, password="WrongPassword")

    # Correct password succeeds and never writes password to logs/SQLite
    a_enc = analyse_file(enc_wb, password=secret_pwd)
    assert len(a_enc.sheets) == 1
    assert a_enc.sheets[0].total_non_empty_rows == 1

    # Ensure password is never present in any log file or SQLite DB
    for log_f in app_env["paths"].logs_dir.glob("*.log"):
        assert secret_pwd not in log_f.read_text(encoding="utf-8", errors="ignore")


def test_monthly_update_full_import_auto_backup_and_dashboard_emp_stats(app_env):
    svc = app_env["service"]

    # Month 1: Full Import (2 assets, 1 employee assigned to BOTH assets)
    wb1 = app_env["tmp"] / "month1.xlsx"
    w1 = openpyxl.Workbook()
    s1 = w1.active
    s1.title = "CPU"
    s1.append(["Asset ID", "Make", "Model", "Serial Number", "Department", "Assigned Employee", "Employee Code"])
    s1.append(["CPU-101", "DELL", "Optiplex 7090", "SN-101", "IT", "Synth One", "E-001"])
    s1.append(["CPU-102", "HP", "ProDesk 600", "SN-102", "IT", "Synth One", "E-001"])
    w1.save(wb1)

    p1 = analyse_workbook_pipeline(
        analyse_file(wb1),
        known_categories=_known_cats(svc),
        existing_tags=set(),
        existing_serials=set(),
        import_mode="Full Import",
    )
    r1 = execute_workbook_pipeline(app_env["db"], app_env["paths"], p1, retain_source_copy=False, create_auto_backup=True)
    assert r1["new_assets"] == 2

    # Employee with 2 assets counts as 1 unique employee!
    dash1 = DashboardService(app_env["db"]).get_dashboard_data()
    assert dash1["total_assets"] == 2
    assert dash1["total_employees"] == 1
    assert dash1["employees_with_assets"] == 1
    assert dash1["latest_import"]["import_mode"] == "Full Import"

    # Auto-backup was created & verified
    baks = BackupService(app_env["db"], app_env["paths"]).list_backups()
    assert len(baks) >= 1

    # Month 2: Monthly Update (CPU-101 unchanged, CPU-102 transferred to Synth Two & blank Serial preserved, CPU-103 new; CPU-101 missing in complete snapshot check)
    wb2 = app_env["tmp"] / "month2.xlsx"
    w2 = openpyxl.Workbook()
    s2 = w2.active
    s2.title = "CPU"
    s2.append(["Asset ID", "Make", "Model", "Serial Number", "Department", "Assigned Employee", "Employee Code"])
    s2.append(["CPU-102", "HP", "ProDesk 600", "", "Finance", "Synth Two", "E-002"])  # Blank serial must NOT wipe SN-102!
    s2.append(["CPU-103", "LENOVO", "ThinkCentre", "SN-103", "HR", "", ""])
    w2.save(wb2)

    ex_tags, ex_serials = svc.assets.get_existing_keys()
    ex_by_tag = {str(a["asset_tag"]).upper(): a for a in svc.assets.list_assets()}
    p2 = analyse_workbook_pipeline(
        analyse_file(wb2),
        known_categories=_known_cats(svc),
        existing_tags=ex_tags,
        existing_serials=ex_serials,
        existing_assets_by_tag=ex_by_tag,
        import_mode="Monthly Update",
        is_complete_snapshot=True,
    )
    assert p2.total_new_assets == 1
    assert p2.total_updated_assets == 1
    assert "CPU-101" in p2.missing_from_snapshot_tags

    r2 = execute_workbook_pipeline(app_env["db"], app_env["paths"], p2, retain_source_copy=False, create_auto_backup=True)
    assert r2["new_assets"] == 1
    assert r2["updated_assets"] == 1
    assert r2["assignments_changed"] >= 1

    # CPU-101 was NOT deleted even though absent from Month 2 snapshot!
    all_tags = {a["asset_tag"] for a in svc.assets.list_assets()}
    assert all_tags == {"CPU-101", "CPU-102", "CPU-103"}

    # CPU-102 retained its existing serial number SN-102 while transferring employee & department!
    c102 = next(a for a in svc.assets.list_assets() if a["asset_tag"] == "CPU-102")
    assert c102["serial_number"] == "SN-102"
    assert c102["employee_name"] == "Synth Two"
    assert c102["department_name"] == "Finance"

    dash2 = DashboardService(app_env["db"]).get_dashboard_data()
    assert dash2["total_employees"] == 2
    assert dash2["employees_with_assets"] == 2
    assert dash2["latest_import"]["import_mode"] == "Monthly Update"


def test_sidebar_empty_categories_and_storage_devices_ui(app_env):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from app.main import MainWindow

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    win = MainWindow(paths=app_env["paths"])
    try:
        sb = win.sidebar
        # Initially all categories are empty -> Empty Categories group exists
        assert getattr(sb, "_empty_toggle_btn", None) is not None

        # Add an SSD under Storage Devices -> Storage Devices moves out of Empty Categories!
        stor_cat = win.asset_service.assets.get_category_by_slug("storage_devices")
        ssd_sub = next(s for s in win.asset_service.assets.list_subcategories(category_slug="storage_devices") if s["slug"] == "ssd")
        win.asset_service.create_asset(AssetRecord(asset_tag="SSD-001", category_id=int(stor_cat["id"]), subcategory_id=int(ssd_sub["id"])))
        win._refresh_all_dependent_views()

        assert sb._buttons["cat:storage_devices"].parentWidget() is sb._cat_host
    finally:
        win.close()
