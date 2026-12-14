"""Row-level import validation, date parsing, currency parsing, and error report generation."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from openpyxl.utils import get_column_letter

from app.exports.csv_exporter import export_to_csv
from app.imports.categorizer import auto_categorize_asset
from app.models.entities import compute_completeness_status

PLACEHOLDER_SERIALS = {
    "-", "--", "na", "n/a", "nil", "none", "no asset", "no serial number",
    "no serial  number", "no monitor", "no mon - server", "all in one pc",
    "server", "no details", "physical damage", "write off",
}

RECOGNISED_STATUSES = {
    "available": "Available",
    "avail": "Available",
    "in stock": "Available",
    "stock": "Available",
    "spare": "Available",
    "with it": "Available",
    "godown": "Available",
    "assigned": "Assigned",
    "in use": "Assigned",
    "issued": "Assigned",
    "deployed": "Assigned",
    "under repair": "Under Repair",
    "repair": "Under Repair",
    "faulty": "Under Repair",
    "maintenance": "Under Repair",
    "retired": "Retired",
    "write off": "Retired",
    "scrapped": "Retired",
    "disposed": "Retired",
    "lost": "Lost",
    "missing": "Lost",
}


def normalize_space(val: str) -> str:
    return re.sub(r"\s+", " ", (val or "").strip())


def parse_date_strict(raw: str, date_rule: str = "AUTO") -> tuple[str, str | None]:
    """
    Parse unambiguous dates to ISO YYYY-MM-DD.
    Returns (iso_date, error_msg). Never guesses ambiguous slash dates like 03/04/2025 unless explicit rule matches.
    """
    s = (raw or "").strip()
    if not s or s.lower() in ("-", "na", "n/a", "nil", "none", "no details", "nill"):
        return ("", None)

    # ISO YYYY-MM-DD (or YYYY-MM-DD HH:MM:SS)
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:\s+\d{2}:\d{2}:\d{2})?$", s)
    if m_iso:
        try:
            d = dt.date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            return (d.isoformat(), None)
        except ValueError:
            return ("", f"Invalid ISO date '{s}'")

    # Slash or dash DD/MM/YYYY vs MM/DD/YYYY
    m_sep = re.match(r"^(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})$", s)
    if m_sep:
        p1, p2, yr = int(m_sep.group(1)), int(m_sep.group(2)), int(m_sep.group(3))
        if p1 > 12 and p2 <= 12:
            # Unambiguous DMY
            try:
                return (dt.date(yr, p2, p1).isoformat(), None)
            except ValueError:
                return ("", f"Invalid date '{s}'")
        if p2 > 12 and p1 <= 12:
            # Unambiguous MDY
            try:
                return (dt.date(yr, p1, p2).isoformat(), None)
            except ValueError:
                return ("", f"Invalid date '{s}'")
        if p1 == p2 and p1 <= 12:
            try:
                return (dt.date(yr, p1, p2).isoformat(), None)
            except ValueError:
                return ("", f"Invalid date '{s}'")
        # Both <= 12 and p1 != p2 -> ambiguous unless date_rule specifies DMY or MDY
        if date_rule == "DMY":
            try:
                return (dt.date(yr, p2, p1).isoformat(), None)
            except ValueError:
                return ("", f"Invalid DMY date '{s}'")
        if date_rule == "MDY":
            try:
                return (dt.date(yr, p1, p2).isoformat(), None)
            except ValueError:
                return ("", f"Invalid MDY date '{s}'")
        return ("", f"Ambiguous date format '{s}' (specify DMY or MDY rule; not guessed)")

    # DD-Mon-YYYY
    for fmt in ("%d-%b-%Y", "%d %b %Y", "%d-%B-%Y"):
        try:
            return (dt.datetime.strptime(s, fmt).date().isoformat(), None)
        except ValueError:
            pass

    return ("", f"Unrecognised/invalid date '{s}'")


def parse_currency(raw: str) -> tuple[float | None, str | None]:
    s = (raw or "").strip()
    if not s or s.lower() in ("-", "na", "n/a", "nil"):
        return (None, None)
    cleaned = re.sub(r"[₹$,\s]|INR|USD", "", s, flags=re.I)
    if not re.match(r"^-?\d+(?:\.\d+)?$", cleaned):
        return (None, f"Invalid currency/numeric value '{s}'")
    val = float(cleaned)
    if val < 0:
        return (None, f"Negative purchase value '{s}' is invalid")
    return (val, None)


def is_multi_asset_id(tag: str) -> bool:
    if "," in tag or ";" in tag:
        return True
    return len(re.findall(r"\b[A-Z]{2,}[A-Z0-9-]*-\d+\b", tag, re.I)) > 1


@dataclass
class ValidatedImportRow:
    source_row_number: int
    asset_tag: str
    serial_number: str
    manufacturer: str
    model: str
    category_slug: str
    subcategory_name: str
    status: str
    department: str
    location: str
    assigned_employee: str
    employee_code: str
    designation: str
    supplier: str
    supply_order_no: str
    purchase_date: str
    install_date: str
    purchase_value: float | None
    warranty_type: str
    warranty_start_date: str
    warranty_expiry_date: str
    remarks: str
    specs: dict[str, Any]
    raw_row: dict[str, str]
    is_tag_pending: bool = False
    completeness_status: str = "Complete"
    import_status: str = "Ready to Import"
    duplicate_action: str = "IMPORT"  # IMPORT | SKIP | UPDATE_MISSING
    category_reason: str = ""
    remark_color: str = ""
    cell_notes: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def is_valid(self) -> bool:
        return len(self.errors) == 0


def validate_mapped_rows(
    *,
    headers: list[str],
    rows: list[tuple[int, list[str]]],
    mapping: dict[int, str],
    default_category_slug: str,
    default_subcategory_name: str = "",
    known_categories: dict[str, str],  # slug_or_lower_name -> slug
    known_subcategories: dict[str, list[tuple[str, str]]] | None = None,
    date_rule: str = "AUTO",
    sheet_name: str = "",
    cell_styles: dict[tuple[int, int], tuple[str, str]] | None = None,
    cell_notes_map: dict[tuple[int, int], list[dict[str, str]]] | None = None,
) -> list[ValidatedImportRow]:
    """Validate mapped spreadsheet rows permissively: preserve incomplete valid assets instead of dropping them."""
    results: list[ValidatedImportRow] = []
    temp_seq = 1
    temp_prefix = f"TMP-{dt.date.today().strftime('%Y%m%d')}-"

    for row_num, cells in rows:
        raw_dict: dict[str, str] = {}
        mapped_vals: dict[str, str] = {}
        specs: dict[str, Any] = {}

        for idx, val in enumerate(cells):
            hname = headers[idx] if idx < len(headers) and headers[idx] else f"Col_{idx + 1}"
            raw_dict[hname] = val
            target = mapping.get(idx, "")
            if not target:
                continue
            cleaned = normalize_space(val)
            if target.startswith("spec."):
                spec_key = target.split(".", 1)[1]
                if cleaned:
                    specs[spec_key] = cleaned
            else:
                if cleaned and target not in mapped_vals:
                    mapped_vals[target] = cleaned

        errors: list[str] = []
        warnings: list[str] = []

        asset_tag = mapped_vals.get("asset_tag", "").strip()
        is_tag_pending = False
        if not asset_tag:
            asset_tag = f"{temp_prefix}{temp_seq:04d}"
            temp_seq += 1
            is_tag_pending = True
            warnings.append("Missing Asset ID — temporary internal ID assigned (pending)")
        elif asset_tag.upper().startswith("TMP-"):
            is_tag_pending = True
        elif asset_tag.endswith("-") and len(asset_tag) <= 5:
            errors.append(f"Truncated/incomplete Asset ID '{asset_tag}'")
        elif is_multi_asset_id(asset_tag):
            errors.append(f"Multiple Asset IDs in one cell ('{asset_tag}') — split into individual rows")

        raw_serial = mapped_vals.get("serial_number", "").strip()
        serial_number = raw_serial
        if raw_serial.lower() in PLACEHOLDER_SERIALS:
            warnings.append(f"Placeholder serial text '{raw_serial}' cleared")
            serial_number = ""

        # Automatic + explicit category resolution (falls back safely to Uncategorized)
        cat_input = mapped_vals.get("category", "").strip()
        subcat_input = mapped_vals.get("subcategory", "").strip()
        cat_slug, subcat_name, cat_reason = auto_categorize_asset(
            explicit_category=cat_input,
            explicit_subcategory=subcat_input,
            asset_tag="" if is_tag_pending else asset_tag,
            manufacturer=mapped_vals.get("manufacturer", "").strip(),
            model=mapped_vals.get("model", "").strip(),
            remarks=mapped_vals.get("remarks", "").strip(),
            sheet_name=sheet_name,
            default_category_slug=default_category_slug,
            default_subcategory_name=default_subcategory_name,
            known_categories=known_categories,
            known_subcategories=known_subcategories,
        )
        if (
            cat_input
            and cat_input.lower() not in known_categories
            and not (known_subcategories and cat_input.lower() in known_subcategories)
            and cat_slug == "uncategorized"
        ):
            warnings.append(f"Unknown category '{cat_input}' — assigned to Uncategorized for review")
        elif cat_slug == "uncategorized":
            warnings.append("Category uncertain — assigned to Uncategorized for review")

        # Status resolution
        raw_status = mapped_vals.get("status", "").strip()
        if raw_status:
            status = RECOGNISED_STATUSES.get(raw_status.lower(), "")
            if not status:
                warnings.append(f"Unrecognised status '{raw_status}'; defaulted to Available for review")
                status = "Available"
        else:
            emp_name = mapped_vals.get("assigned_employee", "").strip()
            status = "Assigned" if emp_name else "Available"

        # Dates
        p_date, p_err = parse_date_strict(mapped_vals.get("purchase_date", ""), date_rule)
        if p_err:
            errors.append(f"Purchase Date: {p_err}")
        i_date, i_err = parse_date_strict(mapped_vals.get("install_date", ""), date_rule)
        if i_err:
            errors.append(f"Install Date: {i_err}")
        ws_date, ws_err = parse_date_strict(mapped_vals.get("warranty_start_date", ""), date_rule)
        if ws_err:
            errors.append(f"Warranty Start Date: {ws_err}")
        we_date, we_err = parse_date_strict(mapped_vals.get("warranty_expiry_date", ""), date_rule)
        if we_err:
            errors.append(f"Warranty Expiry Date: {we_err}")

        # Currency
        p_val, pv_err = parse_currency(mapped_vals.get("purchase_value", ""))
        if pv_err:
            errors.append(pv_err)

        dept = mapped_vals.get("department", "").strip()
        if not dept:
            warnings.append("Missing department")
        mfr = mapped_vals.get("manufacturer", "").strip()
        mdl = mapped_vals.get("model", "").strip()
        if not serial_number:
            warnings.append("Missing serial number")

        completeness = compute_completeness_status(
            is_tag_pending=is_tag_pending,
            asset_tag=asset_tag,
            serial_number=serial_number,
            manufacturer=mfr,
            model=mdl,
            category_slug=cat_slug,
            department_present=bool(dept),
            needs_review=(cat_slug == "uncategorized"),
        )
        if errors:
            import_status = "Rejected"
            dup_action = "SKIP"
        elif completeness == "Needs Review":
            import_status = "Needs Review"
            dup_action = "IMPORT"
        elif completeness == "Incomplete":
            import_status = "Incomplete — Can Import"
            dup_action = "IMPORT"
        else:
            import_status = "Ready to Import"
            dup_action = "IMPORT"

        remarks_text = mapped_vals.get("remarks", "").strip()
        remark_color = ""
        cell_notes: list[dict[str, Any]] = []
        styles_map = cell_styles or {}
        notes_map = cell_notes_map or {}
        rem_col_indices = [idx for idx, tgt in mapping.items() if tgt == "remarks"]
        tag_col_indices = [idx for idx, tgt in mapping.items() if tgt == "asset_tag"]

        for c_idx in rem_col_indices:
            col_color, _ = styles_map.get((row_num, c_idx), ("", ""))
            if remarks_text:
                cell_notes.append({
                    "note_text": remarks_text,
                    "note_color": col_color or "neutral",
                    "note_type": "remark",
                    "note_author": "",
                    "source_cell": f"{get_column_letter(c_idx + 1)}{row_num}",
                    "source_row": row_num,
                })
            if col_color and not remark_color:
                remark_color = col_color
        if remarks_text and not rem_col_indices:
            cell_notes.append({
                "note_text": remarks_text,
                "note_color": "neutral",
                "note_type": "remark",
                "note_author": "",
                "source_cell": f"Row {row_num}",
                "source_row": row_num,
            })

        # Extract Excel cell Notes & Threaded Comments from ALL cells on this row
        note_cols = sorted(
            {c for r, c in styles_map if r == row_num}
            | {c for r, c in notes_map if r == row_num}
        )
        for c_idx in note_cols:
            col_color, col_cmt = styles_map.get((row_num, c_idx), ("", ""))
            rich_notes = notes_map.get((row_num, c_idx), [])
            cell_ref = f"{get_column_letter(c_idx + 1)}{row_num}"
            if rich_notes:
                for rn in rich_notes:
                    ntext = (rn.get("note_text") or "").strip()
                    if not ntext:
                        continue
                    ncolor = rn.get("note_color") or col_color or "neutral"
                    cell_notes.append({
                        "note_text": ntext,
                        "note_color": ncolor,
                        "note_type": rn.get("note_type") or "cell_comment",
                        "note_author": (rn.get("note_author") or "").strip(),
                        "source_cell": cell_ref,
                        "source_row": row_num,
                    })
                    if not remarks_text:
                        remarks_text = ntext
                    if not remark_color and ncolor != "neutral":
                        remark_color = ncolor
            elif col_cmt:
                cell_notes.append({
                    "note_text": col_cmt,
                    "note_color": col_color or "neutral",
                    "note_type": "cell_comment",
                    "note_author": "",
                    "source_cell": cell_ref,
                    "source_row": row_num,
                })
                if not remarks_text:
                    remarks_text = col_cmt
                if not remark_color and col_color and col_color != "neutral":
                    remark_color = col_color

        # Preserve Asset ID cell background colour (e.g. green LAP-208..LAP-210) without inventing note text
        if not remark_color:
            for tc_idx in tag_col_indices:
                t_color, _ = styles_map.get((row_num, tc_idx), ("", ""))
                if t_color and t_color != "neutral":
                    remark_color = t_color
                    break

        if remarks_text and not remark_color:
            remark_color = "neutral"

        results.append(
            ValidatedImportRow(
                source_row_number=row_num,
                asset_tag=asset_tag,
                serial_number=serial_number,
                manufacturer=mfr,
                model=mdl,
                category_slug=cat_slug,
                subcategory_name=subcat_name,
                status=status,
                department=dept,
                location=mapped_vals.get("location", "").strip(),
                assigned_employee=mapped_vals.get("assigned_employee", "").strip(),
                employee_code=mapped_vals.get("employee_code", "").strip(),
                designation=mapped_vals.get("designation", "").strip(),
                supplier=mapped_vals.get("supplier", "").strip(),
                supply_order_no=mapped_vals.get("supply_order_no", "").strip(),
                purchase_date=p_date,
                install_date=i_date,
                purchase_value=p_val,
                warranty_type=mapped_vals.get("warranty_type", "").strip(),
                warranty_start_date=ws_date,
                warranty_expiry_date=we_date,
                remarks=remarks_text,
                specs=specs,
                raw_row=raw_dict,
                is_tag_pending=is_tag_pending,
                completeness_status=completeness,
                import_status=import_status,
                duplicate_action=dup_action,
                category_reason=cat_reason,
                remark_color=remark_color,
                cell_notes=cell_notes,
                errors=errors,
                warnings=warnings,
            )
        )

    return results


def export_validation_errors(output_path: Path, worksheet_name: str, validated_rows: list[ValidatedImportRow]) -> Path:
    """Write row-level error report identifying worksheet and source row number."""
    headers = ["Worksheet", "Source Row", "Asset ID", "Serial Number", "Errors", "Warnings"]
    err_rows = [
        [
            worksheet_name,
            r.source_row_number,
            r.asset_tag,
            r.serial_number,
            "; ".join(r.errors),
            "; ".join(r.warnings),
        ]
        for r in validated_rows
        if r.errors or r.warnings
    ]
    return export_to_csv(output_path, headers, err_rows)
