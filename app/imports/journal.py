"""Transactional change journal recorder for reversible imports (Feature 13)."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass, field
from typing import Any

from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.org_repo import OrgRepository
from app.models.entities import AssetRecord


@dataclass
class JournalEntry:
    seq: int
    entity_type: str
    entity_id: int
    action_type: str  # 'CREATE' | 'UPDATE'
    changed_fields: list[str] = field(default_factory=list)
    before_state: dict[str, Any] = field(default_factory=dict)
    after_state: dict[str, Any] = field(default_factory=dict)


class ImportJournalRecorder:
    """Collect structured before/after DB mutations during a single import transaction."""

    def __init__(self) -> None:
        self._seq = 0
        self.entries: list[JournalEntry] = []

    def record_create(self, entity_type: str, entity_id: int, after_state: dict[str, Any]) -> None:
        self._seq += 1
        self.entries.append(
            JournalEntry(
                seq=self._seq,
                entity_type=entity_type,
                entity_id=entity_id,
                action_type="CREATE",
                changed_fields=sorted(after_state.keys()),
                before_state={},
                after_state=dict(after_state),
            )
        )

    def record_update(
        self,
        entity_type: str,
        entity_id: int,
        changed_fields: list[str],
        before_state: dict[str, Any],
        after_state: dict[str, Any],
    ) -> None:
        if not changed_fields:
            return
        self._seq += 1
        self.entries.append(
            JournalEntry(
                seq=self._seq,
                entity_type=entity_type,
                entity_id=entity_id,
                action_type="UPDATE",
                changed_fields=list(changed_fields),
                before_state=dict(before_state),
                after_state=dict(after_state),
            )
        )

    def tracked_get_or_create_department(
        self, conn: sqlite3.Connection, org_repo: OrgRepository, name: str
    ) -> int | None:
        clean = (name or "").strip()
        if not clean:
            return None
        row = conn.execute("SELECT id FROM departments WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if row:
            return int(row["id"])
        dept_id = org_repo.get_or_create_department(conn, clean)
        if dept_id is not None:
            self.record_create("department", dept_id, {"id": dept_id, "name": clean})
        return dept_id

    def tracked_get_or_create_location(
        self, conn: sqlite3.Connection, org_repo: OrgRepository, name: str
    ) -> int | None:
        clean = (name or "").strip()
        if not clean:
            return None
        row = conn.execute("SELECT id FROM locations WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if row:
            return int(row["id"])
        loc_id = org_repo.get_or_create_location(conn, clean)
        if loc_id is not None:
            self.record_create("location", loc_id, {"id": loc_id, "name": clean})
        return loc_id

    def tracked_get_or_create_supplier(
        self, conn: sqlite3.Connection, org_repo: OrgRepository, name: str
    ) -> int | None:
        clean = (name or "").strip()
        if not clean:
            return None
        row = conn.execute("SELECT id FROM suppliers WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if row:
            return int(row["id"])
        sup_id = org_repo.get_or_create_supplier(conn, clean)
        if sup_id is not None:
            self.record_create("supplier", sup_id, {"id": sup_id, "name": clean})
        return sup_id

    def tracked_get_or_create_subcategory(
        self,
        conn: sqlite3.Connection,
        subcats_cache: dict[tuple[int, str], int],
        cat_id: int,
        sub_name: str,
    ) -> int | None:
        clean = sub_name.strip()
        if not clean:
            return None
        key = (cat_id, clean.lower())
        sub_id = subcats_cache.get(key)
        if sub_id is not None:
            return sub_id
        cur = conn.execute(
            "INSERT INTO asset_subcategories (category_id, slug, name, active) VALUES (?, ?, ?, 1)",
            (cat_id, clean.lower().replace(" ", "_"), clean),
        )
        sub_id = int(cur.lastrowid)
        subcats_cache[key] = sub_id
        self.record_create(
            "asset_subcategory",
            sub_id,
            {"id": sub_id, "category_id": cat_id, "name": clean},
        )
        return sub_id

    def tracked_get_or_create_employee(
        self,
        conn: sqlite3.Connection,
        name: str,
        code: str,
        dept_id: int | None,
        desig: str,
    ) -> int | None:
        clean = (name or "").strip()
        if not clean:
            return None
        erow = None
        if code:
            erow = conn.execute(
                "SELECT id FROM employees WHERE employee_code = ? COLLATE NOCASE LIMIT 1", (code,)
            ).fetchone()
        if erow is None:
            erow = conn.execute(
                "SELECT id FROM employees WHERE full_name = ? COLLATE NOCASE LIMIT 1", (clean,)
            ).fetchone()
        if erow:
            return int(erow["id"])
        cur = conn.execute(
            "INSERT INTO employees (employee_code, full_name, department_id, designation) VALUES (?, ?, ?, ?)",
            (code, clean, dept_id, desig),
        )
        emp_id = int(cur.lastrowid)
        self.record_create(
            "employee",
            emp_id,
            {
                "id": emp_id,
                "employee_code": code,
                "full_name": clean,
                "department_id": dept_id,
                "designation": desig,
            },
        )
        return emp_id

    def tracked_insert_asset(
        self,
        conn: sqlite3.Connection,
        assets_repo: AssetRepository,
        rec: AssetRecord,
        actor: str,
    ) -> int:
        aid = assets_repo.insert_asset_in_tx(conn, rec, actor=actor)
        arow = dict(conn.execute("SELECT * FROM assets WHERE id = ?", (aid,)).fetchone())
        self.record_create("asset", aid, arow)

        # Record auto-inserted CREATED history & default remark (if created inside insert_asset_in_tx)
        for hrow in conn.execute("SELECT * FROM asset_history WHERE asset_id = ? ORDER BY id ASC", (aid,)).fetchall():
            hd = dict(hrow)
            self.record_create("asset_history", int(hd["id"]), hd)
        for rrow in conn.execute("SELECT * FROM asset_remarks WHERE asset_id = ? ORDER BY id ASC", (aid,)).fetchall():
            rd = dict(rrow)
            self.record_create("asset_remark", int(rd["id"]), rd)
        return aid

    def tracked_update_asset(
        self,
        conn: sqlite3.Connection,
        asset_id: int,
        updates: dict[str, Any],
    ) -> None:
        if not updates:
            return
        cols = list(updates.keys())
        select_cols = ", ".join([*cols, "updated_at"])
        cur_row = conn.execute(f"SELECT {select_cols} FROM assets WHERE id = ?", (asset_id,)).fetchone()
        if cur_row is None:
            return
        before: dict[str, Any] = {}
        after: dict[str, Any] = {}
        changed: list[str] = []
        for c in cols:
            old_v = cur_row[c]
            new_v = updates[c]
            if old_v != new_v:
                before[c] = old_v
                after[c] = new_v
                changed.append(c)
        if not changed:
            return
        before["updated_at"] = cur_row["updated_at"]
        set_sql = ", ".join(f"{k} = ?" for k in changed) + ", updated_at = datetime('now')"
        conn.execute(f"UPDATE assets SET {set_sql} WHERE id = ?", (*[after[k] for k in changed], asset_id))
        new_ts = conn.execute("SELECT updated_at FROM assets WHERE id = ?", (asset_id,)).fetchone()["updated_at"]
        after["updated_at"] = new_ts
        self.record_update("asset", asset_id, changed, before, after)

    def tracked_close_active_assignments(
        self,
        conn: sqlite3.Connection,
        asset_id: int,
        return_condition: str,
    ) -> None:
        rows = conn.execute(
            "SELECT id, is_active, returned_date, return_condition FROM assignments WHERE asset_id = ? AND is_active = 1",
            (asset_id,),
        ).fetchall()
        for r in rows:
            asg_id = int(r["id"])
            before = {
                "is_active": int(r["is_active"]),
                "returned_date": str(r["returned_date"] or ""),
                "return_condition": str(r["return_condition"] or ""),
            }
            conn.execute(
                "UPDATE assignments SET is_active = 0, returned_date = date('now'), return_condition = ? WHERE id = ?",
                (return_condition, asg_id),
            )
            upd = conn.execute(
                "SELECT is_active, returned_date, return_condition FROM assignments WHERE id = ?",
                (asg_id,),
            ).fetchone()
            after = {
                "is_active": int(upd["is_active"]),
                "returned_date": str(upd["returned_date"] or ""),
                "return_condition": str(upd["return_condition"] or ""),
            }
            self.record_update(
                "assignment",
                asg_id,
                ["is_active", "returned_date", "return_condition"],
                before,
                after,
            )

    def tracked_insert_assignment(
        self,
        conn: sqlite3.Connection,
        asset_id: int,
        employee_id: int | None,
        dept_id: int | None,
        loc_id: int | None,
        notes: str,
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO assignments (asset_id, employee_id, department_id, location_id, assigned_date, notes, is_active)
            VALUES (?, ?, ?, ?, date('now'), ?, 1)
            """,
            (asset_id, employee_id, dept_id, loc_id, notes),
        )
        asg_id = int(cur.lastrowid)
        row = dict(conn.execute("SELECT * FROM assignments WHERE id = ?", (asg_id,)).fetchone())
        self.record_create("assignment", asg_id, row)
        return asg_id

    def tracked_insert_history(
        self,
        conn: sqlite3.Connection,
        asset_id: int,
        event_type: str,
        summary: str,
        old_value: str,
        new_value: str,
        actor: str,
        details_json: str = "{}",
    ) -> int:
        cur = conn.execute(
            """
            INSERT INTO asset_history (asset_id, event_type, summary, old_value, new_value, actor, details_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (asset_id, event_type, summary, old_value, new_value, actor, details_json),
        )
        hid = int(cur.lastrowid)
        row = dict(conn.execute("SELECT * FROM asset_history WHERE id = ?", (hid,)).fetchone())
        self.record_create("asset_history", hid, row)
        return hid

    def tracked_add_remark(
        self,
        conn: sqlite3.Connection,
        assets_repo: AssetRepository,
        *,
        asset_id: int,
        note_text: str,
        note_color: str = "neutral",
        note_type: str = "remark",
        note_author: str = "",
        source_workbook: str = "",
        source_sheet: str = "",
        source_cell: str = "",
        source_row: int | None = None,
    ) -> None:
        clean = (note_text or "").strip()
        if not clean:
            return
        before_row = conn.execute(
            """
            SELECT * FROM asset_remarks
            WHERE asset_id = ? AND note_text = ? AND source_sheet = ?
            LIMIT 1
            """,
            (asset_id, clean, source_sheet),
        ).fetchone()
        before_dict = dict(before_row) if before_row else None

        assets_repo.add_asset_remark_in_tx(
            conn,
            asset_id=asset_id,
            note_text=clean,
            note_color=note_color,
            note_type=note_type,
            note_author=note_author,
            source_workbook=source_workbook,
            source_sheet=source_sheet,
            source_cell=source_cell,
            source_row=source_row,
        )

        after_row = conn.execute(
            """
            SELECT * FROM asset_remarks
            WHERE asset_id = ? AND note_text = ? AND source_sheet = ?
            LIMIT 1
            """,
            (asset_id, clean, source_sheet),
        ).fetchone()
        if after_row is None:
            return
        after_dict = dict(after_row)
        rid = int(after_dict["id"])
        if before_dict is None:
            self.record_create("asset_remark", rid, after_dict)
        else:
            changed = [
                k for k in ("source_cell", "note_color", "note_type", "note_author", "source_workbook", "source_row")
                if before_dict.get(k) != after_dict.get(k)
            ]
            if changed:
                self.record_update(
                    "asset_remark",
                    rid,
                    changed,
                    {k: before_dict.get(k) for k in changed},
                    {k: after_dict.get(k) for k in changed},
                )

    def flush(self, conn: sqlite3.Connection, batch_id: int) -> None:
        if not self.entries:
            return
        conn.executemany(
            """
            INSERT INTO import_change_journal (
                batch_id, seq, entity_type, entity_id, action_type,
                changed_fields_json, before_state_json, after_state_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    batch_id,
                    e.seq,
                    e.entity_type,
                    e.entity_id,
                    e.action_type,
                    json.dumps(e.changed_fields, default=str),
                    json.dumps(e.before_state, default=str),
                    json.dumps(e.after_state, default=str),
                )
                for e in self.entries
            ],
        )
