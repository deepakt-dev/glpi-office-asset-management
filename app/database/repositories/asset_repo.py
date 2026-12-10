"""Repository for assets, categories, subcategories, statuses, repairs, attachments, and history."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from app.database.connection import DatabaseManager
from app.models.entities import AssetRecord


class AssetRepository:
    """Data-access layer for inventory assets and related lifecycle records."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    # ---- Reference tables ----
    def list_categories(self, active_only: bool = True) -> list[dict[str, Any]]:
        where = "WHERE active = 1" if active_only else ""
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(f"SELECT * FROM asset_categories {where} ORDER BY sort_order, name").fetchall()]

    def get_category_by_slug(self, slug: str) -> dict[str, Any] | None:
        with self.db.read_conn() as conn:
            row = conn.execute("SELECT * FROM asset_categories WHERE slug = ?", (slug,)).fetchone()
            return dict(row) if row else None

    def add_category(self, name: str, has_subcategories: bool = False) -> int:
        clean = name.strip()
        if not clean:
            raise ValueError("Category name is required.")
        slug = "".join(ch if ch.isalnum() else "_" for ch in clean.lower()).strip("_") or "custom_cat"
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO asset_categories (slug, name, has_subcategories, is_system, sort_order, active) VALUES (?, ?, ?, 0, 200, 1)",
                (slug, clean, 1 if has_subcategories else 0),
            )
            return int(cur.lastrowid)

    def list_subcategories(self, category_id: int | None = None, category_slug: str | None = None, active_only: bool = True) -> list[dict[str, Any]]:
        where = ["1=1"]
        params: list[Any] = []
        if active_only:
            where.append("sc.active = 1")
        if category_id is not None:
            where.append("sc.category_id = ?")
            params.append(category_id)
        if category_slug:
            where.append("c.slug = ?")
            params.append(category_slug)
        sql = f"""
            SELECT sc.*, c.slug AS category_slug, c.name AS category_name
            FROM asset_subcategories sc
            JOIN asset_categories c ON c.id = sc.category_id
            WHERE {' AND '.join(where)}
            ORDER BY sc.id
        """
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def add_subcategory(self, category_id: int, name: str) -> int:
        clean = name.strip()
        if not clean:
            raise ValueError("Subcategory name is required.")
        slug = "".join(ch if ch.isalnum() else "_" for ch in clean.lower()).strip("_") or "subcat"
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO asset_subcategories (category_id, slug, name, active) VALUES (?, ?, ?, 1)",
                (category_id, slug, clean),
            )
            return int(cur.lastrowid)

    def list_statuses(self, active_only: bool = True) -> list[dict[str, Any]]:
        where = "WHERE active = 1" if active_only else ""
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(f"SELECT * FROM asset_statuses {where} ORDER BY id").fetchall()]

    def add_status(self, name: str, color_hex: str = "#64748b") -> int:
        clean = name.strip()
        if not clean:
            raise ValueError("Status name is required.")
        with self.db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO asset_statuses (name, color_hex, is_system, active) VALUES (?, ?, 0, 1)",
                (clean, color_hex),
            )
            return int(cur.lastrowid)

    def get_navigation_counts(self) -> dict[str, Any]:
        """
        Return all active parent categories, child subcategories, and live counts
        using a single aggregated SQLite query (zero per-label N+1 queries).
        """
        sql = """
            SELECT c.id AS cat_id, c.slug AS cat_slug, c.name AS cat_name, c.sort_order,
                   sc.id AS sub_id, sc.slug AS sub_slug, sc.name AS sub_name,
                   COUNT(a.id) AS sub_count
            FROM asset_categories c
            LEFT JOIN asset_subcategories sc ON sc.category_id = c.id AND sc.active = 1
            LEFT JOIN assets a
                   ON a.category_id = c.id
                  AND a.is_deleted = 0
                  AND (sc.id IS NOT NULL AND a.subcategory_id = sc.id)
            WHERE c.active = 1
            GROUP BY c.id, sc.id
            ORDER BY c.sort_order, c.id, sc.id
        """
        parent_totals_sql = """
            SELECT c.id AS cat_id, COUNT(a.id) AS total_count
            FROM asset_categories c
            LEFT JOIN assets a ON a.category_id = c.id AND a.is_deleted = 0
            WHERE c.active = 1
            GROUP BY c.id
        """
        with self.db.read_conn() as conn:
            rows = conn.execute(sql).fetchall()
            ptots = {int(r["cat_id"]): int(r["total_count"]) for r in conn.execute(parent_totals_sql).fetchall()}

        parents_by_id: dict[int, dict[str, Any]] = {}
        ordered_parents: list[dict[str, Any]] = []
        for r in rows:
            cid = int(r["cat_id"])
            if cid not in parents_by_id:
                p_obj = {
                    "id": cid,
                    "slug": str(r["cat_slug"]),
                    "name": str(r["cat_name"]),
                    "count": ptots.get(cid, 0),
                    "subcategories": [],
                }
                parents_by_id[cid] = p_obj
                ordered_parents.append(p_obj)
            if r["sub_id"] is not None:
                parents_by_id[cid]["subcategories"].append(
                    {
                        "id": int(r["sub_id"]),
                        "slug": str(r["sub_slug"]),
                        "name": str(r["sub_name"]),
                        "count": int(r["sub_count"]),
                    }
                )

        total_assets = sum(p["count"] for p in ordered_parents)
        return {"total_assets": total_assets, "categories": ordered_parents}

    def list_unmatched_assignments(self, status: str = "Unmatched") -> list[dict[str, Any]]:
        sql = "SELECT * FROM unmatched_assignments"
        params: list[Any] = []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY id DESC"
        with self.db.read_conn() as conn:
            try:
                return [dict(r) for r in conn.execute(sql, params).fetchall()]
            except sqlite3.OperationalError:
                return []

    def count_unmatched_assignments(self, status: str = "Unmatched") -> int:
        with self.db.read_conn() as conn:
            try:
                row = conn.execute(
                    "SELECT COUNT(*) AS c FROM unmatched_assignments WHERE status = ?",
                    (status,),
                ).fetchone()
                return int(row["c"]) if row else 0
            except sqlite3.OperationalError:
                return 0

    # ---- Asset Queries ----
    def list_assets(
        self,
        *,
        category_slug: str = "",
        category_slugs: list[str] | None = None,
        subcategory_id: int | None = None,
        subcategory_slug: str = "",
        status: str = "",
        department_id: int | None = None,
        location_id: int | None = None,
        assigned_employee_id: int | None = None,
        completeness_status: str = "",
        search: str = "",
        limit: int | None = None,
    ) -> list[dict[str, Any]]:
        where = ["a.is_deleted = 0"]
        params: list[Any] = []

        if category_slug:
            where.append("c.slug = ?")
            params.append(category_slug)
        elif category_slugs:
            placeholders = ",".join("?" for _ in category_slugs)
            where.append(f"c.slug IN ({placeholders})")
            params.extend(category_slugs)
        if subcategory_id:
            where.append("a.subcategory_id = ?")
            params.append(subcategory_id)
        elif subcategory_slug:
            where.append("sc.slug = ?")
            params.append(subcategory_slug)
        if status:
            where.append("a.status = ?")
            params.append(status)
        if department_id:
            where.append("a.department_id = ?")
            params.append(department_id)
        if location_id:
            where.append("a.location_id = ?")
            params.append(location_id)
        if assigned_employee_id:
            where.append("a.assigned_employee_id = ?")
            params.append(assigned_employee_id)
        if completeness_status:
            where.append("a.completeness_status = ?")
            params.append(completeness_status)
        if search.strip():
            q = f"%{search.strip()}%"
            where.append(
                "(a.asset_tag LIKE ? OR a.manufacturer LIKE ? OR a.model LIKE ? OR a.serial_number LIKE ? "
                "OR COALESCE(e.full_name,'') LIKE ? OR COALESCE(d.name,'') LIKE ? OR COALESCE(l.name,'') LIKE ? OR a.remarks LIKE ?)"
            )
            params.extend([q] * 8)

        limit_sql = f"LIMIT {int(limit)}" if limit else ""
        sql = f"""
            SELECT a.*,
                   c.slug AS category_slug, c.name AS category_name,
                   COALESCE(sc.name, '') AS subcategory_name,
                   COALESCE(d.name, '') AS department_name,
                   COALESCE(l.name, '') AS location_name,
                   COALESCE(e.full_name, '') AS employee_name,
                   COALESCE(e.employee_code, '') AS employee_code,
                   COALESCE(s.name, '') AS supplier_name
            FROM assets a
            JOIN asset_categories c ON c.id = a.category_id
            LEFT JOIN asset_subcategories sc ON sc.id = a.subcategory_id
            LEFT JOIN departments d ON d.id = a.department_id
            LEFT JOIN locations l ON l.id = a.location_id
            LEFT JOIN employees e ON e.id = a.assigned_employee_id
            LEFT JOIN suppliers s ON s.id = a.supplier_id
            WHERE {' AND '.join(where)}
            ORDER BY a.id DESC
            {limit_sql}
        """
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def get_asset(self, asset_id: int) -> dict[str, Any] | None:
        sql = """
            SELECT a.*,
                   c.slug AS category_slug, c.name AS category_name,
                   COALESCE(sc.name, '') AS subcategory_name,
                   COALESCE(d.name, '') AS department_name,
                   COALESCE(l.name, '') AS location_name,
                   COALESCE(e.full_name, '') AS employee_name,
                   COALESCE(e.employee_code, '') AS employee_code,
                   COALESCE(s.name, '') AS supplier_name
            FROM assets a
            JOIN asset_categories c ON c.id = a.category_id
            LEFT JOIN asset_subcategories sc ON sc.id = a.subcategory_id
            LEFT JOIN departments d ON d.id = a.department_id
            LEFT JOIN locations l ON l.id = a.location_id
            LEFT JOIN employees e ON e.id = a.assigned_employee_id
            LEFT JOIN suppliers s ON s.id = a.supplier_id
            WHERE a.id = ? AND a.is_deleted = 0
        """
        with self.db.read_conn() as conn:
            row = conn.execute(sql, (asset_id,)).fetchone()
            return dict(row) if row else None

    def get_existing_keys(self) -> tuple[set[str], set[str]]:
        """Return uppercase existing asset tags and non-empty serial numbers for duplicate detection."""
        with self.db.read_conn() as conn:
            rows = conn.execute("SELECT asset_tag, serial_number FROM assets WHERE is_deleted = 0").fetchall()
        tags = {str(r["asset_tag"]).strip().upper() for r in rows if r["asset_tag"]}
        serials = {str(r["serial_number"]).strip().upper() for r in rows if r["serial_number"] and str(r["serial_number"]).strip()}
        return tags, serials

    def generate_temp_asset_tag(self, conn: sqlite3.Connection | None = None) -> str:
        """Generate a unique internal temporary Asset ID when business tag is missing."""
        from datetime import date

        prefix = f"TMP-{date.today().strftime('%Y%m%d')}-"
        sql = "SELECT asset_tag FROM assets WHERE asset_tag LIKE ? ORDER BY id DESC LIMIT 1"
        if conn is not None:
            row = conn.execute(sql, (f"{prefix}%",)).fetchone()
        else:
            with self.db.read_conn() as c:
                row = c.execute(sql, (f"{prefix}%",)).fetchone()
        next_num = 1
        if row:
            tail = str(row["asset_tag"]).rsplit("-", 1)[-1]
            if tail.isdigit():
                next_num = int(tail) + 1
        while True:
            cand = f"{prefix}{next_num:04d}"
            exists = (
                conn.execute("SELECT 1 FROM assets WHERE asset_tag = ?", (cand,)).fetchone()
                if conn is not None
                else self.db.read_conn().__enter__().execute("SELECT 1 FROM assets WHERE asset_tag = ?", (cand,)).fetchone()
            )
            if not exists:
                return cand
            next_num += 1

    def insert_asset_in_tx(self, conn: sqlite3.Connection, rec: AssetRecord, actor: str = "Local Operator") -> int:
        """Insert a single AssetRecord using an already-open transaction."""
        from app.models.entities import compute_completeness_status

        tag = rec.asset_tag.strip()
        is_pending = bool(rec.is_tag_pending)
        if not tag:
            tag = self.generate_temp_asset_tag(conn)
            is_pending = True

        cat_row = conn.execute("SELECT slug FROM asset_categories WHERE id = ?", (rec.category_id,)).fetchone()
        cat_slug = str(cat_row["slug"]) if cat_row else ""
        comp = rec.completeness_status or "Complete"
        if comp in ("Complete", "Incomplete"):
            comp = compute_completeness_status(
                is_tag_pending=is_pending,
                asset_tag=tag,
                serial_number=rec.serial_number,
                manufacturer=rec.manufacturer,
                model=rec.model,
                category_slug=cat_slug,
                department_present=rec.department_id is not None,
            )

        cur = conn.execute(
            """
            INSERT INTO assets (
                asset_tag, category_id, subcategory_id, manufacturer, model, serial_number,
                status, department_id, location_id, assigned_employee_id, supplier_id,
                supply_order_no, purchase_date, install_date, purchase_value,
                warranty_start_date, warranty_expiry_date, warranty_type, specs_json,
                remarks, source_sheet, source_row, is_tag_pending, completeness_status
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                tag,
                rec.category_id,
                rec.subcategory_id,
                rec.manufacturer.strip(),
                rec.model.strip(),
                rec.serial_number.strip(),
                rec.status.strip() or "Available",
                rec.department_id,
                rec.location_id,
                rec.assigned_employee_id,
                rec.supplier_id,
                rec.supply_order_no.strip(),
                rec.purchase_date.strip(),
                rec.install_date.strip(),
                rec.purchase_value,
                rec.warranty_start_date.strip(),
                rec.warranty_expiry_date.strip(),
                rec.warranty_type.strip(),
                json.dumps(rec.specs or {}),
                rec.remarks.strip(),
                rec.source_sheet.strip(),
                rec.source_row,
                1 if is_pending else 0,
                comp,
            ),
        )
        new_id = int(cur.lastrowid)
        conn.execute(
            """
            INSERT INTO asset_history (asset_id, event_type, summary, new_value, actor, details_json)
            VALUES (?, 'CREATED', ?, ?, ?, ?)
            """,
            (
                new_id,
                f"Asset {tag} registered" + (" (pending tag)" if is_pending else ""),
                rec.status or "Available",
                actor,
                json.dumps({"source_sheet": rec.source_sheet, "completeness": comp}),
            ),
        )
        return new_id

    def update_asset(self, rec: AssetRecord, actor: str = "Local Operator") -> None:
        if not rec.id:
            raise ValueError("Asset record ID missing for update.")
        from app.models.entities import compute_completeness_status

        with self.db.transaction() as conn:
            prev = conn.execute("SELECT status, is_tag_pending FROM assets WHERE id = ?", (rec.id,)).fetchone()
            tag = rec.asset_tag.strip()
            is_pending = bool(rec.is_tag_pending)
            if not tag:
                tag = self.generate_temp_asset_tag(conn)
                is_pending = True
            elif not tag.upper().startswith("TMP-"):
                is_pending = False

            cat_row = conn.execute("SELECT slug FROM asset_categories WHERE id = ?", (rec.category_id,)).fetchone()
            cat_slug = str(cat_row["slug"]) if cat_row else ""
            comp = rec.completeness_status or "Complete"
            if comp in ("Complete", "Incomplete", "Needs Review"):
                comp = compute_completeness_status(
                    is_tag_pending=is_pending,
                    asset_tag=tag,
                    serial_number=rec.serial_number,
                    manufacturer=rec.manufacturer,
                    model=rec.model,
                    category_slug=cat_slug,
                    department_present=rec.department_id is not None,
                    needs_review=(cat_slug == "uncategorized"),
                )

            conn.execute(
                """
                UPDATE assets
                SET asset_tag = ?, category_id = ?, subcategory_id = ?, manufacturer = ?, model = ?,
                    serial_number = ?, status = ?, department_id = ?, location_id = ?,
                    assigned_employee_id = ?, supplier_id = ?, supply_order_no = ?,
                    purchase_date = ?, install_date = ?, purchase_value = ?,
                    warranty_start_date = ?, warranty_expiry_date = ?, warranty_type = ?,
                    specs_json = ?, remarks = ?, is_tag_pending = ?, completeness_status = ?,
                    updated_at = datetime('now')
                WHERE id = ?
                """,
                (
                    tag,
                    rec.category_id,
                    rec.subcategory_id,
                    rec.manufacturer.strip(),
                    rec.model.strip(),
                    rec.serial_number.strip(),
                    rec.status.strip() or "Available",
                    rec.department_id,
                    rec.location_id,
                    rec.assigned_employee_id,
                    rec.supplier_id,
                    rec.supply_order_no.strip(),
                    rec.purchase_date.strip(),
                    rec.install_date.strip(),
                    rec.purchase_value,
                    rec.warranty_start_date.strip(),
                    rec.warranty_expiry_date.strip(),
                    rec.warranty_type.strip(),
                    json.dumps(rec.specs or {}),
                    rec.remarks.strip(),
                    1 if is_pending else 0,
                    comp,
                    rec.id,
                ),
            )
            old_status = str(prev["status"]) if prev else ""
            conn.execute(
                """
                INSERT INTO asset_history (asset_id, event_type, summary, old_value, new_value, actor)
                VALUES (?, 'UPDATED', ?, ?, ?, ?)
                """,
                (rec.id, f"Asset {tag} updated", old_status, rec.status, actor),
            )

    def soft_delete_assets(self, asset_ids: list[int], actor: str = "Local Operator") -> int:
        if not asset_ids:
            return 0
        with self.db.transaction() as conn:
            count = 0
            for aid in asset_ids:
                cur = conn.execute("UPDATE assets SET is_deleted = 1, updated_at = datetime('now') WHERE id = ? AND is_deleted = 0", (aid,))
                if cur.rowcount > 0:
                    count += 1
                    conn.execute(
                        "INSERT INTO asset_history (asset_id, event_type, summary, actor) VALUES (?, 'DELETED', 'Asset removed by operator', ?)",
                        (aid, actor),
                    )
            return count

    # ---- History, Assignments, Repairs, Attachments ----
    def get_asset_history(self, asset_id: int) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [
                dict(r)
                for r in conn.execute(
                    "SELECT * FROM asset_history WHERE asset_id = ? ORDER BY id DESC",
                    (asset_id,),
                ).fetchall()
            ]

    def get_asset_assignments(self, asset_id: int) -> list[dict[str, Any]]:
        sql = """
            SELECT asg.*, COALESCE(e.full_name, '') AS employee_name,
                   COALESCE(d.name, '') AS department_name,
                   COALESCE(l.name, '') AS location_name
            FROM assignments asg
            LEFT JOIN employees e ON e.id = asg.employee_id
            LEFT JOIN departments d ON d.id = asg.department_id
            LEFT JOIN locations l ON l.id = asg.location_id
            WHERE asg.asset_id = ?
            ORDER BY asg.id DESC
        """
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(sql, (asset_id,)).fetchall()]

    def get_asset_repairs(self, asset_id: int) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [
                dict(r)
                for r in conn.execute("SELECT * FROM repairs WHERE asset_id = ? ORDER BY id DESC", (asset_id,)).fetchall()
            ]

    def list_all_repairs(self) -> list[dict[str, Any]]:
        sql = """
            SELECT r.*, a.asset_tag, c.name AS category_name, a.manufacturer, a.model
            FROM repairs r
            JOIN assets a ON a.id = r.asset_id
            JOIN asset_categories c ON c.id = a.category_id
            WHERE a.is_deleted = 0
            ORDER BY r.id DESC
        """
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def list_all_assignments(self) -> list[dict[str, Any]]:
        sql = """
            SELECT asg.*, a.asset_tag, c.name AS category_name,
                   COALESCE(e.full_name, '') AS employee_name,
                   COALESCE(d.name, '') AS department_name,
                   COALESCE(l.name, '') AS location_name
            FROM assignments asg
            JOIN assets a ON a.id = asg.asset_id
            JOIN asset_categories c ON c.id = a.category_id
            LEFT JOIN employees e ON e.id = asg.employee_id
            LEFT JOIN departments d ON d.id = asg.department_id
            LEFT JOIN locations l ON l.id = asg.location_id
            WHERE a.is_deleted = 0
            ORDER BY asg.id DESC
        """
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(sql).fetchall()]

    def list_attachments(self, asset_id: int) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [
                dict(r)
                for r in conn.execute("SELECT * FROM attachments WHERE asset_id = ? ORDER BY id DESC", (asset_id,)).fetchall()
            ]

    def add_attachment(
        self,
        asset_id: int,
        original_filename: str,
        stored_path: str,
        mime_type: str,
        file_size: int,
        sha256: str,
        notes: str = "",
    ) -> int:
        with self.db.transaction() as conn:
            cur = conn.execute(
                """
                INSERT INTO attachments (asset_id, original_filename, stored_path, mime_type, file_size, sha256, notes)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (asset_id, original_filename, stored_path, mime_type, file_size, sha256, notes),
            )
            conn.execute(
                "INSERT INTO asset_history (asset_id, event_type, summary, new_value) VALUES (?, 'ATTACHMENT', ?, ?)",
                (asset_id, f"Attached document {original_filename}", original_filename),
            )
            return int(cur.lastrowid)

    def generate_next_asset_tag(self, prefix: str = "AST") -> str:
        clean_prefix = (prefix or "AST").strip().upper().rstrip("-")
        with self.db.read_conn() as conn:
            rows = conn.execute(
                "SELECT asset_tag FROM assets WHERE asset_tag LIKE ?",
                (f"{clean_prefix}-%",),
            ).fetchall()
        max_num = 0
        for r in rows:
            tail = str(r["asset_tag"]).rsplit("-", 1)[-1]
            if tail.isdigit():
                max_num = max(max_num, int(tail))
        return f"{clean_prefix}-{max_num + 1:04d}"
