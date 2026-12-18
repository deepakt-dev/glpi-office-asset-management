"""Tests for workbook analysis, Chartsheet/bloat handling, column mapping, validation, cleaning, GPT sanitiser, and rollback."""

from __future__ import annotations

from pathlib import Path
import openpyxl
import pytest

from app.imports.cleaner import analyse_and_propose_cleaning, apply_accepted_proposals, export_cleaned_workbook
from app.imports.column_mapper import guess_category_from_sheet, guess_column_mapping
from app.imports.duplicate_detector import detect_duplicates
from app.imports.gpt_sanitiser import compare_returned_cleaned_xlsx, create_sanitised_workbook
from app.imports.importer import TransactionalImporter
from app.imports.validator import validate_mapped_rows
from app.imports.workbook_analyser import analyse_file, extract_sheet_table


def _build_synthetic_workbook(path: Path) -> Path:
    wb = openpyxl.Workbook()
    ws_cpu = wb.active
    ws_cpu.title = "CPU"
    ws_cpu.append(["ASSET ID", "CPU Sl No", "Make", "Model", "Install date", "Supplied By", "REMARKS", "USER NAME", "MSO Key"])
    ws_cpu.append(["000101", "009911", "  dell all in one ", "Optiplex 7450", "2025-02-19", "Vendor A", "AIO", "John Synthetic", "XXXXX-KEY-123"])
    ws_cpu.append(["CPU-002", "SN-002", "HP", "600 G4", "03/04/2025", "Vendor B", "Good", "Jane Synthetic", "YYYYY-KEY-456"])  # Ambiguous date
    ws_cpu.append(["CPU-002", "SN-003", "HP", "600 G4", "2025-05-20", "Vendor B", "Dup ID", "", ""])  # Duplicate Asset ID
    ws_cpu.append(["", "SN-004", "ACER", "Veriton", "2025-05-20", "Vendor C", "No ID", "", ""])  # Missing Asset ID

    # Row-2 header sheet like NETWORK SWITCHS
    ws_net = wb.create_sheet("NETWORK SWITCHS ")
    ws_net.append(["MON - ID", "MON SL No", "IP", "SERIAL NUMBER", "LOCATION"])  # stale row 1
    ws_net.append(["S.NO", "SWITCH DESCRIPTION", "CONFIGURATION", "SERIAL NUMBER", "LOCATION"])  # real row 2
    ws_net.append(["SW-001", "Aruba 2930F", "10.0.0.10", "CN12345", "Server Room"])

    # Chartsheet to ensure safe skip
    wb.create_chartsheet("Chart1")
    wb.save(path)
    return path


def test_xlsm_macro_rejection(tmp_path: Path):
    xlsm = tmp_path / "macros.xlsm"
    xlsm.write_bytes(b"dummy")
    with pytest.raises(ValueError, match="Macro-enabled"):
        analyse_file(xlsm)


def test_workbook_analysis_mapping_and_validation(app_env):
    wb_path = _build_synthetic_workbook(app_env["tmp"] / "synth_inv.xlsx")
    analysis = analyse_file(wb_path)
    assert analysis.skipped_non_worksheets == ["Chart1"]
    assert len(analysis.sheets) == 2

    cpu_sheet = analysis.sheets[0]
    assert cpu_sheet.suggested_header_row == 1
    net_sheet = analysis.sheets[1]
    assert net_sheet.suggested_header_row == 2

    headers, rows = extract_sheet_table(cpu_sheet, header_row=1)
    assert guess_category_from_sheet("CPU") == ("computers", "Desktops / CPUs")
    mapping = guess_column_mapping(headers, "CPU")

    known = {"computers": "computers", "desktops / cpus": "computers"}
    validated = validate_mapped_rows(
        headers=headers,
        rows=rows,
        mapping=mapping,
        default_category_slug="computers",
        known_categories=known,
        date_rule="AUTO",
    )
    detect_duplicates(validated, set(), set())

    # Row 2: leading zeros preserved cleanly!
    assert validated[0].is_valid
    assert validated[0].asset_tag == "000101"
    assert validated[0].serial_number == "009911"

    # Row 3: ambiguous 03/04/2025 rejected (never guessed!)
    assert not validated[1].is_valid
    assert any("Ambiguous date" in e for e in validated[1].errors)

    # Row 4: duplicate Asset ID detected
    assert not validated[2].is_valid
    assert any("Duplicate Asset ID" in e for e in validated[2].errors)

    # Row 5: missing Asset ID gets temporary pending ID and saves without Incomplete penalty!
    assert validated[3].is_valid
    assert validated[3].is_tag_pending is True
    assert validated[3].asset_tag.startswith("TMP-")
    assert validated[3].completeness_status == "Complete"


