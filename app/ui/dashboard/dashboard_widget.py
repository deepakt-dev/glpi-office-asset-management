"""Live SQLite Dashboard view."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
    QHeaderView,
)

from app.services.dashboard_service import DashboardService
from app.ui.widgets.charts import HorizontalBarChartWidget
from app.ui.widgets.table_helpers import (
    configure_asset_id_table,
    install_asset_id_copy_menu,
    resize_asset_id_columns,
)


class DashboardWidget(QWidget):
    """Dashboard showing real-time SQLite KPIs, category cards, charts, warranties, and recent assets."""

    def __init__(
        self,
        dashboard_service: DashboardService,
        on_navigate_category: Callable[[str], None] | None = None,
        on_navigate_completeness: Callable[[str], None] | None = None,
        on_quick_add: Callable[[], None] | None = None,
        on_quick_import: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.service = dashboard_service
        self.on_navigate_category = on_navigate_category
        self.on_navigate_completeness = on_navigate_completeness
        self.on_quick_add = on_quick_add
        self.on_quick_import = on_quick_import
        self._build_ui()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        container = QWidget()
        container.setObjectName("DashboardContainer")
        self._layout = QVBoxLayout(container)
        self._layout.setContentsMargins(18, 16, 18, 18)
        self._layout.setSpacing(14)

        # Header
        hdr = QHBoxLayout()
        title_box = QVBoxLayout()
        t = QLabel("Inventory Dashboard")
        t.setProperty("class", "PageTitle")
        sub = QLabel("Live offline SQLite overview — all figures update automatically on every change")
        sub.setProperty("class", "PageSubtitle")
        title_box.addWidget(t)
        title_box.addWidget(sub)
        hdr.addLayout(title_box, 1)

        add_btn = QPushButton("+ Add Asset")
        add_btn.setProperty("primary", "true")
        if self.on_quick_add:
            add_btn.clicked.connect(self.on_quick_add)
        imp_btn = QPushButton("Import Excel / CSV")
        if self.on_quick_import:
            imp_btn.clicked.connect(self.on_quick_import)
        ref_btn = QPushButton("Refresh")
        ref_btn.clicked.connect(self.refresh)
        hdr.addWidget(add_btn)
        hdr.addWidget(imp_btn)
        hdr.addWidget(ref_btn)
        self._layout.addLayout(hdr)

        # Top KPI Grid (7 cards)
        self._kpi_grid = QGridLayout()
        self._kpi_grid.setSpacing(10)
        self._kpi_labels: dict[str, QLabel] = {}
        kpi_defs = [
            ("total_assets", "Total Assets", "#1d4ed8", ""),
            ("total_employees", "Total Employees", "#0284c7", ""),
            ("employees_with_assets", "Employees w/ Assets", "#0d9488", ""),
            ("assigned_assets", "Assigned Assets", "#2563eb", ""),
            ("available_assets", "Available Assets", "#16a34a", ""),
            ("retired_assets", "Retired Assets", "#64748b", ""),
            ("lost_assets", "Lost Assets", "#dc2626", ""),
            ("needs_review_assets", "Needs Review", "#f97316", "Needs Review"),
            ("upcoming_warranties_count", "Expiring Warranties (60d)", "#7c3aed", ""),
        ]
        for idx, (key, label, accent, comp_filter) in enumerate(kpi_defs):
            card = QFrame()
            card.setProperty("class", "Card")
            card.setStyleSheet(f"QFrame {{ border-left: 4px solid {accent}; }}")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            lbl = QLabel(label)
            lbl.setProperty("class", "KpiLabel")
            val = QLabel("0")
            val.setProperty("class", "KpiValue")
            cl.addWidget(lbl)
            cl.addWidget(val)
            if comp_filter and self.on_navigate_completeness:
                btn = QPushButton("View")
                btn.setMaximumWidth(70)
                btn.clicked.connect(lambda _=False, cf=comp_filter: self.on_navigate_completeness(cf))
                cl.addWidget(btn)
            self._kpi_labels[key] = val
            self._kpi_grid.addWidget(card, idx // 4, idx % 4)
        self._layout.addLayout(self._kpi_grid)

        # Compact Recent Import Activity strip
        imp_card = QFrame()
        imp_card.setProperty("class", "Card")
        il = QHBoxLayout(imp_card)
        il.setContentsMargins(12, 8, 12, 8)
        imp_hdr = QLabel("Recent Import Activity:")
        imp_hdr.setStyleSheet("font-weight: 700;")
        self._recent_import_lbl = QLabel("No imports recorded yet.")
        self._recent_import_lbl.setProperty("class", "PageSubtitle")
        il.addWidget(imp_hdr)
        il.addWidget(self._recent_import_lbl, 1)
        self._layout.addWidget(imp_card)

        # Category Cards Section
        cat_hdr = QLabel("Inventory Categories & Peripherals Breakdown")
        cat_hdr.setStyleSheet("font-size: 11.5pt; font-weight: 700; margin-top: 4px;")
        self._layout.addWidget(cat_hdr)
        self._cat_grid = QGridLayout()
        self._cat_grid.setSpacing(10)
        self._layout.addLayout(self._cat_grid)

        # Charts Grid (2x2)
        chart_grid = QGridLayout()
        chart_grid.setSpacing(12)
        self._chart_cat = HorizontalBarChartWidget("Category Distribution")
        self._chart_status = HorizontalBarChartWidget("Status Distribution")
        self._chart_dept = HorizontalBarChartWidget("Top Departments")
        self._chart_assign = HorizontalBarChartWidget("Assignment Distribution")
        chart_grid.addWidget(self._chart_cat, 0, 0)
        chart_grid.addWidget(self._chart_status, 0, 1)
        chart_grid.addWidget(self._chart_dept, 1, 0)
        chart_grid.addWidget(self._chart_assign, 1, 1)
        self._layout.addLayout(chart_grid)

        # Bottom Tables: Recently Added + Upcoming Warranties
        bot = QHBoxLayout()
        bot.setSpacing(12)

        rec_card = QFrame()
        rec_card.setProperty("class", "Card")
        rl = QVBoxLayout(rec_card)
        rl.addWidget(QLabel("Recently Added Assets"))
        self._recent_tbl = QTableWidget(0, 5)
        self._recent_tbl.setHorizontalHeaderLabels(["Asset ID", "Category", "Manufacturer", "Model", "Status"])
        configure_asset_id_table(self._recent_tbl, id_columns=(0,), min_id_width=235, min_other_width=105)
        install_asset_id_copy_menu(self._recent_tbl, id_column=0)
        self._recent_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._recent_tbl.setMinimumHeight(180)
        rl.addWidget(self._recent_tbl)
        bot.addWidget(rec_card, 1)

        war_card = QFrame()
        war_card.setProperty("class", "Card")
        wl = QVBoxLayout(war_card)
        wl.addWidget(QLabel("Upcoming Warranty Expirations (Next 60 Days)"))
        self._war_tbl = QTableWidget(0, 5)
        self._war_tbl.setHorizontalHeaderLabels(["Asset ID", "Category", "Manufacturer", "Model", "Expiry Date"])
        configure_asset_id_table(self._war_tbl, id_columns=(0,), min_id_width=235, min_other_width=105)
        install_asset_id_copy_menu(self._war_tbl, id_column=0)
        self._war_tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._war_tbl.setMinimumHeight(180)
        wl.addWidget(self._war_tbl)
        bot.addWidget(war_card, 1)

        self._layout.addLayout(bot)
        self._layout.addStretch(1)

        scroll.setWidget(container)
        root.addWidget(scroll)

    def refresh(self) -> None:
        """Reload live statistics from SQLite."""
        data = self.service.get_dashboard_data()
        for k, lbl in self._kpi_labels.items():
            lbl.setText(str(data.get(k, 0)))

        li = data.get("latest_import")
        if li:
            mode = li.get("import_mode") or "Full Import"
            self._recent_import_lbl.setText(
                f"{li.get('imported_at', '')}  •  {li.get('original_filename', '')}  •  "
                f"Mode: {mode}  •  Imported: {li.get('imported_rows', 0)}  •  Status: {li.get('status', '')}"
            )
        else:
            self._recent_import_lbl.setText("No imports recorded yet.")

        # Rebuild category cards dynamically
        while self._cat_grid.count():
            item = self._cat_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        substats = data.get("peripheral_substats", [])
        top_subs = [f"{s['subcategory_name']}: {s['total']}" for s in substats if int(s["total"]) > 0][:6]
        if not top_subs:
            top_subs = [f"{len(substats)} configured subcategories (0 items)"]

        for idx, c in enumerate(data.get("category_cards", [])):
            card = QFrame()
            card.setProperty("class", "Card")
            card.setMinimumHeight(132)
            cl = QVBoxLayout(card)
            cl.setContentsMargins(12, 10, 12, 10)
            cl.setSpacing(6)
            top = QHBoxLayout()
            name_lbl = QLabel(c["name"])
            name_lbl.setStyleSheet("font-weight: 700; font-size: 10.5pt;")
            total_lbl = QLabel(str(c["total"]))
            total_lbl.setStyleSheet("font-size: 13pt; font-weight: 700; color: #2563eb;")
            top.addWidget(name_lbl, 1)
            top.addWidget(total_lbl)
            cl.addLayout(top)

            stats_lbl = QLabel(
                f"Assigned: {c['assigned'] or 0}  •  Available: {c['available'] or 0}"
            )
            stats_lbl.setStyleSheet("font-size: 8.8pt; color: #64748b;")
            cl.addWidget(stats_lbl)

            if c["slug"] == "peripherals":
                sub_lbl = QLabel("Subcategories: " + " | ".join(top_subs))
                sub_lbl.setWordWrap(True)
                sub_lbl.setStyleSheet("font-size: 8.3pt; color: #475569; margin-top: 2px;")
                cl.addWidget(sub_lbl)

            cl.addStretch(1)
            if self.on_navigate_category:
                open_btn = QPushButton("Open Category")
                slug = c["slug"]
                open_btn.clicked.connect(lambda _=False, s=slug: self.on_navigate_category(s))
                cl.addWidget(open_btn)

            self._cat_grid.addWidget(card, idx // 4, idx % 4)

        self._chart_cat.set_data(data["category_distribution"])
        self._chart_status.set_data(data["status_distribution"])
        self._chart_dept.set_data(data["department_distribution"])
        self._chart_assign.set_data(data["assignment_distribution"])

        # Recent assets
        recents = data.get("recent_assets", [])
        self._recent_tbl.setRowCount(len(recents))
        for r, item in enumerate(recents):
            for c, val in enumerate([item["asset_tag"], item["category_name"], item["manufacturer"], item["model"], item["status"]]):
                self._recent_tbl.setItem(r, c, QTableWidgetItem(str(val or "")))
        resize_asset_id_columns(self._recent_tbl, id_columns=(0,), min_id_width=235, min_other_width=105)

        # Expiring warranties
        wars = data.get("upcoming_warranties", [])
        self._war_tbl.setRowCount(len(wars))
        for r, item in enumerate(wars):
            for c, val in enumerate([item["asset_tag"], item["category_name"], item["manufacturer"], item["model"], item["warranty_expiry_date"]]):
                self._war_tbl.setItem(r, c, QTableWidgetItem(str(val or "")))
        resize_asset_id_columns(self._war_tbl, id_columns=(0,), min_id_width=235, min_other_width=105)
