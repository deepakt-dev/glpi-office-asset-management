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
from app.services.report_service import ReportService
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
from app.ui.widgets.category_sidebar import SidebarNavWidget


class MainWindow(QMainWindow):
    """Main desktop shell for Independent Asset Manager."""

    def __init__(self, paths: AppPaths | None = None) -> None:
        super().__init__()
        self.paths = paths or resolve_app_paths()
        setup_logging(self.paths.logs_dir)
        self.db = DatabaseManager(self.paths.db_path)
        self.schema_version = run_migrations(self.db)

        self.asset_service = AssetService(self.db, self.paths)
        self.dashboard_service = DashboardService(self.db)
        self.report_service = ReportService(self.db, self.paths)
        self.backup_service = BackupService(self.db, self.paths)
        self.org_repo = OrgRepository(self.db)
        self.import_repo = ImportRepository(self.db)
        self.settings_repo = SettingsRepository(self.db)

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

        self.sidebar = SidebarNavWidget(on_navigate=self._on_sidebar_navigate)
        sl.addWidget(self.sidebar, 1)

        root.addWidget(sidebar)

        # Central Content Stack
        self.stack = QStackedWidget()
        root.addWidget(self.stack, 1)
        self.setCentralWidget(central)

        # Status Bar
        sb = QStatusBar()
        sb.showMessage(f"Offline Ready  •  SQLite Schema v{self.schema_version}  •  Data: {self.paths.root}")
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
        self._pages["employees"] = EmployeesView(self.org_repo, on_changed=self._refresh_all_dependent_views)
        self._pages["departments"] = DepartmentsView(self.org_repo, on_changed=self._refresh_all_dependent_views)
        self._pages["locations"] = LocationsView(self.org_repo, on_changed=self._refresh_all_dependent_views)
        self._pages["import_data"] = ImportWizardView(self.db, self.paths, on_import_completed=self._refresh_all_dependent_views)
        self._pages["import_history"] = ImportHistoryView(self.import_repo)
        self._pages["reports"] = ReportsView(self.report_service, self.org_repo)
        self._pages["settings"] = SettingsView(
            self.settings_repo,
            self.asset_service.assets,
            self.paths,
            on_theme_changed=self.apply_theme,
            on_schema_ref_changed=self._refresh_all_dependent_views,
        )
        self._pages["backup"] = BackupRestoreView(self.backup_service, on_restored=self._refresh_all_dependent_views)

        for widget in self._pages.values():
            self.stack.addWidget(widget)

        self.sidebar.refresh_counts(self.asset_service.assets.get_navigation_counts())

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
        idx = self.inventory_view.comp_combo.findData(completeness)
        if idx >= 0:
            self.inventory_view.comp_combo.setCurrentIndex(idx)

    def _open_add_from_dashboard(self) -> None:
        self.navigate("all_assets")
        self.inventory_view.add_asset()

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

    def _refresh_all_dependent_views(self) -> None:
        self.sidebar.refresh_counts(self.asset_service.assets.get_navigation_counts())
        cur = self.stack.currentWidget()
        self.inventory_view.reload_filters()
        if hasattr(cur, "refresh"):
            cur.refresh()
        self._pages["dashboard"].refresh()  # type: ignore[attr-defined]


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Independent Asset Manager")
    win = MainWindow()
    win.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
