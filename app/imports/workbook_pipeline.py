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
from app.imports.user_detail_parser import expand_user_detail_sheet, is_wide_allocation_sheet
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
    enrichment_rows: list[dict[str, str]] = field(default_factory=list)


@dataclass
class WorkbookPipelinePlan:
    analysis: WorkbookAnalysis
    sheet_plans: list[SheetPlan] = field(default_factory=list)
    total_physical_importable: int = 0
    total_incomplete: int = 0
    total_uncategorized: int = 0
    total_duplicates_skipped: int = 0
    total_assignments_matched: int = 0
    total_assignments_unmatched: int = 0
    total_enrichment_matched: int = 0
    unique_employees: int = 0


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
    date_rule: str = "AUTO",
) -> WorkbookPipelinePlan:
    """Analyse every worksheet in a workbook, linking physical assets, assignments, and IP/MAC enrichment."""
    plan = WorkbookPipelinePlan(analysis=analysis)
    batch_tags: set[str] = set(existing_tags)
    batch_serials: set[str] = set(existing_serials)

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
            date_rule=date_rule,
            sheet_name=sheet.name,
        )
        detect_duplicates(validated, batch_tags, batch_serials)
        for vr in validated:
            if vr.is_valid and vr.duplicate_action != "SKIP":
                if vr.asset_tag and not vr.is_tag_pending:
                    batch_tags.add(vr.asset_tag.strip().upper())
                if vr.serial_number:
                    batch_serials.add(vr.serial_number.strip().upper())
                plan.total_physical_importable += 1
                if vr.completeness_status == "Incomplete":
                    plan.total_incomplete += 1
                if vr.category_slug == "uncategorized":
                    plan.total_uncategorized += 1
            elif vr.duplicate_action == "SKIP":
                plan.total_duplicates_skipped += 1

        plan.sheet_plans.append(
            SheetPlan(
                sheet_name=sheet.name,
                role="PHYSICAL_ASSETS",
                header_row=sheet.suggested_header_row,
                total_rows=len(rows),
                validated_rows=validated,
            )
        )

    # Pass 2: Employee / Assignment matrices (USER DETAIL & WITH IT)
    seen_employees: set[str] = set()
    for sheet, headers, rows in pending_assignment_sheets:
        role = classify_worksheet(sheet, headers)
        exp_headers, exp_rows, _ = expand_user_detail_sheet(headers, rows)
        refs: list[dict[str, Any]] = []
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
            if emp_name:
                seen_employees.add(emp_code.lower() if emp_code else emp_name.lower())
            matched = tag.upper() in batch_tags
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
                    "matched": matched,
                }
            )
        plan.sheet_plans.append(
            SheetPlan(
                sheet_name=sheet.name,
                role=role,
                header_row=sheet.suggested_header_row,
                total_rows=len(rows),
                assignment_refs=refs,
            )
        )

    # Pass 3: Network Enrichment sheets (IP & MAC / NW PTR IP)
    for sheet, headers, rows in pending_enrichment_sheets:
        norm_h = [h.strip().lower() for h in headers]
        idx_tag = next((i for i, h in enumerate(norm_h) if "asset id" in h), None)
        idx_ip = next((i for i, h in enumerate(norm_h) if "ip address" in h or h == "ip"), None)
        idx_mac = next((i for i, h in enumerate(norm_h) if "mac address" in h), None)
        idx_host = next((i for i, h in enumerate(norm_h) if "host name" in h), None)
        enr: list[dict[str, str]] = []
        for _, cells in rows:
            tag = cells[idx_tag].strip() if idx_tag is not None and idx_tag < len(cells) else ""
            if not tag or tag.upper() not in batch_tags:
                continue
            ip = cells[idx_ip].strip() if idx_ip is not None and idx_ip < len(cells) else ""
            mac = cells[idx_mac].strip() if idx_mac is not None and idx_mac < len(cells) else ""
            host = cells[idx_host].strip() if idx_host is not None and idx_host < len(cells) else ""
            if ip or mac or host:
                enr.append({"asset_tag": tag, "ip_address": ip, "mac_address": mac, "host_name": host})
                plan.total_enrichment_matched += 1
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
    return plan


