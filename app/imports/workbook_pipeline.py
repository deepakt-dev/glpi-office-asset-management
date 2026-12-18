"""Automatic whole-workbook analysis, multi-sheet asset import, and USER DETAIL assignment matching."""

from __future__ import annotations

import json
import shutil
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from app.core.paths import AppPaths
from app.database.connection import DatabaseManager
from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.import_repo import ImportRepository
from app.database.repositories.org_repo import OrgRepository
from app.imports.column_mapper import guess_category_from_sheet, guess_column_mapping
from app.imports.duplicate_detector import detect_duplicates
from app.imports.journal import ImportJournalRecorder
from app.imports.user_detail_parser import (
    expand_user_detail_sheet,
    is_wide_allocation_sheet,
    normalize_hdd_alias_candidates,
)
from app.imports.validator import ValidatedImportRow, validate_mapped_rows
from app.imports.workbook_analyser import SheetMetadata, WorkbookAnalysis, extract_sheet_table
from app.models.entities import AssetRecord


@dataclass
class SheetPlan:
    sheet_name: str
    role: str  # PHYSICAL_ASSETS | EMPLOYEE_ASSIGNMENTS | STOCK_POOL | NETWORK_ENRICHMENT | IGNORED
    header_row: int
    total_rows: int
    validated_rows: list[ValidatedImportRow] = field(default_factory=list)
    assignment_refs: list[dict[str, Any]] = field(default_factory=list)
    enrichment_rows: list[dict[str, Any]] = field(default_factory=list)
    note_sync_entries: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class WorkbookPipelinePlan:
    analysis: WorkbookAnalysis
    import_mode: str = "Full Import"  # 'Monthly Update' | 'Full Import'
    is_complete_snapshot: bool = False
    sheet_plans: list[SheetPlan] = field(default_factory=list)
    total_physical_importable: int = 0
    total_new_assets: int = 0
    total_updated_assets: int = 0
    total_unchanged_assets: int = 0
    total_incomplete: int = 0
    total_uncategorized: int = 0
    total_duplicates_skipped: int = 0
    total_rejected_rows: int = 0
    total_assignments_matched: int = 0
    total_assignments_unmatched: int = 0
    total_enrichment_matched: int = 0
    total_notes_to_sync: int = 0
    unique_employees: int = 0
    missing_from_snapshot_tags: list[str] = field(default_factory=list)
    rejected_rows: list[tuple[str, ValidatedImportRow]] = field(default_factory=list)
    unmatched_note_reviews: list[dict[str, Any]] = field(default_factory=list)


def classify_worksheet(sheet: SheetMetadata, headers: list[str]) -> str:
    """Classify worksheet role automatically without manual operator selection."""
    sn = sheet.name.strip().lower()
    if sn in ("ip & mac", "nw ptr ip", "ip_mac"):
        return "NETWORK_ENRICHMENT"
    if "with it" in sn:
        return "STOCK_POOL"
    if is_wide_allocation_sheet(sheet.name, headers):
        return "EMPLOYEE_ASSIGNMENTS"
    if not headers or sheet.total_non_empty_rows == 0:
        return "IGNORED"
    return "PHYSICAL_ASSETS"


