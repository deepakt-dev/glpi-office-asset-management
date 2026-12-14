"""Non-blocking searchable dropdown & autocomplete widgets preserving Light/Dark themes and Qt focus."""

from __future__ import annotations

import logging
from typing import Any, Callable

from PySide6.QtCore import QEvent, QObject, QPoint, QRunnable, Qt, QThreadPool, QTimer, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QWidget,
)

log = logging.getLogger(__name__)


def rank_search_items(
    items: list[dict[str, Any]],
    query: str,
) -> list[dict[str, Any]]:
    """
    Case-insensitive 4-tier priority ranking:
      0 = Primary (Name) begins with query
      1 = Secondary (Employee ID / Code) begins with query
      2 = Primary (Name) contains query
      3 = Secondary / Extra metadata contains query
    Deduplicates by non-None 'data' ID and filters out sentinel (data is None) when query is non-empty.
    """
    q = (query or "").strip().lower()
    seen_ids: set[Any] = set()
    if not q:
        out: list[dict[str, Any]] = []
        for it in items:
            d = it.get("data")
            if d is not None:
                if d in seen_ids:
                    continue
                seen_ids.add(d)
            out.append(it)
        return out

    scored: list[tuple[int, str, dict[str, Any]]] = []
    for it in items:
        d = it.get("data")
        if d is None:
            continue
        if d in seen_ids:
            continue
        label = str(it.get("label") or "")
        primary = str(it.get("primary") or label).strip().lower()
        secondary = str(it.get("secondary") or "").strip().lower()
        id_str = str(d).strip().lower()
        extra = str(it.get("search_text") or label).strip().lower()

        if primary.startswith(q):
            tier = 0
        elif (secondary and secondary.startswith(q)) or id_str.startswith(q):
            tier = 1
        elif q in primary:
            tier = 2
        elif (secondary and q in secondary) or (q in id_str) or (q in extra):
            tier = 3
        else:
            continue
        seen_ids.add(d)
        scored.append((tier, primary, it))

    scored.sort(key=lambda x: (x[0], x[1]))
    return [x[2] for x in scored]


class _AsyncSearchSignals(QObject):
    """Qt signal carrier for thread-safe delivery back to main UI thread."""

    resultsReady = Signal(int, str, object, int, str)  # seq, query, matches, total, error


class _SearchWorker(QRunnable):
    """Background worker executing SQLite search off the Qt UI thread."""

    def __init__(
        self,
        seq: int,
        query: str,
        limit: int | None,
        query_fn: Callable[[str, int | None], tuple[list[dict[str, Any]], int]],
        signals: _AsyncSearchSignals,
    ) -> None:
        super().__init__()
        self.setAutoDelete(True)
        self.seq = seq
        self.query = query
        self.limit = limit
        self.query_fn = query_fn
        self.signals = signals

    def run(self) -> None:
        try:
            matches, total = self.query_fn(self.query, self.limit)
            self.signals.resultsReady.emit(self.seq, self.query, matches, total, "")
        except Exception as exc:  # pragma: no cover - defensive fallback
            log.warning("Autocomplete search query failed cleanly: %s", exc)
            self.signals.resultsReady.emit(self.seq, self.query, [], 0, str(exc))


