"""Qt stylesheets for Light, Dark, and System themes."""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtCore import Qt

LIGHT_QSS = """
QMainWindow, QDialog { background-color: #f4f6f9; color: #1e293b; }
QScrollArea, QStackedWidget, #DashboardContainer { background-color: #f4f6f9; border: none; }
QWidget { font-family: "Segoe UI", Arial, sans-serif; font-size: 10pt; color: #1e293b; }
#Sidebar { background-color: #0f172a; border-right: 1px solid #1e293b; }
#SidebarTitle { color: #f8fafc; font-size: 11.5pt; font-weight: 700; padding: 14px 16px 4px 16px; }
#SidebarSub { color: #94a3b8; font-size: 8.5pt; padding: 0 16px 10px 16px; border-bottom: 1px solid #1e293b; }
#SidebarScroll, #SidebarContent { background-color: #0f172a; border: none; }
#NavSectionLabel { color: #64748b; font-size: 8pt; font-weight: 700; letter-spacing: 0.6px; padding: 10px 10px 4px 10px; }
QPushButton[navRole="main"], QPushButton[navRole="parent"], QPushButton[navRole="child"] {
    background-color: transparent; border: none; border-radius: 6px; text-align: left; padding: 0px;
}
QPushButton[navRole="main"] QLabel, QPushButton[navRole="parent"] QLabel { color: #cbd5e1; font-size: 9.5pt; font-weight: 500; }
QPushButton[navRole="child"] QLabel { color: #94a3b8; font-size: 9pt; font-weight: 400; }
QPushButton[navRole="main"]:hover, QPushButton[navRole="parent"]:hover, QPushButton[navRole="child"]:hover { background-color: #1e293b; }
QPushButton[navRole="main"]:focus, QPushButton[navRole="parent"]:focus, QPushButton[navRole="child"]:focus { border: 1px solid #3b82f6; }
QPushButton[active="true"] { background-color: #2563eb; }
QPushButton[active="true"] QLabel { color: #ffffff; font-weight: 600; }
QFrame.Card { background-color: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; }
QLabel.PageTitle { font-size: 16pt; font-weight: 700; color: #0f172a; }
QLabel.PageSubtitle { font-size: 9.5pt; color: #64748b; }
QLabel.KpiValue { font-size: 20pt; font-weight: 700; color: #0f172a; }
QLabel.KpiLabel { font-size: 9pt; font-weight: 600; color: #475569; }
QPushButton { background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 6px; padding: 6px 14px; font-weight: 500; }
QPushButton:hover { background-color: #f1f5f9; border-color: #94a3b8; }
QPushButton[primary="true"] { background-color: #2563eb; color: #ffffff; border-color: #1d4ed8; }
QPushButton[primary="true"]:hover { background-color: #1d4ed8; }
QPushButton[danger="true"] { background-color: #dc2626; color: #ffffff; border-color: #b91c1c; }
QPushButton[danger="true"]:hover { background-color: #b91c1c; }
QLineEdit, QComboBox, QDateEdit, QDoubleSpinBox, QSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #ffffff; border: 1px solid #cbd5e1; border-radius: 5px; padding: 5px 8px;
}
QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QTextEdit:focus { border-color: #2563eb; }
QTableWidget, QTableView {
    background-color: #ffffff; alternate-background-color: #f8fafc;
    border: 1px solid #e2e8f0; gridline-color: #e2e8f0; selection-background-color: #dbeafe; selection-color: #0f172a;
}
QHeaderView::section {
    background-color: #f1f5f9; color: #334155; font-weight: 600;
    padding: 6px 8px; border: none; border-right: 1px solid #e2e8f0; border-bottom: 1px solid #cbd5e1;
}
QTabWidget::pane { border: 1px solid #e2e8f0; background-color: #ffffff; border-radius: 6px; }
QTabBar::tab { background: #e2e8f0; padding: 7px 14px; margin-right: 2px; border-top-left-radius: 5px; border-top-right-radius: 5px; }
QTabBar::tab:selected { background: #ffffff; font-weight: 600; color: #1d4ed8; }
QStatusBar { background-color: #ffffff; border-top: 1px solid #e2e8f0; color: #475569; }
QListWidget#SearchSuggestionPopup {
    background-color: #ffffff; color: #0f172a; border: 1px solid #cbd5e1; border-radius: 6px; padding: 4px; outline: none;
}
QListWidget#SearchSuggestionPopup::item { padding: 6px 8px; border-radius: 4px; }
QListWidget#SearchSuggestionPopup::item:hover { background-color: #f1f5f9; }
QListWidget#SearchSuggestionPopup::item:selected { background-color: #2563eb; color: #ffffff; }
QPushButton#SearchDropBtn { padding: 0px; font-size: 11pt; }
"""

