"""Tests for Portable Deployment Edition: portable paths, first launch, migration backup, and folder relocation."""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from app.core.paths import PORTABLE_MARKER, is_portable_mode, resolve_app_paths
from app.database.connection import DatabaseManager
from app.database.migrations import run_migrations
from app.database.repositories.import_repo import ImportRepository
from app.models.entities import AssetRecord
from app.services.asset_service import AssetService
from app.services.backup_service import BackupService
from scripts.migrate_to_portable import export_verified_inventory_backup


def test_portable_paths_detection_and_isolation(tmp_path, monkeypatch):
    """Portable mode resolves Data/ and Backups/ inside portable folder without touching AppData."""
    portable_dir = tmp_path / "USB_Copy" / "IndependentAssetManager_Portable"
    portable_dir.mkdir(parents=True)
    (portable_dir / PORTABLE_MARKER).write_text("portable=1\n", encoding="utf-8")

    monkeypatch.delenv("IAM_DATA_DIR", raising=False)
    assert is_portable_mode(portable_dir) is True

    p = resolve_app_paths(portable_dir, portable=True)
    assert p.is_portable is True
    assert p.data_dir == (portable_dir / "Data").resolve()
    assert p.db_path == (portable_dir / "Data" / "inventory.db").resolve()
    assert p.documents_dir == (portable_dir / "Data" / "attachments").resolve()
    assert p.import_copies_dir == (portable_dir / "Data" / "import_history").resolve()
    assert p.config_dir == (portable_dir / "Data" / "configuration").resolve()
    assert p.backups_dir == (portable_dir / "Backups").resolve()
    assert (portable_dir / "Data" / "configuration" / "portable.json").exists()

    # Standard AppData-style layout stays unchanged when portable=False
    appdata_sim = tmp_path / "AppDataSim"
    n = resolve_app_paths(appdata_sim, portable=False)
    assert n.is_portable is False
    assert n.db_path == (appdata_sim / "data" / "inventory.db").resolve()
    assert n.documents_dir == (appdata_sim / "documents").resolve()
    assert n.backups_dir == (appdata_sim / "backups").resolve()


def test_portable_data_migration_backup_restore_and_folder_relocation(tmp_path):
    """
    Verify Option B data migration + cross-mode backup/restore + moving Portable folder to another path:
    - Assets, employees, assignments, remarks + Excel Notes, import history, change journals, and attachments transfer cleanly.
    - Existing portable DB is never overwritten on restart/relocation.
    """
    src_root = tmp_path / "DevAppData"
    src_paths = resolve_app_paths(src_root, portable=False)
    src_db = DatabaseManager(src_paths.db_path)
    run_migrations(src_db)
    src_svc = AssetService(src_db, src_paths)

    comp_id = int(src_svc.assets.get_category_by_slug("computers")["id"])
    lap_sub = next(int(s["id"]) for s in src_svc.assets.list_subcategories(category_slug="computers") if s["slug"] == "laptops")
    dept_id = src_svc.org.upsert_department("IT Support")
    emp_id = src_svc.org.upsert_employee("Prashanth", employee_code="EMP-777", department_id=dept_id)

    aid = src_svc.create_asset(
        AssetRecord(
            asset_tag="LAP-999",
            serial_number="SN-999",
            category_id=comp_id,
            subcategory_id=lap_sub,
            manufacturer="Acer",
            model="TravelLite",
            department_id=dept_id,
            status="Available",
            remarks="Verified portable remark",
        )
    )
    src_svc.assign_asset(aid, emp_id, dept_id, None, notes="Portable handover")
    with src_db.transaction() as conn:
        src_svc.assets.add_asset_remark_in_tx(
            conn,
            asset_id=aid,
            note_text="THIS LAPTOP IS ASSET TRANSFER",
            note_type="cell_comment",
            note_author="user",
            source_sheet="LAPTOP",
            source_cell="A216",
            source_row=216,
        )
        bid = ImportRepository(src_db).create_batch(
            conn,
            original_filename="test_src.xlsx",
            copied_source_path="",
            file_sha256="abc123",
            content_fingerprint="def456",
            worksheet_name="LAPTOP",
            profile_id=None,
            profile_name="Auto",
            category_slug="computers",
            total_rows=1,
            imported_rows=1,
            skipped_rows=0,
            failed_rows=0,
            status="Completed",
        )
        conn.execute(
            "INSERT INTO import_change_journal (batch_id, seq, entity_type, entity_id, action_type, after_state_json) VALUES (?, 1, 'asset', ?, 'CREATE', '{}')",
            (bid, aid),
        )

    doc_src = tmp_path / "handover.txt"
    doc_src.write_text("Handover signed receipt", encoding="utf-8")
    src_svc.attach_document(aid, doc_src, notes="Signed receipt")

    # Export verified migration backup
    backup_zip = tmp_path / "IndependentAssetManager_Data_Backup.zip"
    portable_pc1 = tmp_path / "PC1_LocalDrive" / "IndependentAssetManager_Portable"
    portable_pc1.mkdir(parents=True)
    (portable_pc1 / PORTABLE_MARKER).write_text("portable=1\n", encoding="utf-8")

    mig = export_verified_inventory_backup(
        source_root=src_root,
        output_zip=backup_zip,
        target_portable_dir=portable_pc1,
    )
    assert mig["verified"] is True
    assert mig["asset_count"] == 1
    assert mig["employee_count"] == 1
    assert mig["assignment_count"] == 1
    assert mig["remark_count"] >= 2
    assert mig["import_batch_count"] == 1
    assert mig["journal_count"] == 1
    assert mig["document_count"] == 1
    assert mig["restored_into_portable"]["ok"] is True

    # Simulate moving the entire portable folder to a different PC / different Windows user directory
    portable_pc2 = tmp_path / "PC2_AnotherUser" / "IndependentAssetManager_Portable"
    shutil.move(str(portable_pc1), str(portable_pc2))

    # Open relocated Portable folder cleanly (first launch check + full data verification)
    p2_paths = resolve_app_paths(portable_pc2, portable=True)
    p2_db = DatabaseManager(p2_paths.db_path)
    assert run_migrations(p2_db) == 12
    p2_svc = AssetService(p2_db, p2_paths)

    assets = p2_svc.assets.list_assets()
    assert len(assets) == 1
    assert assets[0]["asset_tag"] == "LAP-999"
    assert assets[0]["employee_name"] == "Prashanth"
    notes = p2_svc.assets.list_asset_remarks(int(assets[0]["id"]))
    assert any(n["note_text"] == "THIS LAPTOP IS ASSET TRANSFER" and n["note_author"] == "user" for n in notes)
    assert len(ImportRepository(p2_db).list_batches()) == 1
    assert len(ImportRepository(p2_db).list_batch_journal(bid)) == 1

    atts = p2_svc.assets.list_attachments(int(assets[0]["id"]))
    assert len(atts) == 1
    resolved_doc = p2_paths.resolve_attachment_path(atts[0]["stored_path"])
    assert resolved_doc.exists() and resolved_doc.read_text(encoding="utf-8") == "Handover signed receipt"
    # Ensure resolved attachment sits INSIDE PC2 portable folder, NOT PC1 or DevAppData
    assert str(portable_pc2.resolve()) in str(resolved_doc.resolve())

    # Portable Backup & Restore inside PC2
    b_res = BackupService(p2_db, p2_paths).create_backup(label="portable_usb_test")
    assert Path(b_res["path"]).parent == p2_paths.backups_dir
    assert BackupService(p2_db, p2_paths).verify_backup(Path(b_res["path"]))["ok"] is True
