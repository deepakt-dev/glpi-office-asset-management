"""Tests for Feature 11 (Repair UI removal with DB preservation) and Feature 12 (Color-coded Remarks import & UI)."""

from __future__ import annotations

import csv
import os
from pathlib import Path

import openpyxl
from openpyxl.styles import PatternFill
import pytest

from app.database.connection import DatabaseManager
from app.database.migrations import _migration_v1, _migration_v2, _migration_v3, _migration_v4, _migration_v5, run_migrations
from app.imports.workbook_analyser import analyse_file
from app.imports.workbook_pipeline import analyse_workbook_pipeline, execute_workbook_pipeline
from app.models.entities import AssetRecord
from app.services.report_service import REPORT_TYPES


def _known_cats(svc) -> dict[str, str]:
    out: dict[str, str] = {}
    for c in svc.assets.list_categories():
        out[c["slug"].lower()] = c["slug"]
        out[c["name"].lower()] = c["slug"]
    return out


def test_color_coded_remarks_excel_and_csv_and_monthly_updates(app_env):
    svc = app_env["service"]

    # Build synthetic multi-sheet Excel workbook with Green, Red, Blue, uncolored, blank, and long remarks
    wb_path = app_env["tmp"] / "remarks_test.xlsx"
    wb = openpyxl.Workbook()
    ws_cpu = wb.active
    ws_cpu.title = "CPU"
    ws_cpu.append(["Asset ID", "Make", "Model", "Serial Number", "Remarks"])

    long_note = "Verified asset allocation in Annex Building Room 204; " * 5
    rows_spec = [
        ("CPU-301", "DELL", "Optiplex 7090", "SN-301", "Verified working", "FF00B050"),   # Green
        ("CPU-302", "HP", "ProDesk 600", "SN-302", "Damaged power supply", "FFFF0000"),  # Red
        ("CPU-303", "LENOVO", "ThinkCentre", "SN-303", "Reserved for audit", "FF0070C0"), # Blue
        ("CPU-304", "ACER", "Veriton", "SN-304", "Ordinary uncolored note", None),        # Neutral
        ("CPU-305", "DELL", "Optiplex 3080", "SN-305", "", None),                         # No remark
        ("CPU-306", "HP", "EliteDesk", "SN-306", long_note.strip(), "FF92D050"),          # Long + Green
    ]
    for idx, (tag, mfr, mdl, sn, rem, rgb) in enumerate(rows_spec, start=2):
        ws_cpu.append([tag, mfr, mdl, sn, rem])
        if rgb:
            ws_cpu.cell(row=idx, column=5).fill = PatternFill(start_color=rgb, end_color=rgb, fill_type="solid")

    ws_prt = wb.create_sheet("PTR")
    ws_prt.append(["Asset ID", "Make", "Model", "Serial Number", "Remarks"])
    ws_prt.append(["PTR-401", "EPSON", "M200", "SN-P401", "Toner replaced"])
    ws_prt.cell(row=2, column=5).fill = PatternFill(start_color="FF00B0F0", end_color="FF00B0F0", fill_type="solid")  # Blue
    wb.save(wb_path)

    # Full Import
    plan = analyse_workbook_pipeline(
        analyse_file(wb_path),
        known_categories=_known_cats(svc),
        existing_tags=set(),
        existing_serials=set(),
        import_mode="Full Import",
    )
    res = execute_workbook_pipeline(app_env["db"], app_env["paths"], plan, retain_source_copy=False, create_auto_backup=False)
    assert res["imported_assets"] == 7

    by_tag = {a["asset_tag"]: a for a in svc.assets.list_assets()}
    assert by_tag["CPU-301"]["remark_color"] == "green"
    assert by_tag["CPU-302"]["remark_color"] == "red"
    assert by_tag["CPU-303"]["remark_color"] == "blue"
    assert by_tag["CPU-304"]["remark_color"] == "neutral"
    assert by_tag["CPU-305"]["remarks"] == "" and by_tag["CPU-305"]["remark_color"] == ""
    assert by_tag["CPU-306"]["remarks"] == long_note.strip() and by_tag["CPU-306"]["remark_color"] == "green"
    assert by_tag["PTR-401"]["remark_color"] == "blue"

    # Monthly Update:
    # - CPU-301 receives blank remark -> existing green remark must NOT be erased!
    # - CPU-302 receives same remark -> must NOT duplicate!
    # - CPU-304 receives updated remark -> preserves both & records REMARK_UPDATED in history!
    wb2_path = app_env["tmp"] / "remarks_monthly.xlsx"
    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2.title = "CPU"
    ws2.append(["Asset ID", "Make", "Model", "Serial Number", "Remarks"])
    ws2.append(["CPU-301", "DELL", "Optiplex 7090", "SN-301", ""])
    ws2.append(["CPU-302", "HP", "ProDesk 600", "SN-302", "Damaged power supply"])
    ws2.append(["CPU-304", "ACER", "Veriton", "SN-304", "Moved to Annex"])
    ws2.cell(row=4, column=5).fill = PatternFill(start_color="FF00B050", end_color="FF00B050", fill_type="solid")
    wb2.save(wb2_path)

    ex_tags, ex_serials = svc.assets.get_existing_keys()
    ex_map = {str(a["asset_tag"]).upper(): a for a in svc.assets.list_assets()}
    plan2 = analyse_workbook_pipeline(
        analyse_file(wb2_path),
        known_categories=_known_cats(svc),
        existing_tags=ex_tags,
        existing_serials=ex_serials,
        existing_assets_by_tag=ex_map,
        import_mode="Monthly Update",
    )
    execute_workbook_pipeline(app_env["db"], app_env["paths"], plan2, retain_source_copy=False, create_auto_backup=False)

    by_tag2 = {a["asset_tag"]: a for a in svc.assets.list_assets()}
    assert by_tag2["CPU-301"]["remarks"] == "Verified working" and by_tag2["CPU-301"]["remark_color"] == "green"
    assert by_tag2["CPU-302"]["remarks"] == "Damaged power supply"
    assert "Ordinary uncolored note" in by_tag2["CPU-304"]["remarks"]
    assert "Moved to Annex" in by_tag2["CPU-304"]["remarks"]
    assert by_tag2["CPU-304"]["remark_color"] == "green"

    # CSV import: neutral indicator, no invented colors
    csv_path = app_env["tmp"] / "remarks_csv.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Asset ID", "Make", "Model", "Remarks"])
        w.writerow(["LAP-901", "DELL", "Latitude", "CSV plain remark"])
    plan_csv = analyse_workbook_pipeline(
        analyse_file(csv_path),
        known_categories=_known_cats(svc),
        existing_tags=set(),
        existing_serials=set(),
        import_mode="Full Import",
    )
    execute_workbook_pipeline(app_env["db"], app_env["paths"], plan_csv, retain_source_copy=False, create_auto_backup=False)
    lap901 = next(a for a in svc.assets.list_assets() if a["asset_tag"] == "LAP-901")
    assert lap901["remarks"] == "CSV plain remark" and lap901["remark_color"] == "neutral"


