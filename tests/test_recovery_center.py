"""Tests for Database Recovery Center: Single/Multi Import Undo, Legacy Comparison, and Safe Database Restore."""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path

import openpyxl
import pytest
from PySide6.QtWidgets import QApplication

from app.core.credits import load_creator_credits
from app.database.migrations import CURRENT_SCHEMA_VERSION, MIGRATIONS, run_migrations
from app.database.repositories.import_repo import ImportRepository
from app.imports.workbook_analyser import analyse_file
from app.imports.workbook_pipeline import analyse_workbook_pipeline, execute_workbook_pipeline
from app.models.entities import AssetRecord
from app.services.backup_service import BackupService
from app.services.recovery_service import RecoveryService
from app.ui.backup.backup_view import BackupRestoreView
from app.ui.backup.recovery_dialogs import (
    BackupDetailsRestoreDialog,
    LegacyRecoveryDialog,
    MultiUndoPreviewDialog,
)


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def _known_cats(svc) -> dict[str, str]:
    cats = svc.assets.list_categories(active_only=True)
    out = {c["slug"].lower(): c["slug"] for c in cats}
    for c in cats:
        out[c["name"].lower()] = c["slug"]
    return out


def _make_wb(path: Path, rows: list[list[str]]) -> Path:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CPU"
    ws.append(["Asset ID", "Serial Number", "Make", "Model", "Department", "Assigned Employee", "Remarks"])
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def _run_wb_import(app_env, wb_path: Path, mode: str = "Full Import") -> int:
    svc = app_env["service"]
    db = app_env["db"]
    existing_tags = {a["asset_tag"].upper() for a in svc.assets.list_assets()}
    existing_serials = {a["serial_number"].upper() for a in svc.assets.list_assets() if a.get("serial_number")}
    existing_map = {a["asset_tag"].upper(): a for a in svc.assets.list_assets()}
    plan = analyse_workbook_pipeline(
        analyse_file(wb_path),
        known_categories=_known_cats(svc),
        existing_tags=existing_tags,
        existing_serials=existing_serials,
        existing_assets_by_tag=existing_map,
        import_mode=mode,
    )
    res = execute_workbook_pipeline(db, app_env["paths"], plan, retain_source_copy=False, create_auto_backup=False)
    return int(res["batch_id"])


def test_single_and_multi_import_recovery_order_and_history(app_env):
    db = app_env["db"]
    paths = app_env["paths"]
    svc = app_env["service"]
    rec_svc = RecoveryService(db, paths)
    imp_repo = ImportRepository(db)

    # Unrelated baseline asset that MUST survive every recovery
    comp_id = int(svc.assets.get_category_by_slug("computers")["id"])
    with db.transaction() as conn:
        base_id = svc.assets.insert_asset_in_tx(
            conn,
            AssetRecord(asset_tag="CPU-BASE", category_id=comp_id, manufacturer="Dell", model="Base Model", status="Available"),
        )

    # Batch 1: imports CPU-M1 + CPU-M2 with employee Alice
    wb1 = _make_wb(
        app_env["tmp"] / "batch1.xlsx",
        [
            ["CPU-M1", "SN-M1", "Dell", "Model One", "Finance", "Alice", "Initial M1"],
            ["CPU-M2", "SN-M2", "Dell", "Model Two", "Finance", "Alice", "Initial M2"],
        ],
    )
    bid1 = _run_wb_import(app_env, wb1, mode="Full Import")

    # Batch 2 (newer): Monthly Update modifies CPU-M1's model + remarks, and adds CPU-M3
    wb2 = _make_wb(
        app_env["tmp"] / "batch2.xlsx",
        [
            ["CPU-M1", "SN-M1", "Dell", "Model One Updated", "Finance", "Alice", "Initial M1"],
            ["CPU-M3", "SN-M3", "HP", "ProDesk 3", "IT", "Bob", "New M3"],
        ],
    )
    bid2 = _run_wb_import(app_env, wb2, mode="Monthly Update")

    # Analyse multi-import undo for [bid1, bid2] -> MUST order newest first [bid2, bid1] and chain simulation cleanly!
    multi_plan = rec_svc.analyse_multi_undo([bid1, bid2])
    assert [int(b["id"]) for b in multi_plan.ordered_batches] == [bid2, bid1]
    assert multi_plan.can_reverse_all is True
    assert multi_plan.total_conflicts == 0
    assert multi_plan.safe_batch_ids == [bid2, bid1]
    assert multi_plan.assets_to_remove == 3  # M3 + M1 + M2
    assert multi_plan.assets_to_restore == 1  # M1 restored from v2 -> v1 before deletion

    # Execute multi-import undo -> removes M1, M2, M3, keeps CPU-BASE, preserves both batches + journals, logs multi_undo
    res = rec_svc.execute_multi_undo([bid1, bid2])
    assert res["outcome"] == "Undone"
    assert res["reversed_batches"] == [bid2, bid1]
    assert Path(res["backup_path"]).exists()
    assert [a["asset_tag"] for a in svc.assets.list_assets()] == ["CPU-BASE"]
    assert svc.assets.get_asset(base_id)["model"] == "Base Model"
    assert imp_repo.get_batch(bid1)["status"] == "Undone"
    assert imp_repo.get_batch(bid2)["status"] == "Undone"
    assert len(imp_repo.list_batch_journal(bid1)) > 0
    assert len(imp_repo.list_batch_journal(bid2)) > 0

    # Duplicate undo MUST be rejected
    with pytest.raises(ValueError, match="None of the selected"):
        rec_svc.execute_multi_undo([bid1, bid2])

    hist = rec_svc.list_recovery_history()
    assert any(h["recovery_type"] == "multi_undo" and h["outcome"] == "Undone" for h in hist)


