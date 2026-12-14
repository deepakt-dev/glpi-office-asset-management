"""Comprehensive tests for Automatic Backups, Notes-Only Synchronisation, and About Application credits."""

from __future__ import annotations

import io
import os
import zipfile
from pathlib import Path

import openpyxl
from openpyxl.comments import Comment
import pytest
from PySide6.QtWidgets import QApplication, QLabel

from app import __version__
from app.core.paths import resolve_app_paths
from app.core.themes import get_stylesheet
from app.database.connection import DatabaseManager
from app.database.migrations import MIGRATIONS, run_migrations
from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.org_repo import OrgRepository
from app.database.repositories.settings_repo import SettingsRepository
from app.imports.importer import TransactionalImporter
from app.imports.notes_sync import (
    NotesSyncUnsupportedFileError,
    analyse_notes_sync,
    execute_notes_sync,
)
from app.imports.validator import validate_mapped_rows
from app.imports.workbook_analyser import analyse_file
from app.imports.workbook_pipeline import analyse_workbook_pipeline, execute_workbook_pipeline
from app.models.entities import AssetRecord
from app.services.asset_service import AssetService
from app.services.backup_service import BackupError, BackupService
from app.services.dashboard_service import DashboardService
from app.services.undo_service import ImportUndoService
from app.ui.assets.asset_detail_dialog import AssetDetailDialog
from app.ui.dashboard.dashboard_widget import DashboardWidget
from app.ui.imports.import_wizard_view import ImportWizardView
from app.ui.imports.notes_sync_dialog import NotesSyncDialog
from app.ui.settings.settings_view import SettingsView


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    return QApplication.instance() or QApplication([])


