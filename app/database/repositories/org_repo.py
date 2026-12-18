"""Repository for departments, locations, employees, and suppliers."""

from __future__ import annotations

import sqlite3
from typing import Any

from app.database.connection import DatabaseManager


class OrgRepository:
    """CRUD and lookup queries for organisational entities."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    # ---- Departments ----
    def list_departments(self, search: str = "", include_inactive: bool = True) -> list[dict[str, Any]]:
        where = ["1=1"]
        params: list[Any] = []
        if not include_inactive:
            where.append("d.active = 1")
        if search.strip():
            where.append("(d.name LIKE ? OR d.code LIKE ?)")
            q = f"%{search.strip()}%"
            params.extend([q, q])
        sql = f"""
            SELECT d.*,
                   (SELECT COUNT(*) FROM employees e WHERE e.department_id = d.id) AS employee_count,
                   (SELECT COUNT(*) FROM assets a WHERE a.department_id = d.id AND a.is_deleted = 0) AS asset_count
            FROM departments d
            WHERE {' AND '.join(where)}
            ORDER BY d.name COLLATE NOCASE
        """
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def upsert_department(self, name: str, code: str = "", description: str = "", dept_id: int | None = None, active: int = 1) -> int:
        clean = name.strip()
        if not clean:
            raise ValueError("Department name is required.")
        with self.db.transaction() as conn:
            if dept_id:
                conn.execute(
                    """
                    UPDATE departments
                    SET name = ?, code = ?, description = ?, active = ?, updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (clean, code.strip(), description.strip(), active, dept_id),
                )
                return dept_id
            cur = conn.execute(
                "INSERT INTO departments (name, code, description, active) VALUES (?, ?, ?, ?)",
                (clean, code.strip(), description.strip(), active),
            )
            return int(cur.lastrowid)

    def delete_department(self, dept_id: int) -> None:
        """Delete a department only when it has no employees, active assets, or assignment history."""
        with self.db.transaction() as conn:
            row = conn.execute("SELECT id, name FROM departments WHERE id = ?", (dept_id,)).fetchone()
            if not row:
                raise ValueError("Department not found.")
            emp_cnt = int(conn.execute("SELECT COUNT(*) FROM employees WHERE department_id = ?", (dept_id,)).fetchone()[0])
            asset_cnt = int(conn.execute("SELECT COUNT(*) FROM assets WHERE department_id = ? AND is_deleted = 0", (dept_id,)).fetchone()[0])
            asg_cnt = int(conn.execute("SELECT COUNT(*) FROM assignments WHERE department_id = ?", (dept_id,)).fetchone()[0])
            if emp_cnt > 0 or asset_cnt > 0 or asg_cnt > 0:
                raise ValueError(
                    f"Cannot delete '{row['name']}' because it is linked to {emp_cnt} employee(s), "
                    f"{asset_cnt} active asset(s), and {asg_cnt} assignment record(s).\n\n"
                    "Reassign those records first or use 'Toggle Active / Inactive' instead."
                )
            conn.execute("UPDATE assets SET department_id = NULL WHERE department_id = ? AND is_deleted = 1", (dept_id,))
            conn.execute("DELETE FROM departments WHERE id = ?", (dept_id,))

    def get_or_create_department(self, conn: sqlite3.Connection, name: str) -> int | None:
        clean = (name or "").strip()
        if not clean:
            return None
        row = conn.execute("SELECT id FROM departments WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if row:
            return int(row["id"])
        cur = conn.execute("INSERT INTO departments (name) VALUES (?)", (clean,))
        return int(cur.lastrowid)

    # ---- Locations ----
    def list_locations(self, search: str = "", include_inactive: bool = True) -> list[dict[str, Any]]:
        where = ["1=1"]
        params: list[Any] = []
        if not include_inactive:
            where.append("l.active = 1")
        if search.strip():
            where.append("(l.name LIKE ? OR l.building LIKE ? OR l.floor LIKE ? OR l.room LIKE ?)")
            q = f"%{search.strip()}%"
            params.extend([q, q, q, q])
        sql = f"""
            SELECT l.*,
                   (SELECT COUNT(*) FROM assets a WHERE a.location_id = l.id AND a.is_deleted = 0) AS asset_count
            FROM locations l
            WHERE {' AND '.join(where)}
            ORDER BY l.name COLLATE NOCASE
        """
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def upsert_location(
        self,
        name: str,
        building: str = "",
        floor: str = "",
        room: str = "",
        description: str = "",
        loc_id: int | None = None,
        active: int = 1,
    ) -> int:
        clean = name.strip()
        if not clean:
            raise ValueError("Location name is required.")
        with self.db.transaction() as conn:
            if loc_id:
                conn.execute(
                    """
                    UPDATE locations
                    SET name = ?, building = ?, floor = ?, room = ?, description = ?, active = ?, updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (clean, building.strip(), floor.strip(), room.strip(), description.strip(), active, loc_id),
                )
                return loc_id
            cur = conn.execute(
                "INSERT INTO locations (name, building, floor, room, description, active) VALUES (?, ?, ?, ?, ?, ?)",
                (clean, building.strip(), floor.strip(), room.strip(), description.strip(), active),
            )
            return int(cur.lastrowid)

    def get_or_create_location(self, conn: sqlite3.Connection, name: str) -> int | None:
        clean = (name or "").strip()
        if not clean:
            return None
        row = conn.execute("SELECT id FROM locations WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if row:
            return int(row["id"])
        cur = conn.execute("INSERT INTO locations (name) VALUES (?)", (clean,))
        return int(cur.lastrowid)

    # ---- Suppliers ----
    def list_suppliers(self) -> list[dict[str, Any]]:
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM suppliers ORDER BY name COLLATE NOCASE").fetchall()]

    def get_or_create_supplier(self, conn: sqlite3.Connection, name: str) -> int | None:
        clean = (name or "").strip()
        if not clean:
            return None
        row = conn.execute("SELECT id FROM suppliers WHERE name = ? COLLATE NOCASE", (clean,)).fetchone()
        if row:
            return int(row["id"])
        cur = conn.execute("INSERT INTO suppliers (name) VALUES (?)", (clean,))
        return int(cur.lastrowid)

    # ---- Employees ----
    def list_employees(self, search: str = "", department_id: int | None = None) -> list[dict[str, Any]]:
        where = ["1=1"]
        params: list[Any] = []
        if department_id:
            where.append("e.department_id = ?")
            params.append(department_id)
        if search.strip():
            where.append("(e.full_name LIKE ? OR e.employee_code LIKE ? OR e.designation LIKE ? OR COALESCE(d.name,'') LIKE ?)")
            q = f"%{search.strip()}%"
            params.extend([q, q, q, q])
        sql = f"""
            SELECT e.*, COALESCE(d.name, '') AS department_name,
                   COALESCE(
                       (SELECT asg.location_id FROM assignments asg
                        WHERE asg.employee_id = e.id AND asg.is_active = 1 AND asg.location_id IS NOT NULL
                        ORDER BY asg.id DESC LIMIT 1),
                       (SELECT asg2.location_id FROM assignments asg2
                        WHERE asg2.employee_id = e.id AND asg2.location_id IS NOT NULL
                        ORDER BY asg2.id DESC LIMIT 1)
                   ) AS last_location_id,
                   (SELECT COUNT(*) FROM assets a WHERE a.assigned_employee_id = e.id AND a.is_deleted = 0) AS assigned_asset_count
            FROM employees e
            LEFT JOIN departments d ON d.id = e.department_id
            WHERE {' AND '.join(where)}
            ORDER BY e.full_name COLLATE NOCASE
        """
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(sql, params).fetchall()]

    def search_employees(self, query: str = "", limit: int | None = 5) -> tuple[list[dict[str, Any]], int]:
        """
        Search employees cleanly in SQLite with exact 4-tier priority:
        1. Employee name prefix
        2. Employee code / DB ID prefix
        3. Other employee name partial match
        4. Other employee code / DB ID partial match
        """
        q = (query or "").strip()
        with self.db.read_conn() as conn:
            loc_join = """
                LEFT JOIN (
                    SELECT employee_id, location_id
                    FROM (
                        SELECT employee_id, location_id, is_active, id,
                               ROW_NUMBER() OVER (PARTITION BY employee_id ORDER BY is_active DESC, id DESC) AS rn
                        FROM assignments
                        WHERE employee_id IS NOT NULL AND location_id IS NOT NULL
                    )
                    WHERE rn = 1
                ) latest_loc ON latest_loc.employee_id = e.id
                LEFT JOIN locations l ON l.id = latest_loc.location_id
            """
            if not q:
                total = int(conn.execute("SELECT COUNT(*) FROM employees").fetchone()[0])
                lim_sql = f"LIMIT {int(limit)}" if limit is not None else ""
                rows = conn.execute(
                    f"""
                    SELECT e.*, COALESCE(d.name, '') AS department_name,
                           latest_loc.location_id AS last_location_id,
                           COALESCE(l.name, '') AS last_location_name
                    FROM employees e
                    LEFT JOIN departments d ON d.id = e.department_id
                    {loc_join}
                    ORDER BY e.full_name COLLATE NOCASE, e.id
                    {lim_sql}
                    """
                ).fetchall()
                return [dict(r) for r in rows], total

            ql = q.lower()
            like_any = f"%{ql}%"
            like_prefix = f"{ql}%"
            where = "(LOWER(e.full_name) LIKE ? OR LOWER(e.employee_code) LIKE ? OR CAST(e.id AS TEXT) LIKE ?)"
            total = int(
                conn.execute(f"SELECT COUNT(*) FROM employees e WHERE {where}", (like_any, like_any, like_any)).fetchone()[0]
            )
            lim_sql = f"LIMIT {int(limit)}" if limit is not None else ""
            rows = conn.execute(
                f"""
                SELECT e.*, COALESCE(d.name, '') AS department_name,
                       latest_loc.location_id AS last_location_id,
                       COALESCE(l.name, '') AS last_location_name
                FROM employees e
                LEFT JOIN departments d ON d.id = e.department_id
                {loc_join}
                WHERE {where}
                ORDER BY
                    CASE
                        WHEN LOWER(e.full_name) LIKE ? THEN 0
                        WHEN LOWER(e.employee_code) LIKE ? OR CAST(e.id AS TEXT) LIKE ? THEN 1
                        WHEN LOWER(e.full_name) LIKE ? THEN 2
                        ELSE 3
                    END,
                    e.full_name COLLATE NOCASE,
                    e.id
                {lim_sql}
                """,
                (like_any, like_any, like_any, like_prefix, like_prefix, like_prefix, like_any),
            ).fetchall()
            return [dict(r) for r in rows], total

    def search_departments(self, query: str = "", limit: int | None = 5) -> tuple[list[dict[str, Any]], int]:
        """Search active departments with prefix-first ranking."""
        q = (query or "").strip()
        with self.db.read_conn() as conn:
            if not q:
                total = int(conn.execute("SELECT COUNT(*) FROM departments WHERE active = 1").fetchone()[0])
                lim_sql = f"LIMIT {int(limit)}" if limit is not None else ""
                rows = conn.execute(
                    f"SELECT * FROM departments WHERE active = 1 ORDER BY name COLLATE NOCASE {lim_sql}"
                ).fetchall()
                return [dict(r) for r in rows], total
            ql = q.lower()
            like_any = f"%{ql}%"
            like_prefix = f"{ql}%"
            like_word = f"% {ql}%"
            where = "active = 1 AND (LOWER(name) LIKE ? OR LOWER(code) LIKE ?)"
            total = int(conn.execute(f"SELECT COUNT(*) FROM departments WHERE {where}", (like_any, like_any)).fetchone()[0])
            lim_sql = f"LIMIT {int(limit)}" if limit is not None else ""
            rows = conn.execute(
                f"""
                SELECT * FROM departments
                WHERE {where}
                ORDER BY
                    CASE
                        WHEN LOWER(name) LIKE ? THEN 0
                        WHEN LOWER(code) LIKE ? OR LOWER(name) LIKE ? THEN 1
                        ELSE 2
                    END,
                    name COLLATE NOCASE
                {lim_sql}
                """,
                (like_any, like_any, like_prefix, like_prefix, like_word),
            ).fetchall()
            return [dict(r) for r in rows], total

    def search_locations(self, query: str = "", limit: int | None = 5) -> tuple[list[dict[str, Any]], int]:
        """Search active locations with prefix-first ranking."""
        q = (query or "").strip()
        with self.db.read_conn() as conn:
            if not q:
                total = int(conn.execute("SELECT COUNT(*) FROM locations WHERE active = 1").fetchone()[0])
                lim_sql = f"LIMIT {int(limit)}" if limit is not None else ""
                rows = conn.execute(
                    f"SELECT * FROM locations WHERE active = 1 ORDER BY name COLLATE NOCASE {lim_sql}"
                ).fetchall()
                return [dict(r) for r in rows], total
            ql = q.lower()
            like_any = f"%{ql}%"
            like_prefix = f"{ql}%"
            like_word = f"% {ql}%"
            where = "active = 1 AND LOWER(name) LIKE ?"
            total = int(conn.execute(f"SELECT COUNT(*) FROM locations WHERE {where}", (like_any,)).fetchone()[0])
            lim_sql = f"LIMIT {int(limit)}" if limit is not None else ""
            rows = conn.execute(
                f"""
                SELECT * FROM locations
                WHERE {where}
                ORDER BY
                    CASE
                        WHEN LOWER(name) LIKE ? THEN 0
                        WHEN LOWER(name) LIKE ? THEN 1
                        ELSE 2
                    END,
                    name COLLATE NOCASE
                {lim_sql}
                """,
                (like_any, like_prefix, like_word),
            ).fetchall()
            return [dict(r) for r in rows], total

    def upsert_employee(
        self,
        full_name: str,
        employee_code: str = "",
        department_id: int | None = None,
        designation: str = "",
        email: str = "",
        phone: str = "",
        employment_type: str = "Permanent",
        employment_status: str = "Active",
        emp_id: int | None = None,
    ) -> int:
        clean = full_name.strip()
        if not clean:
            raise ValueError("Employee name is required.")
        with self.db.transaction() as conn:
            if emp_id:
                conn.execute(
                    """
                    UPDATE employees
                    SET employee_code = ?, full_name = ?, department_id = ?, designation = ?,
                        email = ?, phone = ?, employment_type = ?, employment_status = ?,
                        updated_at = datetime('now')
                    WHERE id = ?
                    """,
                    (
                        employee_code.strip(),
                        clean,
                        department_id,
                        designation.strip(),
                        email.strip(),
                        phone.strip(),
                        employment_type.strip(),
                        employment_status.strip(),
                        emp_id,
                    ),
                )
                return emp_id
            cur = conn.execute(
                """
                INSERT INTO employees
                (employee_code, full_name, department_id, designation, email, phone, employment_type, employment_status)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    employee_code.strip(),
                    clean,
                    department_id,
                    designation.strip(),
                    email.strip(),
                    phone.strip(),
                    employment_type.strip(),
                    employment_status.strip(),
                ),
            )
            return int(cur.lastrowid)

    def get_employee_assets(self, employee_id: int) -> list[dict[str, Any]]:
        sql = """
            SELECT a.*, c.name AS category_name, c.slug AS category_slug,
                   COALESCE(sc.name, '') AS subcategory_name,
                   COALESCE(sc.slug, '') AS subcategory_slug,
                   COALESCE(d.name, '') AS department_name,
                   COALESCE(l.name, '') AS location_name,
                   COALESCE(NULLIF(json_extract(a.specs_json, '$.capacity_or_size'), ''), NULLIF(json_extract(a.specs_json, '$.storage_size'), ''), NULLIF(json_extract(a.specs_json, '$.capacity_va'), ''), '') AS spec_capacity,
                   COALESCE(json_extract(a.specs_json, '$.device_type'), '') AS spec_device_type
            FROM assets a
            JOIN asset_categories c ON c.id = a.category_id
            LEFT JOIN asset_subcategories sc ON sc.id = a.subcategory_id
            LEFT JOIN departments d ON d.id = a.department_id
            LEFT JOIN locations l ON l.id = a.location_id
            WHERE a.assigned_employee_id = ? AND a.is_deleted = 0
            ORDER BY a.asset_tag
        """
        with self.db.read_conn() as conn:
            return [dict(r) for r in conn.execute(sql, (employee_id,)).fetchall()]
