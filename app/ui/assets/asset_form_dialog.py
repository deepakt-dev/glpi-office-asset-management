"""Add/Edit Asset dialog with dynamic category-specific technical specification fields."""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from app.models.entities import AssetRecord, CATEGORY_SPEC_FIELDS
from app.services.asset_service import AssetService
from app.ui.assets.lifecycle_dialogs import format_employee_search_entry, make_org_query_callbacks
from app.ui.widgets.searchable_combo import SearchableComboBox


class AssetFormDialog(QDialog):
    """Create or edit an asset with category-appropriate technical fields."""

    def __init__(
        self,
        service: AssetService,
        existing: dict[str, Any] | None = None,
        default_category_slug: str = "",
        default_subcategory_id: int | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.service = service
        self.existing = existing
        self.default_category_slug = default_category_slug
        self.default_subcategory_id = default_subcategory_id
        self._spec_inputs: dict[str, QLineEdit] = {}
        self._subcat_slug_by_id: dict[int, str] = {}

        self.setWindowTitle("Edit Asset" if existing else "Register New Asset")
        self.resize(680, 620)
        self._build_ui()
        self._populate()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        tabs = QTabWidget()

        # Tab 1: General & Assignment
        tab_gen = QWidget()
        form = QFormLayout(tab_gen)
        form.setSpacing(8)

        tag_row = QHBoxLayout()
        self.tag_edit = QLineEdit()
        self.tag_edit.setPlaceholderText("e.g., CPU-001, LAP-015, AST-0001")
        gen_btn = QPushButton("Generate Tag")
        gen_btn.clicked.connect(self._generate_tag)
        tag_row.addWidget(self.tag_edit, 1)
        tag_row.addWidget(gen_btn)

        self.cat_combo = QComboBox()
        self._cats = self.service.assets.list_categories()
        for c in self._cats:
            self.cat_combo.addItem(c["name"], c)
        self.cat_combo.currentIndexChanged.connect(self._on_category_changed)

        self.subcat_combo = QComboBox()
        self.subcat_combo.currentIndexChanged.connect(self._rebuild_specs_form)
        self.subcat_label = QLabel("Subcategory:")

        self.mfr_edit = QLineEdit()
        self.model_edit = QLineEdit()
        self.serial_edit = QLineEdit()

        self.status_combo = QComboBox()
        for s in self.service.assets.list_statuses():
            self.status_combo.addItem(s["name"])

        self.dept_combo = SearchableComboBox(
            placeholder="Search or enter Department...",
            empty_text="No matching departments found",
        )
        self.dept_combo.addItem("-- Unassigned --", None, primary="-- Unassigned --")
        for d in self.service.org.list_departments(include_inactive=False):
            self.dept_combo.addItem(d["name"], int(d["id"]), primary=str(d["name"]), secondary=str(d.get("code") or ""))

        self.loc_combo = SearchableComboBox(
            placeholder="Search or enter Location...",
            empty_text="No matching locations found",
        )
        self.loc_combo.addItem("-- Unspecified --", None, primary="-- Unspecified --")
        for l in self.service.org.list_locations(include_inactive=False):
            self.loc_combo.addItem(l["name"], int(l["id"]), primary=str(l["name"]))

        self.emp_combo = SearchableComboBox(
            placeholder="Enter Employee ID / Name...",
            empty_text="No matching employees found",
        )
        self.emp_combo.addItem("-- Unassigned --", None, primary="-- Unassigned --")
        for e in self.service.org.list_employees():
            item = format_employee_search_entry(e)
            self.emp_combo.addItem(
                item["label"],
                item["data"],
                primary=item["primary"],
                secondary=item["secondary"],
                search_text=item["search_text"],
                popup_label=item["popup_label"],
                meta=item["meta"],
            )
        q_emp, q_dept, q_loc = make_org_query_callbacks(
            self.service.org,
            emp_sentinel="-- Unassigned --",
            dept_sentinel="-- Unassigned --",
            loc_sentinel="-- Unspecified --",
        )
        self.emp_combo.set_query_fn(q_emp)
        self.dept_combo.set_query_fn(q_dept)
        self.loc_combo.set_query_fn(q_loc)
        if not self.existing:
            self.emp_combo.selectionChanged.connect(self._on_form_emp_changed)

        self.remarks_edit = QTextEdit()
        self.remarks_edit.setMaximumHeight(75)

        form.addRow("Asset ID / Tag *:", tag_row)
        form.addRow("Category *:", self.cat_combo)
        form.addRow(self.subcat_label, self.subcat_combo)
        form.addRow("Manufacturer:", self.mfr_edit)
        form.addRow("Model:", self.model_edit)
        form.addRow("Serial Number:", self.serial_edit)
        form.addRow("Status:", self.status_combo)
        form.addRow("Department:", self.dept_combo)
        form.addRow("Location:", self.loc_combo)
        form.addRow("Assigned Employee:", self.emp_combo)
        form.addRow("Remarks:", self.remarks_edit)

        # Tab 2: Technical Specifications (Dynamic per category)
        tab_specs = QWidget()
        ts_lay = QVBoxLayout(tab_specs)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        self._specs_container = QWidget()
        self._specs_form = QFormLayout(self._specs_container)
        scroll.setWidget(self._specs_container)
        ts_lay.addWidget(scroll)

        # Tab 3: Purchase & Warranty
        tab_pur = QWidget()
        pur_form = QFormLayout(tab_pur)
        self.supplier_edit = QLineEdit()
        self.order_edit = QLineEdit()
        self.pdate_edit = QLineEdit()
        self.pdate_edit.setPlaceholderText("YYYY-MM-DD")
        self.idate_edit = QLineEdit()
        self.idate_edit.setPlaceholderText("YYYY-MM-DD")
        self.pvalue_spin = QDoubleSpinBox()
        self.pvalue_spin.setRange(0.0, 100_000_000.0)
        self.pvalue_spin.setDecimals(2)
        self.wtype_edit = QLineEdit()
        self.wtype_edit.setPlaceholderText("WARRANTY / AMC / NILL")
        self.wstart_edit = QLineEdit()
        self.wstart_edit.setPlaceholderText("YYYY-MM-DD")
        self.wexp_edit = QLineEdit()
        self.wexp_edit.setPlaceholderText("YYYY-MM-DD")

        pur_form.addRow("Supplier:", self.supplier_edit)
        pur_form.addRow("Supply Order No:", self.order_edit)
        pur_form.addRow("Purchase Date:", self.pdate_edit)
        pur_form.addRow("Install Date:", self.idate_edit)
        pur_form.addRow("Purchase Value:", self.pvalue_spin)
        pur_form.addRow("Warranty / AMC Type:", self.wtype_edit)
        pur_form.addRow("Warranty Start Date:", self.wstart_edit)
        pur_form.addRow("Warranty Expiry Date:", self.wexp_edit)

        tabs.addTab(tab_gen, "General && Assignment")
        tabs.addTab(tab_specs, "Technical Specifications")
        tabs.addTab(tab_pur, "Purchase && Warranty")
        layout.addWidget(tabs)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._on_save)
        btns.rejected.connect(self.reject)
        layout.addWidget(btns)

    def _generate_tag(self) -> None:
        cat = self.cat_combo.currentData() or {}
        slug = cat.get("slug", "ast")
        sub_id = self.subcat_combo.currentData()
        sub_slug = self._subcat_slug_by_id.get(int(sub_id), "") if sub_id is not None else ""
        prefix_map = {
            "laptops": "LAP",
            "desktops_cpus": "CPU",
            "printers": "PTR",
            "scanners": "SCR",
            "ups": "UPS",
            "hdd": "HDD",
            "ssd": "SSD",
            "tvs": "TV",
            "storage_devices": "HDD",
            "computers": "CPU",
            "printing_scanning": "PTR",
            "peripherals": "PER",
            "networking": "NET",
            "power_equipment": "PWR",
            "other_equipment": "EQP",
        }
        prefix = prefix_map.get(sub_slug) or prefix_map.get(slug, "AST")
        self.tag_edit.setText(self.service.assets.generate_next_asset_tag(prefix))

    def _on_category_changed(self) -> None:
        cat = self.cat_combo.currentData()
        if not cat:
            return
        subs = self.service.assets.list_subcategories(category_id=int(cat["id"]))
        has_sub = bool(cat.get("has_subcategories")) and len(subs) > 0
        self.subcat_combo.setVisible(has_sub)
        self.subcat_label.setVisible(has_sub)
        self.subcat_combo.blockSignals(True)
        self.subcat_combo.clear()
        self._subcat_slug_by_id.clear()
        if has_sub:
            self.subcat_combo.addItem("-- Select Subcategory --", None)
            for sc in subs:
                sid = int(sc["id"])
                self._subcat_slug_by_id[sid] = str(sc.get("slug") or "")
                self.subcat_combo.addItem(sc["name"], sid)
        self.subcat_combo.blockSignals(False)
        self._rebuild_specs_form()

    def _on_form_emp_changed(self, emp_id: object) -> None:
        if emp_id is None:
            return
        meta = self.emp_combo.currentMeta()
        if self.dept_combo.currentData() is None and meta.get("department_id") is not None:
            self.dept_combo.setCurrentData(int(meta["department_id"]))
        if self.loc_combo.currentData() is None and meta.get("last_location_id") is not None:
            self.loc_combo.setCurrentData(int(meta["last_location_id"]))

    def _rebuild_specs_form(self) -> None:
        cat = self.cat_combo.currentData()
        if not cat:
            return
        # Rebuild dynamic spec inputs without cross-contaminating categories/subcategories
        current_vals = {k: w.text() for k, w in self._spec_inputs.items()}
        while self._specs_form.rowCount():
            self._specs_form.removeRow(0)
        self._spec_inputs.clear()

        sub_id = self.subcat_combo.currentData()
        sub_slug = self._subcat_slug_by_id.get(int(sub_id), "") if sub_id is not None else ""
        fields = (
            CATEGORY_SPEC_FIELDS.get(sub_slug)
            or CATEGORY_SPEC_FIELDS.get(cat["slug"])
            or [("notes_spec", "Technical Notes")]
        )
        for key, label in fields:
            inp = QLineEdit(current_vals.get(key, ""))
            self._specs_form.addRow(label + ":", inp)
            self._spec_inputs[key] = inp

    def _populate(self) -> None:
        if self.existing:
            self.tag_edit.setText(self.existing.get("asset_tag", ""))
            cat_slug = self.existing.get("category_slug", "")
            for i in range(self.cat_combo.count()):
                if self.cat_combo.itemData(i)["slug"] == cat_slug:
                    self.cat_combo.setCurrentIndex(i)
                    break
            self._on_category_changed()

            sub_id = self.existing.get("subcategory_id")
            if sub_id is not None:
                for i in range(self.subcat_combo.count()):
                    if self.subcat_combo.itemData(i) == int(sub_id):
                        self.subcat_combo.setCurrentIndex(i)
                        break

            self.mfr_edit.setText(self.existing.get("manufacturer", ""))
            self.model_edit.setText(self.existing.get("model", ""))
            self.serial_edit.setText(self.existing.get("serial_number", ""))
            self.status_combo.setCurrentText(self.existing.get("status", "Available"))

            for combo, key in ((self.dept_combo, "department_id"), (self.loc_combo, "location_id"), (self.emp_combo, "assigned_employee_id")):
                val = self.existing.get(key)
                if val is not None:
                    for i in range(combo.count()):
                        if combo.itemData(i) == int(val):
                            combo.setCurrentIndex(i)
                            break

            self.remarks_edit.setPlainText(self.existing.get("remarks", ""))
            self.supplier_edit.setText(self.existing.get("supplier_name", ""))
            self.order_edit.setText(self.existing.get("supply_order_no", ""))
            self.pdate_edit.setText(self.existing.get("purchase_date", ""))
            self.idate_edit.setText(self.existing.get("install_date", ""))
            if self.existing.get("purchase_value") is not None:
                self.pvalue_spin.setValue(float(self.existing["purchase_value"]))
            self.wtype_edit.setText(self.existing.get("warranty_type", ""))
            self.wstart_edit.setText(self.existing.get("warranty_start_date", ""))
            self.wexp_edit.setText(self.existing.get("warranty_expiry_date", ""))

            specs = json.loads(self.existing.get("specs_json") or "{}")
            for k, w in self._spec_inputs.items():
                w.setText(str(specs.get(k, "")))
        else:
            if self.default_category_slug:
                for i in range(self.cat_combo.count()):
                    if self.cat_combo.itemData(i)["slug"] == self.default_category_slug:
                        self.cat_combo.setCurrentIndex(i)
                        break
            self._on_category_changed()
            if self.default_subcategory_id is not None:
                for i in range(self.subcat_combo.count()):
                    if self.subcat_combo.itemData(i) == int(self.default_subcategory_id):
                        self.subcat_combo.setCurrentIndex(i)
                        break

    def _on_save(self) -> None:
        tag = self.tag_edit.text().strip()
        is_tag_pending = not bool(tag) or tag.upper().startswith("TMP-")
        cat = self.cat_combo.currentData()
        if not cat:
            return
        sub_id = self.subcat_combo.currentData() if cat.get("has_subcategories") else None
        if cat.get("has_subcategories") and sub_id is None and self.subcat_combo.count() > 1:
            # Default cleanly to first real subcategory if operator didn't pick one yet
            sub_id = self.subcat_combo.itemData(1)

        sup_id = None
        sup_name = self.supplier_edit.text().strip()
        if sup_name:
            with self.service.db.transaction() as conn:
                sup_id = self.service.org.get_or_create_supplier(conn, sup_name)

        specs = {k: w.text().strip() for k, w in self._spec_inputs.items() if w.text().strip()}
        pv = self.pvalue_spin.value()

        rec = AssetRecord(
            id=int(self.existing["id"]) if self.existing else None,
            asset_tag=tag,
            category_id=int(cat["id"]),
            subcategory_id=sub_id,
            manufacturer=self.mfr_edit.text().strip(),
            model=self.model_edit.text().strip(),
            serial_number=self.serial_edit.text().strip(),
            status=self.status_combo.currentText(),
            department_id=self.dept_combo.currentData(),
            location_id=self.loc_combo.currentData(),
            assigned_employee_id=self.emp_combo.currentData(),
            supplier_id=sup_id,
            supply_order_no=self.order_edit.text().strip(),
            purchase_date=self.pdate_edit.text().strip(),
            install_date=self.idate_edit.text().strip(),
            purchase_value=pv if pv > 0 else None,
            warranty_start_date=self.wstart_edit.text().strip(),
            warranty_expiry_date=self.wexp_edit.text().strip(),
            warranty_type=self.wtype_edit.text().strip(),
            specs=specs,
            remarks=self.remarks_edit.toPlainText().strip(),
            is_tag_pending=is_tag_pending,
        )
        try:
            if self.existing:
                self.service.update_asset(rec)
            else:
                self.service.create_asset(rec)
            self.accept()
        except Exception as exc:
            QMessageBox.critical(self, "Save Error", f"Failed to save asset:\n{exc}")