def test_multi_import_detects_manual_edit_and_later_dependency_conflicts(app_env):
    db = app_env["db"]
    paths = app_env["paths"]
    svc = app_env["service"]
    rec_svc = RecoveryService(db, paths)

    wb_a = _make_wb(app_env["tmp"] / "a.xlsx", [["CPU-A1", "SN-A1", "Dell", "OptiPlex A", "IT", "E1", ""]])
    bid_a = _run_wb_import(app_env, wb_a, mode="Full Import")

    wb_b = _make_wb(app_env["tmp"] / "b.xlsx", [["CPU-B1", "SN-B1", "Dell", "OptiPlex B", "IT", "E2", ""]])
    bid_b = _run_wb_import(app_env, wb_b, mode="Full Import")

    # Later unselected batch C (Monthly Update) updates CPU-A1's remarks; manual edit modifies CPU-B1 -> both blocked!
    wb_c = _make_wb(app_env["tmp"] / "c.xlsx", [["CPU-A1", "SN-A1", "Dell", "OptiPlex A Updated by C", "IT", "E1", "Added in C"]])
    _run_wb_import(app_env, wb_c, mode="Monthly Update")

    asset_b = next(a for a in svc.assets.list_assets() if a["asset_tag"] == "CPU-B1")
    with db.transaction() as conn:
        conn.execute("UPDATE assets SET model = 'Manual Edit B', updated_at = datetime('now') WHERE id = ?", (asset_b["id"],))

    mplan = rec_svc.analyse_multi_undo([bid_a, bid_b])
    assert mplan.can_reverse_all is False
    assert set(mplan.blocked_batch_ids) == {bid_a, bid_b}
    assert any(c["batch_id"] == bid_a and "Subsequent import" in c["reason"] for c in mplan.conflicts)
    assert any(c["batch_id"] == bid_b and "model" in c["field"] for c in mplan.conflicts)

    # Also test partial chain: clean batch D alongside blocked batch B -> only D reversed, outcome 'Partially Undone'
    wb_d = _make_wb(app_env["tmp"] / "d.xlsx", [["CPU-D1", "SN-D1", "HP", "Clean D", "Ops", "E3", ""]])
    bid_d = _run_wb_import(app_env, wb_d, mode="Full Import")

    mplan2 = rec_svc.analyse_multi_undo([bid_b, bid_d])
    assert bid_d in mplan2.safe_batch_ids and bid_b in mplan2.blocked_batch_ids
    res_part = rec_svc.execute_multi_undo([bid_b, bid_d], allow_partial_batches=True)
    assert res_part["outcome"] == "Partially Undone"
    assert res_part["reversed_batches"] == [bid_d]
    tags_after = {a["asset_tag"] for a in svc.assets.list_assets()}
    assert "CPU-D1" not in tags_after
    assert "CPU-B1" in tags_after


def test_legacy_import_comparison_blocks_unsafe_targeted_reversal(app_env):
    db = app_env["db"]
    paths = app_env["paths"]
    svc = app_env["service"]
    rec_svc = RecoveryService(db, paths)
    bkp_svc = BackupService(db, paths)
    imp_repo = ImportRepository(db)

    comp_id = int(svc.assets.get_category_by_slug("computers")["id"])
    with db.transaction() as conn:
        svc.assets.insert_asset_in_tx(
            conn,
            AssetRecord(asset_tag="LEG-BASE", category_id=comp_id, manufacturer="Dell", model="Base", status="Available"),
        )
    pre_bkp = bkp_svc.create_backup(label="pre_legacy", reason="Pre-legacy manual snapshot")

    # Insert legacy batch with earlier/later timestamp vs pre_bkp and NO Change Journal
    with db.transaction() as conn:
        svc.assets.insert_asset_in_tx(
            conn,
            AssetRecord(asset_tag="LEG-IMP-1", category_id=comp_id, manufacturer="HP", model="ProDesk", status="Available"),
        )
        legacy_bid = imp_repo.create_batch(
            conn,
            original_filename="legacy_2025.xlsx",
            copied_source_path="",
            file_sha256="d" * 64,
            worksheet_name="CPU",
            profile_id=None,
            profile_name="Legacy",
            category_slug="computers",
            total_rows=1,
            imported_rows=1,
            skipped_rows=0,
            failed_rows=0,
            status="Completed",
        )
        # Ensure batch imported_at is >= pre_bkp timestamp
        conn.execute("UPDATE import_batches SET imported_at = datetime('now', '+2 seconds') WHERE id = ?", (legacy_bid,))

    rep = rec_svc.analyse_legacy_batch(legacy_bid)
    assert rep.can_targeted_recovery is False
    assert len(rep.pre_import_backups) >= 1
    assert rep.recommended_backup_name == pre_bkp["filename"]
    assert rep.comparison["assets_added_since_backup"] == 1
    assert rep.comparison["sample_added_tags"] == ["LEG-IMP-1"]
    # Assets remain strictly preserved!
    assert len(svc.assets.list_assets()) == 2
    assert any(h["recovery_type"] == "legacy_analysis" for h in rec_svc.list_recovery_history())


