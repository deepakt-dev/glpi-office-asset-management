"""Duplicate detection against existing SQLite records and within imported sheets."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.imports.validator import ValidatedImportRow


@dataclass
class DuplicateFinding:
    source_row_number: int
    asset_tag: str
    serial_number: str
    duplicate_type: str  # 'IN_FILE_ID', 'IN_FILE_SERIAL', 'DB_ID', 'DB_SERIAL', 'SUSPICIOUS_MATCH'
    detail: str
    blocks_import: bool = True


def detect_duplicates(
    validated_rows: list[ValidatedImportRow],
    existing_tags: set[str],
    existing_serials: set[str],
    existing_signatures: set[tuple[str, str, str]] | None = None,
    existing_tag_serials: dict[str, str] | None = None,
) -> list[DuplicateFinding]:
    """
    Detect duplicates within the batch and against existing database assets.
    Never silently merges uncertain duplicates.
    """
    findings: list[DuplicateFinding] = []
    seen_tags: dict[str, int] = {}
    seen_serials: dict[str, int] = {}
    sigs = existing_signatures or set()
    tag_serials = existing_tag_serials or {}

    for row in validated_rows:
        tag_u = row.asset_tag.strip().upper()
        sn_u = row.serial_number.strip().upper()
        matched_existing_tag = False

        if tag_u and not row.is_tag_pending:
            if tag_u in seen_tags:
                msg = f"Duplicate Asset ID '{row.asset_tag}' inside file (first seen at row {seen_tags[tag_u]})"
                row.errors.append(msg)
                row.completeness_status = "Duplicate Suspected"
                row.import_status = "Duplicate Suspected"
                row.duplicate_action = "SKIP"
                findings.append(DuplicateFinding(row.source_row_number, row.asset_tag, row.serial_number, "IN_FILE_ID", msg, True))
            elif tag_u in existing_tags:
                matched_existing_tag = True
                msg = f"Asset ID '{row.asset_tag}' already exists in database (choose Skip or Update Empty Fields)"
                row.warnings.append(msg)
                row.import_status = "Already Exists"
                row.duplicate_action = "SKIP"
                findings.append(DuplicateFinding(row.source_row_number, row.asset_tag, row.serial_number, "DB_ID", msg, False))
            else:
                seen_tags[tag_u] = row.source_row_number

        if sn_u:
            if sn_u in seen_serials:
                msg = f"Duplicate Serial Number '{row.serial_number}' inside file (first seen at row {seen_serials[sn_u]})"
                row.errors.append(msg)
                row.completeness_status = "Duplicate Suspected"
                row.import_status = "Duplicate Suspected"
                row.duplicate_action = "SKIP"
                findings.append(DuplicateFinding(row.source_row_number, row.asset_tag, row.serial_number, "IN_FILE_SERIAL", msg, True))
            elif sn_u in existing_serials and not (matched_existing_tag and tag_serials.get(tag_u, "") == sn_u):
                msg = f"Serial Number '{row.serial_number}' already exists in database (flagged for review)"
                row.warnings.append(msg)
                row.completeness_status = "Duplicate Suspected"
                row.import_status = "Duplicate Suspected"
                row.duplicate_action = "SKIP"
                findings.append(DuplicateFinding(row.source_row_number, row.asset_tag, row.serial_number, "DB_SERIAL", msg, False))
            else:
                seen_serials[sn_u] = row.source_row_number

        # Suspicious match check when serial missing but exact (category, mfr, model) matches multiple rows
        sig = (row.category_slug.lower(), row.manufacturer.strip().lower(), row.model.strip().lower())
        if not sn_u and sig[1] and sig[2] and sig in sigs:
            msg = f"Potential duplicate hardware signature ({row.manufacturer} {row.model}) without serial number"
            row.warnings.append(msg)
            findings.append(DuplicateFinding(row.source_row_number, row.asset_tag, row.serial_number, "SUSPICIOUS_MATCH", msg, False))

    return findings