def test_cleaning_engine_and_gpt_sanitiser(app_env):
    wb_path = _build_synthetic_workbook(app_env["tmp"] / "synth_clean.xlsx")
    analysis = analyse_file(wb_path)
    cpu_sheet = analysis.sheets[0]
    headers, rows = extract_sheet_table(cpu_sheet)
    mapping = guess_column_mapping(headers, "CPU")

    rep = analyse_and_propose_cleaning(headers, rows, mapping)
    # Whitespace + manufacturer spelling ("  dell all in one " -> "DELL")
    assert any(p.proposed_value == "DELL" for p in rep.proposals)
    assert any(p.result == "Preserved" and p.original_value == "000101" for p in rep.proposals)
    assert any(nr["issue"] == "Duplicate Asset ID" for nr in rep.needs_review_rows)

    for p in rep.proposals:
        if p.safe_auto:
            p.accepted = True
    cleaned_rows = apply_accepted_proposals(rep)
    assert cleaned_rows[0][1][2] == "DELL"  # Accepted safe cleanup applied
    assert rep.original_rows[0][1][2] == "  dell all in one "  # Original preserved

    cleaned_xlsx = app_env["tmp"] / "cleaned_out.xlsx"
    export_cleaned_workbook(cleaned_xlsx, rep, sheet_title="CPU")
    wb_chk = openpyxl.load_workbook(cleaned_xlsx)
    assert set(wb_chk.sheetnames) == {"Summary", "Original_Data", "Cleaned_Data", "Change_Log", "Needs_Review"}
    wb_chk.close()

    # Manual GPT sanitiser strips PII & license keys cleanly
    san_xlsx = app_env["tmp"] / "sanitised.xlsx"
    san_info = create_sanitised_workbook(san_xlsx, headers, rows, strip_sensitive_columns=True)
    assert "USER NAME" in san_info["stripped_headers"]
    assert "MSO Key" in san_info["stripped_headers"]
    assert "USER NAME" not in san_info["kept_headers"]

    # Simulate returning edited XLSX and reviewing diffs
    wb_ret = openpyxl.load_workbook(san_xlsx)
    ws_ret = wb_ret.active
    ws_ret.cell(row=2, column=2, value="MODIFIED-TAG-999")
    ret_xlsx = app_env["tmp"] / "returned.xlsx"
    wb_ret.save(ret_xlsx)
    wb_ret.close()

    diffs = compare_returned_cleaned_xlsx(ret_xlsx, headers, rows, existing_asset_tags=set())
    assert any(d["returned"] == "MODIFIED-TAG-999" and "Uncertain" in d["classification"] for d in diffs)


def test_transactional_import_and_rollback(app_env):
    wb_path = app_env["tmp"] / "batch_tx.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "SCR"
    ws.append(["Scanner - ID", "SCNR Sl No", "Make", "Model"])
    ws.append(["SCR-101", "SN101", "CANON", "LIDE 120"])
    ws.append(["SCR-102", "SN102", "HP", "ScanJet"])
    wb.save(wb_path)

    analysis = analyse_file(wb_path)
    headers, rows = extract_sheet_table(analysis.sheets[0])
    mapping = guess_column_mapping(headers, "SCR")
    validated = validate_mapped_rows(
        headers=headers, rows=rows, mapping=mapping,
        default_category_slug="printing_scanning",
        default_subcategory_name="Scanners",
        known_categories={"printing_scanning": "printing_scanning"},
    )

    importer = TransactionalImporter(app_env["db"], app_env["paths"])

    # Simulate mid-batch error at row 2 -> entire transaction MUST roll back cleanly (0 assets inserted!)
    with pytest.raises(RuntimeError, match="Simulated"):
        importer.execute_import(
            source_file=wb_path,
            file_sha256=analysis.file_sha256,
            worksheet_name="SCR",
            profile_id=None,
            profile_name="Test",
            category_slug="printing_scanning",
            validated_rows=validated,
            simulate_failure_at_row=2,
        )
    assert app_env["service"].assets.list_assets() == []

    # Clean execution commits both rows
    res = importer.execute_import(
        source_file=wb_path,
        file_sha256=analysis.file_sha256,
        worksheet_name="SCR",
        profile_id=None,
        profile_name="Test",
        category_slug="printing_scanning",
        validated_rows=validated,
    )
    assert res["imported"] == 2
    assert len(app_env["service"].assets.list_assets(category_slug="printing_scanning", subcategory_slug="scanners")) == 2


def test_real_org_workbook_analysis_if_present():
    real_wb = Path(r"C:\Users\deepa\OneDrive\Desktop\NOVEMBER_INVENTORY_2026_current - Copy.xlsx")
    if not real_wb.exists():
        return
    try:
        analysis = analyse_file(real_wb)
    except PermissionError:
        pytest.skip("Desktop workbook is currently locked by another application (e.g. Excel)")
    assert "Chart1" in analysis.skipped_non_worksheets
    assert len(analysis.sheets) == 25
    by_name = {s.name: s for s in analysis.sheets}
    assert by_name["USER DETAIL"].is_mixed_assignment_sheet is True
    assert by_name["TV & SERVER"].suggested_header_row == 2
    assert by_name["TAB"].suggested_header_row == 2
    assert by_name["NETWORK SWITCHS "].suggested_header_row == 2
    assert by_name["CPU"].suggested_header_row == 1
    assert by_name["LAPTOP"].total_non_empty_rows == 217