def test_repair_ui_removed_while_preserving_existing_repair_data(tmp_path: Path):
    db_path = tmp_path / "v5_with_repairs.db"
    db = DatabaseManager(db_path)
    with db.transaction() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations (version INTEGER PRIMARY KEY, description TEXT NOT NULL, applied_at TEXT NOT NULL DEFAULT (datetime('now')))"
        )
        for ver, fn in [(1, _migration_v1), (2, _migration_v2), (3, _migration_v3), (4, _migration_v4), (5, _migration_v5)]:
            fn(conn)
            conn.execute("INSERT INTO schema_migrations (version, description) VALUES (?, 'prev')", (ver,))

        comp_id = int(conn.execute("SELECT id FROM asset_categories WHERE slug='computers'").fetchone()[0])
        conn.execute("INSERT INTO assets (asset_tag, category_id, status) VALUES ('REP-001', ?, 'Under Repair')", (comp_id,))
        aid = int(conn.execute("SELECT last_insert_rowid()").fetchone()[0])
        conn.execute("INSERT INTO repairs (asset_id, reported_date, issue_description, repair_status) VALUES (?, '2026-10-01', 'Fan issue', 'Open')", (aid,))

    assert run_migrations(db) == 12
    with db.read_conn() as conn:
        # Existing 'Under Repair' asset & repair row preserved, NOT silently converted to Available!
        row = conn.execute("SELECT status, completeness_status FROM assets WHERE asset_tag='REP-001'").fetchone()
        assert row["status"] == "Under Repair"
        assert row["completeness_status"] == "Needs Review"
        assert conn.execute("SELECT COUNT(*) FROM repairs").fetchone()[0] == 1
        # 'Under Repair' removed from active UI status choices
        active_statuses = {r["name"] for r in conn.execute("SELECT name FROM asset_statuses WHERE active = 1").fetchall()}
        assert "Under Repair" not in active_statuses

    # Repair reports removed from UI dropdown
    report_keys = {k for k, _ in REPORT_TYPES}
    assert "under_repair" not in report_keys
    assert "repair_history" not in report_keys