def test_database_restore_preserves_attachments_and_recovers_from_failure(app_env, monkeypatch):
    db = app_env["db"]
    paths = app_env["paths"]
    svc = app_env["service"]
    rec_svc = RecoveryService(db, paths)
    bkp_svc = BackupService(db, paths)

    cat_id = int(svc.assets.get_category_by_slug("printing_scanning")["id"])
    aid = svc.create_asset(AssetRecord(asset_tag="SCN-GOLD", category_id=cat_id, manufacturer="Canon", model="L300"))
    doc = app_env["tmp"] / "invoice.txt"
    doc.write_text("Gold receipt", encoding="utf-8")
    svc.attach_document(aid, doc)

    gold_bkp = bkp_svc.create_backup(label="gold_state", reason="Verified gold inventory")
    gold_zip = Path(gold_bkp["path"])

    # Modify state after backup
    svc.create_asset(AssetRecord(asset_tag="SCN-EXTRA", category_id=cat_id, manufacturer="Epson", model="Extra"))
    assert len(svc.assets.list_assets()) == 2

    # Simulate failure inside migration/post-restore check -> must roll back automatically preserving SCN-EXTRA!
    import app.services.backup_service as bs_mod
    from app.database import migrations as mig_mod

    monkeypatch.setattr(mig_mod, "run_migrations", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("Simulated restore failure")))
    with pytest.raises(RuntimeError, match="rolled back cleanly"):
        rec_svc.restore_database(gold_zip)
    assert len(svc.assets.list_assets()) == 2
    monkeypatch.undo()

    # Incompatible future-schema backup must be rejected cleanly
    bad_zip = app_env["tmp"] / "future_schema.zip"
    with zipfile.ZipFile(gold_zip, "r") as zin, zipfile.ZipFile(bad_zip, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            raw = zin.read(item.filename)
            if item.filename == "manifest.json":
                m = json.loads(raw.decode("utf-8"))
                m["schema_version"] = 999
                raw = json.dumps(m).encode("utf-8")
            zout.writestr(item, raw)
    # Also simulate future schema inside SQLite copy by testing verify_backup directly with schema > CURRENT
    with zipfile.ZipFile(bad_zip, "r") as zf:
        pass
    monkeypatch.setattr(bs_mod.BackupService, "_quick_db_stats", staticmethod(lambda _p: {
        "schema_version": CURRENT_SCHEMA_VERSION + 5,
        "asset_count": 1,
        "employee_count": 0,
        "assignment_count": 0,
        "remark_count": 0,
    }))
    with pytest.raises(ValueError, match="Incompatible"):
        rec_svc.restore_database(gold_zip)
    monkeypatch.undo()

    # Valid restore succeeds cleanly, preserves attachment file, logs recovery history
    res = rec_svc.restore_database(gold_zip)
    assert res["ok"] is True
    assert res["restored_assets"] == 1
    assert Path(res["safety_backup"]).exists()
    assert [a["asset_tag"] for a in svc.assets.list_assets()] == ["SCN-GOLD"]
    atts = svc.assets.list_attachments(aid)
    assert len(atts) == 1 and paths.resolve_attachment_path(atts[0]["stored_path"]).read_text(encoding="utf-8") == "Gold receipt"
    assert any(h["recovery_type"] == "database_restore" and h["outcome"] == "Restored" for h in rec_svc.list_recovery_history())

    # Creator metadata remains intact across everything
    assert [(c.name, c.email) for c in load_creator_credits().creators] == [
        ("Deepak T", "deepakthillai01@gmail.com"),
        ("Yash A", "yashkhivasara03@gmail.com"),
    ]


def test_recovery_center_three_section_ui_renders(app_env):
    _ensure_qapp()
    db = app_env["db"]
    paths = app_env["paths"]
    rec_svc = RecoveryService(db, paths)
    bkp_svc = rec_svc.backup

    bkp_svc.create_backup(label="ui_check", reason="UI render verification")
    view = BackupRestoreView(bkp_svc, on_restored=lambda: None, recovery_service=rec_svc)
    view.refresh()
    try:
        assert view.tabs.count() == 3
        assert [view.tabs.tabText(i) for i in range(3)] == [
            "Import Recovery",
            "Database Backups",
            "Recovery History",
        ]
        assert view.backups_tbl.rowCount() >= 1
    finally:
        view.close()
        view.deleteLater()
        QApplication.processEvents()
