"""Conservative applicability rules for structured XLSX form sections."""

from __future__ import annotations

import re
from typing import Mapping, Sequence

from openpyxl.worksheet.worksheet import Worksheet

from models.questionnaire import DocumentField, FieldApplicability

GFSI_CERTIFIED_CONDITION = "gfsi_certified"
PRODUCT_IS_ORGANIC_CONDITION = "product_is_organic"
SECTION_HEADING_PATTERN = re.compile(
    r"^\s*(\d+(?:\.\d+)*)\.?\s+(.+)$",
    re.IGNORECASE,
)
ORGANIC_ONLY_PATTERN = re.compile(
    r"\brelevant\s+only\s+for\s+organic\s+products\b",
    re.IGNORECASE,
)
GFSI_JUMP_PATTERN = re.compile(
    r"\bif\s+gfsi\s+certified\b.*\bgo\s+to\s+(?:section\s+)?(\d+)\b",
    re.IGNORECASE,
)


def _visible_cell_texts(worksheet: Worksheet) -> list[tuple[int, str]]:
    """Return non-empty cell text with its one-based worksheet row."""
    result: list[tuple[int, str]] = []
    for row in worksheet.iter_rows():
        for cell in row:
            if cell.value is None:
                continue
            text = " ".join(str(cell.value).split())
            if text:
                result.append((cell.row, text))
    return result


def _section_rows(worksheet: Worksheet) -> list[tuple[int, str, str]]:
    """Return one-based row, section number, and full heading text."""
    headings: list[tuple[int, str, str]] = []
    for row_index, text in _visible_cell_texts(worksheet):
        match = SECTION_HEADING_PATTERN.match(text)
        if match is not None:
            headings.append((row_index, match.group(1), text))
    return headings


def _condition_state(
        value: bool | None,
        *,
        applicable_when_true: bool,
) -> FieldApplicability:
    if value is None:
        return FieldApplicability.UNKNOWN
    condition_is_met = value if applicable_when_true else not value
    return (
        FieldApplicability.APPLICABLE
        if condition_is_met
        else FieldApplicability.NOT_APPLICABLE
    )


def apply_xlsx_applicability(
        worksheet: Worksheet,
        fields: Sequence[DocumentField],
        condition_values: Mapping[str, bool] | None = None,
) -> list[DocumentField]:
    """Apply explicit organic-only and GFSI section-jump instructions."""
    conditions = condition_values or {}
    headings = _section_rows(worksheet)
    row_rules: list[tuple[int, int, FieldApplicability, str]] = []

    for heading_index, (row, _number, text) in enumerate(headings):
        if not ORGANIC_ONLY_PATTERN.search(text):
            continue
        end_row = (
            headings[heading_index + 1][0] - 1
            if heading_index + 1 < len(headings)
            else worksheet.max_row
        )
        row_rules.append(
            (
                row + 1,
                end_row,
                _condition_state(
                    conditions.get(
                        PRODUCT_IS_ORGANIC_CONDITION,
                        conditions.get("manufacturer_organic_operations"),
                    ),
                    applicable_when_true=True,
                ),
                text,
            )
        )

    heading_row_by_number = {number: row for row, number, _text in headings}
    for instruction_row, text in _visible_cell_texts(worksheet):
        match = GFSI_JUMP_PATTERN.search(text)
        if match is None:
            continue
        target_row = heading_row_by_number.get(match.group(1))
        if target_row is None or target_row <= instruction_row:
            continue
        row_rules.append(
            (
                instruction_row + 1,
                target_row - 1,
                _condition_state(
                    conditions.get(GFSI_CERTIFIED_CONDITION),
                    applicable_when_true=False,
                ),
                text,
            )
        )

    updated_fields: list[DocumentField] = []
    for field in fields:
        worksheet_row = (field.row_index or 0) + 1
        matching_rules = [
            (state, reason)
            for start_row, end_row, state, reason in row_rules
            if start_row <= worksheet_row <= end_row
        ]
        if not matching_rules:
            updated_fields.append(field)
            continue
        if len(matching_rules) > 1:
            state = FieldApplicability.UNKNOWN
            reason = "Multiple explicit XLSX applicability instructions apply."
        else:
            state, reason = matching_rules[0]
        updated_fields.append(
            field.model_copy(
                update={
                    "applicability": state,
                    "applicability_reason": reason,
                }
            )
        )
    return updated_fields