def analyse_workbook_pipeline(
    analysis: WorkbookAnalysis,
    *,
    known_categories: dict[str, str],
    existing_tags: set[str],
    existing_serials: set[str],
    existing_assets_by_tag: dict[str, dict[str, Any]] | None = None,
    known_subcategories: dict[str, list[tuple[str, str]]] | None = None,
    import_mode: str = "Full Import",
    is_complete_snapshot: bool = False,
    date_rule: str = "AUTO",
) -> WorkbookPipelinePlan:
    """Analyse every worksheet in a workbook, linking physical assets, assignments, and IP/MAC enrichment."""
    plan = WorkbookPipelinePlan(
        analysis=analysis,
        import_mode=import_mode,
        is_complete_snapshot=is_complete_snapshot,
    )
    batch_tags: set[str] = set(existing_tags)
    batch_serials: set[str] = set(existing_serials)
    existing_map = {k.upper(): v for k, v in (existing_assets_by_tag or {}).items()}
    existing_tag_serials = {
        k: str(v.get("serial_number") or "").strip().upper()
        for k, v in existing_map.items()
    }
    seen_snapshot_tags: set[str] = set()

    pending_assignment_sheets: list[tuple[SheetMetadata, list[str], list[tuple[int, list[str]]]]] = []
    pending_enrichment_sheets: list[tuple[SheetMetadata, list[str], list[tuple[int, list[str]]]]] = []

    # Pass 1: Physical Asset sheets first so their tags are known before matching USER DETAIL
    for sheet in analysis.sheets:
        headers, rows = extract_sheet_table(sheet, header_row=sheet.suggested_header_row)
        role = classify_worksheet(sheet, headers)
        if role == "IGNORED":
            plan.sheet_plans.append(SheetPlan(sheet.name, role, sheet.suggested_header_row, 0))
            continue
        if role in ("EMPLOYEE_ASSIGNMENTS", "STOCK_POOL"):
            pending_assignment_sheets.append((sheet, headers, rows))
            continue
        if role == "NETWORK_ENRICHMENT":
            pending_enrichment_sheets.append((sheet, headers, rows))
            continue

        cat_slug, sub_name = guess_category_from_sheet(sheet.name)
        mapping = guess_column_mapping(headers, sheet.name)
        validated = validate_mapped_rows(
            headers=headers,
            rows=rows,
            mapping=mapping,
            default_category_slug=cat_slug,
            default_subcategory_name=sub_name,
            known_categories=known_categories,
            known_subcategories=known_subcategories,
            date_rule=date_rule,
            sheet_name=sheet.name,
            cell_styles=sheet.cell_styles,
            cell_notes_map=sheet.cell_notes_map,
        )
        detect_duplicates(
            validated,
            batch_tags,
            batch_serials,
            existing_tag_serials=existing_tag_serials,
        )
        note_syncs: list[dict[str, Any]] = []
        for vr in validated:
            tag_u = vr.asset_tag.strip().upper()
            if tag_u and not vr.is_tag_pending:
                seen_snapshot_tags.add(tag_u)

            if not vr.is_valid:
                plan.total_rejected_rows += 1
                plan.rejected_rows.append((sheet.name, vr))
                continue

            if (
                import_mode == "Monthly Update"
                and tag_u in existing_map
                and (
                    vr.import_status == "Already Exists"
                    or (
                        vr.import_status == "Duplicate Suspected"
                        and str(existing_map[tag_u].get("serial_number") or "").strip().upper() == vr.serial_number.strip().upper()
                    )
                )
            ):
                ex = existing_map[tag_u]
                changed = any(
                    (val and val.strip() != str(ex.get(col) or "").strip())
                    for val, col in (
                        (vr.manufacturer, "manufacturer"),
                        (vr.model, "model"),
                        (vr.serial_number, "serial_number"),
                        (vr.department, "department_name"),
                        (vr.location, "location_name"),
                        (vr.assigned_employee, "employee_name"),
                        (vr.status, "status"),
                        (vr.remarks, "remarks"),
                        (vr.remark_color, "remark_color"),
                    )
                )
                if changed:
                    vr.duplicate_action = "UPDATE_CHANGED"
                    vr.import_status = "Update Available"
                    plan.total_updated_assets += 1
                    plan.total_physical_importable += 1
                    plan.total_notes_to_sync += len(vr.cell_notes)
                else:
                    vr.duplicate_action = "SKIP"
                    plan.total_unchanged_assets += 1
                    plan.total_duplicates_skipped += 1
                    # Preserve/sync Excel Cell Notes & missing fill colour on unchanged existing assets
                    if vr.cell_notes or (vr.remark_color and vr.remark_color != "neutral"):
                        note_syncs.append({
                            "asset_tag": vr.asset_tag,
                            "remarks": vr.remarks,
                            "remark_color": vr.remark_color,
                            "source_row": vr.source_row_number,
                            "notes": vr.cell_notes,
                        })
                        plan.total_notes_to_sync += len(vr.cell_notes) or 1
                continue

            if vr.duplicate_action != "SKIP":
                if tag_u and not vr.is_tag_pending:
                    batch_tags.add(tag_u)
                if vr.serial_number:
                    batch_serials.add(vr.serial_number.strip().upper())
                plan.total_physical_importable += 1
                plan.total_new_assets += 1
                plan.total_notes_to_sync += len(vr.cell_notes)
                if vr.completeness_status == "Incomplete":
                    plan.total_incomplete += 1
                if vr.category_slug == "uncategorized":
                    plan.total_uncategorized += 1
            else:
                plan.total_duplicates_skipped += 1
                # In Full Import mode, never duplicate existing assets, but DO sync missing Excel Notes & colours!
                if tag_u in existing_map and vr.import_status == "Already Exists":
                    if vr.cell_notes or (vr.remark_color and vr.remark_color != "neutral"):
                        note_syncs.append({
                            "asset_tag": vr.asset_tag,
                            "remarks": vr.remarks,
                            "remark_color": vr.remark_color,
                            "source_row": vr.source_row_number,
                            "notes": vr.cell_notes,
                        })
                        plan.total_notes_to_sync += len(vr.cell_notes) or 1

        plan.sheet_plans.append(
            SheetPlan(
                sheet_name=sheet.name,
                role="PHYSICAL_ASSETS",
                header_row=sheet.suggested_header_row,
                total_rows=len(rows),
                validated_rows=validated,
                note_sync_entries=note_syncs,
            )
        )

    # Pass 2: Employee / Assignment matrices (USER DETAIL & WITH IT)
    from openpyxl.utils import get_column_letter

    seen_employees: set[str] = set()
    for sheet, headers, rows in pending_assignment_sheets:
        role = classify_worksheet(sheet, headers)
        exp_headers, exp_rows, _ = expand_user_detail_sheet(headers, rows)
        refs: list[dict[str, Any]] = []
        raw_row_lookup = {r_num: cells for r_num, cells in sheet.raw_rows}
        sheet_note_syncs: list[dict[str, Any]] = []
        for row_num, cells in exp_rows:
            tag = cells[0].strip()
            c_slug = cells[1].strip()
            s_name = cells[2].strip()
            emp_name = cells[3].strip()
            emp_code = cells[4].strip()
            desig = cells[5].strip()
            dept = cells[6].strip()
            loc = cells[7].strip()
            ip = cells[8].strip()
            serial_no = cells[10].strip() if len(cells) > 10 else ""
            mfr = cells[11].strip() if len(cells) > 11 else ""
            cap = cells[12].strip() if len(cells) > 12 else ""
            if emp_name:
                seen_employees.add(emp_code.lower() if emp_code else emp_name.lower())
            candidates = normalize_hdd_alias_candidates(tag) if tag else []
            matched = any(c in batch_tags for c in candidates) or (bool(serial_no) and serial_no.upper() in batch_serials)
            create_serial_hdd = bool(serial_no and not tag and c_slug == "storage_devices" and not matched)
            if create_serial_hdd:
                batch_serials.add(serial_no.upper())
                plan.total_physical_importable += 1
                plan.total_new_assets += 1
                matched = True
            if role == "EMPLOYEE_ASSIGNMENTS":
                if matched:
                    plan.total_assignments_matched += 1
                else:
                    plan.total_assignments_unmatched += 1
            refs.append(
                {
                    "source_row": row_num,
                    "asset_tag": tag,
                    "category_slug": c_slug,
                    "subcategory_name": s_name,
                    "employee_name": emp_name,
                    "employee_code": emp_code,
                    "designation": desig,
                    "department": dept,
                    "location": loc,
                    "ip_address": ip,
                    "serial_number": serial_no,
                    "manufacturer": mfr,
                    "capacity": cap,
                    "create_serial_hdd": create_serial_hdd,
                    "matched": matched,
                }
            )

        # Extract Excel Notes on assignment/stock matrices ONLY when the note's exact cell identifies a physical asset
        note_positions = sorted(set(sheet.cell_notes_map.keys()) | {k for k, v in sheet.cell_styles.items() if v[1]})
        for r_num, c_idx in note_positions:
            if r_num <= sheet.suggested_header_row:
                continue
            row_cells = raw_row_lookup.get(r_num, [])
            cell_val = row_cells[c_idx].strip() if c_idx < len(row_cells) else ""
            rich = sheet.cell_notes_map.get((r_num, c_idx))
            if not rich:
                col_c, col_t = sheet.cell_styles.get((r_num, c_idx), ("", ""))
                rich = [{"note_text": col_t, "note_author": "", "note_color": col_c or "neutral", "note_type": "cell_comment"}] if col_t else []
            if not rich:
                continue
            cell_ref = f"{get_column_letter(c_idx + 1)}{r_num}"
            if cell_val and cell_val.upper() in batch_tags:
                notes_for_tag = [
                    {
                        "note_text": n["note_text"],
                        "note_color": n.get("note_color") or "neutral",
                        "note_type": n.get("note_type") or "cell_comment",
                        "note_author": n.get("note_author") or "",
                        "source_cell": cell_ref,
                        "source_row": r_num,
                    }
                    for n in rich
                    if n.get("note_text")
                ]
                if notes_for_tag:
                    sheet_note_syncs.append({
                        "asset_tag": cell_val,
                        "remarks": "",
                        "remark_color": "",
                        "source_row": r_num,
                        "notes": notes_for_tag,
                    })
                    plan.total_notes_to_sync += len(notes_for_tag)
            else:
                # Uncertain association (blank cell, employee cell, or multi-tag cell): queue for review, never guess
                for n in rich:
                    if n.get("note_text"):
                        plan.unmatched_note_reviews.append({
                            "sheet": sheet.name,
                            "row": r_num,
                            "cell": cell_ref,
                            "cell_value": cell_val,
                            "note_author": n.get("note_author", ""),
                            "note_text": n["note_text"],
                        })

        plan.sheet_plans.append(
            SheetPlan(
                sheet_name=sheet.name,
                role=role,
                header_row=sheet.suggested_header_row,
                total_rows=len(rows),
                assignment_refs=refs,
                note_sync_entries=sheet_note_syncs,
            )
        )

    # Pass 3: Network Enrichment sheets (IP & MAC / NW PTR IP) + cell comments on matched rows
    for sheet, headers, rows in pending_enrichment_sheets:
        norm_h = [h.strip().lower() for h in headers]
        idx_tag = next((i for i, h in enumerate(norm_h) if "asset id" in h), None)
        idx_ip = next((i for i, h in enumerate(norm_h) if "ip address" in h or h == "ip"), None)
        idx_mac = next((i for i, h in enumerate(norm_h) if "mac address" in h), None)
        idx_host = next((i for i, h in enumerate(norm_h) if "host name" in h), None)
        enr: list[dict[str, Any]] = []
        for row_num, cells in rows:
            tag = cells[idx_tag].strip() if idx_tag is not None and idx_tag < len(cells) else ""
            if not tag or tag.upper() not in batch_tags:
                continue
            ip = cells[idx_ip].strip() if idx_ip is not None and idx_ip < len(cells) else ""
            mac = cells[idx_mac].strip() if idx_mac is not None and idx_mac < len(cells) else ""
            host = cells[idx_host].strip() if idx_host is not None and idx_host < len(cells) else ""
            row_notes: list[dict[str, Any]] = []
            note_cols = sorted(
                {c for r, c in sheet.cell_styles if r == row_num}
                | {c for r, c in sheet.cell_notes_map if r == row_num}
            )
            for c_idx in note_cols:
                rich = sheet.cell_notes_map.get((row_num, c_idx))
                if rich:
                    for n in rich:
                        if n.get("note_text"):
                            row_notes.append({
                                "note_text": n["note_text"],
                                "note_color": n.get("note_color") or "neutral",
                                "note_type": n.get("note_type") or "cell_comment",
                                "note_author": n.get("note_author") or "",
                                "source_cell": f"{get_column_letter(c_idx + 1)}{row_num}",
                                "source_row": row_num,
                            })
                else:
                    col_color, col_cmt = sheet.cell_styles.get((row_num, c_idx), ("", ""))
                    if col_cmt:
                        row_notes.append({
                            "note_text": col_cmt,
                            "note_color": col_color or "neutral",
                            "note_type": "cell_comment",
                            "note_author": "",
                            "source_cell": f"{get_column_letter(c_idx + 1)}{row_num}",
                            "source_row": row_num,
                        })
            if ip or mac or host or row_notes:
                enr.append({
                    "asset_tag": tag,
                    "ip_address": ip,
                    "mac_address": mac,
                    "host_name": host,
                    "notes": row_notes,
                })
                if ip or mac or host:
                    plan.total_enrichment_matched += 1
                plan.total_notes_to_sync += len(row_notes)
        plan.sheet_plans.append(
            SheetPlan(
                sheet_name=sheet.name,
                role="NETWORK_ENRICHMENT",
                header_row=sheet.suggested_header_row,
                total_rows=len(rows),
                enrichment_rows=enr,
            )
        )

    plan.unique_employees = len(seen_employees)
    if import_mode == "Monthly Update" and is_complete_snapshot and existing_map:
        for ref in seen_snapshot_tags:
            pass
        plan.missing_from_snapshot_tags = sorted(
            tag for tag in existing_map if tag not in seen_snapshot_tags
        )
    return plan


