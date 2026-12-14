"""Tests for Import History per-row Actions column (Undo Import / safe Delete / protection rules)."""

from __future__ import annotations

import os
from pathlib import Path

import openpyxl
import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QMessageBox

from app.database.repositories.import_repo import ImportRepository
from app.imports.workbook_analyser import analyse_file
from app.imports.workbook_pipeline import analyse_workbook_pipeline, execute_workbook_pipeline
from app.models.entities import AssetRecord
from app.services.undo_service import ImportUndoService
from app.ui.imports import import_history_view as ihv_mod
from app.ui.imports.import_history_view import ImportHistoryView, _UndoPreviewDialog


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
    ws.append(["Asset ID", "Serial Number", "Make", "Model", "Department"])
    for r in rows:
        ws.append(r)
    wb.save(path)
    return path


def _insert_dummy_batch(db, repo: ImportRepository, *, filename: str, status: str, imported_rows: int = 0, failed_rows: int = 0) -> int:
    with db.transaction() as conn:
        bid = repo.create_batch(
            conn,
            original_filename=filename,
            copied_source_path="",
            file_sha256="c" * 64,
            worksheet_name="CPU",
            profile_id=None,
            profile_name="Auto",
            category_slug="computers",
            total_rows=max(imported_rows + failed_rows, 1),
            imported_rows=imported_rows,
            skipped_rows=0,
            failed_rows=failed_rows,
            status=status,
        )
        repo.record_import_rows(
            conn,
            bid,
            [{"source_row_number": 2, "asset_tag": "X-1", "serial_number": "", "action_taken": status.upper(), "status": status, "message": "synthetic"}],
        )
        return bid


def test_import_history_row_actions_lifecycle_and_protections(app_env, monkeypatch):
    _ensure_qapp()
    db = app_env["db"]
    paths = app_env["paths"]
    svc = app_env["service"]
    imp_repo = ImportRepository(db)
    undo_svc = ImportUndoService(db, paths)

    # Seed one pre-existing legacy asset + legacy Completed batch WITHOUT change journal
    comp_id = next(c["id"] for c in svc.assets.list_categories() if c["slug"] == "computers")
    with db.transaction() as conn:
        legacy_asset_id = svc.assets.insert_asset_in_tx(
            conn,
            AssetRecord(asset_tag="CPU-LEGACY", category_id=comp_id, manufacturer="Dell", model="OptiPlex", status="Available"),
        )
    legacy_bid = _insert_dummy_batch(db, imp_repo, filename="legacy_2025.xlsx", status="Completed", imported_rows=1)

    # Create a tracked Completed batch via real workbook pipeline
    wb1 = _make_wb(app_env["tmp"] / "tracked_batch.xlsx", [["CPU-TRK-1", "SN-T1", "HP", "ProDesk", "Finance"]])
    plan1 = analyse_workbook_pipeline(
        analyse_file(wb1),
        known_categories=_known_cats(svc),
        existing_tags={"CPU-LEGACY"},
        existing_serials=set(),
        import_mode="Full Import",
    )
    res1 = execute_workbook_pipeline(db, paths, plan1, retain_source_copy=False, create_auto_backup=False)
    tracked_bid = int(res1["batch_id"])

    # Create a Rejected batch and a Failed batch (zero DB writes)
    rejected_bid = _insert_dummy_batch(db, imp_repo, filename="bad_rejected.xlsx", status="Rejected", failed_rows=10)
    failed_bid = _insert_dummy_batch(db, imp_repo, filename="bad_failed.xlsx", status="Failed", failed_rows=5)

    view = ImportHistoryView(imp_repo, undo_service=undo_svc)
    view.refresh()

    # Check Actions column added at far right after Status
    assert view.batch_tbl.columnCount() == 13
    assert view.batch_tbl.horizontalHeaderItem(11).text() == "Status"
    assert view.batch_tbl.horizontalHeaderItem(12).text() == "Actions"

    # Check context-appropriate row buttons
    btn_legacy = view.row_action_button(legacy_bid)
    assert btn_legacy is not None
    assert btn_legacy.isEnabled() is False
    assert btn_legacy.text() == "Undo Unavailable"

    btn_tracked = view.row_action_button(tracked_bid)
    assert btn_tracked is not None
    assert btn_tracked.isEnabled() is True
    assert btn_tracked.text() == "Undo Import"

    btn_rejected = view.row_action_button(rejected_bid)
    assert btn_rejected is not None
    assert btn_rejected.isEnabled() is True
    assert btn_rejected.text() == "Delete"

    btn_failed = view.row_action_button(failed_bid)
    assert btn_failed is not None
    assert btn_failed.isEnabled() is True
    assert btn_failed.text() == "Delete"

    # 5. Legacy completed batch MUST refuse deletion at repository level & preserve inventory
    with pytest.raises(ValueError, match="Only Rejected or Failed"):
        imp_repo.delete_non_committed_batch(legacy_bid)
    assert svc.assets.get_asset(legacy_asset_id) is not None

    # 2 & 7 & 8. Delete Rejected batch while a DIFFERENT row (legacy_bid) is selected -> targets exact batch!
    view._select_row_by_batch_id(legacy_bid)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes)
    monkeypatch.setattr(QMessageBox, "information", lambda *a, **kw: QMessageBox.StandardButton.Ok)
    view._on_row_delete_clicked(rejected_bid)

    assert imp_repo.get_batch(rejected_bid) is None
    assert imp_repo.get_batch(legacy_bid) is not None
    assert imp_repo.get_batch(tracked_bid) is not None
    assert len(svc.assets.list_assets()) == 2  # CPU-LEGACY + CPU-TRK-1 intact

    # 3. Delete Failed batch via its row button
    btn_failed_cur = view.row_action_button(failed_bid)
    assert btn_failed_cur is not None
    btn_failed_cur.click()
    assert imp_repo.get_batch(failed_bid) is None
    assert len(svc.assets.list_assets()) == 2

    # Audit log recorded history removals safely
    with db.read_conn() as conn:
        del_audits = conn.execute("SELECT entity_id FROM audit_log WHERE action = 'DELETE_IMPORT_HISTORY'").fetchall()
        assert {str(rejected_bid), str(failed_bid)}.issubset({str(r["entity_id"]) for r in del_audits})

    # 1 & 4. Undo tracked batch using its own row button (even after sorting batch_tbl!)
    view.batch_tbl.sortItems(0, Qt.SortOrder.AscendingOrder)
    assert view.batch_tbl.item(0, 0).data(Qt.ItemDataRole.UserRole) == legacy_bid

    class _AcceptFull(_UndoPreviewDialog):
        def exec(self) -> int:
            self.selected_mode = "full"
            return 1

    monkeypatch.setattr(ihv_mod, "_UndoPreviewDialog", _AcceptFull)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **kw: QMessageBox.StandardButton.Yes)

    btn_tracked_sorted = view.row_action_button(tracked_bid)
    assert btn_tracked_sorted is not None
    btn_tracked_sorted.click()

    # Inventory reverted (CPU-TRK-1 removed, CPU-LEGACY untouched); batch marked Undone; journal retained
    remaining_tags = {a["asset_tag"] for a in svc.assets.list_assets()}
    assert remaining_tags == {"CPU-LEGACY"}
    assert imp_repo.get_batch(tracked_bid)["status"] == "Undone"
    assert len(imp_repo.list_batch_journal(tracked_bid)) > 0

    # After refresh, Undo button is permanently disabled ("Already Undone") and cannot repeat
    btn_after_undo = view.row_action_button(tracked_bid)
    assert btn_after_undo is not None
    assert btn_after_undo.isEnabled() is False
    assert btn_after_undo.text() == "Already Undone"
    with pytest.raises(ValueError, match="Cannot delete Batch"):
        imp_repo.delete_non_committed_batch(tracked_bid)

    # 9. Top-level View Details & View Undo Report still resolve via exact Batch ID even when sorted
    view._select_row_by_batch_id(tracked_bid)
    assert view._current_batch()["id"] == tracked_bid
    view.close()
    view.deleteLater()
    QApplication.processEvents()


