"""Asset lifecycle service: create, update, assign, return, transfer, repair, and attachments."""

from __future__ import annotations

import json
import mimetypes
import shutil
import uuid
from datetime import date
from pathlib import Path
from typing import Any

from app.core.paths import AppPaths
from app.database.connection import DatabaseManager
from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.org_repo import OrgRepository
from app.database.repositories.settings_repo import SettingsRepository
from app.models.entities import AssetRecord
from app.security.validators import safe_filename, sha256_file, validate_attachment_file


class AssetService:
    """High-level transactional asset management service."""

    def __init__(self, db: DatabaseManager, paths: AppPaths) -> None:
        self.db = db
        self.paths = paths
        self.assets = AssetRepository(db)
        self.org = OrgRepository(db)
        self.settings = SettingsRepository(db)

    def create_asset(self, rec: AssetRecord, actor: str = "Local Operator") -> int:
        with self.db.transaction() as conn:
            new_id = self.assets.insert_asset_in_tx(conn, rec, actor=actor)
            if rec.assigned_employee_id:
                conn.execute(
                    """
                    INSERT INTO assignments (asset_id, employee_id, department_id, location_id, assigned_date, notes, is_active)
                    VALUES (?, ?, ?, ?, ?, 'Initial assignment on registration', 1)
                    """,
                    (new_id, rec.assigned_employee_id, rec.department_id, rec.location_id, date.today().isoformat()),
                )
        self.settings.log_audit("asset", str(new_id), "CREATE", {"asset_tag": rec.asset_tag}, actor=actor)
        return new_id

    def update_asset(self, rec: AssetRecord, actor: str = "Local Operator") -> None:
        self.assets.update_asset(rec, actor=actor)
        self.settings.log_audit("asset", str(rec.id or ""), "UPDATE", {"asset_tag": rec.asset_tag}, actor=actor)

    def delete_assets(self, asset_ids: list[int], actor: str = "Local Operator") -> int:
        cnt = self.assets.soft_delete_assets(asset_ids, actor=actor)
        self.settings.log_audit("asset", ",".join(map(str, asset_ids)), "DELETE", {"count": cnt}, actor=actor)
        return cnt

    def bulk_update_status(self, asset_ids: list[int], new_status: str, actor: str = "Local Operator") -> int:
        if not asset_ids:
            return 0
        with self.db.transaction() as conn:
            cnt = 0
            for aid in asset_ids:
                row = conn.execute("SELECT status FROM assets WHERE id = ? AND is_deleted = 0", (aid,)).fetchone()
                if not row:
                    continue
                old_st = str(row["status"])
                conn.execute(
                    "UPDATE assets SET status = ?, updated_at = datetime('now') WHERE id = ?",
                    (new_status, aid),
                )
                conn.execute(
                    "INSERT INTO asset_history (asset_id, event_type, summary, old_value, new_value, actor) VALUES (?, 'STATUS_CHANGE', ?, ?, ?, ?)",
                    (aid, f"Bulk status change: {old_st} -> {new_status}", old_st, new_status, actor),
                )
                cnt += 1
        self.settings.log_audit("asset", ",".join(map(str, asset_ids)), "BULK_STATUS", {"status": new_status, "count": cnt}, actor=actor)
        return cnt

    def assign_asset(
        self,
        asset_id: int,
        employee_id: int | None,
        department_id: int | None = None,
        location_id: int | None = None,
        assigned_date: str = "",
        notes: str = "",
        actor: str = "Local Operator",
    ) -> int:
        """Assign or transfer an asset while preserving all historical assignment rows."""
        assign_dt = assigned_date.strip() or date.today().isoformat()
        with self.db.transaction() as conn:
            asset = conn.execute("SELECT * FROM assets WHERE id = ? AND is_deleted = 0", (asset_id,)).fetchone()
            if not asset:
                raise ValueError("Asset not found.")

            if employee_id and department_id is None:
                emp = conn.execute("SELECT department_id FROM employees WHERE id = ?", (employee_id,)).fetchone()
                if emp and emp["department_id"]:
                    department_id = int(emp["department_id"])

            prev_active = conn.execute(
                "SELECT * FROM assignments WHERE asset_id = ? AND is_active = 1 ORDER BY id DESC LIMIT 1",
                (asset_id,),
            ).fetchone()
            transfer_from_id = None
            event_type = "ASSIGNED"
            if prev_active:
                transfer_from_id = int(prev_active["id"])
                event_type = "TRANSFERRED"
                conn.execute(
                    """
                    UPDATE assignments
                    SET is_active = 0, returned_date = ?, return_condition = 'Transferred'
                    WHERE id = ?
                    """,
                    (assign_dt, transfer_from_id),
                )

            cur = conn.execute(
                """
                INSERT INTO assignments
                (asset_id, employee_id, department_id, location_id, assigned_date, transfer_from_assignment_id, notes, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (asset_id, employee_id, department_id, location_id, assign_dt, transfer_from_id, notes.strip()),
            )
            asg_id = int(cur.lastrowid)

            new_dept = department_id if department_id is not None else asset["department_id"]
            new_loc = location_id if location_id is not None else asset["location_id"]
            conn.execute(
                """
                UPDATE assets
                SET assigned_employee_id = ?, department_id = ?, location_id = ?, status = 'Assigned', updated_at = datetime('now')
                WHERE id = ?
                """,
                (employee_id, new_dept, new_loc, asset_id),
            )

            emp_name = ""
            if employee_id:
                er = conn.execute("SELECT full_name FROM employees WHERE id = ?", (employee_id,)).fetchone()
                emp_name = str(er["full_name"]) if er else str(employee_id)
            dept_name = ""
            if new_dept:
                dr = conn.execute("SELECT name FROM departments WHERE id = ?", (new_dept,)).fetchone()
                dept_name = str(dr["name"]) if dr else ""

            summary = f"{'Transferred' if transfer_from_id else 'Assigned'} to {emp_name or dept_name or 'Department'}"
            conn.execute(
                """
                INSERT INTO asset_history (asset_id, event_type, summary, old_value, new_value, actor, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    asset_id,
                    event_type,
                    summary,
                    str(asset["status"]),
                    "Assigned",
                    actor,
                    json.dumps({"employee_id": employee_id, "department_id": new_dept, "location_id": new_loc, "notes": notes}),
                ),
            )
        self.settings.log_audit("asset", str(asset_id), event_type, {"employee_id": employee_id, "department_id": department_id}, actor=actor)
        return asg_id

    def return_asset(
        self,
        asset_id: int,
        returned_date: str = "",
        return_condition: str = "Good",
        new_status: str = "Available",
        location_id: int | None = None,
        notes: str = "",
        actor: str = "Local Operator",
    ) -> None:
        """Close active assignment without deleting history and update asset availability."""
        ret_dt = returned_date.strip() or date.today().isoformat()
        with self.db.transaction() as conn:
            asset = conn.execute("SELECT * FROM assets WHERE id = ? AND is_deleted = 0", (asset_id,)).fetchone()
            if not asset:
                raise ValueError("Asset not found.")

            conn.execute(
                """
                UPDATE assignments
                SET is_active = 0, returned_date = ?, return_condition = ?, notes = CASE WHEN ? != '' THEN ? ELSE notes END
                WHERE asset_id = ? AND is_active = 1
                """,
                (ret_dt, return_condition.strip(), notes.strip(), notes.strip(), asset_id),
            )
            upd_loc = location_id if location_id is not None else asset["location_id"]
            conn.execute(
                """
                UPDATE assets
                SET assigned_employee_id = NULL, status = ?, location_id = ?, updated_at = datetime('now')
                WHERE id = ?
                """,
                (new_status, upd_loc, asset_id),
            )
            conn.execute(
                """
                INSERT INTO asset_history (asset_id, event_type, summary, old_value, new_value, actor, details_json)
                VALUES (?, 'RETURNED', ?, ?, ?, ?, ?)
                """,
                (
                    asset_id,
                    f"Returned ({return_condition})",
                    str(asset["status"]),
                    new_status,
                    actor,
                    json.dumps({"returned_date": ret_dt, "condition": return_condition, "notes": notes}),
                ),
            )
        self.settings.log_audit("asset", str(asset_id), "RETURN", {"new_status": new_status}, actor=actor)

    def change_location_or_department(
        self,
        asset_id: int,
        department_id: int | None,
        location_id: int | None,
        notes: str = "",
        actor: str = "Local Operator",
    ) -> None:
        with self.db.transaction() as conn:
            asset = conn.execute("SELECT department_id, location_id FROM assets WHERE id = ? AND is_deleted = 0", (asset_id,)).fetchone()
            if not asset:
                raise ValueError("Asset not found.")
            conn.execute(
                """
                UPDATE assets SET department_id = ?, location_id = ?, updated_at = datetime('now') WHERE id = ?
                """,
                (department_id, location_id, asset_id),
            )
            conn.execute(
                """
                INSERT INTO asset_history (asset_id, event_type, summary, old_value, new_value, actor, details_json)
                VALUES (?, 'LOCATION_DEPT_CHANGE', ?, ?, ?, ?, ?)
                """,
                (
                    asset_id,
                    "Updated department / physical location",
                    f"dept={asset['department_id']},loc={asset['location_id']}",
                    f"dept={department_id},loc={location_id}",
                    actor,
                    json.dumps({"notes": notes}),
                ),
            )

    def register_repair(
        self,
        asset_id: int,
        issue_description: str,
        reported_date: str = "",
        vendor_name: str = "",
        repair_cost: float | None = None,
        mark_under_repair: bool = True,
        actor: str = "Local Operator",
    ) -> int:
        if not issue_description.strip():
            raise ValueError("Issue description is required.")
        rep_dt = reported_date.strip() or date.today().isoformat()
        with self.db.transaction() as conn:
            asset = conn.execute("SELECT status FROM assets WHERE id = ? AND is_deleted = 0", (asset_id,)).fetchone()
            if not asset:
                raise ValueError("Asset not found.")
            cur = conn.execute(
                """
                INSERT INTO repairs (asset_id, reported_date, issue_description, vendor_name, repair_cost, repair_status)
                VALUES (?, ?, ?, ?, ?, 'Open')
                """,
                (asset_id, rep_dt, issue_description.strip(), vendor_name.strip(), repair_cost),
            )
            repair_id = int(cur.lastrowid)
            if mark_under_repair:
                conn.execute("UPDATE assets SET status = 'Under Repair', updated_at = datetime('now') WHERE id = ?", (asset_id,))
            conn.execute(
                """
                INSERT INTO asset_history (asset_id, event_type, summary, old_value, new_value, actor)
                VALUES (?, 'REPAIR_OPENED', ?, ?, ?, ?)
                """,
                (
                    asset_id,
                    f"Repair logged: {issue_description.strip()[:120]}",
                    str(asset["status"]),
                    "Under Repair" if mark_under_repair else str(asset["status"]),
                    actor,
                ),
            )
        self.settings.log_audit("repair", str(repair_id), "CREATE", {"asset_id": asset_id}, actor=actor)
        return repair_id

    def complete_repair(
        self,
        repair_id: int,
        resolution_notes: str,
        completed_date: str = "",
        repair_cost: float | None = None,
        restore_status: str = "Available",
        actor: str = "Local Operator",
    ) -> None:
        comp_dt = completed_date.strip() or date.today().isoformat()
        with self.db.transaction() as conn:
            rep = conn.execute("SELECT * FROM repairs WHERE id = ?", (repair_id,)).fetchone()
            if not rep:
                raise ValueError("Repair record not found.")
            asset_id = int(rep["asset_id"])
            cost = repair_cost if repair_cost is not None else rep["repair_cost"]
            conn.execute(
                """
                UPDATE repairs
                SET completed_date = ?, repair_cost = ?, repair_status = 'Completed',
                    resolution_notes = ?, updated_at = datetime('now')
                WHERE id = ?
                """,
                (comp_dt, cost, resolution_notes.strip(), repair_id),
            )
            conn.execute(
                "UPDATE assets SET status = ?, updated_at = datetime('now') WHERE id = ?",
                (restore_status, asset_id),
            )
            conn.execute(
                """
                INSERT INTO asset_history (asset_id, event_type, summary, old_value, new_value, actor)
                VALUES (?, 'REPAIR_COMPLETED', ?, 'Under Repair', ?, ?)
                """,
                (asset_id, f"Repair #{repair_id} completed: {resolution_notes.strip()[:120]}", restore_status, actor),
            )

    def attach_document(self, asset_id: int, source_file: Path, notes: str = "") -> int:
        validate_attachment_file(source_file)
        digest = sha256_file(source_file)
        clean_name = safe_filename(source_file.name)
        asset_doc_dir = self.paths.documents_dir / f"asset_{asset_id}"
        asset_doc_dir.mkdir(parents=True, exist_ok=True)
        dest = asset_doc_dir / f"{uuid.uuid4().hex[:8]}_{clean_name}"
        shutil.copy2(source_file, dest)
        mime, _ = mimetypes.guess_type(clean_name)
        rel_path = dest.relative_to(self.paths.root).as_posix()
        return self.assets.add_attachment(
            asset_id=asset_id,
            original_filename=source_file.name,
            stored_path=rel_path,
            mime_type=mime or "application/octet-stream",
            file_size=source_file.stat().st_size,
            sha256=digest,
            notes=notes.strip(),
        )
