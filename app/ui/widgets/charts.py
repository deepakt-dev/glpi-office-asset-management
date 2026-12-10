"""Lightweight QPainter offline charts for Light and Dark themes (zero external dependencies)."""

from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QFrame, QLabel, QVBoxLayout, QWidget

PALETTE = [
    "#2563eb", "#0d9488", "#d97706", "#7c3aed",
    "#059669", "#dc2626", "#0284c7", "#4f46e5",
    "#64748b", "#db2777",
]


class HorizontalBarChartWidget(QFrame):
    """Render clean horizontal bars with labels and live counts from SQLite."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("class", "Card")
        self.setObjectName("ChartCard")
        self._title = title
        self._data: list[tuple[str, int]] = []
        self.setMinimumHeight(210)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        lbl = QLabel(title)
        lbl.setStyleSheet("font-weight: 700; font-size: 10.5pt;")
        layout.addWidget(lbl)
        self._canvas = _BarCanvas(self)
        layout.addWidget(self._canvas, 1)

    def set_data(self, items: list[tuple[str, int]]) -> None:
        self._data = items[:10]
        self._canvas.set_data(self._data)


class _BarCanvas(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._data: list[tuple[str, int]] = []

    def set_data(self, items: list[tuple[str, int]]) -> None:
        self._data = items
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        rect = self.rect()
        text_color = self.palette().text().color()
        muted = QColor(text_color)
        muted.setAlpha(150)

        if not self._data:
            p.setPen(muted)
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, "No inventory records yet")
            return

        max_val = max(v for _, v in self._data) or 1
        n = len(self._data)
        row_h = min(28, max(18, (rect.height() - 8) // max(n, 1)))
        label_w = min(145, int(rect.width() * 0.38))
        val_w = 42
        bar_max_w = max(30, rect.width() - label_w - val_w - 16)

        font = QFont(p.font())
        font.setPointSize(9)
        p.setFont(font)

        for idx, (label, val) in enumerate(self._data):
            y = 4 + idx * row_h
            # Label
            p.setPen(text_color)
            short_lbl = label if len(label) <= 20 else label[:18] + "…"
            p.drawText(QRectF(0, y, label_w - 6, row_h), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, short_lbl)

            # Bar background
            bar_x = label_w
            bar_y = y + 5
            bar_h = max(8, row_h - 10)
            track_col = QColor(148, 163, 184, 45)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(track_col)
            p.drawRoundedRect(QRectF(bar_x, bar_y, bar_max_w, bar_h), 4, 4)

            # Bar fill
            fill_w = max(4.0, (val / max_val) * bar_max_w) if val > 0 else 0.0
            p.setBrush(QColor(PALETTE[idx % len(PALETTE)]))
            p.drawRoundedRect(QRectF(bar_x, bar_y, fill_w, bar_h), 4, 4)

            # Value
            p.setPen(text_color)
            p.drawText(
                QRectF(bar_x + bar_max_w + 6, y, val_w, row_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                str(val),
            )