class _SuggestionPopup(QListWidget):
    """
    Non-activating suggestion popup (Qt.Tool | FramelessWindowHint | WindowDoesNotAcceptFocus).
    Never steals keyboard or mouse grab from the owning QLineEdit while open.
    """

    itemChosen = Signal(QListWidgetItem)

    def __init__(self, owner: QWidget) -> None:
        super().__init__(owner)
        self._owner = owner
        self._filter_installed = False
        self.setObjectName("SearchSuggestionPopup")
        self.setWindowFlags(
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setFocusProxy(owner)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setWordWrap(True)
        self.setUniformItemSizes(False)
        self.setMaximumHeight(260)
        self.itemClicked.connect(self.itemChosen.emit)

    def showEvent(self, event: QEvent) -> None:
        super().showEvent(event)
        app = QApplication.instance()
        if app is not None and not self._filter_installed:
            app.installEventFilter(self)
            self._filter_installed = True

    def hideEvent(self, event: QEvent) -> None:
        app = QApplication.instance()
        if app is not None and self._filter_installed:
            app.removeEventFilter(self)
            self._filter_installed = False
        super().hideEvent(event)

    def eventFilter(self, obj: object, event: QEvent) -> bool:
        if self.isVisible() and event.type() == QEvent.Type.MouseButtonPress:
            gp = event.globalPosition().toPoint() if hasattr(event, "globalPosition") else None
            if gp is not None:
                w = QApplication.widgetAt(gp)
                inside_popup = w is not None and (w is self or self.isAncestorOf(w))
                inside_owner = w is not None and (w is self._owner or self._owner.isAncestorOf(w))
                if not inside_popup and not inside_owner:
                    self.hide()
        return False

    def adjust_geometry_below(self, min_width: int = 280) -> None:
        w = max(self._owner.width(), min_width)
        total_h = 10
        for i in range(self.count()):
            hint = self.sizeHintForRow(i)
            total_h += max(28, hint if hint > 0 else 28)
        h = min(260, max(38, total_h))
        self.resize(w, h)
        self.move(self._owner.mapToGlobal(QPoint(0, self._owner.height())))


class SearchableComboBox(QWidget):
    """
    Editable QComboBox replacement with live non-blocking autocomplete, 4-tier prefix-first
    ranking, max-5 initial suggestion cap, keyboard/mouse support, and SQLite DB ID storage.
    """

    currentIndexChanged = Signal(int)
    selectionChanged = Signal(object)

    def __init__(
        self,
        *,
        placeholder: str = "Type to search...",
        empty_text: str = "No matching results found",
        max_initial: int = 5,
        debounce_ms: int = 160,
        show_on_empty_click: bool = True,
        show_dropdown_button: bool = True,
        allow_show_all: bool = True,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._max_initial = max_initial
        self._empty_text = empty_text
        self._show_on_empty_click = show_on_empty_click
        self._allow_show_all = allow_show_all
        self._items: list[dict[str, Any]] = []
        self._current_index: int = -1
        self._signals_blocked: bool = False
        self._show_all: bool = False
        self._query_fn: Callable[[str, int | None], tuple[list[dict[str, Any]], int]] | None = None
        self._last_selected_text: str = ""
        self._request_seq: int = 0
        self._active_workers: set[_SearchWorker] = set()
        self._setting_text_programmatically: bool = False

        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)

        self.line_edit = QLineEdit()
        self.line_edit.setPlaceholderText(placeholder)
        self.line_edit.setClearButtonEnabled(True)
        self.line_edit.installEventFilter(self)
        self.line_edit.textEdited.connect(self._on_text_edited)
        self.line_edit.textChanged.connect(self._on_text_changed)
        lay.addWidget(self.line_edit, 1)

        self._drop_btn = QPushButton("▾")
        self._drop_btn.setObjectName("SearchDropBtn")
        self._drop_btn.setFixedWidth(28)
        self._drop_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._drop_btn.setToolTip("Show options")
        self._drop_btn.setVisible(show_dropdown_button)
        self._drop_btn.clicked.connect(self._toggle_popup)
        lay.addWidget(self._drop_btn)

        self._popup = _SuggestionPopup(self)
        self._popup.itemChosen.connect(self._on_popup_item_clicked)

        self._async_signals = _AsyncSearchSignals(self)
        self._async_signals.resultsReady.connect(self._on_async_results)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(debounce_ms)
        self._debounce.timeout.connect(self._dispatch_async_search)

    def blockSignals(self, block: bool) -> bool:  # type: ignore[override]
        prev = self._signals_blocked
        self._signals_blocked = block
        return prev

    def set_query_fn(self, query_fn: Callable[[str, int | None], tuple[list[dict[str, Any]], int]] | None) -> None:
        """Attach thread-safe SQLite query callback returning (items, total_matching)."""
        self._query_fn = query_fn

    def _set_line_edit_text(self, text: str) -> None:
        self._setting_text_programmatically = True
        try:
            self.line_edit.setText(text)
        finally:
            self._setting_text_programmatically = False

    def clear(self) -> None:
        self._request_seq += 1
        self._debounce.stop()
        self._items.clear()
        self._current_index = -1
        self._last_selected_text = ""
        self._set_line_edit_text("")
        self._popup.hide()

    def addItem(
        self,
        label: str,
        userData: Any = None,
        *,
        primary: str = "",
        secondary: str = "",
        search_text: str = "",
        popup_label: str = "",
        meta: dict[str, Any] | None = None,
    ) -> None:
        entry = {
            "label": label,
            "popup_label": popup_label or label,
            "data": userData,
            "primary": primary or label,
            "secondary": secondary,
            "search_text": search_text or f"{label} {secondary}".strip(),
            "meta": meta or {},
        }
        self._items.append(entry)
        if self._current_index == -1 and len(self._items) == 1 and userData is None:
            self.setCurrentIndex(0)

    def count(self) -> int:
        return len(self._items)

    def itemData(self, index: int) -> Any:
        if 0 <= index < len(self._items):
            return self._items[index]["data"]
        return None

    def itemText(self, index: int) -> str:
        if 0 <= index < len(self._items):
            return str(self._items[index]["label"])
        return ""

    def itemMeta(self, index: int) -> dict[str, Any]:
        if 0 <= index < len(self._items):
            return dict(self._items[index].get("meta") or {})
        return {}

    def findData(self, data: Any) -> int:
        for i, it in enumerate(self._items):
            if it["data"] == data:
                return i
        return -1

    def currentIndex(self) -> int:
        return self._current_index

    def currentData(self) -> Any:
        return self.itemData(self._current_index)

    def currentText(self) -> str:
        return self.itemText(self._current_index)

    def currentMeta(self) -> dict[str, Any]:
        return self.itemMeta(self._current_index)

    def setCurrentIndex(self, index: int) -> None:
        if not (0 <= index < len(self._items)):
            prev_idx = self._current_index
            self._current_index = -1
            self._last_selected_text = ""
            self._set_line_edit_text("")
            if prev_idx != -1 and not self._signals_blocked:
                self.currentIndexChanged.emit(-1)
                self.selectionChanged.emit(None)
            return
        changed = index != self._current_index
        item = self._items[index]
        self._current_index = index
        if item["data"] is None:
            # Keep None sentinels represented cleanly by placeholder so typing starts fresh
            self._last_selected_text = ""
            self._set_line_edit_text("")
        else:
            lbl = str(item["label"])
            self._last_selected_text = lbl
            self._set_line_edit_text(lbl)
        if changed and not self._signals_blocked:
            self.currentIndexChanged.emit(index)
            self.selectionChanged.emit(item["data"])

    def setCurrentData(self, data: Any) -> bool:
        idx = self.findData(data)
        if idx >= 0:
            self.setCurrentIndex(idx)
            return True
        if data is not None and self._query_fn is not None:
            matches, _ = self._query_fn("", None)
            for it in matches:
                if it.get("data") == data:
                    self._items.append(it)
                    self.setCurrentIndex(len(self._items) - 1)
                    return True
        return False

    def current_suggestions(self, query: str | None = None, *, limit: int | None = None) -> tuple[list[dict[str, Any]], int]:
        """Compute ranked matching suggestions and total match count (also usable by tests)."""
        q = self.line_edit.text() if query is None else query
        cap = limit if limit is not None else (None if self._show_all else self._max_initial)
        if self._query_fn is not None:
            return self._query_fn(q, cap)
        ranked = rank_search_items(self._items, q)
        total = len(ranked)
        return (ranked if cap is None else ranked[:cap]), total

    def _toggle_popup(self) -> None:
        if self._popup.isVisible():
            self._popup.hide()
            return
        self._show_all = False
        self.line_edit.setFocus()
        self._refresh_suggestions(query_override="")

    def _clear_selection_state(self) -> None:
        self._request_seq += 1
        self._debounce.stop()
        none_idx = self.findData(None)
        target_idx = none_idx if none_idx >= 0 else -1
        prev_data = self.currentData()
        self._current_index = target_idx
        self._last_selected_text = ""
        if prev_data is not None and not self._signals_blocked:
            self.currentIndexChanged.emit(target_idx)
            self.selectionChanged.emit(None)
        self._popup.hide()

    def _on_text_changed(self, text: str) -> None:
        # Handle built-in QLineEdit clear ('×') button or programmatic clear() synchronously
        if self._setting_text_programmatically:
            return
        if not text.strip():
            self._clear_selection_state()

    def _on_text_edited(self, text: str) -> None:
        self._show_all = False
        if not text.strip():
            self._clear_selection_state()
            return

        if self._query_fn is not None:
            self._request_seq += 1
            self._debounce.start()
        else:
            self._refresh_suggestions()

    def _dispatch_async_search(self) -> None:
        if self._query_fn is None:
            return
        q = self.line_edit.text()
        if not q.strip():
            return
        self._request_seq += 1
        seq = self._request_seq
        cap = None if self._show_all else self._max_initial
        worker = _SearchWorker(seq, q, cap, self._query_fn, self._async_signals)
        worker.setAutoDelete(False)
        self._active_workers.add(worker)
        QThreadPool.globalInstance().start(worker)

    def _on_async_results(self, seq: int, query: str, matches: object, total: int, err: str) -> None:
        # Prune completed worker references cleanly
        if self._active_workers:
            self._active_workers = {w for w in self._active_workers if w.seq > seq}
        if seq != self._request_seq:
            return
        if err:
            self._populate_popup(query, [], 0, error_msg="Search error — check local database")
            return
        self._populate_popup(query, list(matches), total)  # type: ignore[arg-type]

    def _refresh_suggestions(self, query_override: str | None = None) -> None:
        self._request_seq += 1
        self._debounce.stop()
        q = self.line_edit.text() if query_override is None else query_override
        try:
            matches, total = self.current_suggestions(q)
            self._populate_popup(q, matches, total)
        except Exception as exc:  # pragma: no cover - defensive fallback
            log.warning("Suggestion lookup error: %s", exc)
            self._populate_popup(q, [], 0, error_msg="Search error — check local database")

    def _populate_popup(
        self,
        query: str,
        matches: list[dict[str, Any]],
        total: int,
        *,
        error_msg: str = "",
    ) -> None:
        self._popup.clear()
        seen_datas: set[Any] = set()
        deduped: list[dict[str, Any]] = []
        for it in matches:
            d = it.get("data")
            marker = ("__none__" if d is None else d)
            if marker in seen_datas:
                continue
            seen_datas.add(marker)
            deduped.append(it)

        if error_msg:
            err_item = QListWidgetItem(error_msg)
            err_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._popup.addItem(err_item)
        elif not deduped:
            if (query or "").strip():
                empty_item = QListWidgetItem(self._empty_text)
                empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
                self._popup.addItem(empty_item)
            else:
                self._popup.hide()
                return
        else:
            for it in deduped:
                item = QListWidgetItem(str(it.get("popup_label") or it["label"]))
                item.setData(Qt.ItemDataRole.UserRole, ("select", it))
                self._popup.addItem(item)
            if self._allow_show_all and not self._show_all and total > len(deduped):
                more_item = QListWidgetItem(f"Show all {total} matching results...")
                more_item.setData(Qt.ItemDataRole.UserRole, ("show_all", query))
                self._popup.addItem(more_item)

        self._popup.adjust_geometry_below(min_width=280)
        if not self._popup.isVisible():
            self._popup.show()
        self.line_edit.setFocus()
        if self._popup.count() > 0 and self._popup.item(0).flags() & Qt.ItemFlag.ItemIsSelectable:
            self._popup.setCurrentRow(0)

    def _on_popup_item_clicked(self, item: QListWidgetItem) -> None:
        payload = item.data(Qt.ItemDataRole.UserRole)
        if not payload:
            return
        kind, val = payload
        if kind == "show_all":
            self._show_all = True
            self._refresh_suggestions(query_override=str(val))
            return
        if kind == "select":
            self._select_entry(val)

    def _select_entry(self, entry: dict[str, Any]) -> None:
        target_data = entry.get("data")
        idx = self.findData(target_data)
        if idx < 0:
            self._items.append(entry)
            idx = len(self._items) - 1
        self._popup.hide()
        self.setCurrentIndex(idx)
        self.line_edit.setFocus()

    def eventFilter(self, obj: object, event: QEvent) -> bool:
        if obj is self.line_edit:
            etype = event.type()
            if etype == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
                key = event.key()
                if key == Qt.Key.Key_Down:
                    if not self._popup.isVisible():
                        if self.line_edit.text().strip() or self._show_on_empty_click:
                            self._show_all = False
                            self._refresh_suggestions(query_override="" if not self.line_edit.text().strip() else None)
                    else:
                        nxt = min(self._popup.count() - 1, self._popup.currentRow() + 1)
                        self._popup.setCurrentRow(nxt)
                    return True
                if key == Qt.Key.Key_Up:
                    if self._popup.isVisible():
                        prv = max(0, self._popup.currentRow() - 1)
                        self._popup.setCurrentRow(prv)
                    return True
                if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                    if self._popup.isVisible() and self._popup.currentItem() is not None:
                        self._on_popup_item_clicked(self._popup.currentItem())
                        return True
                if key == Qt.Key.Key_Escape:
                    self._request_seq += 1
                    self._debounce.stop()
                    if self._popup.isVisible():
                        self._popup.hide()
                    self._set_line_edit_text(self._last_selected_text)
                    return True
            elif etype == QEvent.Type.MouseButtonPress:
                if self._show_on_empty_click and not self.line_edit.text().strip() and not self._popup.isVisible():
                    self._show_all = False
                    self._refresh_suggestions(query_override="")
            elif etype == QEvent.Type.FocusOut:
                # Delay slightly so clicking inside non-activating popup runs itemClicked before restoring text
                QTimer.singleShot(140, self._handle_focus_lost)
        return super().eventFilter(obj, event)

    def _handle_focus_lost(self) -> None:
        if self.line_edit.hasFocus():
            return
        self._popup.hide()
        # Never retain arbitrary unrecognised text; restore verified selection display cleanly
        if self.line_edit.text() != self._last_selected_text:
            self._set_line_edit_text(self._last_selected_text)


class AssetSearchEdit(QLineEdit):
    """
    QLineEdit drop-in for main asset list search providing non-blocking debounced autocomplete
    suggestions without interfering with existing live table filtering or sorting.
    """

    suggestionActivated = Signal(int)  # asset database ID

    def __init__(self, placeholder: str = "", debounce_ms: int = 160, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        if placeholder:
            self.setPlaceholderText(placeholder)
        self.setClearButtonEnabled(True)
        self._query_fn: Callable[[str, int | None], tuple[list[dict[str, Any]], int]] | None = None
        self._max_initial = 5
        self._show_all = False
        self._request_seq = 0
        self._active_workers: set[_SearchWorker] = set()

        self._popup = _SuggestionPopup(self)
        self._popup.itemChosen.connect(self._on_item_chosen)

        self._async_signals = _AsyncSearchSignals(self)
        self._async_signals.resultsReady.connect(self._on_async_results)

        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(debounce_ms)
        self._timer.timeout.connect(self._dispatch_async_search)

        self.textEdited.connect(self._on_edited)

    def set_query_fn(self, query_fn: Callable[[str, int | None], tuple[list[dict[str, Any]], int]]) -> None:
        self._query_fn = query_fn

    def _on_edited(self, text: str) -> None:
        self._show_all = False
        self._request_seq += 1
        if not text.strip():
            self._timer.stop()
            self._popup.hide()
            return
        self._timer.start()

    def current_suggestions(self, query: str | None = None, *, limit: int | None = None) -> tuple[list[dict[str, Any]], int]:
        if self._query_fn is None:
            return [], 0
        q = self.text() if query is None else query
        cap = limit if limit is not None else (None if self._show_all else self._max_initial)
        return self._query_fn(q, cap)

    def _dispatch_async_search(self) -> None:
        q = self.text().strip()
        if not q or self._query_fn is None:
            self._popup.hide()
            return
        self._request_seq += 1
        seq = self._request_seq
        cap = None if self._show_all else self._max_initial
        worker = _SearchWorker(seq, q, cap, self._query_fn, self._async_signals)
        worker.setAutoDelete(False)
        self._active_workers.add(worker)
        QThreadPool.globalInstance().start(worker)

    def _on_async_results(self, seq: int, query: str, rows: object, total: int, err: str) -> None:
        if self._active_workers:
            self._active_workers = {w for w in self._active_workers if w.seq > seq}
        if seq != self._request_seq:
            return
        if err:
            self._popup.hide()
            return
        self._populate_asset_popup(query, list(rows), total)  # type: ignore[arg-type]

    def _refresh_suggestions(self, query_override: str | None = None) -> None:
        self._request_seq += 1
        self._timer.stop()
        q = (self.text() if query_override is None else query_override).strip()
        if not q or self._query_fn is None:
            self._popup.hide()
            return
        rows, total = self.current_suggestions(q)
        self._populate_asset_popup(q, rows, total)

    def _populate_asset_popup(self, q: str, rows: list[dict[str, Any]], total: int) -> None:
        self._popup.clear()
        if not rows:
            empty_item = QListWidgetItem("No matching assets found")
            empty_item.setFlags(Qt.ItemFlag.NoItemFlags)
            self._popup.addItem(empty_item)
        else:
            for r in rows:
                parts = [str(r.get("asset_tag") or "")]
                mfr_mdl = " ".join(x for x in (r.get("manufacturer", ""), r.get("model", "")) if x).strip()
                if mfr_mdl:
                    parts.append(mfr_mdl)
                if r.get("serial_number"):
                    parts.append(f"SN:{r['serial_number']}")
                if r.get("employee_name"):
                    emp_disp = r["employee_name"]
                    if r.get("employee_code"):
                        emp_disp += f" ({r['employee_code']})"
                    parts.append(emp_disp)
                elif r.get("department_name"):
                    parts.append(r["department_name"])
                item = QListWidgetItem("  •  ".join(p for p in parts if p))
                item.setData(Qt.ItemDataRole.UserRole, ("asset", int(r["id"])))
                self._popup.addItem(item)
            if not self._show_all and total > len(rows):
                more = QListWidgetItem(f"Show all {total} matching assets...")
                more.setData(Qt.ItemDataRole.UserRole, ("show_all", q))
                self._popup.addItem(more)

        self._popup.adjust_geometry_below(min_width=440)
        if not self._popup.isVisible():
            self._popup.show()
        self.setFocus()

    def _on_item_chosen(self, item: QListWidgetItem) -> None:
        payload = item.data(Qt.ItemDataRole.UserRole)
        if not payload:
            return
        kind, val = payload
        if kind == "show_all":
            self._show_all = True
            self._refresh_suggestions(query_override=str(val))
            return
        if kind == "asset":
            self._popup.hide()
            self.suggestionActivated.emit(int(val))

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if self._popup.isVisible():
            if key == Qt.Key.Key_Down:
                nxt = min(self._popup.count() - 1, self._popup.currentRow() + 1)
                self._popup.setCurrentRow(nxt)
                return
            if key == Qt.Key.Key_Up:
                prv = max(0, self._popup.currentRow() - 1)
                self._popup.setCurrentRow(prv)
                return
            if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._popup.currentItem() is not None:
                self._on_item_chosen(self._popup.currentItem())
                return
            if key == Qt.Key.Key_Escape:
                self._request_seq += 1
                self._timer.stop()
                self._popup.hide()
                return
        super().keyPressEvent(event)
