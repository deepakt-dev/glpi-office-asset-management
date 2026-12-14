"""Transactional SQLite importer with source copy preservation, rollback, and batch history."""

from __future__ import annotations

import shutil
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.paths import AppPaths
from app.database.connection import DatabaseManager
from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.import_repo import ImportRepository
from app.database.repositories.org_repo import OrgRepository
from app.database.repositories.settings_repo import SettingsRepository
from app.imports.journal import ImportJournalRecorder
from app.imports.validator import ValidatedImportRow, export_validation_errors
from app.models.entities import AssetRecord
from app.services.backup_service import BackupError, BackupService


class TransactionalImporter:
    """Import validated rows atomically into SQLite."""

    def __init__(self, db: DatabaseManager, paths: AppPaths) -> None:
        self.db = db
        self.paths = paths
        self.assets = AssetRepository(db)
        self.org = OrgRepository(db)
        self.imports = ImportRepository(db)
        self.settings = SettingsRepository(db)

    def execute_import(
        self,
        *,
        source_file: Path,
        file_sha256: str,
        worksheet_name: str,
        profile_id: int | None,
        profile_name: str,
        category_slug: str,
        validated_rows: list[ValidatedImportRow],
        retain_source_copy: bool = True,
        create_auto_backup: bool = True,
        cleaning_report_path: str = "",
        content_fingerprint: str = "",
        simulate_failure_at_row: int | None = None,  # Hook used cleanly in rollback tests
    ) -> dict[str, Any]:
        """
        Execute all valid rows in one SQLite transaction.
        Any failure rolls back all inserted assets and org entities cleanly.
        """
        valid_rows = [r for r in validated_rows if r.is_valid and r.duplicate_action != "SKIP"]
        rejected_rows = [r for r in validated_rows if not (r.is_valid and r.duplicate_action != "SKIP")]

        if create_auto_backup and valid_rows and self.paths.db_path.exists():
            safe_sheet = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in (worksheet_name or "sheet"))[:32]
            try:
                BackupService(self.db, self.paths).create_backup(
                    label=f"pre_single_sheet_{safe_sheet}",
                    apply_retention=True,
                    reason=f"Automatic pre-import backup (Single-Sheet: {source_file.name} [{worksheet_name}])",
                )
            except Exception as exc:
                if isinstance(exc, BackupError):
                    raise
                raise BackupError(
                    f"Single-sheet import aborted because its automatic safety backup could not be created/verified: {exc}"
                ) from exc

        copied_path = ""
        if retain_source_copy and source_file.exists():
            stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            dest = self.paths.import_copies_dir / f"{stamp}_{uuid.uuid4().hex[:6]}_{source_file.name}"
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source_file, dest)
            copied_path = str(dest)

        err_report_path = ""
        if any(r.errors or r.warnings for r in validated_rows):
            err_file = self.paths.reports_dir / f"import_errors_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            export_validation_errors(err_file, worksheet_name, validated_rows)
            err_report_path = str(err_file)

        imported_count = 0
        row_logs: list[dict[str, Any]] = []

        journal = ImportJournalRecorder()
        with self.db.transaction() as conn:
            cats = {
                str(r["slug"]): int(r["id"])
                for r in conn.execute("SELECT id, slug FROM asset_categories").fetchall()
            }
            subcats: dict[tuple[int, str], int] = {
                (int(r["category_id"]), str(r["name"]).strip().lower()): int(r["id"])
                for r in conn.execute("SELECT id, category_id, name FROM asset_subcategories").fetchall()
            }

            for idx, vr in enumerate(valid_rows, start=1):
                if simulate_failure_at_row is not None and idx == simulate_failure_at_row:
                    raise RuntimeError("Simulated mid-batch failure for rollback verification")

                cat_id = cats.get(vr.category_slug)
                if not cat_id:
                    raise ValueError(f"Category slug '{vr.category_slug}' does not exist")

                sub_id: int | None = None
                effective_sub = vr.subcategory_name.strip()
                if not effective_sub:
                    fallback_map = {
                        "peripherals": "Other Peripherals",
                        "networking": "Other Networking Equipment",
                        "power_equipment": "Other Power Equipment",
                        "other_equipment": "Miscellaneous Equipment",
                        "uncategorized": "Uncategorized / Needs Review",
                    }
                    effective_sub = fallback_map.get(vr.category_slug, "")
                if effective_sub:
                    sub_id = journal.tracked_get_or_create_subcategory(conn, subcats, cat_id, effective_sub)

                dept_id = journal.tracked_get_or_create_department(conn, self.org, vr.department)
                loc_id = journal.tracked_get_or_create_location(conn, self.org, vr.location)
                sup_id = journal.tracked_get_or_create_supplier(conn, self.org, vr.supplier)
                emp_id = journal.tracked_get_or_create_employee(
                    conn, vr.assigned_employee, vr.employee_code, dept_id, vr.designation
                )

                existing_asset = None
                if not vr.is_tag_pending and vr.asset_tag:
                    existing_asset = conn.execute(
                        "SELECT * FROM assets WHERE asset_tag = ? COLLATE NOCASE AND is_deleted = 0",
                        (vr.asset_tag,),
                    ).fetchone()

                if existing_asset is not None and vr.duplicate_action == "UPDATE_MISSING":
                    asset_id = int(existing_asset["id"])
                    updates: dict[str, Any] = {}
                    for col, val in (
                        ("manufacturer", vr.manufacturer),
                        ("model", vr.model),
                        ("serial_number", vr.serial_number),
                        ("remarks", vr.remarks),
                    ):
                        if val and not str(existing_asset[col] or "").strip():
                            updates[col] = val
                    if dept_id and existing_asset["department_id"] is None:
                        updates["department_id"] = dept_id
                    if loc_id and existing_asset["location_id"] is None:
                        updates["location_id"] = loc_id
                    if emp_id and existing_asset["assigned_employee_id"] is None:
                        updates["assigned_employee_id"] = emp_id
                        updates["status"] = "Assigned"
                        journal.tracked_insert_assignment(
                            conn,
                            asset_id,
                            emp_id,
                            dept_id,
                            loc_id,
                            f"Linked via {worksheet_name} row {vr.source_row_number}",
                        )
                    if vr.remark_color and vr.remark_color != "neutral" and str(existing_asset["remark_color"] or "") in ("", "neutral"):
                        updates["remark_color"] = vr.remark_color
                    if updates:
                        journal.tracked_update_asset(conn, asset_id, updates)
                    for cn in vr.cell_notes:
                        journal.tracked_add_remark(
                            conn,
                            self.assets,
                            asset_id=asset_id,
                            note_text=cn["note_text"],
                            note_color=cn["note_color"],
                            note_type=cn["note_type"],
                            note_author=cn.get("note_author", ""),
                            source_workbook=source_file.name,
                            source_sheet=worksheet_name,
                            source_cell=cn["source_cell"],
                            source_row=cn["source_row"],
                        )
                    imported_count += 1
                    row_logs.append({
                        "source_row_number": vr.source_row_number,
                        "asset_tag": vr.asset_tag,
                        "serial_number": vr.serial_number,
                        "action_taken": "UPDATED_MISSING",
                        "status": "OK",
                        "message": "; ".join(vr.warnings),
                    })
                    continue

                rec = AssetRecord(
                    asset_tag="" if vr.is_tag_pending else vr.asset_tag,
                    category_id=cat_id,
                    subcategory_id=sub_id,
                    manufacturer=vr.manufacturer,
                    model=vr.model,
                    serial_number=vr.serial_number,
                    status=vr.status,
                    department_id=dept_id,
                    location_id=loc_id,
                    assigned_employee_id=emp_id,
                    supplier_id=sup_id,
                    supply_order_no=vr.supply_order_no,
                    purchase_date=vr.purchase_date,
                    install_date=vr.install_date,
                    purchase_value=vr.purchase_value,
                    warranty_start_date=vr.warranty_start_date,
                    warranty_expiry_date=vr.warranty_expiry_date,
                    warranty_type=vr.warranty_type,
                    specs=vr.specs,
                    remarks=vr.remarks,
                    source_sheet=worksheet_name,
                    source_row=vr.source_row_number,
                    is_tag_pending=vr.is_tag_pending,
                    completeness_status=vr.completeness_status,
                    remark_color=vr.remark_color,
                    remark_source=f"{source_file.name} | {worksheet_name} row {vr.source_row_number}" if vr.remarks else "",
                )
                asset_id = journal.tracked_insert_asset(conn, self.assets, rec, actor=f"Import:{source_file.name}")
                for cn in vr.cell_notes:
                    journal.tracked_add_remark(
                        conn,
                        self.assets,
                        asset_id=asset_id,
                        note_text=cn["note_text"],
                        note_color=cn["note_color"],
                        note_type=cn["note_type"],
                        note_author=cn.get("note_author", ""),
                        source_workbook=source_file.name,
                        source_sheet=worksheet_name,
                        source_cell=cn["source_cell"],
                        source_row=cn["source_row"],
                    )
                if emp_id:
                    journal.tracked_insert_assignment(
                        conn,
                        asset_id,
                        emp_id,
                        dept_id,
                        loc_id,
                        f"Imported from {worksheet_name} row {vr.source_row_number}",
                    )
                imported_count += 1
                row_logs.append({
                    "source_row_number": vr.source_row_number,
                    "asset_tag": vr.asset_tag,
                    "serial_number": vr.serial_number,
                    "action_taken": "INSERTED",
                    "status": "OK",
                    "message": "; ".join(vr.warnings),
                    "raw": vr.raw_row,
                })

            for rr in rejected_rows:
                is_dup = any("already exists" in e.lower() or "duplicate" in e.lower() for e in rr.errors)
                row_logs.append({
                    "source_row_number": rr.source_row_number,
                    "asset_tag": rr.asset_tag,
                    "serial_number": rr.serial_number,
                    "action_taken": "SKIPPED_DUPLICATE" if is_dup else "REJECTED",
                    "status": "FAILED",
                    "message": "; ".join(rr.errors),
                    "raw": rr.raw_row,
                })

            dup_cnt = sum(1 for l in row_logs if l["action_taken"] == "SKIPPED_DUPLICATE")
            fail_cnt = sum(1 for l in row_logs if l["action_taken"] == "REJECTED")
            batch_status = "Completed" if fail_cnt == 0 else ("Completed with Warnings" if imported_count > 0 else "Rejected")

            batch_id = self.imports.create_batch(
                conn,
                original_filename=source_file.name,
                copied_source_path=copied_path,
                file_sha256=file_sha256,
                content_fingerprint=content_fingerprint,
                worksheet_name=worksheet_name,
                profile_id=profile_id,
                profile_name=profile_name,
                category_slug=category_slug,
                total_rows=len(validated_rows),
                imported_rows=imported_count,
                skipped_rows=dup_cnt,
                failed_rows=fail_cnt,
                status=batch_status,
                error_report_path=err_report_path,
                cleaning_report_path=cleaning_report_path,
            )
            self.imports.record_import_rows(conn, batch_id, row_logs)
            journal.flush(conn, batch_id)

        self.settings.log_audit(
            "import_batch",
            str(batch_id),
            "IMPORT",
            {"file": source_file.name, "sheet": worksheet_name, "imported": imported_count, "rejected": len(rejected_rows)},
        )
        return {
            "batch_id": batch_id,
            "total": len(validated_rows),
            "imported": imported_count,
            "skipped": dup_cnt,
            "failed": fail_cnt,
            "error_report_path": err_report_path,
            "copied_source_path": copied_path,
        }