def test_import_history_row_undo_detects_conflicts_before_reversal(app_env, monkeypatch):
    _ensure_qapp()
    db = app_env["db"]
    paths = app_env["paths"]
    svc = app_env["service"]
    imp_repo = ImportRepository(db)
    undo_svc = ImportUndoService(db, paths)

    wb = _make_wb(app_env["tmp"] / "conflict_src.xlsx", [["CPU-CONF-1", "SN-CF1", "Dell", "Vostro", "HR"]])
    plan = analyse_workbook_pipeline(
        analyse_file(wb),
        known_categories=_known_cats(svc),
        existing_tags=set(),
        existing_serials=set(),
        import_mode="Full Import",
    )
    res = execute_workbook_pipeline(db, paths, plan, retain_source_copy=False, create_auto_backup=False)
    bid = int(res["batch_id"])

    # Modify CPU-CONF-1 manually so full Undo detects conflict
    asset = next(a for a in svc.assets.list_assets() if a["asset_tag"] == "CPU-CONF-1")
    with db.transaction() as conn:
        conn.execute("UPDATE assets SET model = 'Manually Updated Vostro', updated_at = datetime('now') WHERE id = ?", (asset["id"],))

    captured_plan: list = []

    class _InspectDialog(_UndoPreviewDialog):
        def exec(self) -> int:
            captured_plan.append(self.plan)
            return 0  # Cancel cleanly after inspecting

    monkeypatch.setattr(ihv_mod, "_UndoPreviewDialog", _InspectDialog)

    view = ImportHistoryView(imp_repo, undo_service=undo_svc)
    view.refresh()
    btn = view.row_action_button(bid)
    assert btn is not None and btn.isEnabled()
    btn.click()

    assert len(captured_plan) == 1
    assert captured_plan[0].can_full_undo is False
    assert captured_plan[0].conflict_count >= 1
    # Inventory untouched on cancel
    assert svc.assets.get_asset(asset["id"])["model"] == "Manually Updated Vostro"
    view.close()
    view.deleteLater()
    QApplication.processEvents()