def execute_workbook_pipeline(
    db: DatabaseManager,
    paths: AppPaths,
    plan: WorkbookPipelinePlan,
    *,
    retain_source_copy: bool = True,
) -> dict[str, Any]:
    """Execute the entire multi-sheet plan atomically inside one SQLite transaction."""
    assets_repo = AssetRepository(db)
    org_repo = OrgRepository(db)
    import_repo = ImportRepository(db)

    copied_path = ""
    src = plan.analysis.file_path
    if retain_source_copy and src.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        dest = paths.import_copies_dir / f"{stamp}_{uuid.uuid4().hex[:6]}_{src.name}"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied_path = str(dest)

    imported_assets = 0
    matched_assignments = 0
    unmatched_assignments = 0
    enriched_assets = 0

    with db.transaction() as conn:
        cats = {str(r["slug"]): int(r["id"]) for r in conn.execute("SELECT id, slug FROM asset_categories").fetchall()}
        subcats: dict[tuple[int, str], int] = {
            (int(r["category_id"]), str(r["name"]).strip().lower()): int(r["id"])
            for r in conn.execute("SELECT id, category_id, name FROM asset_subcategories").fetchall()
        }

        def _get_or_create_emp(name: str, code: str, dept_id: int | None, desig: str) -> int | None:
            if not name:
                return None
            erow = None
            if code:
                erow = conn.execute("SELECT id FROM employees WHERE employee_code = ? COLLATE NOCASE LIMIT 1", (code,)).fetchone()
            if erow is None:
                erow = conn.execute("SELECT id FROM employees WHERE full_name = ? COLLATE NOCASE LIMIT 1", (name,)).fetchone()
            if erow:
                return int(erow["id"])
            cur = conn.execute(
                "INSERT INTO employees (employee_code, full_name, department_id, designation) VALUES (?, ?, ?, ?)",
                (code, name, dept_id, desig),
            )
            return int(cur.lastrowid)

        # 1. Insert physical assets
        for sp in plan.sheet_plans:
            if sp.role != "PHYSICAL_ASSETS":
                continue
            for vr in sp.validated_rows:
                if not (vr.is_valid and vr.duplicate_action != "SKIP"):
                    continue
                cat_id = cats.get(vr.category_slug) or cats["uncategorized"]
                sub_id: int | None = None
                eff_sub = vr.subcategory_name.strip() or {
                    "peripherals": "Other Peripherals",
                    "networking": "Other Networking Equipment",
                    "power_equipment": "Other Power Equipment",
                    "other_equipment": "Miscellaneous Equipment",
                    "uncategorized": "Uncategorized / Needs Review",
                }.get(vr.category_slug, "")
                if eff_sub:
                    sk = (cat_id, eff_sub.lower())
                    sub_id = subcats.get(sk)
                    if sub_id is None:
                        cur = conn.execute(
                            "INSERT INTO asset_subcategories (category_id, slug, name, active) VALUES (?, ?, ?, 1)",
                            (cat_id, eff_sub.lower().replace(" ", "_"), eff_sub),
                        )
                        sub_id = int(cur.lastrowid)
                        subcats[sk] = sub_id

                dept_id = org_repo.get_or_create_department(conn, vr.department)
                loc_id = org_repo.get_or_create_location(conn, vr.location)
                sup_id = org_repo.get_or_create_supplier(conn, vr.supplier)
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
                )
                aid = assets_repo.insert_asset_in_tx(conn, rec, actor=f"AutoImport:{src.name}")
                if emp_id:
                    conn.execute(
                        "INSERT INTO assignments (asset_id, employee_id, department_id, location_id, assigned_date, notes, is_active) VALUES (?, ?, ?, ?, date('now'), ?, 1)",
                        (aid, emp_id, dept_id, loc_id, f"Imported from {sp.sheet_name} row {vr.source_row_number}"),
                    )
                imported_assets += 1

        # 2. Match USER DETAIL assignments & record unmatched references
        for sp in plan.sheet_plans:
            if sp.role != "EMPLOYEE_ASSIGNMENTS":
                continue
            for ref in sp.assignment_refs:
                dept_id = org_repo.get_or_create_department(conn, ref["department"])
                loc_id = org_repo.get_or_create_location(conn, ref["location"])
                emp_id = _get_or_create_emp(ref["employee_name"], ref["employee_code"], dept_id, ref["designation"])

                arow = conn.execute(
                    "SELECT id, assigned_employee_id, department_id, location_id, specs_json FROM assets WHERE asset_tag = ? COLLATE NOCASE AND is_deleted = 0",
                    (ref["asset_tag"],),
                ).fetchone()

                if arow is not None:
                    aid = int(arow["id"])
                    if emp_id and arow["assigned_employee_id"] != emp_id:
                        conn.execute("UPDATE assignments SET is_active = 0, returned_date = date('now'), return_condition = 'Reassigned via USER DETAIL' WHERE asset_id = ? AND is_active = 1", (aid,))
                        conn.execute(
                            "INSERT INTO assignments (asset_id, employee_id, department_id, location_id, assigned_date, notes, is_active) VALUES (?, ?, ?, ?, date('now'), ?, 1)",
                            (aid, emp_id, dept_id, loc_id, f"Matched from {sp.sheet_name} row {ref['source_row']}"),
                        )
                        conn.execute(
                            "UPDATE assets SET assigned_employee_id = ?, department_id = COALESCE(department_id, ?), location_id = COALESCE(location_id, ?), status = 'Assigned', updated_at = datetime('now') WHERE id = ?",
                            (emp_id, dept_id, loc_id, aid),
                        )
                        matched_assignments += 1
                    elif emp_id is None and (dept_id or loc_id):
                        conn.execute(
                            "UPDATE assets SET department_id = COALESCE(department_id, ?), location_id = COALESCE(location_id, ?), updated_at = datetime('now') WHERE id = ?",
                            (dept_id, loc_id, aid),
                        )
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
                        conn.execute("UPDATE assets SET specs_json = ?, updated_at = datetime('now') WHERE id = ?", (json.dumps(specs), int(arow["id"])))
                        enriched_assets += 1

        batch_id = import_repo.create_batch(
            conn,
            original_filename=src.name,
            copied_source_path=copied_path,
            file_sha256=plan.analysis.file_sha256,
            worksheet_name="(All Worksheets - Auto)",
            profile_id=None,
            profile_name="Automatic Whole-Workbook Import",
            category_slug="",
            total_rows=sum(sp.total_rows for sp in plan.sheet_plans),
            imported_rows=imported_assets,
            skipped_rows=plan.total_duplicates_skipped + unmatched_assignments,
            failed_rows=0,
            status="Completed",
            error_report_path="",
            cleaning_report_path="",
        )
    return {
        "batch_id": batch_id,
        "imported_assets": imported_assets,
        "matched_assignments": matched_assignments,
        "unmatched_assignments": unmatched_assignments,
        "enriched_assets": enriched_assets,
        "duplicates_skipped": plan.total_duplicates_skipped,
    }