DARK_QSS = """
QMainWindow, QDialog { background-color: #0b1120; color: #e2e8f0; }
QScrollArea, QStackedWidget, #DashboardContainer { background-color: #0b1120; border: none; }
QWidget { font-family: "Segoe UI", Arial, sans-serif; font-size: 10pt; color: #e2e8f0; }
#Sidebar { background-color: #060a14; border-right: 1px solid #1e293b; }
#SidebarTitle { color: #f8fafc; font-size: 11.5pt; font-weight: 700; padding: 14px 16px 4px 16px; }
#SidebarSub { color: #94a3b8; font-size: 8.5pt; padding: 0 16px 10px 16px; border-bottom: 1px solid #1e293b; }
#SidebarScroll, #SidebarContent { background-color: #060a14; border: none; }
#NavSectionLabel { color: #64748b; font-size: 8pt; font-weight: 700; letter-spacing: 0.6px; padding: 10px 10px 4px 10px; }
QPushButton[navRole="main"], QPushButton[navRole="parent"], QPushButton[navRole="child"] {
    background-color: transparent; border: none; border-radius: 6px; text-align: left; padding: 0px;
}
QPushButton[navRole="main"] QLabel, QPushButton[navRole="parent"] QLabel { color: #cbd5e1; font-size: 9.5pt; font-weight: 500; }
QPushButton[navRole="child"] QLabel { color: #94a3b8; font-size: 9pt; font-weight: 400; }
QPushButton[navRole="main"]:hover, QPushButton[navRole="parent"]:hover, QPushButton[navRole="child"]:hover { background-color: #111827; }
QPushButton[navRole="main"]:focus, QPushButton[navRole="parent"]:focus, QPushButton[navRole="child"]:focus { border: 1px solid #3b82f6; }
QPushButton[active="true"] { background-color: #2563eb; }
QPushButton[active="true"] QLabel { color: #ffffff; font-weight: 600; }
QFrame.Card { background-color: #111827; border: 1px solid #1f2937; border-radius: 8px; }
QLabel.PageTitle { font-size: 16pt; font-weight: 700; color: #f8fafc; }
QLabel.PageSubtitle { font-size: 9.5pt; color: #94a3b8; }
QLabel.KpiValue { font-size: 20pt; font-weight: 700; color: #f8fafc; }
QLabel.KpiLabel { font-size: 9pt; font-weight: 600; color: #9ca3af; }
QPushButton { background-color: #1f2937; color: #e5e7eb; border: 1px solid #374151; border-radius: 6px; padding: 6px 14px; font-weight: 500; }
QPushButton:hover { background-color: #374151; }
QPushButton[primary="true"] { background-color: #2563eb; color: #ffffff; border-color: #1d4ed8; }
QPushButton[primary="true"]:hover { background-color: #1d4ed8; }
QPushButton[danger="true"] { background-color: #dc2626; color: #ffffff; border-color: #b91c1c; }
QLineEdit, QComboBox, QDateEdit, QDoubleSpinBox, QSpinBox, QTextEdit, QPlainTextEdit {
    background-color: #1f2937; color: #f3f4f6; border: 1px solid #374151; border-radius: 5px; padding: 5px 8px;
}
QLineEdit:focus, QComboBox:focus, QDateEdit:focus, QTextEdit:focus { border-color: #3b82f6; }
QTableWidget, QTableView {
    background-color: #111827; alternate-background-color: #0f172a; color: #e5e7eb;
    border: 1px solid #1f2937; gridline-color: #1f2937; selection-background-color: #1d4ed8; selection-color: #ffffff;
}
QHeaderView::section {
    background-color: #1f2937; color: #e5e7eb; font-weight: 600;
    padding: 6px 8px; border: none; border-right: 1px solid #374151; border-bottom: 1px solid #374151;
}
QTabWidget::pane { border: 1px solid #1f2937; background-color: #111827; border-radius: 6px; }
QTabBar::tab { background: #1f2937; color: #cbd5e1; padding: 7px 14px; margin-right: 2px; border-top-left-radius: 5px; border-top-right-radius: 5px; }
QTabBar::tab:selected { background: #111827; font-weight: 600; color: #60a5fa; }
QStatusBar { background-color: #111827; border-top: 1px solid #1f2937; color: #9ca3af; }
QMenu { background-color: #1f2937; color: #f3f4f6; border: 1px solid #374151; }
QMenu::item:selected { background-color: #2563eb; }
QListWidget#SearchSuggestionPopup {
    background-color: #1f2937; color: #f3f4f6; border: 1px solid #3b82f6; border-radius: 6px; padding: 4px; outline: none;
}
QListWidget#SearchSuggestionPopup::item { padding: 6px 8px; border-radius: 4px; }
QListWidget#SearchSuggestionPopup::item:hover { background-color: #374151; }
QListWidget#SearchSuggestionPopup::item:selected { background-color: #2563eb; color: #ffffff; }
QPushButton#SearchDropBtn { padding: 0px; font-size: 11pt; }
"""


def resolve_effective_theme(theme_mode: str) -> str:
    """Resolve 'system' to 'light' or 'dark' using Qt colorScheme."""
    mode = (theme_mode or "system").strip().lower()
    if mode in ("light", "dark"):
        return mode
    app = QGuiApplication.instance()
    if app is not None:
        hints = app.styleHints()
        if hasattr(hints, "colorScheme") and hints.colorScheme() == Qt.ColorScheme.Dark:
            return "dark"
    return "light"


def get_stylesheet(theme_mode: str) -> str:
    """Return the QSS stylesheet for 'light', 'dark', or 'system'."""
    return DARK_QSS if resolve_effective_theme(theme_mode) == "dark" else LIGHT_QSS