def test_remarks_and_repair_removal_ui_rendering(app_env):
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from app.main import MainWindow
    from app.ui.assets.asset_detail_dialog import AssetDetailDialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    svc = app_env["service"]
    comp_cat = svc.assets.get_category_by_slug("computers")
    lap_sub = next(s for s in svc.assets.list_subcategories(category_slug="computers") if s["slug"] == "laptops")
    aid = svc.create_asset(
        AssetRecord(
            asset_tag="UI-REM-1",
            category_id=int(comp_cat["id"]),
            subcategory_id=int(lap_sub["id"]),
            remarks="Checked & verified",
            remark_color="green",
            remark_source="test.xlsx | CPU row 2",
        )
    )

    win = MainWindow(paths=app_env["paths"])
    dlg = AssetDetailDialog(svc, aid, parent=win)
    try:
        # Repair button removed & empty repair history tab hidden
        assert not hasattr(dlg, "_btn_repair")
        assert dlg._tabs.isTabVisible(dlg._rep_tab_idx) is False
        # Table renders Remarks column with icon
        win.navigate("all_assets")
        rem_col = next(i for i, (k, _, _) in enumerate(__import__("app.ui.assets.asset_table_widget", fromlist=["BASE_COLUMNS"]).BASE_COLUMNS) if k == "remarks")
        item = win.inventory_view.table.item(0, rem_col)
        assert item is not None and not item.icon().isNull()
        assert "Available (Green)" in item.toolTip()
        # Dedicated Remarks tab shows structured note card
        assert dlg._tabs.tabText(dlg._rem_tab_idx).startswith("Remarks")
        assert dlg._rem_list_lay.count() >= 2  # card + stretch
    finally:
        dlg.close()
        win.close()