def execute_workbook_pipeline(
    db: DatabaseManager,
    paths: AppPaths,
    plan: WorkbookPipelinePlan,
    *,
    retain_source_copy: bool = True,
    create_auto_backup: bool = True,
) -> dict[str, Any]:
    """Execute the entire multi-sheet plan atomically inside one SQLite transaction."""
    from app.services.backup_service import BackupError, BackupService

    src = plan.analysis.file_path
    if create_auto_backup and paths.db_path.exists():
        mode_lbl = "monthly_update" if plan.import_mode == "Monthly Update" else "full_import"
        try:
            BackupService(db, paths).create_backup(
                label=f"pre_{mode_lbl}",
                apply_retention=True,
                reason=f"Automatic pre-import backup ({plan.import_mode}: {src.name})",
            )
        except Exception as exc:
            if isinstance(exc, BackupError):
                raise
            raise BackupError(
                f"{plan.import_mode} import aborted because its automatic safety backup could not be created/verified: {exc}"
            ) from exc
    assets_repo = AssetRepository(db)
    org_repo = OrgRepository(db)
    import_repo = ImportRepository(db)

    copied_path = ""
    if retain_source_copy and src.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = paths.import_copies_dir / f"{stamp}_{uuid.uuid4().hex[:6]}_{src.name}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied_path = str(dest)

    imported_assets = 0
    new_assets_cnt = 0
    updated_assets_cnt = 0
    assignments_changed_cnt = 0
    matched_assignments = 0
    unmatched_assignments = 0
    enriched_assets = 0
    notes_synced_cnt = 0

    err_report_path = ""
    if plan.rejected_rows:
        from app.exports.csv_exporter import export_to_csv

        err_file = paths.reports_dir / f"import_errors_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
        export_to_csv(
            err_file,
            ["Worksheet", "Source Row", "Asset ID", "Serial Number", "Errors", "Warnings"],
            [
                [sname, r.source_row_number, r.asset_tag, r.serial_number, "; ".join(r.errors), "; ".join(r.warnings)]
                for sname, r in plan.rejected_rows
            ],
        )
        err_report_path = str(err_file)

    journal = ImportJournalRecorder()
    with db.transaction() as conn:
        cats = {str(r["slug"]): int(r["id"]) for r in conn.execute("SELECT id, slug FROM asset_categories").fetchall()}
        subcats: dict[tuple[int, str], int] = {
            (int(r["category_id"]), str(r["name"]).strip().lower()): int(r["id"])
            for r in conn.execute("SELECT id, category_id, name FROM asset_subcategories").fetchall()
        }

        def _get_or_create_emp(name: str, code: str, dept_id: int | None, desig: str) -> int | None:
            return journal.tracked_get_or_create_employee(conn, name, code, dept_id, desig)

        # 1. Insert new physical assets or apply safe Monthly Update changes
        for sp in plan.sheet_plans:
            if sp.role != "PHYSICAL_ASSETS":
                continue
            for vr in sp.validated_rows:
                if not (vr.is_valid and vr.duplicate_action != "SKIP"):
                    continue
                if vr.duplicate_action == "UPDATE_CHANGED" and vr.asset_tag and not vr.is_tag_pending:
                    ex_row = conn.execute(
                        "SELECT * FROM assets WHERE asset_tag = ? COLLATE NOCASE AND is_deleted = 0",
                        (vr.asset_tag,),
                    ).fetchone()
                    if ex_row is not None:
                        aid = int(ex_row["id"])
                        dept_id = journal.tracked_get_or_create_department(conn, org_repo, vr.department)
                        loc_id = journal.tracked_get_or_create_location(conn, org_repo, vr.location)
                        emp_id = _get_or_create_emp(vr.assigned_employee, vr.employee_code, dept_id, vr.designation)
                        updates: dict[str, Any] = {}
                        # Preserve existing DB values if spreadsheet cell is blank
                        for col, val in (
                            ("manufacturer", vr.manufacturer),
                            ("model", vr.model),
                            ("serial_number", vr.serial_number),
                            ("status", vr.status),
                        ):
                            if val and val.strip() != str(ex_row[col] or "").strip():
                                updates[col] = val.strip()
                        # Safe remark merge/update (never erase existing remark; avoid duplicates)
                        inc_rem = vr.remarks.strip()
                        ex_rem = str(ex_row["remarks"] or "").strip()
                        if inc_rem:
                            if not ex_rem:
                                updates["remarks"] = inc_rem
                                updates["remark_color"] = vr.remark_color or "neutral"
                                updates["remark_source"] = f"{src.name} | {sp.sheet_name} row {vr.source_row_number}"
                            elif inc_rem != ex_rem:
                                if inc_rem not in ex_rem:
                                    updates["remarks"] = f"{ex_rem} | {inc_rem}"
                                if vr.remark_color and vr.remark_color != "neutral":
                                    updates["remark_color"] = vr.remark_color
                                updates["remark_source"] = f"{src.name} | {sp.sheet_name} row {vr.source_row_number}"
                                journal.tracked_insert_history(
                                    conn,
                                    aid,
                                    "REMARK_UPDATED",
                                    "Remark updated via Monthly Update",
                                    ex_rem,
                                    updates.get("remarks", inc_rem),
                                    f"AutoImport:{src.name}",
                                )
                            elif vr.remark_color and vr.remark_color != "neutral" and str(ex_row["remark_color"] or "") in ("", "neutral"):
                                updates["remark_color"] = vr.remark_color
                        if dept_id is not None and ex_row["department_id"] != dept_id:
                            updates["department_id"] = dept_id
                        if loc_id is not None and ex_row["location_id"] != loc_id:
                            updates["location_id"] = loc_id
                        if emp_id is not None and ex_row["assigned_employee_id"] != emp_id:
                            journal.tracked_close_active_assignments(conn, aid, "Updated via Monthly Update")
                            journal.tracked_insert_assignment(
                                conn,
                                aid,
                                emp_id,
                                dept_id,
                                loc_id,
                                f"Monthly Update from {sp.sheet_name} row {vr.source_row_number}",
                            )
                            updates["assigned_employee_id"] = emp_id
                            updates["status"] = "Assigned"
                            assignments_changed_cnt += 1
                        if updates:
                            journal.tracked_update_asset(conn, aid, updates)
                            updated_assets_cnt += 1
                        for cn in vr.cell_notes:
                            journal.tracked_add_remark(
                                conn,
                                assets_repo,
                                asset_id=aid,
                                note_text=cn["note_text"],
                                note_color=cn["note_color"],
                                note_type=cn["note_type"],
                                note_author=cn.get("note_author", ""),
                                source_workbook=src.name,
                                source_sheet=sp.sheet_name,
                                source_cell=cn["source_cell"],
                                source_row=cn["source_row"],
                            )
                            notes_synced_cnt += 1
                        continue
                cat_id = cats.get(vr.category_slug) or cats["uncategorized"]
                eff_sub = vr.subcategory_name.strip() or {
                    "peripherals": "Other Peripherals",
                    "networking": "Other Networking Equipment",
                    "power_equipment": "Other Power Equipment",
                    "other_equipment": "Miscellaneous Equipment",
                    "uncategorized": "Uncategorized / Needs Review",
                }.get(vr.category_slug, "")
                sub_id = (
                    journal.tracked_get_or_create_subcategory(conn, subcats, cat_id, eff_sub)
                    if eff_sub
                    else None
                )

                dept_id = journal.tracked_get_or_create_department(conn, org_repo, vr.department)
                loc_id = journal.tracked_get_or_create_location(conn, org_repo, vr.location)
                sup_id = journal.tracked_get_or_create_supplier(conn, org_repo, vr.supplier)
                emp_id = _get_or_create_emp(vr.assigned_employee, vr.employee_code, dept_id, vr.designation)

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
                    source_sheet=sp.sheet_name,
                    source_row=vr.source_row_number,
                    is_tag_pending=vr.is_tag_pending,
                    completeness_status=vr.completeness_status,
                    remark_color=vr.remark_color,
                    remark_source=f"{src.name} | {sp.sheet_name} row {vr.source_row_number}" if vr.remarks else "",
                )
                aid = journal.tracked_insert_asset(conn, assets_repo, rec, actor=f"AutoImport:{src.name}")
                for cn in vr.cell_notes:
                    journal.tracked_add_remark(
                        conn,
                        assets_repo,
                        asset_id=aid,
                        note_text=cn["note_text"],
                        note_color=cn["note_color"],
                        note_type=cn["note_type"],
                        note_author=cn.get("note_author", ""),
                        source_workbook=src.name,
                        source_sheet=sp.sheet_name,
                        source_cell=cn["source_cell"],
                        source_row=cn["source_row"],
                    )
                    notes_synced_cnt += 1
                new_assets_cnt += 1
                if emp_id:
                    journal.tracked_insert_assignment(
                        conn,
                        aid,
                        emp_id,
                        dept_id,
                        loc_id,
                        f"Imported from {sp.sheet_name} row {vr.source_row_number}",
                    )
                    assignments_changed_cnt += 1
                imported_assets += 1

        # 2. Match USER DETAIL assignments & record unmatched references
        for sp in plan.sheet_plans:
            if sp.role != "EMPLOYEE_ASSIGNMENTS":
                continue
            for ref in sp.assignment_refs:
                dept_id = journal.tracked_get_or_create_department(conn, org_repo, ref["department"])
                loc_id = journal.tracked_get_or_create_location(conn, org_repo, ref["location"])
                emp_id = _get_or_create_emp(ref["employee_name"], ref["employee_code"], dept_id, ref["designation"])

                arow = None
                for cand in normalize_hdd_alias_candidates(ref["asset_tag"]):
                    arow = conn.execute(
                        "SELECT id, assigned_employee_id, department_id, location_id, specs_json FROM assets WHERE asset_tag = ? COLLATE NOCASE AND is_deleted = 0",
                        (cand,),
                    ).fetchone()
                    if arow is not None:
                        break
                if arow is None and ref.get("serial_number"):
                    arow = conn.execute(
                        "SELECT id, assigned_employee_id, department_id, location_id, specs_json FROM assets WHERE LOWER(serial_number) = LOWER(?) AND is_deleted = 0",
                        (ref["serial_number"],),
                    ).fetchone()

                if arow is None and ref.get("serial_number") and ref.get("category_slug") == "storage_devices":
                    # Serial-identified external HDD from USER DETAIL without an official tag in HDD sheet
                    stor_cat_id = cats.get("storage_devices") or cats.get("uncategorized")
                    hdd_sub_id = journal.tracked_get_or_create_subcategory(
                        conn, subcats, int(stor_cat_id), ref.get("subcategory_name") or "HDD"
                    )
                    hdd_specs = {"device_type": "External HDD"}
                    if ref.get("capacity"):
                        hdd_specs["capacity_or_size"] = ref["capacity"]
                    new_rec = AssetRecord(
                        asset_tag="",
                        category_id=int(stor_cat_id),
                        subcategory_id=hdd_sub_id,
                        manufacturer=str(ref.get("manufacturer") or ""),
                        model="",
                        serial_number=str(ref["serial_number"]),
                        status="Assigned" if emp_id else "Available",
                        department_id=dept_id,
                        location_id=loc_id,
                        assigned_employee_id=emp_id,
                        specs=hdd_specs,
                        remarks=f"External HDD identified by serial number from {sp.sheet_name} row {ref['source_row']}",
                        source_sheet=sp.sheet_name,
                        source_row=ref["source_row"],
                        is_tag_pending=True,
                        completeness_status="Complete",
                    )
                    new_aid = journal.tracked_insert_asset(conn, assets_repo, new_rec, actor=f"AutoImport:{src.name}")
                    imported_assets += 1
                    new_assets_cnt += 1
                    if emp_id:
                        journal.tracked_insert_assignment(
                            conn,
                            new_aid,
                            emp_id,
                            dept_id,
                            loc_id,
                            f"Matched from {sp.sheet_name} row {ref['source_row']}",
                        )
                        matched_assignments += 1
                        assignments_changed_cnt += 1
                elif arow is not None:
                    aid = int(arow["id"])
                    if emp_id and arow["assigned_employee_id"] != emp_id:
                        journal.tracked_close_active_assignments(conn, aid, "Reassigned via USER DETAIL")
                        journal.tracked_insert_assignment(
                            conn,
                            aid,
                            emp_id,
                            dept_id,
                            loc_id,
                            f"Matched from {sp.sheet_name} row {ref['source_row']}",
                        )
                        upd_a: dict[str, Any] = {"assigned_employee_id": emp_id, "status": "Assigned"}
                        if arow["department_id"] is None and dept_id is not None:
                            upd_a["department_id"] = dept_id
                        if arow["location_id"] is None and loc_id is not None:
                            upd_a["location_id"] = loc_id
                        journal.tracked_update_asset(conn, aid, upd_a)
                        matched_assignments += 1
                        assignments_changed_cnt += 1
                    elif emp_id is None and (dept_id or loc_id):
                        upd_a = {}
                        if arow["department_id"] is None and dept_id is not None:
                            upd_a["department_id"] = dept_id
                        if arow["location_id"] is None and loc_id is not None:
                            upd_a["location_id"] = loc_id
                        if upd_a:
                            journal.tracked_update_asset(conn, aid, upd_a)
                else:
                    # Do NOT invent a false physical hardware record — retain in unmatched_assignments for review!
                    cur = conn.execute(
                        """
                        INSERT OR IGNORE INTO unmatched_assignments (
                            source_sheet, source_row, asset_tag_ref, expected_category_slug,
                            expected_subcategory_name, employee_id, employee_name, employee_code,
                            designation, department_name, location_name, ip_address, status
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Unmatched')
                        """,
                        (
                            sp.sheet_name,
                            ref["source_row"],
                            ref["asset_tag"],
                            ref["category_slug"],
                            ref["subcategory_name"],
                            emp_id,
                            ref["employee_name"],
                            ref["employee_code"],
                            ref["designation"],
                            ref["department"],
                            ref["location"],
                            ref["ip_address"],
                        ),
                    )
                    if cur.rowcount:
                        ua_id = int(cur.lastrowid)
                        journal.record_create(
                            "unmatched_assignment",
                            ua_id,
                            {"id": ua_id, "asset_tag_ref": ref["asset_tag"], "source_sheet": sp.sheet_name},
                        )
                    unmatched_assignments += cur.rowcount

        # 3. Enrich IP / MAC / Host Name on matched assets without duplicating assets
        for sp in plan.sheet_plans:
            if sp.role != "NETWORK_ENRICHMENT":
                continue
            for enr in sp.enrichment_rows:
                arow = conn.execute(
                    "SELECT id, specs_json FROM assets WHERE asset_tag = ? COLLATE NOCASE AND is_deleted = 0",
                    (enr["asset_tag"],),
                ).fetchone()
                if arow:
                    try:
                        specs = json.loads(arow["specs_json"] or "{}")
                    except Exception:
                        specs = {}
                    changed = False
                    for k in ("ip_address", "mac_address", "host_name"):
                        if enr.get(k) and not specs.get(k):
                            specs[k] = enr[k]
                            changed = True
                    if changed:
                        journal.tracked_update_asset(conn, int(arow["id"]), {"specs_json": json.dumps(specs)})
                        enriched_assets += 1
                    for rn in enr.get("notes", []):
                        journal.tracked_add_remark(
                            conn,
                            assets_repo,
                            asset_id=int(arow["id"]),
                            note_text=rn["note_text"],
                            note_color=rn["note_color"],
                            note_type=rn["note_type"],
                            note_author=rn.get("note_author", ""),
                            source_workbook=src.name,
                            source_sheet=sp.sheet_name,
                            source_cell=rn["source_cell"],
                            source_row=rn["source_row"],
                        )
                        notes_synced_cnt += 1

        # 4. Sync Excel Notes, Authors, and Highlight Colours onto existing matched assets without duplicating assets
        for sp in plan.sheet_plans:
            for se in sp.note_sync_entries:
                arow = conn.execute(
                    "SELECT id, remarks, remark_color FROM assets WHERE asset_tag = ? COLLATE NOCASE AND is_deleted = 0",
                    (se["asset_tag"],),
                ).fetchone()
                if arow is None:
                    continue
                aid = int(arow["id"])
                for cn in se.get("notes", []):
                    journal.tracked_add_remark(
                        conn,
                        assets_repo,
                        asset_id=aid,
                        note_text=cn["note_text"],
                        note_color=cn["note_color"],
                        note_type=cn["note_type"],
                        note_author=cn.get("note_author", ""),
                        source_workbook=src.name,
                        source_sheet=sp.sheet_name,
                        source_cell=cn["source_cell"],
                        source_row=cn["source_row"],
                    )
                    notes_synced_cnt += 1
                se_rem = str(se.get("remarks") or "").strip()
                se_col = str(se.get("remark_color") or "").strip().lower()
                sync_upd: dict[str, Any] = {}
                if se_rem and not str(arow["remarks"] or "").strip():
                    sync_upd["remarks"] = se_rem
                    sync_upd["remark_source"] = f"{src.name} | {sp.sheet_name} row {se['source_row']}"
                if se_col and se_col != "neutral" and str(arow["remark_color"] or "").strip().lower() in ("", "neutral"):
                    sync_upd["remark_color"] = se_col
                if sync_upd:
                    journal.tracked_update_asset(conn, aid, sync_upd)

        batch_id = import_repo.create_batch(
            conn,
            original_filename=src.name,
            copied_source_path=copied_path,
            file_sha256=plan.analysis.file_sha256,
            content_fingerprint=plan.analysis.content_fingerprint,
            worksheet_name="(All Worksheets - Auto)",
            profile_id=None,
            profile_name=f"Automatic {plan.import_mode}",
            category_slug="",
            total_rows=sum(sp.total_rows for sp in plan.sheet_plans),
            imported_rows=new_assets_cnt + updated_assets_cnt,
            skipped_rows=plan.total_duplicates_skipped + unmatched_assignments,
            failed_rows=plan.total_rejected_rows,
            status="Completed" if plan.total_rejected_rows == 0 else "Completed with Warnings",
            error_report_path=err_report_path,
            cleaning_report_path="",
            import_mode=plan.import_mode,
            new_assets_count=new_assets_cnt,
            updated_assets_count=updated_assets_cnt,
            assignments_changed_count=assignments_changed_cnt,
            incomplete_count=plan.total_incomplete,
        )
        journal.flush(conn, batch_id)
    return {
        "batch_id": batch_id,
        "import_mode": plan.import_mode,
        "imported_assets": imported_assets,
        "new_assets": new_assets_cnt,
        "updated_assets": updated_assets_cnt,
        "assignments_changed": assignments_changed_cnt,
        "matched_assignments": matched_assignments,
        "unmatched_assignments": unmatched_assignments,
        "enriched_assets": enriched_assets,
        "notes_synced": notes_synced_cnt,
        "unmatched_note_reviews": plan.unmatched_note_reviews,
        "duplicates_skipped": plan.total_duplicates_skipped,
        "rejected_rows": plan.total_rejected_rows,
        "incomplete_count": plan.total_incomplete,
        "error_report_path": err_report_path,
        "missing_from_snapshot": plan.missing_from_snapshot_tags,
    }
