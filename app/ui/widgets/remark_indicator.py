"""Status-driven Green (#16A34A) and Red (#DC2626) remark indicator helpers.

Only two indicator colours are used:
- GREEN (#16A34A): Asset has remarks/notes AND status is 'Available'.
- RED (#DC2626): Asset has remarks/notes AND status is 'Retired' or 'Assigned' (Given/Issued).
No remark or unmapped status -> no indicator (never grey, blue, yellow, or placeholder dots).
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

REMARK_COLOR_META: dict[str, tuple[str, str]] = {
    "green": ("#16A34A", "Available"),
    "red": ("#DC2626", "Retired / Assigned"),
}


def get_status_remark_indicator(status: str, *, has_remark: bool) -> tuple[str, str, str] | None:
    """
    Return (color_key, hex_color, accessible_label) when the asset has at least one remark/note
    and its current status maps explicitly to Green (Available) or Red (Retired / Assigned).
    Returns None when there is no remark or when the status has no defined colour mapping.
    """
    if not has_remark:
        return None
    st = (status or "").strip().lower()
    if st == "available":
        return ("green", "#16A34A", "Available (Green)")
    if st == "retired":
        return ("red", "#DC2626", "Retired (Red)")
    if st in ("assigned", "given", "issued"):
        return ("red", "#DC2626", "Assigned / Issued (Red)")
    return None


def get_remark_meta(color_key: str) -> tuple[str, str] | None:
    return REMARK_COLOR_META.get((color_key or "").strip().lower())


def make_status_remark_dot_icon(status: str, *, has_remark: bool, size: int = 12) -> QIcon | None:
    """Create a circular Green/Red QIcon strictly when has_remark is True and status is Green/Red."""
    ind = get_status_remark_indicator(status, has_remark=has_remark)
    if ind is None:
        return None
    return _draw_dot_icon(ind[1], size=size)


def make_remark_dot_icon(color_key: str, size: int = 12) -> QIcon | None:
    """Create a circular QIcon only for explicit 'green' or 'red' keys."""
    meta = get_remark_meta(color_key)
    if meta is None:
        return None
    return _draw_dot_icon(meta[0], size=size)


def _draw_dot_icon(hex_col: str, size: int = 12) -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setBrush(QColor(hex_col))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawEllipse(1, 1, size - 2, size - 2)
    painter.end()
    return QIcon(pix)