def test_dedicated_remarks_tab_multi_sheet_cell_comments_yellow_and_empty_state(app_env):
    """Test Excel cell Comments across Asset ID / Serial / IP & MAC sheets, Yellow fill, and empty Remarks tab."""
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from openpyxl.comments import Comment
    from app.ui.assets.asset_detail_dialog import AssetDetailDialog

    svc = app_env["service"]
    wb_path = app_env["tmp"] / "multi_notes.xlsx"
    wb = openpyxl.Workbook()
    ws_cpu = wb.active
    ws_cpu.title = "CPU"
    ws_cpu.append(["Asset ID", "Make", "Model", "Serial Number", "Remarks"])
    ws_cpu.append(["CPU-701", "DELL", "Optiplex", "SN-701", "Primary remark"])
    ws_cpu.cell(row=2, column=5).fill = PatternFill(start_color="FFFFFF00", end_color="FFFFFF00", fill_type="solid")  # Yellow
    ws_cpu.cell(row=2, column=1).comment = Comment("Note on Asset ID cell", "Auditor")
    ws_cpu.cell(row=2, column=4).comment = Comment("Note on Serial cell", "Auditor")
    ws_cpu.append(["CPU-702", "HP", "ProDesk", "SN-702", ""])  # Asset without remarks/notes

    ws_ip = wb.create_sheet("IP & MAC")
    ws_ip.append(["ASSET ID", "IP Address"])
    ws_ip.append(["CPU-701", "10.0.0.50"])
    ws_ip.cell(row=2, column=2).comment = Comment("Static IP note from IP & MAC sheet", "NetAdmin")
    wb.save(wb_path)

    plan = analyse_workbook_pipeline(
        analyse_file(wb_path),
        known_categories=_known_cats(svc),
        existing_tags=set(),
        existing_serials=set(),
        import_mode="Full Import",
    )
    execute_workbook_pipeline(app_env["db"], app_env["paths"], plan, retain_source_copy=False, create_auto_backup=False)

    by_tag = {a["asset_tag"]: a for a in svc.assets.list_assets()}
    assert by_tag["CPU-701"]["remark_color"] == "yellow"
    notes_701 = svc.assets.list_asset_remarks(int(by_tag["CPU-701"]["id"]))
    texts_701 = {n["note_text"] for n in notes_701}
    assert texts_701 == {
        "Primary remark",
        "Note on Asset ID cell",
        "Note on Serial cell",
        "Static IP note from IP & MAC sheet",
    }
    assert len(svc.assets.list_asset_remarks(int(by_tag["CPU-702"]["id"]))) == 0

    # UI Remarks tab: CPU-701 shows 4 cards, CPU-702 shows exact empty state message
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dlg1 = AssetDetailDialog(svc, int(by_tag["CPU-701"]["id"]))
    dlg2 = AssetDetailDialog(svc, int(by_tag["CPU-702"]["id"]))
    try:
        assert dlg1._tabs.tabText(dlg1._rem_tab_idx) == "Remarks (4)"
        assert dlg2._tabs.tabText(dlg2._rem_tab_idx) == "Remarks"
        empty_lbl = dlg2._rem_list_lay.itemAt(0).widget()
        assert empty_lbl is not None and empty_lbl.text() == "No remarks or notes available for this asset."
    finally:
        dlg1.close()
        dlg2.close()


