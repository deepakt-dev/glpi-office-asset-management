"""Safe Undo Import analysis, conflict detection, preview, and transactional reversal (Feature 13)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from app.core.paths import AppPaths
from app.database.connection import DatabaseManager
from app.database.repositories.import_repo import ImportRepository
from app.database.repositories.settings_repo import SettingsRepository
from app.models.entities import compute_completeness_status
from app.services.backup_service import BackupService


@dataclass
class UndoConflict:
    entity_type: str
    entity_id: int
    label: str
    field: str
    reason: str
    expected_value: str = ""
    actual_value: str = ""


@dataclass
class UndoPlan:
    batch: dict[str, Any]
    eligible: bool
    ineligible_reason: str = ""
    safe_entries: list[dict[str, Any]] = field(default_factory=list)
    conflicts: list[UndoConflict] = field(default_factory=list)
    conflicted_keys: set[tuple[str, int]] = field(default_factory=set)

    # Preview summary counts
    assets_to_remove: int = 0
    assets_to_restore: int = 0
    employees_to_remove: int = 0
    employees_to_restore: int = 0
    assignments_to_restore: int = 0
    remarks_to_restore: int = 0
    other_to_restore: int = 0

    @property
    def safe_count(self) -> int:
        return (
            self.assets_to_remove
            + self.assets_to_restore
            + self.employees_to_remove
            + self.employees_to_restore
            + self.assignments_to_restore
            + self.remarks_to_restore
            + self.other_to_restore
        )

    @property
    def conflict_count(self) -> int:
        return len(self.conflicts)

    @property
    def can_full_undo(self) -> bool:
        return self.eligible and self.conflict_count == 0 and len(self.safe_entries) > 0

    @property
    def can_selective_undo(self) -> bool:
        return self.eligible and self.conflict_count > 0 and len(self.safe_entries) > 0


def _table_for_entity(entity_type: str) -> str:
    return {
        "asset": "assets",
        "employee": "employees",
        "assignment": "assignments",
        "asset_remark": "asset_remarks",
        "asset_history": "asset_history",
        "unmatched_assignment": "unmatched_assignments",
        "department": "departments",
        "location": "locations",
        "supplier": "suppliers",
        "asset_subcategory": "asset_subcategories",
    }[entity_type]


class ImportUndoService:
    """Analyse and safely reverse committed import batches using import_change_journal."""

    def __init__(self, db: DatabaseManager, paths: AppPaths) -> None:
        self.db = db
        self.paths = paths
        self.imports = ImportRepository(db)
        self.settings = SettingsRepository(db)

    def analyse_undo(
        self,
        batch_id: int,
        *,
        ignored_later_batch_ids: set[int] | None = None,
        sim_cache: dict[tuple[str, int], dict[str, Any] | None] | None = None,
        ignored_created_children: dict[str, set[int]] | None = None,
    ) -> UndoPlan:
        batch = self.imports.get_batch(batch_id)
        if batch is None:
            raise ValueError(f"Import batch #{batch_id} not found.")

        status = str(batch.get("status") or "")
        if status == "Undone":
            return UndoPlan(batch=batch, eligible=False, ineligible_reason="This import batch has already been undone.")
        if status == "Partially Undone":
            return UndoPlan(
                batch=batch,
                eligible=False,
                ineligible_reason="This import batch was already partially undone (see Undo Report).",
            )
        if status in ("Pending", "Failed", "Rejected", "Undo In Progress"):
            return UndoPlan(
                batch=batch,
                eligible=False,
                ineligible_reason=f"Cannot undo an import with status '{status}'.",
            )

        with self.db.read_conn() as conn:
            raw_journal = [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM import_change_journal WHERE batch_id = ? ORDER BY seq DESC, id DESC",
                    (batch_id,),
                ).fetchall()
            ]
            if not raw_journal:
                return UndoPlan(
                    batch=batch,
                    eligible=False,
                    ineligible_reason=(
                        "No change journal exists for this batch (zero database writes, or legacy batch created "
                        "before Change Journal tracking)."
                    ),
                )

            # Parse JSON payloads once
            journal: list[dict[str, Any]] = []
            batch_created_ids: dict[str, set[int]] = {}
            for r in raw_journal:
                entry = {
                    "id": int(r["id"]),
                    "seq": int(r["seq"]),
                    "entity_type": str(r["entity_type"]),
                    "entity_id": int(r["entity_id"]),
                    "action_type": str(r["action_type"]),
                    "changed_fields": json.loads(r["changed_fields_json"] or "[]"),
                    "before_state": json.loads(r["before_state_json"] or "{}"),
                    "after_state": json.loads(r["after_state_json"] or "{}"),
                }
                journal.append(entry)
                if entry["action_type"] == "CREATE":
                    batch_created_ids.setdefault(entry["entity_type"], set()).add(entry["entity_id"])

            # Find subsequent active batches & which entities they actively touched (excluding already-undone entries)
            later_batches = {
                int(b["id"]): dict(b)
                for b in conn.execute(
                    """
                    SELECT id, original_filename, status, undo_report_json
                    FROM import_batches
                    WHERE id > ? AND status NOT IN ('Undone', 'Failed', 'Rejected', 'Pending')
                    """,
                    (batch_id,),
                ).fetchall()
                if int(b["id"]) not in (ignored_later_batch_ids or set())
            }
            later_touch: dict[tuple[str, int], tuple[int, str]] = {}
            if later_batches:
                placeholders = ",".join("?" for _ in later_batches)
                later_rows = conn.execute(
                    f"SELECT batch_id, seq, entity_type, entity_id FROM import_change_journal WHERE batch_id IN ({placeholders})",
                    list(later_batches.keys()),
                ).fetchall()
                rev_by_later: dict[int, set[int]] = {}
                for lbid, lb in later_batches.items():
                    if lb["status"] == "Partially Undone":
                        try:
                            rep = json.loads(lb.get("undo_report_json") or "{}")
                            rev_by_later[lbid] = {int(s) for s in rep.get("reversed_seqs", [])}
                        except Exception:
                            rev_by_later[lbid] = set()
                for lr in later_rows:
                    lbid = int(lr["batch_id"])
                    if int(lr["seq"]) in rev_by_later.get(lbid, set()):
                        continue
                    key = (str(lr["entity_type"]), int(lr["entity_id"]))
                    later_touch.setdefault(key, (lbid, str(later_batches[lbid]["original_filename"])))

            # Load current live rows (or shared multi-undo simulation state) for referenced entities
            sim: dict[tuple[str, int], dict[str, Any] | None] = sim_cache if sim_cache is not None else {}
            for e in journal:
                key = (e["entity_type"], e["entity_id"])
                if key not in sim:
                    tbl = _table_for_entity(e["entity_type"])
                    row = conn.execute(f"SELECT * FROM {tbl} WHERE id = ?", (e["entity_id"],)).fetchone()
                    sim[key] = dict(row) if row else None
            ext_ign_asg = (ignored_created_children or {}).get("assignment", set())
            ext_ign_rem = (ignored_created_children or {}).get("asset_remark", set())

            conflicts: list[UndoConflict] = []
            conflicted_units: set[tuple[str, int]] = set()
            planned_asset_deletions: set[int] = set()
            planned_asg_deletions: set[int] = set()

            # Pre-register any asset deletions vs conflict checks in reverse-seq order
            for e in journal:
                et = e["entity_type"]
                eid = e["entity_id"]
                act = e["action_type"]
                cur = sim.get((et, eid))

                if (et, eid) in later_touch:
                    lbid, lfname = later_touch[(et, eid)]
                    lbl = self._entity_label(et, eid, cur, e["after_state"])
                    conflicts.append(UndoConflict(
                        et, eid, lbl, "*",
                        f"Subsequent import batch #{lbid} ({lfname}) modified or depends on this record.",
                    ))
                    conflicted_units.add((et, eid))
                    if et == "asset":
                        self._mark_asset_unit_conflict(journal, eid, conflicted_units)
                    continue

                if cur is None:
                    lbl = self._entity_label(et, eid, None, e["after_state"])
                    conflicts.append(UndoConflict(
                        et, eid, lbl, "*",
                        "Record no longer exists in the database.",
                    ))
                    conflicted_units.add((et, eid))
                    continue

                if et == "asset":
                    tag_lbl = f"Asset {cur.get('asset_tag') or eid}"
                    if act == "UPDATE":
                        # Field-level comparison against what this batch wrote
                        field_conflict = False
                        for f in e["changed_fields"]:
                            exp = e["after_state"].get(f)
                            actual = cur.get(f)
                            if actual != exp:
                                conflicts.append(UndoConflict(
                                    "asset", eid, tag_lbl, f,
                                    f"Field '{f}' was modified after this import.",
                                    expected_value=str(exp),
                                    actual_value=str(actual),
                                ))
                                field_conflict = True
                        if field_conflict:
                            conflicted_units.add(("asset", eid))
                            self._mark_asset_unit_conflict(journal, eid, conflicted_units)
                        else:
                            for f in e["changed_fields"]:
                                cur[f] = e["before_state"].get(f)
                            if "updated_at" in e["before_state"]:
                                cur["updated_at"] = e["before_state"]["updated_at"]

                    elif act == "CREATE":
                        if int(cur.get("is_deleted") or 0) == 1:
                            conflicts.append(UndoConflict(
                                "asset", eid, tag_lbl, "is_deleted",
                                "Asset was deleted manually after import.",
                            ))
                            conflicted_units.add(("asset", eid))
                            self._mark_asset_unit_conflict(journal, eid, conflicted_units)
                            continue
                        after = e["after_state"]
                        compare_cols = (
                            "asset_tag", "category_id", "subcategory_id", "manufacturer", "model",
                            "serial_number", "status", "department_id", "location_id",
                            "assigned_employee_id", "remarks", "specs_json", "remark_color",
                        )
                        edited_fields = [c for c in compare_cols if cur.get(c) != after.get(c)]
                        if edited_fields:
                            for ef in edited_fields:
                                conflicts.append(UndoConflict(
                                    "asset", eid, tag_lbl, ef,
                                    f"Asset field '{ef}' was modified manually after import.",
                                    expected_value=str(after.get(ef)),
                                    actual_value=str(cur.get(ef)),
                                ))
                            conflicted_units.add(("asset", eid))
                            self._mark_asset_unit_conflict(journal, eid, conflicted_units)
                            continue

                        # Check post-import child dependencies created outside this batch
                        ext_asg = conn.execute(
                            "SELECT id FROM assignments WHERE asset_id = ?", (eid,)
                        ).fetchall()
                        for r in ext_asg:
                            if int(r["id"]) not in batch_created_ids.get("assignment", set()) and int(r["id"]) not in ext_ign_asg:
                                conflicts.append(UndoConflict(
                                    "asset", eid, tag_lbl, "assignments",
                                    "Asset has manual or subsequent assignment records.",
                                ))
                                conflicted_units.add(("asset", eid))
                                self._mark_asset_unit_conflict(journal, eid, conflicted_units)
                                break
                        if ("asset", eid) in conflicted_units:
                            continue

                        ext_rep = conn.execute("SELECT COUNT(*) FROM repairs WHERE asset_id = ?", (eid,)).fetchone()[0]
                        ext_att = conn.execute("SELECT COUNT(*) FROM attachments WHERE asset_id = ?", (eid,)).fetchone()[0]
                        if ext_rep > 0 or ext_att > 0:
                            conflicts.append(UndoConflict(
                                "asset", eid, tag_lbl, "dependencies",
                                "Asset has repair or document attachment records added after import.",
                            ))
                            conflicted_units.add(("asset", eid))
                            self._mark_asset_unit_conflict(journal, eid, conflicted_units)
                            continue

                        ext_rems = [
                            int(r["id"])
                            for r in conn.execute("SELECT id FROM asset_remarks WHERE asset_id = ?", (eid,)).fetchall()
                            if int(r["id"]) not in batch_created_ids.get("asset_remark", set())
                            and int(r["id"]) not in ext_ign_rem
                        ]
                        if ext_rems:
                            conflicts.append(UndoConflict(
                                "asset", eid, tag_lbl, "remarks",
                                "Asset has notes or remarks added manually after import.",
                            ))
                            conflicted_units.add(("asset", eid))
                            self._mark_asset_unit_conflict(journal, eid, conflicted_units)
                            continue

                        planned_asset_deletions.add(eid)

                elif et == "assignment":
                    aid_fk = int(cur.get("asset_id") or e["after_state"].get("asset_id") or 0)
                    lbl = f"Assignment #{eid}"
                    if ("asset", aid_fk) in conflicted_units:
                        conflicted_units.add(("assignment", eid))
                        continue
                    if act == "CREATE":
                        exp_act = int(e["after_state"].get("is_active", 1))
                        if int(cur.get("is_active", 0)) != exp_act:
                            conflicts.append(UndoConflict(
                                "assignment", eid, lbl, "is_active",
                                "Assignment status changed manually after import (e.g. returned or reassigned).",
                                expected_value=str(exp_act),
                                actual_value=str(cur.get("is_active")),
                            ))
                            conflicted_units.add(("assignment", eid))
                            self._mark_asset_unit_conflict(journal, aid_fk, conflicted_units)
                        else:
                            planned_asg_deletions.add(eid)
                    elif act == "UPDATE":
                        for f in e["changed_fields"]:
                            if cur.get(f) != e["after_state"].get(f):
                                conflicts.append(UndoConflict(
                                    "assignment", eid, lbl, f,
                                    f"Previous assignment field '{f}' changed after import.",
                                ))
                                conflicted_units.add(("assignment", eid))
                                self._mark_asset_unit_conflict(journal, aid_fk, conflicted_units)
                                break
                        else:
                            for f in e["changed_fields"]:
                                cur[f] = e["before_state"].get(f)

                elif et == "asset_remark":
                    aid_fk = int(cur.get("asset_id") or e["after_state"].get("asset_id") or 0)
                    if ("asset", aid_fk) in conflicted_units:
                        conflicted_units.add(("asset_remark", eid))
                        continue
                    if act == "UPDATE":
                        for f in e["changed_fields"]:
                            if cur.get(f) != e["after_state"].get(f):
                                conflicts.append(UndoConflict(
                                    "asset_remark", eid, f"Remark #{eid}", f,
                                    f"Remark metadata '{f}' modified after import.",
                                ))
                                conflicted_units.add(("asset_remark", eid))
                                self._mark_asset_unit_conflict(journal, aid_fk, conflicted_units)
                                break
                        else:
                            for f in e["changed_fields"]:
                                cur[f] = e["before_state"].get(f)

                elif et == "asset_history":
                    aid_fk = int(cur.get("asset_id") or e["after_state"].get("asset_id") or 0)
                    if ("asset", aid_fk) in conflicted_units:
                        conflicted_units.add(("asset_history", eid))

                elif et == "employee" and act == "CREATE":
                    emp_lbl = f"Employee {cur.get('full_name') or eid}"
                    after = e["after_state"]
                    if any(
                        str(cur.get(c) or "") != str(after.get(c) or "")
                        for c in ("employee_code", "full_name", "designation")
                    ) or cur.get("department_id") != after.get("department_id"):
                        conflicts.append(UndoConflict(
                            "employee", eid, emp_lbl, "profile",
                            "Employee details were edited manually after import.",
                        ))
                        conflicted_units.add(("employee", eid))
                        continue

                    # Check if surviving assets or surviving assignments still reference this employee
                    rem_assets = []
                    ext_ign_asset = (ignored_created_children or {}).get("asset", set())
                    for r in conn.execute(
                        "SELECT id, assigned_employee_id FROM assets WHERE assigned_employee_id = ? AND is_deleted = 0",
                        (eid,),
                    ).fetchall():
                        aid_r = int(r["id"])
                        if aid_r in planned_asset_deletions or aid_r in ext_ign_asset:
                            continue
                        sim_a = sim.get(("asset", aid_r))
                        eff_emp = sim_a.get("assigned_employee_id") if sim_a is not None else r["assigned_employee_id"]
                        if eff_emp == eid:
                            rem_assets.append(aid_r)
                    rem_asg = [
                        int(r["id"])
                        for r in conn.execute(
                            "SELECT id FROM assignments WHERE employee_id = ?", (eid,)
                        ).fetchall()
                        if int(r["id"]) not in planned_asg_deletions and int(r["id"]) not in ext_ign_asg
                    ]
                    if rem_assets or rem_asg:
                        conflicts.append(UndoConflict(
                            "employee", eid, emp_lbl, "assignments",
                            "Employee is referenced by other active or historical assets/assignments.",
                        ))
                        conflicted_units.add(("employee", eid))

            # Build safe entry list (respecting any unit conflicts propagated during reverse scan)
            safe_entries: list[dict[str, Any]] = []
            plan = UndoPlan(batch=batch, eligible=True, conflicts=conflicts, conflicted_keys=conflicted_units)
            for e in journal:
                et, eid = e["entity_type"], e["entity_id"]
                if (et, eid) in conflicted_units:
                    continue
                if et in ("asset_remark", "assignment", "asset_history"):
                    aid_fk = int((sim.get((et, eid)) or e["after_state"]).get("asset_id") or 0)
                    if ("asset", aid_fk) in conflicted_units:
                        continue
                # Shared org lookup entities: only include in safe removal when no remaining reference exists
                if et in ("department", "location", "supplier", "asset_subcategory") and e["action_type"] == "CREATE":
                    if not self._is_lookup_unused(
                        conn, et, eid, planned_asset_deletions, batch_created_ids, conflicted_units, sim=sim
                    ):
                        continue

                safe_entries.append(e)
                if et == "asset":
                    if e["action_type"] == "CREATE":
                        plan.assets_to_remove += 1
                    else:
                        plan.assets_to_restore += 1
                elif et == "employee":
                    if e["action_type"] == "CREATE":
                        plan.employees_to_remove += 1
                    else:
                        plan.employees_to_restore += 1
                elif et == "assignment":
                    plan.assignments_to_restore += 1
                elif et == "asset_remark":
                    plan.remarks_to_restore += 1
                elif et != "asset_history":
                    plan.other_to_restore += 1

            plan.safe_entries = safe_entries
            if not safe_entries and not conflicts:
                plan.eligible = False
                plan.ineligible_reason = "No reversible records remain for this import batch."
            return plan

    @staticmethod
    def _entity_label(et: str, eid: int, cur: dict[str, Any] | None, after: dict[str, Any]) -> str:
        src = cur or after or {}
        if et == "asset":
            return f"Asset {src.get('asset_tag') or eid}"
        if et == "employee":
            return f"Employee {src.get('full_name') or eid}"
        return f"{et} #{eid}"

    @staticmethod
    def _mark_asset_unit_conflict(
        journal: list[dict[str, Any]], asset_id: int, conflicted_units: set[tuple[str, int]]
    ) -> None:
        if asset_id <= 0:
            return
        conflicted_units.add(("asset", asset_id))
        for je in journal:
            if je["entity_type"] in ("assignment", "asset_remark", "asset_history"):
                fk = int((je["after_state"] or {}).get("asset_id") or 0)
                if fk == asset_id:
                    conflicted_units.add((je["entity_type"], je["entity_id"]))

    @staticmethod
    def _is_lookup_unused(
        conn: sqlite3.Connection,
        et: str,
        eid: int,
        planned_asset_deletions: set[int],
        batch_created_ids: dict[str, set[int]],
        conflicted_units: set[tuple[str, int]],
        sim: dict[tuple[str, int], dict[str, Any] | None] | None = None,
    ) -> bool:
        removable_emps = batch_created_ids.get("employee", set()) - {
            id_ for t, id_ in conflicted_units if t == "employee"
        }
        sim_map = sim or {}

        def _count_asset_refs(col: str) -> int:
            cnt = 0
            for r in conn.execute(f"SELECT id, {col} FROM assets WHERE {col} = ? AND is_deleted = 0", (eid,)).fetchall():
                aid_r = int(r["id"])
                if aid_r in planned_asset_deletions:
                    continue
                sa = sim_map.get(("asset", aid_r))
                eff_v = sa.get(col) if sa is not None else r[col]
                if eff_v == eid:
                    cnt += 1
            return cnt

        if et == "department":
            e_refs = [
                int(r["id"]) for r in conn.execute("SELECT id FROM employees WHERE department_id = ?", (eid,)).fetchall()
                if int(r["id"]) not in removable_emps
            ]
            return _count_asset_refs("department_id") == 0 and len(e_refs) == 0
        if et == "location":
            return _count_asset_refs("location_id") == 0
        if et == "supplier":
            return _count_asset_refs("supplier_id") == 0
        if et == "asset_subcategory":
            return _count_asset_refs("subcategory_id") == 0
        return True

    def execute_undo(
        self,
        batch_id: int,
        *,
        allow_selective: bool = False,
        create_auto_backup: bool = True,
        _safety_backup_override: dict[str, Any] | None = None,
        _simulate_failure: bool = False,
    ) -> dict[str, Any]:
        """
        Safely reverse an import batch:
        1. Create and verify SQLite backup.
        2. Run reversals inside a single transaction in reverse seq order.
        3. Verify PRAGMA foreign_key_check and PRAGMA integrity_check.
        4. Update import_batches status & audit_log while preserving batch history & journal.
        """
        plan = self.analyse_undo(batch_id)
        if not plan.eligible:
            raise ValueError(plan.ineligible_reason)
        if plan.conflict_count > 0 and not allow_selective:
            with self.db.transaction() as conn:
                conn.execute(
                    "UPDATE import_batches SET status = 'Undo Blocked', undo_report_json = ? WHERE id = ?",
                    (
                        json.dumps({
                            "blocked_at": datetime.now().isoformat(),
                            "conflicts": [c.__dict__ for c in plan.conflicts],
                        }),
                        batch_id,
                    ),
                )
            raise ValueError(
                f"Undo blocked by {plan.conflict_count} conflict(s). Newer manual edits or later imports protect those records."
            )
        if not plan.safe_entries:
            raise ValueError("No safe reversible changes exist for this import batch.")

        # Part E.1 & E.2: Create verified SQLite backup BEFORE modifying database
        from app.services.backup_service import BackupError

        if create_auto_backup:
            try:
                backup_info = BackupService(self.db, self.paths).create_backup(
                    label=f"pre_undo_batch_{batch_id}",
                    apply_retention=True,
                    reason=f"Automatic pre-undo backup (Import Batch #{batch_id}: {plan.batch.get('original_filename', '')})",
                )
            except Exception as exc:
                if isinstance(exc, BackupError):
                    raise
                raise BackupError(
                    f"Undo Import aborted because its automatic safety backup could not be created/verified: {exc}"
                ) from exc
        else:
            backup_info = _safety_backup_override or {"path": "", "filename": "external_safety_backup"}

        # Ordered reversal priority: delete/revert children before parent assets/employees/lookups
        # Reversing in `seq DESC` already follows child->parent within an item, and grouping
        # lookups last guarantees zero FK issues if any cross-row shared reference was created.
        child_first_rank = {
            "asset_history": 1,
            "asset_remark": 2,
            "assignment": 3,
            "unmatched_assignment": 4,
            "asset": 5,
            "employee": 6,
            "asset_subcategory": 7,
            "supplier": 8,
            "location": 9,
            "department": 10,
        }
        ordered = sorted(
            plan.safe_entries,
            key=lambda e: (child_first_rank.get(e["entity_type"], 5), -int(e["seq"])),
        )

        reversed_seqs: list[int] = []
        restored_asset_ids: set[int] = set()
        counts = {
            "assets_removed": 0,
            "assets_restored": 0,
            "employees_removed": 0,
            "assignments_restored": 0,
            "remarks_restored": 0,
            "other_restored": 0,
        }

        with self.db.transaction() as conn:
            conn.execute("UPDATE import_batches SET status = 'Undo In Progress' WHERE id = ?", (batch_id,))

            for e in ordered:
                et = e["entity_type"]
                eid = int(e["entity_id"])
                act = e["action_type"]
                tbl = _table_for_entity(et)

                if act == "CREATE":
                    if et == "asset":
                        # Extra safety: only delete if no surviving children created outside this batch remain
                        conn.execute(f"DELETE FROM {tbl} WHERE id = ?", (eid,))
                        counts["assets_removed"] += 1
                    elif et == "employee":
                        ref_a = conn.execute(
                            "SELECT COUNT(*) FROM assets WHERE assigned_employee_id = ? AND is_deleted = 0", (eid,)
                        ).fetchone()[0]
                        ref_g = conn.execute("SELECT COUNT(*) FROM assignments WHERE employee_id = ?", (eid,)).fetchone()[0]
                        if ref_a == 0 and ref_g == 0:
                            conn.execute("DELETE FROM employees WHERE id = ?", (eid,))
                            counts["employees_removed"] += 1
                        else:
                            continue
                    elif et in ("department", "location", "supplier", "asset_subcategory"):
                        if self._is_lookup_unused(
                            conn, et, eid, set(), {}, set()
                        ):
                            conn.execute(f"DELETE FROM {tbl} WHERE id = ?", (eid,))
                            counts["other_restored"] += 1
                        else:
                            continue
                    elif et == "assignment":
                        conn.execute(f"DELETE FROM {tbl} WHERE id = ?", (eid,))
                        counts["assignments_restored"] += 1
                    elif et == "asset_remark":
                        conn.execute(f"DELETE FROM {tbl} WHERE id = ?", (eid,))
                        counts["remarks_restored"] += 1
                    elif et == "unmatched_assignment":
                        conn.execute(f"DELETE FROM {tbl} WHERE id = ?", (eid,))
                        counts["other_restored"] += 1
                    else:
                        conn.execute(f"DELETE FROM {tbl} WHERE id = ?", (eid,))

                elif act == "UPDATE":
                    before = e["before_state"]
                    fields = [f for f in e["changed_fields"] if f in before]
                    if fields:
                        set_parts = [f"{f} = ?" for f in fields]
                        vals = [before[f] for f in fields]
                        if et == "asset" and "updated_at" in before:
                            set_parts.append("updated_at = ?")
                            vals.append(before["updated_at"])
                        conn.execute(f"UPDATE {tbl} SET {', '.join(set_parts)} WHERE id = ?", (*vals, eid))
                        if et == "asset":
                            # Keep completeness_status consistent after field restoration
                            ar = conn.execute(
                                """
                                SELECT a.*, c.slug AS category_slug
                                FROM assets a JOIN asset_categories c ON c.id = a.category_id
                                WHERE a.id = ?
                                """,
                                (eid,),
                            ).fetchone()
                            if ar:
                                comp = compute_completeness_status(
                                    is_tag_pending=bool(ar["is_tag_pending"]),
                                    asset_tag=str(ar["asset_tag"] or ""),
                                    serial_number=str(ar["serial_number"] or ""),
                                    manufacturer=str(ar["manufacturer"] or ""),
                                    model=str(ar["model"] or ""),
                                    category_slug=str(ar["category_slug"] or ""),
                                    department_present=ar["department_id"] is not None,
                                    needs_review=(str(ar["category_slug"] or "") == "uncategorized"),
                                )
                                conn.execute("UPDATE assets SET completeness_status = ? WHERE id = ?", (comp, eid))
                            restored_asset_ids.add(eid)
                            counts["assets_restored"] = len(restored_asset_ids)
                        elif et == "assignment":
                            counts["assignments_restored"] += 1
                        elif et == "asset_remark":
                            counts["remarks_restored"] += 1

                reversed_seqs.append(int(e["seq"]))

            if _simulate_failure:
                raise RuntimeError("Simulated Undo failure for transaction rollback verification")

            fk_violations = conn.execute("PRAGMA foreign_key_check;").fetchall()
            if fk_violations:
                raise RuntimeError(f"Foreign key integrity check failed during Undo: {len(fk_violations)} violation(s)")

            integ = conn.execute("PRAGMA integrity_check;").fetchone()
            if not integ or str(integ[0]).lower() != "ok":
                raise RuntimeError(f"SQLite integrity check failed after Undo: {integ}")

            final_status = "Partially Undone" if (allow_selective and plan.conflict_count > 0) else "Undone"
            report = {
                "undone_at": datetime.now().isoformat(),
                "mode": "selective" if final_status == "Partially Undone" else "full",
                "backup_path": backup_info["path"],
                "counts": counts,
                "reversed_seqs": reversed_seqs,
                "skipped_conflicts": [c.__dict__ for c in plan.conflicts],
            }
            conn.execute(
                """
                UPDATE import_batches
                SET status = ?, undone_at = datetime('now'), undo_report_json = ?
                WHERE id = ?
                """,
                (final_status, json.dumps(report), batch_id),
            )

        self.settings.log_audit(
            "import_batch",
            str(batch_id),
            "PARTIAL_UNDO_IMPORT" if final_status == "Partially Undone" else "UNDO_IMPORT",
            {"counts": counts, "conflicts_skipped": len(plan.conflicts), "backup": backup_info["filename"]},
        )
        return {
            "batch_id": batch_id,
            "status": final_status,
            "backup_path": backup_info["path"],
            "counts": counts,
            "conflicts": plan.conflicts,
        }
