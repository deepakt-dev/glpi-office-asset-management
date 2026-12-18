"""Main application entrypoint and MainWindow shell with expandable category navigation."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from app.core.logging_config import setup_logging
from app.core.paths import AppPaths, resolve_app_paths
from app.core.themes import get_stylesheet
from app.database.connection import DatabaseManager
from app.database.migrations import run_migrations
from app.database.repositories.import_repo import ImportRepository
from app.database.repositories.org_repo import OrgRepository
from app.database.repositories.settings_repo import SettingsRepository
from app.services.asset_service import AssetService
from app.services.backup_service import BackupService
from app.services.dashboard_service import DashboardService
from app.services.recovery_service import RecoveryService
from app.services.report_service import ReportService
from app.services.undo_service import ImportUndoService
from app.ui.assets.asset_table_widget import AssetTableView
from app.ui.backup.backup_view import BackupRestoreView
from app.ui.dashboard.dashboard_widget import DashboardWidget
from app.ui.departments.departments_view import DepartmentsView
from app.ui.departments.locations_view import LocationsView
from app.ui.employees.employees_view import EmployeesView
from app.ui.imports.import_history_view import ImportHistoryView
from app.ui.imports.import_wizard_view import ImportWizardView
from app.ui.reports.reports_view import ReportsView
from app.ui.settings.settings_view import SettingsView
from app.ui.widgets.category_dialogs import (
    run_add_category_dialog,
    run_add_subcategory_dialog,
    run_delete_category_dialog,
    run_delete_subcategory_dialog,
    run_rename_category_dialog,
    run_rename_subcategory_dialog,
)
from app.ui.widgets.category_sidebar import SidebarNavWidget


class MainWindow(QMainWindow):
    """Main desktop shell for Independent Asset Manager."""

    def __init__(self, paths: AppPaths | None = None) -> None:
        super().__init__()
        self.paths = paths or resolve_app_paths()
        setup_logging(self.paths.logs_dir)
        self._verify_existing_db_if_present()
        self.db = DatabaseManager(self.paths.db_path)
        self.schema_version = run_migrations(self.db, paths=self.paths, auto_backup=True)

        self.asset_service = AssetService(self.db, self.paths)
        self.dashboard_service = DashboardService(self.db)
        self.report_service = ReportService(self.db, self.paths)
        self.backup_service = BackupService(self.db, self.paths)
        self.undo_service = ImportUndoService(self.db, self.paths)
        self.org_repo = OrgRepository(self.db)
        self.import_repo = ImportRepository(self.db)
        self.settings_repo = SettingsRepository(self.db)
        self.recovery_service = RecoveryService(
            self.db, self.paths, self.backup_service, self.undo_service, self.import_repo
        )

        self.setWindowTitle("Independent Asset Manager")
        self.resize(1340, 820)
        self._pages: dict[str, QWidget] = {}
        self._build_ui()
        self.apply_theme(self.settings_repo.get("theme", "system"))
        self.navigate("dashboard")

    def _build_ui(self) -> None:
        central = QWidget()
        root = QHBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Left Navigation Sidebar (expandable categories + live SQLite counts)
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(260)
        sl = QVBoxLayout(sidebar)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)

        self.sidebar = SidebarNavWidget(
            on_navigate=self._on_sidebar_navigate,
            on_add_category=self._handle_add_category,
            on_add_subcategory=self._handle_add_subcategory,
            on_rename_category=self._handle_rename_category,
            on_delete_category=self._handle_delete_category,
            on_rename_subcategory=self._handle_rename_subcategory,
            on_delete_subcategory=self._handle_delete_subcategory,
        )
        sl.addWidget(self.sidebar, 1)

        root.addWidget(sidebar)

        # Central Content Stack
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        # Status Bar
        sb = QStatusBar()
        mode_lbl = "Portable Mode" if self.paths.is_portable else "Offline Ready"
        loc_lbl = str(self.paths.data_dir if self.paths.is_portable else self.paths.root)
        sb.showMessage(f"{mode_lbl}  •  SQLite Schema v{self.schema_version}  •  Data: {loc_lbl}")
        self.setStatusBar(sb)

        # Instantiate views
        self._pages["dashboard"] = DashboardWidget(
            self.dashboard_service,
            on_navigate_category=self._navigate_from_category_slug,
            on_navigate_completeness=self._navigate_to_completeness,
            on_quick_add=lambda: self._open_add_from_dashboard(),
            on_quick_import=lambda: self.navigate("import_data"),
        )
        self.inventory_view = AssetTableView(
            self.asset_service,
            "assets_browser",
            "All Assets",
            "Complete searchable inventory across every category",
            on_data_changed=self._refresh_all_dependent_views,
        )
        self._pages["assets_browser"] = self.inventory_view
        self._pages["employees"] = EmployeesView(
            self.org_repo,
            on_changed=self._refresh_all_dependent_views,
            asset_service=self.asset_service,
        )
        self._pages["departments"] = DepartmentsView(
            self.org_repo,
            on_changed=self._refresh_all_dependent_views,
            asset_service=self.asset_service,
        )
        self._pages["locations"] = LocationsView(self.org_repo, on_changed=self._refresh_all_dependent_views)
        self._pages["import_data"] = ImportWizardView(
            self.db,
            self.paths,
            on_import_completed=self._refresh_all_dependent_views,
            on_view_previous_import=self._open_previous_import_batch,
        )
        self._pages["import_history"] = ImportHistoryView(
            self.import_repo,
            undo_service=self.undo_service,
            on_undo_completed=self._refresh_all_dependent_views,
        )
        self._pages["reports"] = ReportsView(self.report_service, self.org_repo)
        self._pages["settings"] = SettingsView(
            self.settings_repo,
            self.asset_service.assets,
            self.paths,
            on_theme_changed=self.apply_theme,
            on_schema_ref_changed=self._refresh_all_dependent_views,
        )
        self._pages["backup"] = BackupRestoreView(
            self.backup_service,
            on_restored=self._refresh_all_dependent_views,
            recovery_service=self.recovery_service,
        )

        for widget in self._pages.values():
            self.stack.addWidget(widget)

        self.sidebar.refresh_counts(self.asset_service.assets.get_navigation_counts())

    def _verify_existing_db_if_present(self) -> None:
        """Never silently overwrite an existing database on startup; verify integrity if already present."""
        import sqlite3

        dbp = self.paths.db_path
        if not dbp.exists() or dbp.stat().st_size == 0:
            return
        try:
            conn = sqlite3.connect(str(dbp), timeout=10.0)
            try:
                res = conn.execute("PRAGMA quick_check;").fetchone()
                if not res or str(res[0]).lower() != "ok":
                    raise RuntimeError(f"Database integrity check returned: {res}")
            finally:
                conn.close()
        except Exception as exc:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.critical(
                self,
                "Database Integrity Error",
                f"Existing database at:\n{dbp}\ncould not be verified safely:\n{exc}\n\n"
                "The application will not overwrite your existing file. Restore a verified backup from Backups/ or contact support.",
            )
            raise

    def apply_theme(self, mode: str) -> None:
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(get_stylesheet(mode))

    def navigate(self, key: str) -> None:
        self.sidebar.select_programmatically(key, emit=True)

    def _navigate_from_category_slug(self, slug: str) -> None:
        self.sidebar.select_programmatically(f"cat:{slug}", emit=True)

    def _navigate_to_completeness(self, completeness: str) -> None:
        self.navigate("all_assets")
        self.inventory_view._needs_review_only = (completeness == "Needs Review")
        self.inventory_view.refresh()

    def _open_add_from_dashboard(self) -> None:
        self.navigate("all_assets")
        self.inventory_view.add_asset()

    def _open_previous_import_batch(self, batch_id: int) -> None:
        self.navigate("import_history")
        hist_view = self._pages.get("import_history")
        if hasattr(hist_view, "select_batch"):
            hist_view.select_batch(batch_id)  # type: ignore[attr-defined]

    def _on_sidebar_navigate(self, nav_id: str, meta: dict[str, Any]) -> None:
        if nav_id == "all_assets":
            self.inventory_view.set_category_context()
            self.stack.setCurrentWidget(self.inventory_view)
        elif nav_id == "category":
            self.inventory_view.set_category_context(
                category_slug=meta.get("category_slug", ""),
                category_name=meta.get("category_name", ""),
            )
            self.stack.setCurrentWidget(self.inventory_view)
        elif nav_id == "subcategory":
            self.inventory_view.set_category_context(
                category_slug=meta.get("category_slug", ""),
                category_name=meta.get("category_name", ""),
                subcategory_id=meta.get("subcategory_id"),
                subcategory_name=meta.get("subcategory_name", ""),
                subcategory_slug=meta.get("subcategory_slug", ""),
            )
            self.stack.setCurrentWidget(self.inventory_view)
        elif nav_id in self._pages:
            widget = self._pages[nav_id]
            self.stack.setCurrentWidget(widget)
            if hasattr(widget, "refresh"):
                widget.refresh()

    def _handle_add_category(self) -> None:
        new_id = run_add_category_dialog(self, self.asset_service.assets)
        if new_id is not None:
            cat = self.asset_service.assets.get_category_by_id(new_id)
            self._refresh_all_dependent_views()
            if cat:
                self.sidebar.select_programmatically(f"cat:{cat['slug']}", emit=True)

    def _handle_add_subcategory(self, parent_cat: dict[str, Any]) -> None:
        res = run_add_subcategory_dialog(self, self.asset_service.assets, default_category_id=int(parent_cat["id"]))
        if res is not None:
            cid, _ = res
            cat = self.asset_service.assets.get_category_by_id(cid)
            slug = str(cat["slug"]) if cat else str(parent_cat.get("slug", ""))
            if slug:
                self.sidebar.expand_category(slug, True)
            self._refresh_all_dependent_views()

    def _handle_rename_category(self, cat: dict[str, Any]) -> None:
        if run_rename_category_dialog(self, self.asset_service.assets, cat):
            self._refresh_all_dependent_views()
            if self.sidebar.active_id() == f"cat:{cat['slug']}":
                self.sidebar.select_programmatically(f"cat:{cat['slug']}", emit=True)

    def _handle_delete_category(self, cat: dict[str, Any]) -> None:
        was_active = self.sidebar.active_id() == f"cat:{cat['slug']}" or self.sidebar.active_id().startswith(
            f"sub:{cat['slug']}:"
        )
        if run_delete_category_dialog(self, self.asset_service.assets, cat):
            self._refresh_all_dependent_views()
            if was_active:
                self.navigate("all_assets")

    def _handle_rename_subcategory(self, parent_cat: dict[str, Any], sub: dict[str, Any]) -> None:
        if run_rename_subcategory_dialog(self, self.asset_service.assets, sub):
            self._refresh_all_dependent_views()

    def _handle_delete_subcategory(self, parent_cat: dict[str, Any], sub: dict[str, Any]) -> None:
        s_nav = f"sub:{parent_cat['slug']}:{sub['slug']}"
        was_active = self.sidebar.active_id() == s_nav
        if run_delete_subcategory_dialog(self, self.asset_service.assets, parent_cat, sub):
            self._refresh_all_dependent_views()
            if was_active:
                self.sidebar.select_programmatically(f"cat:{parent_cat['slug']}", emit=True)

    def _refresh_all_dependent_views(self) -> None:
        self.sidebar.refresh_counts(self.asset_service.assets.get_navigation_counts())
        cur = self.stack.currentWidget()
        self.inventory_view.reload_filters()
        if "import_data" in self._pages and hasattr(self._pages["import_data"], "refresh_reference_lists"):
            self._pages["import_data"].refresh_reference_lists()  # type: ignore[attr-defined]
        if hasattr(cur, "refresh"):
            cur.refresh()
        self._pages["dashboard"].refresh()  # type: ignore[attr-defined]


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Independent Asset Manager")
    try:
        win = MainWindow()
    except Exception as exc:
        QMessageBox.critical(
            None,
            "Startup Safety Check Failed",
            f"Independent Asset Manager could not start safely:\n\n{exc}",
        )
        return 1
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