def test_excel_legacy_notes_authors_colors_and_resync_regression(app_env):
    """
    Regression test for actual Excel legacy Notes extraction:
    - LAP-211 with unfilled cell & Note by author 'user' ("user:\\nTHIS LAPTOP IS ASSET TRANSFER FROM HYDERABAD MANAGER PRASHANTH CELL")
    - Green-highlighted Asset IDs (LAP-208, LAP-209, LAP-210) retaining green colour without fake remarks
    - Red & Blue highlighted Asset IDs + Remarks column entry on LAP-032 ("ASSET TRANSFER") + multiple Notes
    - Re-importing against an existing DB (Full Import & Monthly Update) syncs Excel Notes cleanly without duplicates
    - Remarks tab renders complete Note text, Author, neutral/red/blue dot, and source Sheet | Row | Cell
    """
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from openpyxl.comments import Comment
    from app.ui.assets.asset_detail_dialog import AssetDetailDialog

    svc = app_env["service"]
    wb_path = app_env["tmp"] / "laptop_notes_regression.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "LAPTOP"
    ws.append(["LAPTOP - ID", "LAP Sl No", "Make", "Model", "REMARKS"])

    # Row 2: LAP-032 with Blue Asset ID highlight + Note, plus Remarks col "ASSET TRANSFER" (Red) & Serial Note
    ws.append(["LAP-032", "5CD8416MQD", "HP LAPTOP", "430 G5", "ASSET TRANSFER"])
    ws.cell(row=2, column=1).fill = PatternFill(start_color="FF00B0F0", end_color="FF00B0F0", fill_type="solid")
    ws.cell(row=2, column=1).comment = Comment("Admin:\nHAND OVER TO USER ON 15-04-2025", "Admin")
    ws.cell(row=2, column=2).comment = Comment("Admin:\n1 TB SSD REPLACED", "Admin")
    ws.cell(row=2, column=5).fill = PatternFill(start_color="FFFF0000", end_color="FFFF0000", fill_type="solid")

    # Rows 3-5: Green Asset IDs without Note text
    for r_i, tag in enumerate(("LAP-208", "LAP-209", "LAP-210"), start=3):
        ws.append([tag, "", "Acer LAPTOP", "TRAVEL LITE", ""])
        ws.cell(row=r_i, column=1).fill = PatternFill(start_color="FF00B050", end_color="FF00B050", fill_type="solid")

    # Row 6: LAP-211 with unfilled cell and legacy Excel Note by 'user'
    ws.append(["LAP-211", "SN-LAP-211", "Acer LAPTOP", "TRAVEL LITE", ""])
    ws.cell(row=6, column=1).comment = Comment(
        "user:\nTHIS LAPTOP IS ASSET TRANSFER FROM HYDERABAD MANAGER PRASHANTH CELL",
        "user",
    )

    # Row 7: Red Asset ID highlight with Note
    ws.append(["LAP-212", "SN-LAP-212", "Acer LAPTOP", "TL 14-52M", ""])
    ws.cell(row=7, column=1).fill = PatternFill(start_color="FFC00000", end_color="FFC00000", fill_type="solid")
    ws.cell(row=7, column=1).comment = Comment("USER:\nASSET TRANSFER TO TRICHY", "USER")

    wb.save(wb_path)

    # Simulate pre-existing DB before Notes extraction (e.g. LAP-032 only has Remarks column text)
    comp_cat = svc.assets.get_category_by_slug("computers")
    lap_sub = next(s for s in svc.assets.list_subcategories(category_slug="computers") if s["slug"] == "laptops")
    svc.create_asset(
        AssetRecord(
            asset_tag="LAP-032",
            serial_number="5CD8416MQD",
            category_id=int(comp_cat["id"]),
            subcategory_id=int(lap_sub["id"]),
            manufacturer="HP LAPTOP",
            model="430 G5",
            remarks="ASSET TRANSFER",
            source_sheet="LAPTOP",
            source_row=2,
        )
    )

    existing_tags, existing_serials = svc.assets.get_existing_keys()
    existing_by_tag = {a["asset_tag"].upper(): a for a in svc.assets.list_assets()}
    plan = analyse_workbook_pipeline(
        analyse_file(wb_path),
        known_categories=_known_cats(svc),
        existing_tags=existing_tags,
        existing_serials=existing_serials,
        existing_assets_by_tag=existing_by_tag,
        import_mode="Full Import",
    )
    res = execute_workbook_pipeline(app_env["db"], app_env["paths"], plan, retain_source_copy=False, create_auto_backup=False)
    assert res["notes_synced"] >= 4

    by_tag = {a["asset_tag"]: a for a in svc.assets.list_assets()}

    # LAP-208..210 keep green Asset ID colour without inventing fake remark rows
    for g_tag in ("LAP-208", "LAP-209", "LAP-210"):
        assert by_tag[g_tag]["remark_color"] == "green"
        assert svc.assets.list_asset_remarks(int(by_tag[g_tag]["id"])) == []

    # LAP-211 gets exact Note text, author='user', cell='A6', neutral color (NOT yellow popup)
    notes_211 = svc.assets.list_asset_remarks(int(by_tag["LAP-211"]["id"]))
    assert len(notes_211) == 1
    assert notes_211[0]["note_text"] == "THIS LAPTOP IS ASSET TRANSFER FROM HYDERABAD MANAGER PRASHANTH CELL"
    assert notes_211[0]["note_author"] == "user"
    assert notes_211[0]["note_color"] == "neutral"
    assert notes_211[0]["note_type"] == "cell_comment"
    assert notes_211[0]["source_sheet"] == "LAPTOP"
    assert notes_211[0]["source_cell"] == "A6"
    assert notes_211[0]["source_row"] == 6

    # Pre-existing LAP-032 keeps "ASSET TRANSFER" AND gained both Excel Cell Notes with blue/red/neutral colours & authors
    notes_032 = svc.assets.list_asset_remarks(int(by_tag["LAP-032"]["id"]))
    assert len(notes_032) == 3
    by_text_032 = {n["note_text"]: n for n in notes_032}
    assert by_text_032["ASSET TRANSFER"]["note_color"] == "red"
    assert by_text_032["ASSET TRANSFER"]["note_type"] == "remark"
    assert by_text_032["HAND OVER TO USER ON 15-04-2025"]["note_color"] == "blue"
    assert by_text_032["HAND OVER TO USER ON 15-04-2025"]["note_author"] == "Admin"
    assert by_text_032["HAND OVER TO USER ON 15-04-2025"]["note_type"] == "cell_comment"
    assert by_text_032["1 TB SSD REPLACED"]["note_color"] == "neutral"

    # LAP-212 red fill + USER note
    notes_212 = svc.assets.list_asset_remarks(int(by_tag["LAP-212"]["id"]))
    assert len(notes_212) == 1
    assert notes_212[0]["note_text"] == "ASSET TRANSFER TO TRICHY"
    assert notes_212[0]["note_color"] == "red"
    assert notes_212[0]["note_author"] == "USER"

    # Re-import in Monthly Update mode is idempotent for remarks
    plan2 = analyse_workbook_pipeline(
        analyse_file(wb_path),
        known_categories=_known_cats(svc),
        existing_tags={a["asset_tag"].upper() for a in svc.assets.list_assets()},
        existing_serials={a["serial_number"].upper() for a in svc.assets.list_assets() if a["serial_number"]},
        existing_assets_by_tag={a["asset_tag"].upper(): a for a in svc.assets.list_assets()},
        import_mode="Monthly Update",
    )
    execute_workbook_pipeline(app_env["db"], app_env["paths"], plan2, retain_source_copy=False, create_auto_backup=False)
    assert len(svc.assets.list_asset_remarks(int(by_tag["LAP-032"]["id"]))) == 3
    assert len(svc.assets.list_asset_remarks(int(by_tag["LAP-211"]["id"]))) == 1

    # UI verification on AssetDetailDialog -> Remarks tab for LAP-211
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    dlg = AssetDetailDialog(svc, int(by_tag["LAP-211"]["id"]))
    try:
        assert dlg._tabs.tabText(dlg._rem_tab_idx) == "Remarks (1)"
        all_labels = [lbl.text() for lbl in dlg._tab_remarks.findChildren(QtWidgets.QLabel)]
        joined = "\n".join(all_labels)
        assert "Excel Note · LAP-211" in joined
        assert "Author: user" in joined
        assert "THIS LAPTOP IS ASSET TRANSFER FROM HYDERABAD MANAGER PRASHANTH CELL" in joined
        assert "Source: LAPTOP | Row 6 | Cell A6" in joined
    finally:
        dlg.close()


