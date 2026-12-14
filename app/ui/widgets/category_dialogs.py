"""Dialogs for creating, renaming, and safely deleting custom asset categories and subcategories."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)


STANDARD_CATEGORY_ICONS: list[tuple[str, str]] = [
    ("📁", "📁 Standard Folder (Default)"),
    ("📦", "📦 Equipment / Hardware"),
    ("💻", "💻 Computing"),
    ("🖨", "🖨 Printing & Imaging"),
    ("🔌", "🔌 Peripherals & Accessories"),
    ("🌐", "🌐 Networking"),
    ("🔋", "🔋 Power & Electrical"),
    ("💾", "💾 Storage"),
    ("🎤", "🎤 AV / Conferencing"),
    ("🔧", "🔧 Tools & Instrumentation"),
    ("__custom__", "Custom Icon / Symbol..."),
]


class CategoryFormDialog(QDialog):
    """Create or rename a main asset category."""

    def __init__(
        self,
        *,
        existing: dict[str, Any] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._existing = existing
        is_edit = existing is not None
        self.setWindowTitle("Rename / Edit Main Category" if is_edit else "Add Main Category")
        self.setMinimumWidth(420)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        self.name_edit = QLineEdit(str(existing.get("name", "")) if existing else "")
        self.name_edit.setPlaceholderText("e.g., Audio Visual, Laboratory Equipment, Security")
        form.addRow("Category Name *:", self.name_edit)

        self.desc_edit = QLineEdit(str(existing.get("description", "")) if existing else "")
        self.desc_edit.setPlaceholderText("Optional description or usage notes")
        form.addRow("Description:", self.desc_edit)

        icon_row = QHBoxLayout()
        self.icon_combo = QComboBox()
        for val, lbl in STANDARD_CATEGORY_ICONS:
            self.icon_combo.addItem(lbl, val)
        self.custom_icon_edit = QLineEdit()
        self.custom_icon_edit.setPlaceholderText("Symbol")
        self.custom_icon_edit.setMaximumWidth(90)
        self.custom_icon_edit.setVisible(False)
        self.icon_combo.currentIndexChanged.connect(self._on_icon_mode_changed)
        icon_row.addWidget(self.icon_combo, 1)
        icon_row.addWidget(self.custom_icon_edit)
        form.addRow("Sidebar Icon:", icon_row)

        if existing and existing.get("icon_text"):
            cur_icon = str(existing["icon_text"])
            idx = self.icon_combo.findData(cur_icon)
            if idx >= 0:
                self.icon_combo.setCurrentIndex(idx)
            else:
                cidx = self.icon_combo.findData("__custom__")
                if cidx >= 0:
                    self.icon_combo.setCurrentIndex(cidx)
                self.custom_icon_edit.setText(cur_icon)

        self.has_subs_chk = QCheckBox("Allow child subcategories under this category")
        self.has_subs_chk.setChecked(True if not existing else bool(int(existing.get("has_subcategories", 1))))
        if is_edit:
            self.has_subs_chk.setEnabled(False)
        form.addRow("", self.has_subs_chk)

        root.addLayout(form)

        hint = QLabel("Custom categories appear immediately in the sidebar, Add/Edit Asset forms, filters, and reports.")
        hint.setWordWrap(True)
        hint.setProperty("class", "Muted")
        root.addWidget(hint)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def _on_icon_mode_changed(self) -> None:
        is_custom = self.icon_combo.currentData() == "__custom__"
        self.custom_icon_edit.setVisible(is_custom)
        if is_custom:
            self.custom_icon_edit.setFocus()

    def _accept(self) -> None:
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Validation", "Category name cannot be empty.")
            self.name_edit.setFocus()
            return
        if self.icon_combo.currentData() == "__custom__" and not self.custom_icon_edit.text().strip():
            QMessageBox.warning(self, "Validation", "Enter a custom icon symbol or choose a standard icon.")
            self.custom_icon_edit.setFocus()
            return
        self.accept()

    def values(self) -> tuple[str, str, str, bool]:
        icon_val = str(self.icon_combo.currentData() or "📁")
        if icon_val == "__custom__":
            icon_val = self.custom_icon_edit.text().strip()[:4] or "📁"
        return (
            self.name_edit.text().strip(),
            self.desc_edit.text().strip(),
            icon_val,
            self.has_subs_chk.isChecked(),
        )


class SubcategoryFormDialog(QDialog):
    """Create or rename a child subcategory under a parent category."""

    def __init__(
        self,
        categories: list[dict[str, Any]],
        *,
        default_category_id: int | None = None,
        existing: dict[str, Any] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._existing = existing
        is_edit = existing is not None
        self.setWindowTitle("Rename Subcategory" if is_edit else "Add Subcategory")
        self.setMinimumWidth(400)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        form = QFormLayout()
        form.setSpacing(8)

        self.parent_combo = QComboBox()
        for c in categories:
            if str(c.get("slug", "")) == "uncategorized" and not is_edit:
                continue
            self.parent_combo.addItem(str(c["name"]), int(c["id"]))

        target_cid = int(existing["category_id"]) if existing and existing.get("category_id") else default_category_id
        if target_cid is not None:
            idx = self.parent_combo.findData(int(target_cid))
            if idx >= 0:
                self.parent_combo.setCurrentIndex(idx)
        if is_edit:
            self.parent_combo.setEnabled(False)
        form.addRow("Parent Category *:", self.parent_combo)

        self.name_edit = QLineEdit(str(existing.get("name", "")) if existing else "")
        self.name_edit.setPlaceholderText("e.g., Podiums, Barcode Printers, Smart Boards")
        form.addRow("Subcategory Name *:", self.name_edit)

        self.desc_edit = QLineEdit(str(existing.get("description", "")) if existing else "")
        self.desc_edit.setPlaceholderText("Optional description")
        form.addRow("Description:", self.desc_edit)

        root.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def _accept(self) -> None:
        if self.parent_combo.currentData() is None:
            QMessageBox.warning(self, "Validation", "Please choose a parent category.")
            return
        if not self.name_edit.text().strip():
            QMessageBox.warning(self, "Validation", "Subcategory name cannot be empty.")
            self.name_edit.setFocus()
            return
        self.accept()

    def values(self) -> tuple[int, str, str]:
        return (
            int(self.parent_combo.currentData()),
            self.name_edit.text().strip(),
            self.desc_edit.text().strip(),
        )


class DeleteCategoryDialog(QDialog):
    """Confirm deleting a category or subcategory, requiring asset reassignment if non-empty."""

    def __init__(
        self,
        *,
        kind: str,  # "category" or "subcategory"
        item_name: str,
        asset_count: int,
        target_options: list[tuple[str, tuple[int | None, int | None, bool]]],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.kind = kind
        self.asset_count = int(asset_count)
        self.setWindowTitle(f"Delete {'Category' if kind == 'category' else 'Subcategory'}")
        self.setMinimumWidth(440)

        root = QVBoxLayout(self)
        root.setSpacing(10)

        if self.asset_count > 0:
            msg = QLabel(
                f"<b>{item_name}</b> currently contains <b>{self.asset_count}</b> active asset(s).<br>"
                "Assets cannot be orphaned or deleted silently. Choose where to reassign them before deletion:"
            )
            msg.setWordWrap(True)
            root.addWidget(msg)

            self.target_combo = QComboBox()
            for lbl, payload in target_options:
                self.target_combo.addItem(lbl, payload)
            root.addWidget(self.target_combo)
        else:
            msg = QLabel(
                f"No active assets are assigned to <b>{item_name}</b>.<br>"
                "Do you want to delete it permanently?"
            )
            msg.setWordWrap(True)
            root.addWidget(msg)
            self.target_combo = None

        btns = QDialogButtonBox()
        confirm_btn = btns.addButton(
            "Reassign & Delete" if self.asset_count > 0 else "Delete",
            QDialogButtonBox.ButtonRole.AcceptRole,
        )
        confirm_btn.setProperty("danger", "true")
        btns.addButton(QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._accept)
        btns.rejected.connect(self.reject)
        root.addWidget(btns)

    def _accept(self) -> None:
        if self.asset_count > 0 and (self.target_combo is None or self.target_combo.count() == 0):
            QMessageBox.warning(self, "Cannot Delete", "No valid reassignment target is available.")
            return
        self.accept()

    def reassignment_target(self) -> tuple[int | None, int | None, bool]:
        if self.target_combo is None or self.target_combo.count() == 0:
            return (None, None, False)
        return self.target_combo.currentData()


def run_add_category_dialog(parent: QWidget | None, assets_repo: Any) -> int | None:
    dlg = CategoryFormDialog(parent=parent)
    while dlg.exec():
        name, desc, icon_text, has_subs = dlg.values()
        try:
            return int(assets_repo.add_category(name, has_subcategories=has_subs, description=desc, icon_text=icon_text))
        except ValueError as exc:
            QMessageBox.warning(dlg, "Duplicate / Invalid Category", str(exc))
    return None


def run_rename_category_dialog(parent: QWidget | None, assets_repo: Any, cat: dict[str, Any]) -> bool:
    if str(cat.get("slug", "")) == "uncategorized":
        QMessageBox.information(parent, "Protected Category", "The built-in Uncategorized bucket cannot be renamed.")
        return False
    dlg = CategoryFormDialog(existing=cat, parent=parent)
    while dlg.exec():
        name, desc, icon_text, _ = dlg.values()
        try:
            assets_repo.rename_category(int(cat["id"]), name, description=desc, icon_text=icon_text)
            return True
        except ValueError as exc:
            QMessageBox.warning(dlg, "Invalid Category Name", str(exc))
    return False


def run_delete_category_dialog(parent: QWidget | None, assets_repo: Any, cat: dict[str, Any]) -> bool:
    cid = int(cat["id"])
    if int(cat.get("is_system", 1)) == 1:
        QMessageBox.information(parent, "Built-in Category", f"'{cat['name']}' is a built-in category and cannot be deleted.")
        return False
    count = int(assets_repo.count_category_assets(cid))
    options: list[tuple[str, tuple[int | None, int | None, bool]]] = []
    if count > 0:
        for other in assets_repo.list_categories(active_only=True):
            oid = int(other["id"])
            if oid == cid:
                continue
            options.append((f"{other['name']} (Category)", (oid, None, False)))
            for sub in assets_repo.list_subcategories(category_id=oid, active_only=True):
                options.append((f"{other['name']}  \u2192  {sub['name']}", (oid, int(sub["id"]), False)))
    dlg = DeleteCategoryDialog(
        kind="category",
        item_name=str(cat["name"]),
        asset_count=count,
        target_options=options,
        parent=parent,
    )
    if not dlg.exec():
        return False
    target_cid, target_sid, _ = dlg.reassignment_target()
    try:
        assets_repo.delete_category(cid, reassign_to_category_id=target_cid, reassign_to_subcategory_id=target_sid)
        return True
    except ValueError as exc:
        QMessageBox.warning(parent, "Cannot Delete Category", str(exc))
        return False


def run_add_subcategory_dialog(
    parent: QWidget | None,
    assets_repo: Any,
    default_category_id: int | None = None,
) -> tuple[int, int] | None:
    cats = assets_repo.list_categories(active_only=True)
    dlg = SubcategoryFormDialog(cats, default_category_id=default_category_id, parent=parent)
    while dlg.exec():
        cid, name, desc = dlg.values()
        try:
            sid = int(assets_repo.add_subcategory(cid, name, description=desc))
            return (cid, sid)
        except ValueError as exc:
            QMessageBox.warning(dlg, "Duplicate / Invalid Subcategory", str(exc))
    return None


def run_rename_subcategory_dialog(parent: QWidget | None, assets_repo: Any, sub: dict[str, Any]) -> bool:
    cats = assets_repo.list_categories(active_only=True)
    dlg = SubcategoryFormDialog(cats, existing=sub, parent=parent)
    while dlg.exec():
        _, name, desc = dlg.values()
        try:
            assets_repo.rename_subcategory(int(sub["id"]), name, description=desc)
            return True
        except ValueError as exc:
            QMessageBox.warning(dlg, "Invalid Subcategory Name", str(exc))
    return False


def run_delete_subcategory_dialog(
    parent: QWidget | None,
    assets_repo: Any,
    parent_cat: dict[str, Any],
    sub: dict[str, Any],
) -> bool:
    sid = int(sub["id"])
    cid = int(parent_cat["id"])
    count = int(assets_repo.count_subcategory_assets(sid))
    options: list[tuple[str, tuple[int | None, int | None, bool]]] = []
    if count > 0:
        for other in assets_repo.list_subcategories(category_id=cid, active_only=True):
            oid = int(other["id"])
            if oid == sid:
                continue
            options.append((f"{parent_cat['name']}  \u2192  {other['name']}", (cid, oid, False)))
        options.append((f"Keep directly under '{parent_cat['name']}' (No subcategory)", (cid, None, True)))
    dlg = DeleteCategoryDialog(
        kind="subcategory",
        item_name=str(sub["name"]),
        asset_count=count,
        target_options=options,
        parent=parent,
    )
    if not dlg.exec():
        return False
    _, target_sid, clear_sub = dlg.reassignment_target()
    try:
        assets_repo.delete_subcategory(sid, reassign_to_subcategory_id=target_sid, clear_subcategory=clear_sub)
        return True
    except ValueError as exc:
        QMessageBox.warning(parent, "Cannot Delete Subcategory", str(exc))
        return False

