"""Live SQLite analytics service for Dashboard KPIs and charts."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from app.database.connection import DatabaseManager


class DashboardService:
    """Computes live inventory statistics directly from SQLite (never hardcoded)."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    def get_dashboard_data(self, warranty_alert_days: int = 60) -> dict[str, Any]:
        today = date.today().isoformat()
        cutoff = (date.today() + timedelta(days=warranty_alert_days)).isoformat()

        with self.db.read_conn() as conn:
            status_rows = conn.execute(
                "SELECT status, COUNT(*) AS cnt FROM assets WHERE is_deleted = 0 GROUP BY status"
            ).fetchall()
            status_counts = {str(r["status"]): int(r["cnt"]) for r in status_rows}
            total_assets = sum(status_counts.values())

            comp_rows = conn.execute(
                "SELECT completeness_status, COUNT(*) AS cnt FROM assets WHERE is_deleted = 0 GROUP BY completeness_status"
            ).fetchall()
            comp_counts = {str(r["completeness_status"]): int(r["cnt"]) for r in comp_rows}

            cat_rows = conn.execute(
                """
                SELECT c.id, c.slug, c.name, c.has_subcategories,
                       COUNT(a.id) AS total,
                       SUM(CASE WHEN a.status = 'Assigned' THEN 1 ELSE 0 END) AS assigned,
                       SUM(CASE WHEN a.status = 'Available' THEN 1 ELSE 0 END) AS available,
                       SUM(CASE WHEN a.status = 'Under Repair' THEN 1 ELSE 0 END) AS under_repair
                FROM asset_categories c
                LEFT JOIN assets a ON a.category_id = c.id AND a.is_deleted = 0
                WHERE c.active = 1
                GROUP BY c.id
                ORDER BY c.sort_order, c.name
                """
            ).fetchall()
            category_cards = [dict(r) for r in cat_rows]

            periph_sub_rows = conn.execute(
                """
                SELECT sc.name AS subcategory_name, COUNT(a.id) AS total
                FROM asset_subcategories sc
                JOIN asset_categories c ON c.id = sc.category_id
                LEFT JOIN assets a ON a.subcategory_id = sc.id AND a.is_deleted = 0
                WHERE c.slug = 'peripherals' AND sc.active = 1
                GROUP BY sc.id
                ORDER BY total DESC, sc.name
                """
            ).fetchall()
            peripheral_substats = [dict(r) for r in periph_sub_rows]

            dept_rows = conn.execute(
                """
                SELECT COALESCE(d.name, 'Unassigned Dept') AS dept_name, COUNT(a.id) AS total
                FROM assets a
                LEFT JOIN departments d ON d.id = a.department_id
                WHERE a.is_deleted = 0
                GROUP BY COALESCE(d.name, 'Unassigned Dept')
                ORDER BY total DESC
                LIMIT 10
                """
            ).fetchall()
            dept_distribution = [(str(r["dept_name"]), int(r["total"])) for r in dept_rows]

            assigned_emp_cnt = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM assets WHERE is_deleted = 0 AND assigned_employee_id IS NOT NULL"
                ).fetchone()["c"]
            )
            unassigned_emp_cnt = max(0, total_assets - assigned_emp_cnt)

            total_employees = int(
                conn.execute(
                    "SELECT COUNT(*) AS c FROM employees WHERE COALESCE(employment_status, 'Active') != 'Inactive'"
                ).fetchone()["c"]
            )
            employees_with_assets = int(
                conn.execute(
                    "SELECT COUNT(DISTINCT assigned_employee_id) AS c FROM assets WHERE is_deleted = 0 AND assigned_employee_id IS NOT NULL"
                ).fetchone()["c"]
            )
            latest_import_row = conn.execute(
                """
                SELECT id, imported_at, original_filename, import_mode, imported_rows,
                       new_assets_count, updated_assets_count, failed_rows, status
                FROM import_batches
                ORDER BY id DESC
                LIMIT 1
                """
            ).fetchone()
            latest_import = dict(latest_import_row) if latest_import_row else None

            expiring_rows = conn.execute(
                """
                SELECT a.id, a.asset_tag, c.name AS category_name, a.manufacturer, a.model, a.warranty_expiry_date
                FROM assets a
                JOIN asset_categories c ON c.id = a.category_id
                WHERE a.is_deleted = 0
                  AND a.warranty_expiry_date != ''
                  AND a.warranty_expiry_date >= ?
                  AND a.warranty_expiry_date <= ?
                ORDER BY a.warranty_expiry_date ASC
                LIMIT 15
                """,
                (today, cutoff),
            ).fetchall()

            recent_rows = conn.execute(
                """
                SELECT a.id, a.asset_tag, c.name AS category_name, a.manufacturer, a.model, a.status, a.created_at
                FROM assets a
                JOIN asset_categories c ON c.id = a.category_id
                WHERE a.is_deleted = 0
                ORDER BY a.id DESC
                LIMIT 12
                """
            ).fetchall()

            return {
                "total_assets": total_assets,
                "total_employees": total_employees,
                "employees_with_assets": employees_with_assets,
                "latest_import": latest_import,
                "assigned_assets": status_counts.get("Assigned", 0),
                "available_assets": status_counts.get("Available", 0),
                "under_repair_assets": status_counts.get("Under Repair", 0),
                "retired_assets": status_counts.get("Retired", 0),
                "lost_assets": status_counts.get("Lost", 0),
                "incomplete_assets": comp_counts.get("Incomplete", 0),
                "needs_review_assets": (
                    comp_counts.get("Needs Review", 0)
                    + comp_counts.get("Duplicate Suspected", 0)
                    + comp_counts.get("Unmatched", 0)
                ),
                "upcoming_warranties_count": len(expiring_rows),
                "upcoming_warranties": [dict(r) for r in expiring_rows],
                "recent_assets": [dict(r) for r in recent_rows],
                "category_cards": category_cards,
                "peripheral_substats": peripheral_substats,
                "status_distribution": [(k, v) for k, v in status_counts.items() if v > 0],
                "category_distribution": [(c["name"], int(c["total"])) for c in category_cards if int(c["total"]) > 0],
                "department_distribution": dept_distribution,
                "assignment_distribution": [
                    ("Assigned to Employee", assigned_emp_cnt),
                    ("Unassigned / Pool", unassigned_emp_cnt),
                ]
                if total_assets > 0
                else [],
            }
