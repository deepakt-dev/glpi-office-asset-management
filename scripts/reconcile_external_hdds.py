"""Safely reconcile missing and unlinked External Hard Disks (HDD) from workbook into SQLite."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import openpyxl

from app.core.paths import resolve_app_paths
from app.database.connection import DatabaseManager
from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.org_repo import OrgRepository
from app.imports.user_detail_parser import (
    expand_user_detail_sheet,
    normalize_hdd_alias_candidates,
)
from app.models.entities import AssetRecord
from app.services.backup_service import BackupService


def reconcile_hdds(db_path: Path, workbook_path: Path, *, apply_changes: bool = False) -> dict[str, object]:
    """Match and reconcile HDD master sheet & USER DETAIL HARD DISK allocations without duplicating records."""
    db = DatabaseManager(db_path)
    assets_repo = AssetRepository(db)
    org_repo = OrgRepository(db)

    wb = openpyxl.load_workbook(workbook_path, data_only=True, read_only=True)
    try:
        ws_hdd = wb["HDD"]
        hdd_rows = list(ws_hdd.iter_rows(values_only=True))
        ws_ud = wb["USER DETAIL"]
        ud_rows_raw = list(ws_ud.iter_rows(values_only=True))
    finally:
        wb.close()

    with db.read_conn() as conn:
        before_assets = int(conn.execute("SELECT COUNT(*) FROM assets WHERE is_deleted=0").fetchone()[0])
        before_employees = int(conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0])
        before_assignments = int(conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0])
        before_hdds = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM assets a
                JOIN asset_categories c ON c.id = a.category_id
                LEFT JOIN asset_subcategories sc ON sc.id = a.subcategory_id
                WHERE a.is_deleted=0 AND (c.slug='storage_devices' OR sc.slug='hdd')
                """
            ).fetchone()[0]
        )

    # Expand USER DETAIL rows cleanly using updated parser
    ud_headers = [str(x or "").strip() for x in ud_rows_raw[0]]
    ud_numbered = [(idx, [str(x or "").strip() if x is not None else "" for x in row]) for idx, row in enumerate(ud_rows_raw[1:], 2)]
    _, exp_rows, _ = expand_user_detail_sheet(ud_headers, ud_numbered)
    hdd_allocs = [r for r in exp_rows if r[1][1] == "storage_devices"]

    added_from_master: list[str] = []
    added_serial_hdds: list[str] = []
    linked_assignments: list[dict[str, str]] = []
    ambiguous_records: list[dict[str, str]] = []
    skipped_already_linked: list[str] = []

    if apply_changes:
        with db.transaction() as conn:
            stor_cat = conn.execute("SELECT id FROM asset_categories WHERE slug='storage_devices'").fetchone()
            stor_cat_id = int(stor_cat["id"])
            hdd_sub = conn.execute(
                "SELECT id FROM asset_subcategories WHERE category_id=? AND slug='hdd'",
                (stor_cat_id,),
            ).fetchone()
            hdd_sub_id = int(hdd_sub["id"])

            # 1. Reconcile any missing verified rows from the HDD master sheet (e.g., AAI-SR-IT-EXTERNAL HDD-020)
            for row_idx, r in enumerate(hdd_rows[1:], 2):
                tag = str(r[0] or "").strip()
                serial = str(r[1] or "").strip()
                mfr = str(r[2] or "").strip()
                mdl = str(r[3] or "").strip()
                cap = str(r[4] or "").strip()
                raw_inst = str(r[6] or "").strip() if len(r) > 6 and r[6] is not None else ""
                supplier = str(r[7] or "").strip() if len(r) > 7 and r[7] is not None else ""
                order_no = str(r[8] or "").strip() if len(r) > 8 and r[8] is not None else ""
                wtype = str(r[9] or "").strip() if len(r) > 9 and r[9] is not None else ""
                if not tag:
                    continue
                exists = conn.execute(
                    "SELECT id FROM assets WHERE (asset_tag = ? COLLATE NOCASE OR (serial_number != '' AND LOWER(serial_number) = LOWER(?))) AND is_deleted=0",
                    (tag, serial),
                ).fetchone()
                if exists:
                    continue
                sup_id = org_repo.get_or_create_supplier(conn, supplier) if supplier else None
                specs = {"device_type": "External HDD"}
                if cap:
                    specs["capacity_or_size"] = cap
                remark_note = ""
                if raw_inst and not raw_inst[:4].isdigit():
                    remark_note = f"Workbook HDD row {row_idx} install note: {raw_inst}"
                rec = AssetRecord(
                    asset_tag=tag,
                    category_id=stor_cat_id,
                    subcategory_id=hdd_sub_id,
                    manufacturer=mfr,
                    model=mdl,
                    serial_number=serial,
                    status="Available",
                    supplier_id=sup_id,
                    supply_order_no=order_no,
                    warranty_type=wtype,
                    specs=specs,
                    remarks=remark_note,
                    source_sheet="HDD",
                    source_row=row_idx,
                    completeness_status="Complete",
                )
                assets_repo.insert_asset_in_tx(conn, rec, actor="HDD-Reconcile")
                added_from_master.append(tag)

            # 2. Reconcile USER DETAIL HARD DISK assignments & serial-identified drives
            for row_num, cells in hdd_allocs:
                tag = cells[0].strip()
                emp_name = cells[3].strip()
                emp_code = cells[4].strip()
                desig = cells[5].strip()
                dept = cells[6].strip()
                loc = cells[7].strip()
                serial_no = cells[10].strip() if len(cells) > 10 else ""
                mfr = cells[11].strip() if len(cells) > 11 else ""
                cap = cells[12].strip() if len(cells) > 12 else ""

                if not emp_name:
                    ambiguous_records.append(
                        {
                            "row": str(row_num),
                            "ref": tag or serial_no,
                            "reason": "Blank employee/user name in USER DETAIL HARD DISK column; kept unassigned for review.",
                        }
                    )
                    continue

                dept_id = org_repo.get_or_create_department(conn, dept) if dept else None
                loc_id = org_repo.get_or_create_location(conn, loc) if loc else None
                emp_row = None
                if emp_code:
                    emp_row = conn.execute(
                        "SELECT id, department_id FROM employees WHERE employee_code = ?",
                        (emp_code,),
                    ).fetchone()
                if emp_row is None:
                    emp_row = conn.execute(
                        "SELECT id, department_id FROM employees WHERE TRIM(LOWER(full_name)) = TRIM(LOWER(?))",
                        (emp_name,),
                    ).fetchone()
                if emp_row is not None:
                    emp_id = int(emp_row["id"])
                    if emp_row["department_id"] is None and dept_id is not None:
                        conn.execute("UPDATE employees SET department_id = ? WHERE id = ?", (dept_id, emp_id))
                else:
                    cur_e = conn.execute(
                        "INSERT INTO employees (employee_code, full_name, department_id, designation) VALUES (?, ?, ?, ?)",
                        (emp_code, emp_name, dept_id, desig),
                    )
                    emp_id = int(cur_e.lastrowid)

                # Find matching physical HDD
                arow = None
                for cand in normalize_hdd_alias_candidates(tag):
                    arow = conn.execute(
                        "SELECT id, asset_tag, assigned_employee_id, department_id, location_id FROM assets WHERE asset_tag = ? COLLATE NOCASE AND is_deleted = 0",
                        (cand,),
                    ).fetchone()
                    if arow is not None:
                        break
                if arow is None and serial_no:
                    arow = conn.execute(
                        "SELECT id, asset_tag, assigned_employee_id, department_id, location_id FROM assets WHERE LOWER(serial_number) = LOWER(?) AND is_deleted = 0",
                        (serial_no,),
                    ).fetchone()

                if arow is None and serial_no:
                    specs = {"device_type": "External HDD"}
                    if cap:
                        specs["capacity_or_size"] = cap
                    rec = AssetRecord(
                        asset_tag="",
                        category_id=stor_cat_id,
                        subcategory_id=hdd_sub_id,
                        manufacturer=mfr,
                        model="",
                        serial_number=serial_no,
                        status="Assigned",
                        department_id=dept_id,
                        location_id=loc_id,
                        assigned_employee_id=emp_id,
                        specs=specs,
                        remarks=f"External HDD identified by serial number from USER DETAIL row {row_num}",
                        source_sheet="USER DETAIL",
                        source_row=row_num,
                        is_tag_pending=True,
                        completeness_status="Complete",
                    )
                    new_aid = assets_repo.insert_asset_in_tx(conn, rec, actor="HDD-Reconcile")
                    new_tag = str(conn.execute("SELECT asset_tag FROM assets WHERE id=?", (new_aid,)).fetchone()["asset_tag"])
                    conn.execute(
                        """
                        INSERT INTO assignments (asset_id, employee_id, department_id, location_id, assigned_date, is_active, notes)
                        VALUES (?, ?, ?, ?, date('now'), 1, ?)
                        """,
                        (new_aid, emp_id, dept_id, loc_id, f"Reconciled from USER DETAIL row {row_num}"),
                    )
                    added_serial_hdds.append(f"{new_tag} ({serial_no}) -> {emp_name}")
                    continue

                if arow is None:
                    ambiguous_records.append(
                        {"row": str(row_num), "ref": tag or serial_no, "reason": "No matching HDD asset found in DB."}
                    )
                    continue

                aid = int(arow["id"])
                if arow["assigned_employee_id"] == emp_id:
                    skipped_already_linked.append(str(arow["asset_tag"]))
                    continue

                conn.execute(
                    "UPDATE assignments SET is_active = 0, returned_date = COALESCE(NULLIF(returned_date,''), date('now')) WHERE asset_id = ? AND is_active = 1",
                    (aid,),
                )
                conn.execute(
                    """
                    INSERT INTO assignments (asset_id, employee_id, department_id, location_id, assigned_date, is_active, notes)
                    VALUES (?, ?, ?, ?, date('now'), 1, ?)
                    """,
                    (aid, emp_id, dept_id, loc_id, f"Reconciled from USER DETAIL row {row_num} ({tag})"),
                )
                conn.execute(
                    """
                    UPDATE assets
                    SET assigned_employee_id = ?, status = 'Assigned',
                        department_id = COALESCE(department_id, ?),
                        location_id = COALESCE(location_id, ?),
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (emp_id, dept_id, loc_id, aid),
                )
                linked_assignments.append({"asset_tag": str(arow["asset_tag"]), "ref": tag, "employee": emp_name})

            # Mark previously unmatched HDD references in unmatched_assignments as Resolved when matched above
            resolved_refs = {item["ref"] for item in linked_assignments}
            for rref in resolved_refs:
                conn.execute(
                    "UPDATE unmatched_assignments SET status = 'Resolved' WHERE asset_tag_ref = ? AND status = 'Unmatched'",
                    (rref,),
                )
            if added_serial_hdds:
                conn.execute(
                    "UPDATE unmatched_assignments SET status = 'Resolved' WHERE (asset_tag_ref LIKE '%SEAGATE%' OR asset_tag_ref LIKE 'NAC5%') AND status = 'Unmatched'"
                )

    with db.read_conn() as conn:
        after_assets = int(conn.execute("SELECT COUNT(*) FROM assets WHERE is_deleted=0").fetchone()[0])
        after_employees = int(conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0])
        after_assignments = int(conn.execute("SELECT COUNT(*) FROM assignments").fetchone()[0])
        after_hdds = int(
            conn.execute(
                """
                SELECT COUNT(*) FROM assets a
                JOIN asset_categories c ON c.id = a.category_id
                LEFT JOIN asset_subcategories sc ON sc.id = a.subcategory_id
                WHERE a.is_deleted=0 AND (c.slug='storage_devices' OR sc.slug='hdd')
                """
            ).fetchone()[0]
        )
        integrity = conn.execute("PRAGMA integrity_check;").fetchone()[0]
        fk_violations = len(conn.execute("PRAGMA foreign_key_check;").fetchall())

    return {
        "db_path": str(db_path),
        "applied": apply_changes,
        "before": {
            "assets": before_assets,
            "employees": before_employees,
            "assignments": before_assignments,
            "hdds": before_hdds,
        },
        "after": {
            "assets": after_assets,
            "employees": after_employees,
            "assignments": after_assignments,
            "hdds": after_hdds,
        },
        "added_from_master": added_from_master,
        "added_serial_hdds": added_serial_hdds,
        "linked_assignments": linked_assignments,
        "skipped_already_linked": skipped_already_linked,
        "ambiguous_records": ambiguous_records,
        "integrity_check": integrity,
        "fk_violations": fk_violations,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Reconcile External HDD records safely.")
    parser.add_argument("--db-path", default="")
    parser.add_argument(
        "--workbook",
        default=r"C:\Users\deepa\OneDrive\Desktop\NOVEMBER_INVENTORY_2026_current - Copy.xlsx",
    )
    parser.add_argument("--apply", action="store_true", help="Apply changes (otherwise dry-run).")
    args = parser.parse_args()

    paths = resolve_app_paths()
    target_db = Path(args.db_path) if args.db_path else paths.db_path
    wb_path = Path(args.workbook)

    if args.apply and target_db.resolve() == paths.db_path.resolve():
        # Always take a verified safety backup before updating live DB
        bkp = BackupService(DatabaseManager(target_db), paths).create_backup(reason="pre_hdd_reconcile")
        print("Created pre-reconcile backup:", json.dumps(bkp))

    summary = reconcile_hdds(target_db, wb_path, apply_changes=args.apply)
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