def test_status_only_green_red_remark_indicators_and_dynamic_updates(app_env):
    """
    Verify simplified Green (#16A34A) / Red (#DC2626) status-based remark indicators:
    1. Available asset with remark -> Green (#16A34A)
    2. Retired asset with remark -> Red (#DC2626)
    3. Assigned/Given asset with remark -> Red (#DC2626)
    4. Asset without remarks -> NO indicator (even when Available/Retired/Assigned)
    5. Unmapped status (e.g. Lost) -> NO indicator
    6. Changing asset status updates its indicator dynamically; Excel Note remains complete.
    """
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from app.main import MainWindow
    from app.ui.assets.asset_detail_dialog import AssetDetailDialog
    from app.ui.assets.asset_table_widget import BASE_COLUMNS
    from app.ui.widgets.remark_indicator import get_remark_meta, get_status_remark_indicator

    # Never return grey, blue, yellow, or empty indicators
    assert get_remark_meta("blue") is None
    assert get_remark_meta("yellow") is None
    assert get_remark_meta("neutral") is None
    assert get_status_remark_indicator("Available", has_remark=False) is None
    assert get_status_remark_indicator("Retired", has_remark=False) is None
    assert get_status_remark_indicator("Assigned", has_remark=False) is None
    assert get_status_remark_indicator("Lost", has_remark=True) is None
    assert get_status_remark_indicator("Available", has_remark=True) == ("green", "#16A34A", "Available (Green)")
    assert get_status_remark_indicator("Retired", has_remark=True) == ("red", "#DC2626", "Retired (Red)")
    assert get_status_remark_indicator("Assigned", has_remark=True) == ("red", "#DC2626", "Assigned / Issued (Red)")

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    svc = app_env["service"]
    comp_id = int(svc.assets.get_category_by_slug("computers")["id"])
    cpu_sub = next(int(s["id"]) for s in svc.assets.list_subcategories(category_slug="computers") if s["slug"] == "desktops_cpus")
    emp_id = svc.org.upsert_employee("Prashanth", employee_code="EMP-900")

    a_avail = svc.create_asset(AssetRecord(
        asset_tag="IND-AVAIL", category_id=comp_id, subcategory_id=cpu_sub,
        status="Available", remarks="Spare in IT store", remark_color="blue",
    ))
    a_ret = svc.create_asset(AssetRecord(
        asset_tag="IND-RET", category_id=comp_id, subcategory_id=cpu_sub,
        status="Retired", remarks="Write off approved", remark_color="yellow",
    ))
    a_asg = svc.create_asset(AssetRecord(
        asset_tag="IND-ASG", category_id=comp_id, subcategory_id=cpu_sub,
        status="Available", remarks="", remark_color="neutral",
    ))
    with svc.db.transaction() as conn:
        svc.assets.add_asset_remark_in_tx(
            conn, asset_id=a_asg, note_text="THIS LAPTOP IS ASSET TRANSFER FROM HYDERABAD",
            note_color="neutral", note_type="cell_comment", note_author="user",
            source_sheet="LAPTOP", source_cell="A216", source_row=216,
        )
    svc.assign_asset(a_asg, emp_id, None, None, notes="Given to PC user")
    svc.create_asset(AssetRecord(
        asset_tag="IND-NONE", category_id=comp_id, subcategory_id=cpu_sub,
        status="Available", remarks="", remark_color="green",
    ))
    svc.create_asset(AssetRecord(
        asset_tag="IND-LOST", category_id=comp_id, subcategory_id=cpu_sub,
        status="Lost", remarks="Missing since audit", remark_color="red",
    ))

    win = MainWindow(paths=app_env["paths"])
    try:
        win.navigate("all_assets")
        tbl = win.inventory_view.table
        tag_col = next(i for i, (k, _, _) in enumerate(BASE_COLUMNS) if k == "asset_tag")
        rem_col = next(i for i, (k, _, _) in enumerate(BASE_COLUMNS) if k == "remarks")

        def _row_item(tag: str):
            for r in range(tbl.rowCount()):
                if tbl.item(r, tag_col).text() == tag:
                    return tbl.item(r, rem_col)
            raise AssertionError(f"{tag} not in table")

        def _center_hex(item) -> str:
            pix = item.icon().pixmap(12, 12)
            return pix.toImage().pixelColor(6, 6).name().upper()

        it_avail = _row_item("IND-AVAIL")
        assert not it_avail.icon().isNull() and _center_hex(it_avail) == "#16A34A"

        it_ret = _row_item("IND-RET")
        assert not it_ret.icon().isNull() and _center_hex(it_ret) == "#DC2626"

        # Assigned asset with imported Excel Note (even with assets.remarks == "") shows Red #DC2626
        it_asg = _row_item("IND-ASG")
        assert not it_asg.icon().isNull() and _center_hex(it_asg) == "#DC2626"

        # No remark/note -> NO text and NO icon (even with remark_color='green' in DB)
        it_none = _row_item("IND-NONE")
        assert it_none.text() == "" and it_none.icon().isNull()

        # Unmapped status 'Lost' with remark -> keeps text, NO icon
        it_lost = _row_item("IND-LOST")
        assert "Missing since audit" in it_lost.text() and it_lost.icon().isNull()

        # Returning IND-ASG -> Available automatically updates indicator from Red (#DC2626) to Green (#16A34A)
        svc.return_asset(a_asg, new_status="Available")
        win.inventory_view.refresh()
        it_asg_after = _row_item("IND-ASG")
        assert not it_asg_after.icon().isNull() and _center_hex(it_asg_after) == "#16A34A"

        # Complete Excel Note remains visible in Asset Details -> Remarks tab
        dlg = AssetDetailDialog(svc, a_asg, parent=win)
        try:
            joined = "\n".join(l.text() for l in dlg._tab_remarks.findChildren(QtWidgets.QLabel))
            assert "THIS LAPTOP IS ASSET TRANSFER FROM HYDERABAD" in joined
            assert "Author: user" in joined
            assert "Source: LAPTOP | Row 216 | Cell A216" in joined
        finally:
            dlg.close()
    finally:
        win.close()
