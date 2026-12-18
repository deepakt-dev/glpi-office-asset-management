"""Report definitions and export coordinator backed directly by SQLite."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import Any

from app.core.paths import AppPaths
from app.database.connection import DatabaseManager
from app.database.repositories.asset_repo import AssetRepository
from app.database.repositories.import_repo import ImportRepository
from app.exports.csv_exporter import export_to_csv
from app.exports.excel_exporter import export_to_xlsx
from app.exports.pdf_exporter import export_to_pdf

REPORT_TYPES: list[tuple[str, str]] = [
    ("complete_inventory", "Complete Asset Inventory"),
    ("category_wise", "Category-Wise Summary"),
    ("laptops", "Laptop Inventory"),
    ("desktop_cpu", "Desktop / CPU Inventory"),
    ("peripherals", "Peripheral Inventory"),
    ("peripheral_subcategories", "Peripheral Subcategories Summary"),
    ("tvs", "TVs Inventory"),
    ("printers", "Printers Inventory"),
    ("scanners", "Scanners Inventory"),
    ("external_hdd", "External Hard Disks (HDD) Inventory"),
    ("ups", "UPS Inventory"),
    ("department_wise", "Department-Wise Inventory"),
    ("employee_assignments", "Employee-Wise Assignments"),
    ("available", "Available Assets"),
    ("assigned", "Assigned Assets"),
    ("retired_lost", "Retired & Lost Assets"),
    ("warranty_expirations", "Upcoming & Expired Warranties"),
    ("purchase_values", "Purchase Values Report"),
    ("assignment_history", "Assignment & Transfer History"),
    ("import_history", "Import History"),
]


class ReportService:
    """Generate live report tables and export them to XLSX, CSV, or PDF."""

    def __init__(self, db: DatabaseManager, paths: AppPaths) -> None:
        self.db = db
        self.paths = paths
        self.assets = AssetRepository(db)
        self.imports = ImportRepository(db)

    def build_report(
        self,
        report_key: str,
        *,
        department_id: int | None = None,
        category_slug: str = "",
        status: str = "",
        search: str = "",
        warranty_days: int = 90,
    ) -> dict[str, Any]:
        """Execute SQLite query for the requested report key and return headers + rows."""
        title = dict(REPORT_TYPES).get(report_key, report_key)

        if report_key in (
            "complete_inventory",
            "laptops",
            "desktop_cpu",
            "peripherals",
            "tvs",
            "printers",
            "scanners",
            "external_hdd",
            "ups",
            "available",
            "assigned",
            "under_repair",
            "retired_lost",
        ):
            sub_slug_map = {
                "laptops": "laptops",
                "desktop_cpu": "desktops_cpus",
                "tvs": "tvs",
                "printers": "printers",
                "scanners": "scanners",
                "external_hdd": "hdd",
                "ups": "ups",
            }
            cat_slug = category_slug or ("peripherals" if report_key in ("peripherals", "tvs") else "")
            sub_slug = sub_slug_map.get(report_key, "")
            st_filter = status
            if report_key == "available":
                st_filter = "Available"
            elif report_key == "assigned":
                st_filter = "Assigned"
            elif report_key == "under_repair":
                st_filter = "Under Repair"

            rows_raw = self.assets.list_assets(
                category_slug=cat_slug,
                subcategory_slug=sub_slug,
                status=st_filter,
                department_id=department_id,
                search=search,
            )
            if report_key == "retired_lost":
                rows_raw = [r for r in rows_raw if r["status"] in ("Retired", "Lost")]

            if report_key == "external_hdd":
                headers = [
                    "Asset ID", "Device Type", "Manufacturer", "Model", "Capacity",
                    "Serial Number", "Status", "Department", "Location", "Assigned Employee", "Remarks",
                ]
                rows = [
                    [
                        r["asset_tag"], r.get("spec_device_type") or "External HDD", r["manufacturer"], r["model"],
                        r.get("spec_capacity", ""), r["serial_number"], r["status"], r["department_name"],
                        r["location_name"], r["employee_name"], r["remarks"],
                    ]
                    for r in rows_raw
                ]
                return {"title": title, "headers": headers, "rows": rows}

            headers = [
                "Asset ID", "Category", "Subcategory", "Manufacturer", "Model",
                "Serial Number", "Status", "Department", "Location", "Assigned Employee", "Warranty Expiry", "Capacity",
            ]
            rows = [
                [
                    r["asset_tag"], r["category_name"], r["subcategory_name"], r["manufacturer"], r["model"],
                    r["serial_number"], r["status"], r["department_name"], r["location_name"],
                    r["employee_name"], r["warranty_expiry_date"], r.get("spec_capacity", ""),
                ]
                for r in rows_raw
            ]
            return {"title": title, "headers": headers, "rows": rows}

        if report_key == "category_wise":
            with self.db.read_conn() as conn:
                recs = conn.execute(
                    """
                    SELECT c.name AS category_name,
                           COUNT(a.id) AS total,
                           SUM(CASE WHEN a.status='Available' THEN 1 ELSE 0 END) AS available,
                           SUM(CASE WHEN a.status='Assigned' THEN 1 ELSE 0 END) AS assigned,
                           SUM(CASE WHEN a.status='Under Repair' THEN 1 ELSE 0 END) AS under_repair,
                           SUM(CASE WHEN a.status IN ('Retired','Lost') THEN 1 ELSE 0 END) AS retired_lost
                    FROM asset_categories c
                    LEFT JOIN assets a ON a.category_id = c.id AND a.is_deleted = 0
                    WHERE c.active = 1
                    GROUP BY c.id ORDER BY c.sort_order, c.id
                    """
                ).fetchall()
            headers = ["Category", "Total", "Available", "Assigned", "Under Repair", "Retired / Lost"]
            rows = [[r["category_name"], r["total"], r["available"], r["assigned"], r["under_repair"], r["retired_lost"]] for r in recs]
            return {"title": title, "headers": headers, "rows": rows}

        if report_key == "peripheral_subcategories":
            with self.db.read_conn() as conn:
                recs = conn.execute(
                    """
                    SELECT sc.name AS subcat,
                           COUNT(a.id) AS total,
                           SUM(CASE WHEN a.status='Available' THEN 1 ELSE 0 END) AS available,
                           SUM(CASE WHEN a.status='Assigned' THEN 1 ELSE 0 END) AS assigned,
                           SUM(CASE WHEN a.status='Under Repair' THEN 1 ELSE 0 END) AS under_repair
                    FROM asset_subcategories sc
                    JOIN asset_categories c ON c.id = sc.category_id
                    LEFT JOIN assets a ON a.subcategory_id = sc.id AND a.is_deleted = 0
                    WHERE c.slug = 'peripherals'
                    GROUP BY sc.id ORDER BY total DESC, sc.name
                    """
                ).fetchall()
            headers = ["Peripheral Subcategory", "Total", "Available", "Assigned", "Under Repair"]
            rows = [[r["subcat"], r["total"], r["available"], r["assigned"], r["under_repair"]] for r in recs]
            return {"title": title, "headers": headers, "rows": rows}

        if report_key == "department_wise":
            with self.db.read_conn() as conn:
                recs = conn.execute(
                    """
                    SELECT COALESCE(d.name, 'Unassigned') AS dept,
                           COUNT(a.id) AS total,
                           SUM(CASE WHEN a.status='Assigned' THEN 1 ELSE 0 END) AS assigned,
                           SUM(CASE WHEN a.status='Available' THEN 1 ELSE 0 END) AS available,
                           SUM(CASE WHEN a.status='Under Repair' THEN 1 ELSE 0 END) AS under_repair
                    FROM assets a
                    LEFT JOIN departments d ON d.id = a.department_id
                    WHERE a.is_deleted = 0
                    GROUP BY COALESCE(d.name, 'Unassigned')
                    ORDER BY total DESC, dept
                    """
                ).fetchall()
            headers = ["Department", "Total Assets", "Assigned", "Available", "Under Repair"]
            rows = [[r["dept"], r["total"], r["assigned"], r["available"], r["under_repair"]] for r in recs]
            return {"title": title, "headers": headers, "rows": rows}

        if report_key == "employee_assignments":
            rows_raw = self.assets.list_assets(department_id=department_id, search=search)
            assigned = [r for r in rows_raw if r["assigned_employee_id"] is not None]
            headers = ["Employee", "Emp Code", "Department", "Asset ID", "Category", "Manufacturer", "Model", "Location", "Status"]
            rows = [
                [
                    r["employee_name"], r["employee_code"], r["department_name"],
                    r["asset_tag"], r["category_name"], r["manufacturer"], r["model"], r["location_name"], r["status"],
                ]
                for r in assigned
            ]
            return {"title": title, "headers": headers, "rows": rows}

        if report_key == "warranty_expirations":
            cutoff = (date.today() + timedelta(days=warranty_days)).isoformat()
            rows_raw = self.assets.list_assets(department_id=department_id, status=status, search=search)
            filtered = [r for r in rows_raw if r["warranty_expiry_date"] and r["warranty_expiry_date"] <= cutoff]
            filtered.sort(key=lambda x: x["warranty_expiry_date"])
            headers = ["Asset ID", "Category", "Manufacturer", "Model", "Warranty Type", "Warranty Expiry", "Status", "Department"]
            rows = [
                [r["asset_tag"], r["category_name"], r["manufacturer"], r["model"], r["warranty_type"], r["warranty_expiry_date"], r["status"], r["department_name"]]
                for r in filtered
            ]
            return {"title": title, "headers": headers, "rows": rows}

        if report_key == "purchase_values":
            rows_raw = self.assets.list_assets(department_id=department_id, status=status, search=search)
            headers = ["Asset ID", "Category", "Manufacturer", "Model", "Purchase Date", "Purchase Value", "Supplier", "Order No", "Department"]
            rows = [
                [
                    r["asset_tag"], r["category_name"], r["manufacturer"], r["model"],
                    r["purchase_date"] or r["install_date"],
                    f"{r['purchase_value']:.2f}" if r["purchase_value"] is not None else "",
                    r["supplier_name"], r["supply_order_no"], r["department_name"],
                ]
                for r in rows_raw
            ]
            return {"title": title, "headers": headers, "rows": rows}

        if report_key == "assignment_history":
            recs = self.assets.list_all_assignments()
            headers = ["ID", "Asset ID", "Category", "Employee", "Department", "Location", "Assigned Date", "Returned Date", "Condition", "Active"]
            rows = [
                [r["id"], r["asset_tag"], r["category_name"], r["employee_name"], r["department_name"], r["location_name"], r["assigned_date"], r["returned_date"], r["return_condition"], "Yes" if r["is_active"] else "No"]
                for r in recs
            ]
            return {"title": title, "headers": headers, "rows": rows}

        if report_key == "repair_history":
            recs = self.assets.list_all_repairs()
            headers = ["Repair ID", "Asset ID", "Category", "Reported Date", "Completed Date", "Vendor", "Cost", "Repair Status", "Issue"]
            rows = [
                [r["id"], r["asset_tag"], r["category_name"], r["reported_date"], r["completed_date"], r["vendor_name"], f"{r['repair_cost']:.2f}" if r["repair_cost"] is not None else "", r["repair_status"], r["issue_description"]]
                for r in recs
            ]
            return {"title": title, "headers": headers, "rows": rows}

        if report_key == "import_history":
            recs = self.imports.list_batches()
            headers = ["Batch ID", "Date", "Filename", "Worksheet", "Profile", "Category", "Total", "Imported", "Skipped", "Failed", "Status"]
            rows = [
                [r["id"], r["imported_at"], r["original_filename"], r["worksheet_name"], r["profile_name"], r["category_slug"], r["total_rows"], r["imported_rows"], r["skipped_rows"], r["failed_rows"], r["status"]]
                for r in recs
            ]
            return {"title": title, "headers": headers, "rows": rows}

        return {"title": title, "headers": [], "rows": []}

    def export_report(
        self,
        report_key: str,
        fmt: str,
        output_path: Path | None = None,
        **filters: Any,
    ) -> Path:
        data = self.build_report(report_key, **filters)
        ext = fmt.lower().strip(".")
        if output_path is None:
            output_path = self.paths.exports_dir / f"{report_key}_{date.today().isoformat()}.{ext}"
        if ext == "csv":
            return export_to_csv(output_path, data["headers"], data["rows"])
        if ext == "xlsx":
            return export_to_xlsx(output_path, data["title"], data["headers"], data["rows"])
        if ext == "pdf":
            return export_to_pdf(output_path, data["title"], "Independent Asset Manager Offline Report", data["headers"], data["rows"])
        raise ValueError(f"Unsupported export format: {fmt}")
