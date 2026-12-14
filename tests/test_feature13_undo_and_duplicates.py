"""Tests for Feature 13: Safe File Removal, Duplicate Upload Detection, Change Journal, and Undo Import."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

import openpyxl
import pytest
from openpyxl.comments import Comment
from openpyxl.styles import PatternFill

from app.database.repositories.import_repo import ImportRepository
from app.imports.workbook_analyser import analyse_file
from app.imports.workbook_pipeline import analyse_workbook_pipeline, execute_workbook_pipeline
from app.models.entities import AssetRecord
from app.services.undo_service import ImportUndoService


def _known_cats(svc) -> dict[str, str]:
    cats = svc.assets.list_categories(active_only=True)
    out = {c["slug"].lower(): c["slug"] for c in cats}
    for c in cats:
        out[c["name"].lower()] = c["slug"]
    return out


def _make_sample_wb(path: Path, *, rows: list[list[str]], with_style: bool = False) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CPU"
    ws.append(["Asset ID", "Serial Number", "Make", "Model", "Department", "Assigned Employee", "Remarks"])
    for r_i, row in enumerate(rows, start=2):
        ws.append(row)
        if with_style:
            ws.cell(row=r_i, column=1).fill = PatternFill(start_color="FF00B050", end_color="FF00B050", fill_type="solid")
            ws.cell(row=r_i, column=1).comment = Comment("Styled note", "Auditor")
    wb.save(path)
    return path


def _encrypt_wb(src: Path, dst: Path, password: str) -> Path:
    """Create a real Office OLE2 password-protected .xlsx without modifying source."""
    import msoffcrypto
    from msoffcrypto.format.ooxml import OOXMLFile

    # Pure-Python minimal test helper using msoffcrypto / PySide or Office encryption if supported;
    # fall back cleanly if installed msoffcrypto version lacks write encryption API.
    with src.open("rb") as plain:
        f = OOXMLFile(plain)
        with dst.open("wb") as out:
            f.encrypt(password, out)
    return dst


def test_pending_upload_removal_and_encrypted_cleanup(app_env):
    """Test Parts A & G: removing pending normal and encrypted uploads clears state without touching DB."""
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from app.ui.imports.import_wizard_view import ImportWizardView

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    wiz = ImportWizardView(app_env["db"], app_env["paths"])
    try:
        wb_path = _make_sample_wb(
            app_env["tmp"] / "pending.xlsx",
            rows=[["CPU-801", "SN-801", "DELL", "Optiplex", "IT", "Alice", "Initial note"]],
        )
        wiz.load_workbook(wb_path, skip_duplicate_prompt=True)
        assert wiz._analysis is not None
        assert wiz._remove_btn.isEnabled() is True
        assert wiz.file_edit.text() == str(wb_path)

        wiz.clear_pending_upload()
        assert wiz._analysis is None
        assert wiz._workbook_plan is None
        assert wiz._data_rows == []
        assert wiz._validated_rows == []
        assert wiz.file_edit.text() == ""
        assert wiz._remove_btn.isEnabled() is False
        assert app_env["service"].assets.list_assets() == []
        assert ImportRepository(app_env["db"]).list_batches() == []

        # Also test pending encrypted upload removal when OOXMLFile.encrypt is available
        enc_path = app_env["tmp"] / "pending_enc.xlsx"
        try:
            _encrypt_wb(wb_path, enc_path, "Secret123!")
            wiz.load_workbook(enc_path, password="Secret123!", skip_duplicate_prompt=True)
            assert wiz._analysis is not None
            wiz.clear_pending_upload()
            assert wiz._analysis is None
            assert wiz.file_edit.text() == ""
            assert list(app_env["paths"].import_copies_dir.glob("*")) == []
        except (AttributeError, NotImplementedError):
            pass
    finally:
        wiz.close()


def test_duplicate_upload_detection_exact_renamed_and_resaved(app_env):
    """Test Part B: identical, renamed, re-saved content fingerprint, and re-import after Undo."""
    svc = app_env["service"]
    imp_repo = ImportRepository(app_env["db"])

    wb1 = _make_sample_wb(
        app_env["tmp"] / "DECEMBER_INVENTORY.xlsx",
        rows=[["CPU-810", "SN-810", "DELL", "Optiplex 7090", "Finance", "Bob", "Ready"]],
    )
    an1 = analyse_file(wb1)
    plan1 = analyse_workbook_pipeline(
        an1, known_categories=_known_cats(svc), existing_tags=set(), existing_serials=set(), import_mode="Full Import"
    )
    res1 = execute_workbook_pipeline(
        app_env["db"], app_env["paths"], plan1, retain_source_copy=False, create_auto_backup=False
    )

    # 1. Exact duplicate upload (same path)
    an_same = analyse_file(wb1)
    dup_same = imp_repo.find_previous_uploads(an_same.file_sha256, an_same.content_fingerprint)
    assert len(dup_same["exact_matches"]) == 1
    assert dup_same["exact_matches"][0]["id"] == res1["batch_id"]

    # 2. Identical file with a different filename
    wb_copy = app_env["tmp"] / "DECEMBER_INVENTORY_Copy.xlsx"
    shutil.copy2(wb1, wb_copy)
    an_copy = analyse_file(wb_copy)
    dup_copy = imp_repo.find_previous_uploads(an_copy.file_sha256, an_copy.content_fingerprint)
    assert len(dup_copy["exact_matches"]) == 1
    assert dup_copy["exact_matches"][0]["original_filename"] == "DECEMBER_INVENTORY.xlsx"

    # 3. Re-saved workbook with identical data but different formatting/metadata
    wb_resaved = _make_sample_wb(
        app_env["tmp"] / "DECEMBER_RESAVED.xlsx",
        rows=[["CPU-810", "SN-810", "DELL", "Optiplex 7090", "Finance", "Bob", "Ready"]],
        with_style=True,
    )
    an_resaved = analyse_file(wb_resaved)
    assert an_resaved.file_sha256 != an1.file_sha256
    assert an_resaved.content_fingerprint == an1.content_fingerprint
    dup_content = imp_repo.find_previous_uploads(an_resaved.file_sha256, an_resaved.content_fingerprint)
    assert dup_content["exact_matches"] == []
    assert len(dup_content["content_matches"]) == 1

    # 4. Undo batch 1, check duplicate warning still recognises prior (Undone) upload & allows intentional re-import
    undo_svc = ImportUndoService(app_env["db"], app_env["paths"])
    undo_res = undo_svc.execute_undo(res1["batch_id"])
    assert undo_res["status"] == "Undone"

    dup_after_undo = imp_repo.find_previous_uploads(an_same.file_sha256, an_same.content_fingerprint)
    assert dup_after_undo["exact_matches"][0]["status"] == "Undone"

    # Intentional re-import creates a fresh batch & retains prior Undone history
    plan2 = analyse_workbook_pipeline(
        analyse_file(wb1),
        known_categories=_known_cats(svc),
        existing_tags=set(),
        existing_serials=set(),
        import_mode="Full Import",
    )
    execute_workbook_pipeline(
        app_env["db"], app_env["paths"], plan2, retain_source_copy=False, create_auto_backup=False
    )
    batches = imp_repo.list_batches()
    assert len(batches) == 2
    assert {b["status"] for b in batches} == {"Completed", "Undone"}


def test_undo_full_reversal_assets_updates_employees_assignments_and_remarks(app_env):
    """Test Parts C, D, E, F: full Undo reverses new assets, field updates, assignments, employees, and remarks."""
    svc = app_env["service"]
    imp_repo = ImportRepository(app_env["db"])
    undo_svc = ImportUndoService(app_env["db"], app_env["paths"])

    # Pre-existing asset assigned to EmpA
    comp_id = int(svc.assets.get_category_by_slug("computers")["id"])
    cpu_sub = next(int(s["id"]) for s in svc.assets.list_subcategories(category_slug="computers") if s["slug"] == "desktops_cpus")
    emp_a_id = svc.org.upsert_employee("Emp Alpha", employee_code="E001")
    dept_old_id = svc.org.upsert_department("Operations")
    existing_aid = svc.create_asset(
        AssetRecord(
            asset_tag="CPU-001",
            serial_number="SN-001",
            category_id=comp_id,
            subcategory_id=cpu_sub,
            manufacturer="HP",
            model="ProDesk 400",
            department_id=dept_old_id,
            status="Available",
            remarks="Original note",
            remark_color="neutral",
        )
    )
    svc.assign_asset(existing_aid, emp_a_id, dept_old_id, None, notes="Pre-existing assignment")

    # Monthly Update workbook:
    # - Updates CPU-001 (model, Emp Beta [new employee!], NewRemark + green fill)
    # - Creates CPU-002 (new asset, new Dept Engineering, new Employee Gamma)
    wb_upd = _make_sample_wb(
        app_env["tmp"] / "monthly_undo.xlsx",
        rows=[
            ["CPU-001", "SN-001", "HP", "ProDesk 600 G6", "Operations", "Emp Beta", "Verified Dec"],
            ["CPU-002", "SN-002", "DELL", "Optiplex 7090", "Engineering", "Emp Gamma", "New machine"],
        ],
        with_style=True,
    )
    existing_tags, existing_serials = svc.assets.get_existing_keys()
    existing_by_tag = {a["asset_tag"].upper(): a for a in svc.assets.list_assets()}
    plan = analyse_workbook_pipeline(
        analyse_file(wb_upd),
        known_categories=_known_cats(svc),
        existing_tags=existing_tags,
        existing_serials=existing_serials,
        existing_assets_by_tag=existing_by_tag,
        import_mode="Monthly Update",
    )
    res = execute_workbook_pipeline(
        app_env["db"], app_env["paths"], plan, retain_source_copy=False, create_auto_backup=False
    )
    bid = res["batch_id"]

    # Confirm updates took effect before Undo
    by_tag = {a["asset_tag"]: a for a in svc.assets.list_assets()}
    assert set(by_tag) == {"CPU-001", "CPU-002"}
    assert by_tag["CPU-001"]["model"] == "ProDesk 600 G6"
    assert by_tag["CPU-001"]["employee_name"] == "Emp Beta"
    assert "Verified Dec" in by_tag["CPU-001"]["remarks"]

    # Simulate Undo failure mid-transaction -> MUST roll back cleanly & NOT mark Undone!
    with pytest.raises(RuntimeError, match="Simulated Undo failure"):
        undo_svc.execute_undo(bid, _simulate_failure=True)
    assert imp_repo.get_batch(bid)["status"] == "Completed"
    assert {a["asset_tag"] for a in svc.assets.list_assets()} == {"CPU-001", "CPU-002"}

    # Execute real Undo
    undo_res = undo_svc.execute_undo(bid)
    assert undo_res["status"] == "Undone"
    assert Path(undo_res["backup_path"]).exists()

    # Verify exact DB restoration
    after_assets = {a["asset_tag"]: a for a in svc.assets.list_assets()}
    assert set(after_assets) == {"CPU-001"}
    c1 = after_assets["CPU-001"]
    assert c1["model"] == "ProDesk 400"
    assert c1["employee_name"] == "Emp Alpha"
    assert c1["remarks"] == "Original note"
    assert c1["remark_color"] == "neutral"

    # Assignment history restored: Emp Alpha active again!
    asgs = svc.assets.get_asset_assignments(existing_aid)
    assert len(asgs) == 1
    assert asgs[0]["employee_name"] == "Emp Alpha" and asgs[0]["is_active"] == 1

    # Newly created employees & Engineering department removed cleanly
    emp_names = {e["full_name"] for e in svc.org.list_employees()}
    assert emp_names == {"Emp Alpha"}
    dept_names = {d["name"] for d in svc.org.list_departments()}
    assert dept_names == {"Operations"}

    # Batch history & journal preserved; second Undo blocked!
    b_row = imp_repo.get_batch(bid)
    assert b_row["status"] == "Undone" and b_row["undone_at"] != ""
    assert len(imp_repo.list_batch_journal(bid)) > 0
    plan_again = undo_svc.analyse_undo(bid)
    assert plan_again.eligible is False
    with pytest.raises(ValueError, match="already been undone"):
        undo_svc.execute_undo(bid)

    with app_env["db"].read_conn() as conn:
        assert conn.execute("PRAGMA foreign_key_check;").fetchall() == []
        assert conn.execute("PRAGMA integrity_check;").fetchone()[0] == "ok"


def test_undo_conflict_detection_manual_edits_subsequent_batch_and_selective_undo(app_env):
    """Test conflicts: manual edit, subsequent import dependency, blocked full undo, and selective partial undo."""
    QtWidgets = pytest.importorskip("PySide6.QtWidgets")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from app.ui.imports.import_history_view import ImportHistoryView, _UndoPreviewDialog

    svc = app_env["service"]
    undo_svc = ImportUndoService(app_env["db"], app_env["paths"])
    imp_repo = ImportRepository(app_env["db"])

    # Batch 1 imports CPU-901, CPU-902, CPU-903
    wb1 = _make_sample_wb(
        app_env["tmp"] / "batch1.xlsx",
        rows=[
            ["CPU-901", "SN-901", "DELL", "Model A", "IT", "", ""],
            ["CPU-902", "SN-902", "HP", "Model B", "IT", "", ""],
            ["CPU-903", "SN-903", "LENOVO", "Model C", "IT", "", ""],
        ],
    )
    p1 = analyse_workbook_pipeline(
        analyse_file(wb1), known_categories=_known_cats(svc), existing_tags=set(), existing_serials=set(), import_mode="Full Import"
    )
    r1 = execute_workbook_pipeline(app_env["db"], app_env["paths"], p1, retain_source_copy=False, create_auto_backup=False)
    bid1 = r1["batch_id"]

    # Manual edit on CPU-901 after Batch 1
    c901 = next(a for a in svc.assets.list_assets() if a["asset_tag"] == "CPU-901")
    svc.update_asset(
        AssetRecord(
            id=int(c901["id"]),
            asset_tag="CPU-901",
            category_id=int(c901["category_id"]),
            subcategory_id=c901["subcategory_id"],
            serial_number="SN-901",
            manufacturer="DELL",
            model="Manually Edited Model X",
            department_id=c901["department_id"],
            status=c901["status"],
        )
    )

    # Batch 2 updates CPU-902 (subsequent batch dependency)
    wb2 = _make_sample_wb(
        app_env["tmp"] / "batch2.xlsx",
        rows=[["CPU-902", "SN-902", "HP", "Model B v2", "IT", "", ""]],
    )
    ex_tags, ex_sns = svc.assets.get_existing_keys()
    ex_map = {a["asset_tag"].upper(): a for a in svc.assets.list_assets()}
    p2 = analyse_workbook_pipeline(
        analyse_file(wb2),
        known_categories=_known_cats(svc),
        existing_tags=ex_tags,
        existing_serials=ex_sns,
        existing_assets_by_tag=ex_map,
        import_mode="Monthly Update",
    )
    execute_workbook_pipeline(app_env["db"], app_env["paths"], p2, retain_source_copy=False, create_auto_backup=False)

    # Analyse Undo for Batch 1: CPU-901 & CPU-902 conflict; CPU-903 is safe
    plan = undo_svc.analyse_undo(bid1)
    assert plan.eligible is True
    assert plan.conflict_count >= 2
    assert plan.can_full_undo is False
    assert plan.can_selective_undo is True
    assert plan.assets_to_remove == 1  # CPU-903 only

    # Full Undo MUST be blocked
    with pytest.raises(ValueError, match="Undo blocked"):
        undo_svc.execute_undo(bid1, allow_selective=False)
    assert imp_repo.get_batch(bid1)["status"] == "Undo Blocked"

    # UI Preview dialog smoke check
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    hist = ImportHistoryView(imp_repo, undo_service=undo_svc)
    hist.refresh()
    dlg = _UndoPreviewDialog(plan, parent=hist)
    dlg.close()
    hist.close()

    # Selective Undo removes ONLY safe CPU-903, leaving manually edited CPU-901 and Batch-2 CPU-902 intact
    sel_res = undo_svc.execute_undo(bid1, allow_selective=True)
    assert sel_res["status"] == "Partially Undone"
    remaining = {a["asset_tag"]: a for a in svc.assets.list_assets()}
    assert set(remaining) == {"CPU-901", "CPU-902"}
    assert remaining["CPU-901"]["model"] == "Manually Edited Model X"
    assert remaining["CPU-902"]["model"] == "Model B v2"
