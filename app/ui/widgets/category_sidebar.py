"""Compact, accessible, expandable parent-child sidebar navigation widget."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

PARENT_ICONS = {
    "computers": "💻",
    "printing_scanning": "🖨",
    "peripherals": "🖱",
    "networking": "🌐",
    "power_equipment": "🔋",
    "other_equipment": "📦",
    "uncategorized": "❓",
}

MGMT_ITEMS = [
    ("employees", "Employees"),
    ("departments", "Departments"),
    ("locations", "Locations"),
    ("import_data", "Import Data"),
    ("import_history", "Import History"),
    ("reports", "Reports"),
    ("settings", "Settings"),
    ("backup", "Backup & Restore"),
]


class _NavRowButton(QPushButton):
    """Compact full-width navigation row with optional chevron, icon, label, and right-aligned count."""

    def __init__(
        self,
        nav_id: str,
        label: str,
        role: str,
        icon_text: str = "",
        count: int | None = None,
        show_chevron: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.nav_id = nav_id
        self.setProperty("navRole", role)
        self.setProperty("active", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setFlat(True)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(24 if role == "child" else 10, 6, 10, 6)
        lay.setSpacing(6)

        self._chevron_lbl: QLabel | None = None
        if show_chevron:
            self._chevron_lbl = QLabel("▸")
            self._chevron_lbl.setFixedWidth(12)
            self._chevron_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(self._chevron_lbl)

        if icon_text:
            ic = QLabel(icon_text)
            ic.setFixedWidth(18)
            ic.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(ic)

        self._text_lbl = QLabel(label)
        self._text_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        lay.addWidget(self._text_lbl, 1)

        self._count_lbl: QLabel | None = None
        if count is not None:
            self._count_lbl = QLabel(f"({count})")
            self._count_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self._count_lbl.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            lay.addWidget(self._count_lbl)

        self.setMinimumHeight(30 if role == "child" else 34)

    def set_count(self, count: int) -> None:
        if self._count_lbl is not None:
            self._count_lbl.setText(f"({count})")

    def set_expanded_chevron(self, expanded: bool) -> None:
        if self._chevron_lbl is not None:
            self._chevron_lbl.setText("▾" if expanded else "▸")

    def set_active(self, active: bool) -> None:
        self.setProperty("active", active)
        self.style().unpolish(self)
        self.style().polish(self)


class SidebarNavWidget(QFrame):
    """
    Expandable sidebar navigation implementing Option A parent clicks:
    Clicking a parent toggles expansion AND navigates to the parent's combined asset view.
    """

    def __init__(
        self,
        on_navigate: Callable[[str, dict[str, Any]], None],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("Sidebar")
        self.setFixedWidth(260)
        self._on_navigate = on_navigate
        self._expanded: dict[str, bool] = {}
        self._active_id: str = "dashboard"
        self._buttons: dict[str, _NavRowButton] = {}
        self._child_containers: dict[str, QWidget] = {}
        self._cat_data: dict[str, Any] = {"total_assets": 0, "categories": []}

        self._build_shell()

    def _build_shell(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        title = QLabel("Independent Asset Manager")
        title.setObjectName("SidebarTitle")
        title.setWordWrap(True)
        sub = QLabel("Offline SQLite Edition")
        sub.setObjectName("SidebarSub")
        outer.addWidget(title)
        outer.addWidget(sub)

        scroll = QScrollArea()
        scroll.setObjectName("SidebarScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        self._content = QWidget()
        self._content.setObjectName("SidebarContent")
        self._lay = QVBoxLayout(self._content)
        self._lay.setContentsMargins(8, 8, 8, 12)
        self._lay.setSpacing(2)

        # Static Main section
        self._btn_dashboard = _NavRowButton("dashboard", "Dashboard", "main", icon_text="📊")
        self._btn_dashboard.clicked.connect(lambda: self._select_static("dashboard"))
        self._btn_all_assets = _NavRowButton("all_assets", "All Assets", "main", icon_text="📋", count=0)
        self._btn_all_assets.clicked.connect(lambda: self._select_static("all_assets"))
        self._lay.addWidget(self._btn_dashboard)
        self._lay.addWidget(self._btn_all_assets)

        # Dynamic Asset Categories Section
        cat_hdr = QLabel("ASSET CATEGORIES")
        cat_hdr.setObjectName("NavSectionLabel")
        self._lay.addWidget(cat_hdr)

        self._cat_host = QWidget()
        self._cat_lay = QVBoxLayout(self._cat_host)
        self._cat_lay.setContentsMargins(0, 0, 0, 0)
        self._cat_lay.setSpacing(2)
        self._lay.addWidget(self._cat_host)

        # Management Section
        mgmt_hdr = QLabel("MANAGEMENT")
        mgmt_hdr.setObjectName("NavSectionLabel")
        self._lay.addWidget(mgmt_hdr)

        self._mgmt_buttons: dict[str, _NavRowButton] = {}
        for key, lbl in MGMT_ITEMS:
            btn = _NavRowButton(key, lbl, "main")
            btn.clicked.connect(lambda _=False, k=key: self._select_static(k))
            self._lay.addWidget(btn)
            self._mgmt_buttons[key] = btn

        self._lay.addStretch(1)
        scroll.setWidget(self._content)
        outer.addWidget(scroll, 1)

    def refresh_counts(self, nav_data: dict[str, Any]) -> None:
        """Rebuild or update parent/child category tree and live counts from SQLite."""
        self._cat_data = nav_data
        self._btn_all_assets.set_count(int(nav_data.get("total_assets", 0)))

        # Clear existing dynamic category rows cleanly while preserving self._expanded states
        while self._cat_lay.count():
            item = self._cat_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        self._buttons.clear()
        self._buttons["dashboard"] = self._btn_dashboard
        self._buttons["all_assets"] = self._btn_all_assets
        self._buttons.update(self._mgmt_buttons)
        self._child_containers.clear()

        for cat in nav_data.get("categories", []):
            c_slug = cat["slug"]
            p_nav_id = f"cat:{c_slug}"
            is_exp = self._expanded.get(c_slug, False)

            p_btn = _NavRowButton(
                p_nav_id,
                cat["name"],
                "parent",
                icon_text=PARENT_ICONS.get(c_slug, "▸"),
                count=int(cat["count"]),
                show_chevron=True,
            )
            p_btn.set_expanded_chevron(is_exp)
            p_btn.clicked.connect(lambda _=False, c=cat: self._on_parent_clicked(c))
            self._cat_lay.addWidget(p_btn)
            self._buttons[p_nav_id] = p_btn

            child_wrap = QWidget()
            child_lay = QVBoxLayout(child_wrap)
            child_lay.setContentsMargins(0, 0, 0, 2)
            child_lay.setSpacing(1)
            for sub in cat.get("subcategories", []):
                s_slug = sub["slug"]
                s_nav_id = f"sub:{c_slug}:{s_slug}"
                c_btn = _NavRowButton(
                    s_nav_id,
                    sub["name"],
                    "child",
                    count=int(sub["count"]),
                )
                c_btn.clicked.connect(lambda _=False, p=cat, s=sub: self._on_child_clicked(p, s))
                child_lay.addWidget(c_btn)
                self._buttons[s_nav_id] = c_btn

            child_wrap.setVisible(is_exp)
            self._cat_lay.addWidget(child_wrap)
            self._child_containers[c_slug] = child_wrap

        self._apply_active_highlight()

    def _apply_active_highlight(self) -> None:
        for nav_id, btn in self._buttons.items():
            btn.set_active(nav_id == self._active_id)

    def _select_static(self, key: str) -> None:
        self._active_id = key
        self._apply_active_highlight()
        self._on_navigate(key, {})

    def _on_parent_clicked(self, cat: dict[str, Any]) -> None:
        """
        Mandatory Option A Behaviour:
        1. Expand children if collapsed; collapse if expanded.
        2. Navigate to parent's complete asset listing.
        3. Highlight parent as active.
        4. Preserve expanded state on other navigation.
        """
        c_slug = cat["slug"]
        new_exp = not self._expanded.get(c_slug, False)
        self._expanded[c_slug] = new_exp
        if c_slug in self._child_containers:
            self._child_containers[c_slug].setVisible(new_exp)
        p_nav_id = f"cat:{c_slug}"
        if p_nav_id in self._buttons:
            self._buttons[p_nav_id].set_expanded_chevron(new_exp)

        self._active_id = p_nav_id
        self._apply_active_highlight()
        self._on_navigate(
            "category",
            {
                "category_slug": c_slug,
                "category_name": cat["name"],
                "subcategory_slug": "",
                "subcategory_id": None,
                "subcategory_name": "",
                "count": int(cat["count"]),
            },
        )

    def _on_child_clicked(self, parent_cat: dict[str, Any], sub: dict[str, Any]) -> None:
        """Select child category, keep parent expanded, highlight child."""
        c_slug = parent_cat["slug"]
        self._expanded[c_slug] = True
        if c_slug in self._child_containers:
            self._child_containers[c_slug].setVisible(True)
        p_nav_id = f"cat:{c_slug}"
        if p_nav_id in self._buttons:
            self._buttons[p_nav_id].set_expanded_chevron(True)

        s_nav_id = f"sub:{c_slug}:{sub['slug']}"
        self._active_id = s_nav_id
        self._apply_active_highlight()
        self._on_navigate(
            "subcategory",
            {
                "category_slug": c_slug,
                "category_name": parent_cat["name"],
                "subcategory_slug": sub["slug"],
                "subcategory_id": int(sub["id"]),
                "subcategory_name": sub["name"],
                "count": int(sub["count"]),
            },
        )

    def select_programmatically(self, nav_id: str, emit: bool = True) -> None:
        """Select a navigation item by id ('dashboard', 'all_assets', 'cat:<slug>', 'sub:<p>:<s>', or mgmt key)."""
        if nav_id.startswith("sub:"):
            _, c_slug, s_slug = nav_id.split(":", 2)
            for cat in self._cat_data.get("categories", []):
                if cat["slug"] == c_slug:
                    for sub in cat.get("subcategories", []):
                        if sub["slug"] == s_slug:
                            self._on_child_clicked(cat, sub) if emit else None
                            return
        if nav_id.startswith("cat:"):
            c_slug = nav_id.split(":", 1)[1]
            for cat in self._cat_data.get("categories", []):
                if cat["slug"] == c_slug:
                    if emit:
                        self._on_parent_clicked(cat)
                    else:
                        self._active_id = nav_id
                        self._apply_active_highlight()
                    return
        self._active_id = nav_id
        self._apply_active_highlight()
        if emit:
            self._on_navigate(nav_id, {})

    def is_expanded(self, category_slug: str) -> bool:
        return self._expanded.get(category_slug, False)

    def active_id(self) -> str:
        return self._active_id
