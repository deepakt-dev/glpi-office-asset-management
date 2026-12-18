"""Shared QTableWidget configuration helpers for readable, non-truncated Asset IDs."""

from __future__ import annotations

from typing import Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QHeaderView,
    QMenu,
    QTableWidget,
)


def configure_asset_id_table(
    table: QTableWidget,
    id_columns: Sequence[int] = (0,),
    *,
    min_id_width: int = 235,
    min_other_width: int = 120,
    stretch_last: bool = False,
) -> None:
    """Configure a QTableWidget so complete Asset IDs never truncate with ellipses."""
    table.setTextElideMode(Qt.TextElideMode.ElideNone)
    table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
    hdr = table.horizontalHeader()
    hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
    hdr.setStretchLastSection(stretch_last)
    id_set = set(id_columns)
    for col in range(table.columnCount()):
        if col in id_set:
            table.setColumnWidth(col, min_id_width)
        elif table.columnWidth(col) < min_other_width:
            table.setColumnWidth(col, min_other_width)


def resize_asset_id_columns(
    table: QTableWidget,
    id_columns: Sequence[int] = (0,),
    *,
    min_id_width: int = 235,
    max_id_width: int = 440,
    min_other_width: int = 110,
    max_other_width: int = 240,
) -> None:
    """Resize columns after row population so Asset IDs always render completely without clipping."""
    fm = table.fontMetrics()
    id_set = set(id_columns)
    for col in range(table.columnCount()):
        if table.isColumnHidden(col):
            continue
        hdr_item = table.horizontalHeaderItem(col)
        max_w = fm.horizontalAdvance(hdr_item.text()) + 28 if hdr_item else 80
        for row in range(table.rowCount()):
            it = table.item(row, col)
            if it is not None and it.text():
                w = fm.horizontalAdvance(it.text()) + 34
                if w > max_w:
                    max_w = w
        if col in id_set:
            final_w = max(min_id_width, min(max_id_width, max_w))
        else:
            final_w = max(min_other_width, min(max_other_width, max_w))
        table.setColumnWidth(col, final_w)


def install_asset_id_copy_menu(table: QTableWidget, id_column: int = 0) -> None:
    """Attach a right-click 'Copy Asset ID' context menu to a table."""
    table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

    def _on_ctx(pos) -> None:
        idx = table.indexAt(pos)
        if not idx.isValid():
            return
        item = table.item(idx.row(), id_column)
        if item is None:
            return
        asset_tag = item.text().strip()
        if not asset_tag:
            return
        menu = QMenu(table)
        act_copy = menu.addAction(f"Copy Asset ID: {asset_tag}")
        chosen = menu.exec(table.viewport().mapToGlobal(pos))
        if chosen == act_copy:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(asset_tag)

    table.customContextMenuRequested.connect(_on_ctx)
