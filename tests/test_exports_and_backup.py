"""Tests for XLSX/CSV/ReportLab PDF export accuracy and SQLite Backup & Restore."""

from __future__ import annotations

import csv
import openpyxl

from app.models.entities import AssetRecord
from app.services.backup_service import BackupService
from app.services.report_service import REPORT_TYPES, ReportService


def test_exports_xlsx_csv_pdf(app_env):
    svc = app_env["service"]
    pwr_cat = svc.assets.get_category_by_slug("power_equipment")
    ups_sub = next(s for s in svc.assets.list_subcategories(category_slug="power_equipment") if s["slug"] == "ups")
    svc.create_asset(
        AssetRecord(
            asset_tag="SYN-UPS-009",
            category_id=int(pwr_cat["id"]),
            subcategory_id=int(ups_sub["id"]),
            manufacturer="BPE",
            model="BP1000",
            serial_number="007788",
            purchase_value=4500.0,
            status="Available",
        )
    )

    rep_svc = ReportService(app_env["db"], app_env["paths"])
    # Verify all 20 report keys execute cleanly against SQLite
    for key, _ in REPORT_TYPES:
        res = rep_svc.build_report(key)
        assert isinstance(res["headers"], list)
        assert isinstance(res["rows"], list)

    csv_path = rep_svc.export_report("ups", "csv")
    with csv_path.open("r", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    assert len(rows) == 2
    assert rows[1][0] == "SYN-UPS-009"
    assert rows[1][5] == "007788"

    xlsx_path = rep_svc.export_report("ups", "xlsx")
    wb = openpyxl.load_workbook(xlsx_path)
    assert wb.active.cell(row=4, column=1).value == "SYN-UPS-009"
    wb.close()

    pdf_path = rep_svc.export_report("ups", "pdf")
    assert pdf_path.exists() and pdf_path.read_bytes().startswith(b"%PDF")


def test_backup_verify_and_restore(app_env):
    svc = app_env["service"]
    cat = svc.assets.get_category_by_slug("printing_scanning")
    sub = next(s for s in svc.assets.list_subcategories(category_slug="printing_scanning") if s["slug"] == "scanners")
    aid = svc.create_asset(AssetRecord(asset_tag="SYN-SCN-100", category_id=int(cat["id"]), subcategory_id=int(sub["id"]), manufacturer="CANON", model="LIDE"))

    doc = app_env["tmp"] / "manual.txt"
    doc.write_text("Scanner receipt", encoding="utf-8")
    svc.attach_document(aid, doc)

    backup_svc = BackupService(app_env["db"], app_env["paths"])
    b1 = backup_svc.create_backup(label="gold")
    assert b1["verified"] is True
    assert b1["asset_count"] == 1
    assert b1["document_count"] == 1

    # Add a second asset AFTER backup, then restore backup and confirm state reverts cleanly + safety backup created
    svc.create_asset(AssetRecord(asset_tag="SYN-SCN-200", category_id=int(cat["id"]), subcategory_id=int(sub["id"])))
    assert len(svc.assets.list_assets()) == 2

    from pathlib import Path
    restore_res = backup_svc.restore_backup(Path(b1["path"]))
    assert restore_res["ok"] is True
    assert restore_res["restored_assets"] == 1
    assert Path(restore_res["safety_backup"]).exists()
    assert [a["asset_tag"] for a in svc.assets.list_assets()] == ["SYN-SCN-100"]