def _build_v10_db(db_path: Path) -> DatabaseManager:
    """Create a schema v10 database (prior to v11) for migration backup/rollback testing."""
    db = DatabaseManager(db_path)
    with db.transaction() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                description TEXT NOT NULL,
                applied_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
            """
        )
        for ver, desc, fn in MIGRATIONS:
            if ver <= 10:
                fn(conn)
                conn.execute(
                    "INSERT INTO schema_migrations (version, description) VALUES (?, ?)",
                    (ver, desc),
                )
    return db


def _make_workbook_with_notes(
    path: Path,
    *,
    note_a2_text: str = "THIS LAPTOP TRANSFERRED FROM REGIONAL OFFICE",
    include_threaded: bool = True,
    password: str | None = None,
) -> Path:
    wb = openpyxl.Workbook()
    ws_lap = wb.active
    ws_lap.title = "LAPTOP"
    ws_lap.append(["SL NO", "ASSET ID", "MAKE", "MODEL", "SERIAL NO", "STATUS"])
    ws_lap.append([1, "LAP-901", "Dell", "Latitude 5440", "SN-L901", "Available"])
    ws_lap.append([2, "LAP-999", "Lenovo", "ThinkPad", "SN-L999", "Available"])
    ws_lap.append([3, "LAP-902", "HP", "EliteBook", "SN-L902", "Available"])

    # Traditional Excel Note on LAP-901 cell (B2)
    ws_lap["B2"].comment = Comment(note_a2_text, "manager")
    # Duplicate/unmatched note on LAP-999 (does not exist in DB)
    ws_lap["B3"].comment = Comment("PENDING PURCHASE VERIFICATION", "auditor")

    ws_cpu = wb.create_sheet("CPU")
    ws_cpu.append(["ASSET ID", "MAKE", "MODEL", "SERIAL NO"])
    ws_cpu.append(["CPU-901", "HP", "ProDesk 600", "SN-C901"])
    ws_cpu.append(["CPU-901", "HP", "ProDesk 600", "SN-C901"])

    ws_ud = wb.create_sheet("USER DETAIL")
    ws_ud.append(["SL NO", "EMP NAME", "EMP CODE", "DEPT", "LAPTOP", "DESKTOP"])
    ws_ud.append([1, "Arun Kumar", "10022001", "Finance", "LAP-901", "CPU-901"])
    # Note placed on employee name cell (ambiguous on mixed assignment sheet)
    ws_ud["B2"].comment = Comment("Check dual-device issuance with Finance HOD", "hr_lead")

    if not password:
        wb.save(path)
    else:
        import msoffcrypto

        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        enc = io.BytesIO()
        office = msoffcrypto.OfficeFile(buf)
        office.load_key(password=password)
        office.encrypt(password, enc)
        path.write_bytes(enc.getvalue())

    if include_threaded:
        # Inject real OOXML threadedComment XML part targeting CPU!B2 and duplicate CPU!B3
        # (unless workbook is encrypted, in which case re-encrypt after injection).
        src_bytes = path.read_bytes()
        if password:
            import msoffcrypto

            dec = io.BytesIO()
            of = msoffcrypto.OfficeFile(io.BytesIO(src_bytes))
            of.load_key(password=password)
            of.decrypt(dec)
            raw_zip = io.BytesIO(dec.getvalue())
        else:
            raw_zip = io.BytesIO(src_bytes)

        out_zip = io.BytesIO()
        with zipfile.ZipFile(raw_zip, "r") as zin, zipfile.ZipFile(out_zip, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                data = zin.read(item.filename)
                if item.filename == "[Content_Types].xml":
                    txt = data.decode("utf-8")
                    if "threadedComments" not in txt:
                        txt = txt.replace(
                            "</Types>",
                            '<Override PartName="/xl/persons/person.xml" '
                            'ContentType="application/vnd.ms-excel.person+xml"/>'
                            '<Override PartName="/xl/threadedComments/threadedComment1.xml" '
                            'ContentType="application/vnd.ms-excel.threadedcomments+xml"/></Types>',
                        )
                        data = txt.encode("utf-8")
                zout.writestr(item, data)

            zout.writestr(
                "xl/persons/person.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<personList xmlns="http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments">'
                '<person displayName="IT Reviewer" id="{11111111-1111-1111-1111-111111111111}" userId="it_rev"/>'
                "</personList>",
            )
            zout.writestr(
                "xl/threadedComments/threadedComment1.xml",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ThreadedComments xmlns="http://schemas.microsoft.com/office/spreadsheetml/2018/threadedcomments">'
                '<threadedComment ref="A2" dT="2026-12-10T10:00:00" '
                'personId="{11111111-1111-1111-1111-111111111111}" id="{22222222-2222-2222-2222-222222222222}">'
                "<text>Threaded BIOS Firmware Verified</text></threadedComment>"
                "</ThreadedComments>",
            )
            # Wire sheet2 rels so _extract_excel_zip_comments finds threadedComment1.xml for sheet2 (CPU)
            zout.writestr(
                "xl/worksheets/_rels/sheet2.xml.rels",
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
                '<Relationship Id="rId99" '
                'Type="http://schemas.microsoft.com/office/2017/10/relationships/threadedComment" '
                'Target="../threadedComments/threadedComment1.xml"/></Relationships>',
            )

        if password:
            import msoffcrypto

            out_zip.seek(0)
            enc2 = io.BytesIO()
            of2 = msoffcrypto.OfficeFile(out_zip)
            of2.load_key(password=password)
            of2.encrypt(password, enc2)
            path.write_bytes(enc2.getvalue())
        else:
            path.write_bytes(out_zip.getvalue())

    return path


def test_automatic_backups_across_all_protected_operations(app_env):
    db = app_env["db"]
    paths = app_env["paths"]
    bkp_svc = BackupService(db, paths)

    # 1. Single-Sheet Import creates verified pre-import backup with reason
    src_csv = paths.root / "single_sheet.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "CPU"
    ws.append(["ASSET ID", "MAKE", "MODEL"])
    ws.append(["CPU-501", "Dell", "OptiPlex"])
    wb.save(src_csv)

    importer = TransactionalImporter(db, paths)
    vrows = validate_mapped_rows(
        headers=["ASSET ID", "MAKE", "MODEL"],
        rows=[(2, ["CPU-501", "Dell", "OptiPlex"])],
        mapping={0: "asset_tag", 1: "manufacturer", 2: "model"},
        default_category_slug="computers",
        default_subcategory_name="Desktops / CPUs",
        known_categories={"computers": "computers"},
    )
    res_single = importer.execute_import(
        source_file=src_csv,
        file_sha256="a" * 64,
        worksheet_name="CPU",
        profile_id=None,
        profile_name="Auto",
        category_slug="computers",
        validated_rows=vrows,
        retain_source_copy=False,
    )
    assert res_single["imported"] == 1
    zips_after_single = sorted(paths.backups_dir.glob("*pre_single_sheet_*.zip"))
    assert len(zips_after_single) == 1
    v_single = bkp_svc.verify_backup(zips_after_single[0])
    assert v_single["ok"] is True
    assert "Single-Sheet" in v_single["reason"]

    # 2. Undo Import creates verified pre-undo backup with reason
    undo_svc = ImportUndoService(db, paths)
    undo_res = undo_svc.execute_undo(int(res_single["batch_id"]))
    assert undo_res["counts"]["assets_removed"] == 1
    zips_after_undo = sorted(paths.backups_dir.glob("*pre_undo_batch_*.zip"))
    assert len(zips_after_undo) == 1
    v_undo = bkp_svc.verify_backup(zips_after_undo[0])
    assert v_undo["ok"] is True
    assert "pre-undo backup" in v_undo["reason"].lower()

    # 3. Full Workbook Import + Monthly Update create verified backups with reasons
    analysis = analyse_file(src_csv)
    plan_full = analyse_workbook_pipeline(
        analysis,
        known_categories={"computers": "computers"},
        existing_tags=set(),
        existing_serials=set(),
        import_mode="Full Import",
    )
    execute_workbook_pipeline(db, paths, plan_full, retain_source_copy=False)
    zips_full = sorted(paths.backups_dir.glob("*pre_full_import.zip"))
    assert len(zips_full) == 1
    assert "Full Import" in bkp_svc.verify_backup(zips_full[0])["reason"]

    plan_monthly = analyse_workbook_pipeline(
        analysis,
        known_categories={"computers": "computers"},
        existing_tags={"CPU-501"},
        existing_serials=set(),
        import_mode="Monthly Update",
    )
    execute_workbook_pipeline(db, paths, plan_monthly, retain_source_copy=False)
    zips_monthly = sorted(paths.backups_dir.glob("*pre_monthly_update.zip"))
    assert len(zips_monthly) == 1
    assert "Monthly Update" in bkp_svc.verify_backup(zips_monthly[0])["reason"]


def test_pre_migration_backup_and_failure_abort_and_rollback(tmp_path: Path, monkeypatch):
    root = tmp_path / "app_root"
    paths = resolve_app_paths(root=root)
    paths.ensure_all()

    # Create a schema v10 DB with 1 real asset
    db = _build_v10_db(paths.db_path)
    repo = AssetRepository(db)
    comp_id = next(c["id"] for c in repo.list_categories() if c["slug"] == "computers")
    with db.transaction() as conn:
        conn.execute(
            "INSERT INTO assets (asset_tag, category_id, manufacturer, status) VALUES ('PRE-MIG-01', ?, 'Dell', 'Available')",
            (comp_id,),
        )

    # Simulate backup verification failure -> migration MUST abort at v10 without touching schema
    def _fail_create(self, **kwargs):
        raise BackupError("Simulated disk write failure")

    monkeypatch.setattr(BackupService, "create_backup", _fail_create)
    with pytest.raises(BackupError, match="Simulated disk write failure"):
        run_migrations(db, paths=paths, auto_backup=True)

    with db.read_conn() as conn:
        assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 10

    # Undo monkeypatch, now simulate SQL failure inside _migration_v12 -> backup preserved & DB rolled back to v10
    monkeypatch.undo()
    orig_v12 = MIGRATIONS[-1]

    def _boom_v12(conn):
        raise RuntimeError("Simulated mid-migration failure")

    import app.database.migrations as mig_mod

    monkeypatch.setattr(
        mig_mod,
        "MIGRATIONS",
        mig_mod.MIGRATIONS[:-1] + [(12, orig_v12[1], _boom_v12)],
    )
    with pytest.raises(RuntimeError, match="Simulated mid-migration failure"):
        run_migrations(db, paths=paths, auto_backup=True)

    # Pre-migration backup WAS created & verified BEFORE rollback, and schema stayed cleanly at v10!
    mig_zips = sorted(paths.backups_dir.glob("*pre_migration_v10_to_v12.zip"))
    assert len(mig_zips) == 1
    assert BackupService(db, paths).verify_backup(mig_zips[0])["ok"] is True
    with db.read_conn() as conn:
        assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 10
        assert conn.execute("SELECT COUNT(*) FROM assets WHERE asset_tag = 'PRE-MIG-01'").fetchone()[0] == 1

    # Now restore real MIGRATIONS and migrate cleanly -> reaches v12 with all data intact!
    monkeypatch.undo()
    assert run_migrations(db, paths=paths, auto_backup=True) == 12
    assert repo.get_asset(1)["asset_tag"] == "PRE-MIG-01"


def test_backup_failure_blocks_single_sheet_and_workbook_import(app_env, monkeypatch):
    db = app_env["db"]
    paths = app_env["paths"]
    wb_path = paths.root / "blocked.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "LAPTOP"
    ws.append(["ASSET ID", "MAKE"])
    ws.append(["LAP-BLOCK", "Dell"])
    wb.save(wb_path)

    def _fail_backup(self, **kwargs):
        raise BackupError("Simulated backup integrity error")

    monkeypatch.setattr(BackupService, "create_backup", _fail_backup)

    # Single-sheet import blocked cleanly
    importer = TransactionalImporter(db, paths)
    vrows = validate_mapped_rows(
        headers=["ASSET ID", "MAKE"],
        rows=[(2, ["LAP-BLOCK", "Dell"])],
        mapping={0: "asset_tag", 1: "manufacturer"},
        default_category_slug="computers",
        default_subcategory_name="Laptops",
        known_categories={"computers": "computers"},
    )
    with pytest.raises(BackupError, match="Simulated backup integrity error"):
        importer.execute_import(
            source_file=wb_path,
            file_sha256="b" * 64,
            worksheet_name="LAPTOP",
            profile_id=None,
            profile_name="Auto",
            category_slug="computers",
            validated_rows=vrows,
            retain_source_copy=False,
        )

    # Whole-workbook pipeline blocked cleanly
    plan = analyse_workbook_pipeline(
        analyse_file(wb_path),
        known_categories={"computers": "computers"},
        existing_tags=set(),
        existing_serials=set(),
        import_mode="Full Import",
    )
    with pytest.raises(BackupError, match="Simulated backup integrity error"):
        execute_workbook_pipeline(db, paths, plan, retain_source_copy=False)

    assert len(AssetRepository(db).list_assets()) == 0


def test_notes_only_sync_multi_sheet_dedup_update_password_and_status_indicators(app_env):
    _ensure_qapp()
    db = app_env["db"]
    paths = app_env["paths"]
    svc = AssetService(db, paths)
    org = OrgRepository(db)

    dept_id = org.upsert_department("Finance")
    emp_id = org.upsert_employee("Arun Kumar", "10022001", dept_id)
    comp_cat = next(c["id"] for c in svc.assets.list_categories() if c["slug"] == "computers")
    lap_sub = next(s["id"] for s in svc.assets.list_subcategories(category_slug="computers") if s["name"] == "Laptops")
    cpu_sub = next(s["id"] for s in svc.assets.list_subcategories(category_slug="computers") if "Desktop" in s["name"])

    with db.transaction() as conn:
        id_lap901 = svc.assets.insert_asset_in_tx(
            conn,
            AssetRecord(
                asset_tag="LAP-901",
                category_id=comp_cat,
                subcategory_id=lap_sub,
                manufacturer="Dell",
                model="Latitude 5440",
                serial_number="SN-L901",
                status="Available",
                department_id=dept_id,
                remarks="",
            ),
        )
        id_cpu901 = svc.assets.insert_asset_in_tx(
            conn,
            AssetRecord(
                asset_tag="CPU-901",
                category_id=comp_cat,
                subcategory_id=cpu_sub,
                manufacturer="HP",
                model="ProDesk 600",
                serial_number="SN-C901",
                status="Assigned",
                assigned_employee_id=emp_id,
                department_id=dept_id,
                remarks="ORDINARY COLUMN REMARK",
            ),
        )
        id_lap902 = svc.assets.insert_asset_in_tx(
            conn,
            AssetRecord(
                asset_tag="LAP-902",
                category_id=comp_cat,
                subcategory_id=lap_sub,
                manufacturer="HP",
                model="EliteBook",
                serial_number="SN-L902",
                status="Available",
                department_id=dept_id,
                remarks="",
            ),
        )

    # CSV must be rejected clearly because CSV files cannot carry Excel Notes
    csv_file = paths.root / "bad.csv"
    csv_file.write_text("ASSET ID,MAKE\nLAP-901,Dell\n", encoding="utf-8")
    with pytest.raises(NotesSyncUnsupportedFileError, match="CSV files"):
        analyse_notes_sync(csv_file, db)

    # Encrypted workbook with legacy Notes + Threaded Comment + Unmatched Note on LAP-999 + mixed USER DETAIL Note
    enc_xlsx = _make_workbook_with_notes(paths.root / "monthly_notes.xlsx", password="secret")
    plan = analyse_notes_sync(enc_xlsx, db, password="secret")

    assert plan.total_notes_found == 4
    assert plan.matched_notes == 2
    assert plan.new_notes == 2
    assert plan.unmatched_notes == 2
    assert plan.already_synced_notes == 0

    sync_res = execute_notes_sync(db, paths, plan, create_auto_backup=True)
    assert sync_res["notes_inserted"] == 2
    assert sync_res["notes_updated"] == 0
    assert Path(sync_res["backup_file"]).exists()

    # Inventory core fields, counts, employee, status & ordinary remarks MUST be untouched!
    assert len(svc.assets.list_assets()) == 3
    assert svc.assets.get_asset(id_cpu901)["remarks"] == "ORDINARY COLUMN REMARK"
    assert svc.assets.get_asset(id_cpu901)["assigned_employee_id"] == emp_id
    assert svc.assets.get_asset(id_lap901)["status"] == "Available"

    # Re-running sync with identical workbook must NOT duplicate notes
    plan2 = analyse_notes_sync(enc_xlsx, db, password="secret")
    assert plan2.new_notes == 0
    assert plan2.already_synced_notes == 2
    res2 = execute_notes_sync(db, paths, plan2, create_auto_backup=False)
    assert res2["notes_inserted"] == 0
    assert res2["notes_skipped_duplicates"] >= 2

    # Edited Note wording updates existing cell note cleanly without duplicating rows
    upd_xlsx = _make_workbook_with_notes(
        paths.root / "monthly_notes_updated.xlsx",
        note_a2_text="THIS LAPTOP TRANSFERRED FROM REGIONAL OFFICE - CONFIRMED",
        include_threaded=True,
    )
    plan3 = analyse_notes_sync(upd_xlsx, db)
    assert plan3.updated_notes == 1
    assert plan3.already_synced_notes == 1
    res3 = execute_notes_sync(db, paths, plan3, create_auto_backup=False)
    assert res3["notes_updated"] == 1

    lap_notes = svc.assets.list_asset_remarks(id_lap901)
    assert len(lap_notes) == 1
    assert lap_notes[0]["note_text"] == "THIS LAPTOP TRANSFERRED FROM REGIONAL OFFICE - CONFIRMED"
    assert lap_notes[0]["previous_note_text"] == "THIS LAPTOP TRANSFERRED FROM REGIONAL OFFICE"
    assert lap_notes[0]["note_author"] == "manager"
    assert lap_notes[0]["note_type"] == "cell_comment"

    cpu_notes = svc.assets.list_asset_remarks(id_cpu901)
    assert any(
        n["note_type"] == "threaded_comment" and "Threaded BIOS Firmware Verified" in n["note_text"]
        for n in cpu_notes
    )

    # Resolve Unmatched Note (USER DETAIL B2) manually to LAP-902 via NotesSyncDialog / execute_notes_sync
    unmatched_ud = next(it for it in plan3.items if it.sync_status == "UNMATCHED" and it.source_sheet == "USER DETAIL")
    res_resolve = execute_notes_sync(
        db,
        paths,
        plan3,
        unmatched_resolutions={unmatched_ud.note_id: id_lap902},
        create_auto_backup=False,
    )
    assert res_resolve["notes_inserted"] == 1
    assert any("dual-device" in n["note_text"] for n in svc.assets.list_asset_remarks(id_lap902))

    # UI check: NotesSyncDialog + AssetDetailDialog Remarks tab + Green/Red indicator updates
    wiz = ImportWizardView(db, paths)
    dlg_sync = NotesSyncDialog(db, paths, plan3, parent=wiz)
    assert dlg_sync.plan.total_notes_found == 4

    dlg_lap = AssetDetailDialog(svc, id_lap901, lambda: None)
    rem_labels = " ".join(lbl.text() for lbl in dlg_lap.findChildren(QLabel))
    assert "THIS LAPTOP TRANSFERRED FROM REGIONAL OFFICE - CONFIRMED" in rem_labels
    assert "Author: manager" in rem_labels
    dots_lap = [w for w in dlg_lap.findChildren(QLabel) if w.width() == 10 and w.height() == 10]
    assert any("#16a34a" in w.styleSheet().lower() for w in dots_lap)

    # Changing status Available -> Assigned dynamically turns indicator Red (#dc2626)
    rec_lap = AssetRecord(
        id=id_lap901,
        asset_tag="LAP-901",
        category_id=comp_cat,
        subcategory_id=lap_sub,
        manufacturer="Dell",
        model="Latitude 5440",
        serial_number="SN-L901",
        status="Assigned",
        assigned_employee_id=emp_id,
        department_id=dept_id,
    )
    svc.assets.update_asset(rec_lap)
    dlg_lap.reload()
    dots_lap_after = [w for w in dlg_lap.findChildren(QLabel) if w.width() == 10 and w.height() == 10]
    assert any("#dc2626" in w.styleSheet().lower() for w in dots_lap_after)


def test_about_application_credits_only_in_settings_and_themed(app_env):
    _ensure_qapp()
    db = app_env["db"]
    paths = app_env["paths"]
    settings_repo = SettingsRepository(db)
    asset_repo = AssetRepository(db)

    sv = SettingsView(
        settings_repo=settings_repo,
        asset_repo=asset_repo,
        paths=paths,
        on_theme_changed=lambda _: None,
        on_schema_ref_changed=lambda: None,
    )
    about_box = sv.findChild(object, "AboutApplicationBox")
    assert about_box is not None
    assert about_box.title() == "About Application"

    texts = " ".join(lbl.text() for lbl in about_box.findChildren(QLabel))
    assert "Independent Asset Manager" in texts
    assert __version__ in texts
    assert "Office Asset Management System" in texts
    assert "Developed &amp; Maintained By" in texts or "Developed & Maintained By" in texts
    assert "deepakthillai01@gmail.com" in texts
    assert "yashkhivasara03@gmail.com" in texts
    assert 'mailto:deepakthillai01@gmail.com' in texts
    assert 'mailto:yashkhivasara03@gmail.com' in texts

    form_labels = " ".join(lbl.text() for lbl in about_box.findChildren(QLabel))
    assert "Deepak T" in form_labels
    assert "Yash A" in form_labels

    # Both Light and Dark themes render cleanly without custom hardcoding conflicts
    for theme_mode in ("light", "dark"):
        sv.setStyleSheet(get_stylesheet(theme_mode))

    # Main Dashboard must NEVER show developer credits
    dash_svc = DashboardService(db)
    dash = DashboardWidget(dash_svc)
    dash.refresh()
    dash_text = " ".join(lbl.text() for lbl in dash.findChildren(QLabel))
    assert "Deepak T" not in dash_text
    assert "Yash A" not in dash_text
    assert "deepakthillai01@gmail.com" not in dash_text
    assert "yashkhivasara03@gmail.com" not in dash_text
