"""Conservative extraction for worksheet forms built from adjacent cell areas.

Some Excel questionnaires do not have explicit Question and Answer headers.
Instead, each numbered row places a question in one cell or merged range and a
styled answer area immediately to its right. This module recognizes that
reusable layout without knowing a questionnaire or customer name.
"""

import re

from openpyxl.cell.cell import MergedCell
from openpyxl.worksheet.cell_range import CellRange
from openpyxl.worksheet.worksheet import Worksheet

from models.questionnaire import AnswerType, DocumentField

MANUAL_LABEL_PATTERN = re.compile(
    r"\b(?:bank\s+account|swift|signature|company\s+stamp|producer\s+data)\b|"
    r"\b(?:attach|enclose|send\s+us\s+catalogues?)\b",
    flags=re.IGNORECASE,
)
COMPOSITE_DETAIL_PATTERNS = (
    re.compile(r"\bname\b", re.IGNORECASE),
    re.compile(r"\be-?mail\b", re.IGNORECASE),
    re.compile(r"\b(?:phone|tel\.?)(?:\s+no\.?)?\b", re.IGNORECASE),
    re.compile(r"\bstreet\b", re.IGNORECASE),
    re.compile(r"\bpostal\s+code\b", re.IGNORECASE),
    re.compile(r"\bcity\b", re.IGNORECASE),
    re.compile(r"\bcountry\b", re.IGNORECASE),
    re.compile(r"\bfax\b", re.IGNORECASE),
    re.compile(r"\bweb\s*page\b", re.IGNORECASE),
)
ADDRESS_BLOCK_DETAILS = (
    re.compile(r"\bstreet\b", re.IGNORECASE),
    re.compile(r"\bpostal\s+code\b", re.IGNORECASE),
    re.compile(r"\bcity\b", re.IGNORECASE),
    re.compile(r"\bcountry\b", re.IGNORECASE),
)
CONTACT_BLOCK_ROLES = re.compile(
    r"\b(?:sales|quality|emergency|crisis|out\s+of\s+hours)\b",
    re.IGNORECASE,
)
PRODUCT_CATALOGUE_PATTERN = re.compile(
    r"\b(?:catalogue|catalog|leaflets?|brochures?)\b",
    re.IGNORECASE,
)
SECTION_HEADING_PATTERN = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s+\S")
CONTACT_ROLE_LABEL_PATTERN = re.compile(
    r"\b(?:sales|quality|emergency|crisis|out\s+of\s+hours)\s+contact\b",
    re.IGNORECASE,
)
CONTACT_DETAIL_LABEL_PATTERN = re.compile(
    r"^(?:name|e-?mail|phone|telephone|tel\.?|position|function|role)"
    r"(?:\s+number)?\s*:?$",
    re.IGNORECASE,
)
FOLLOW_UP_LABEL_PATTERN = re.compile(
    r"^(?:if\s+(?:yes|no|so)\b|please\s+(?:explain|elaborate)\b|other\s*:|"
    r"(?:please\s+)?specify\s*[:.?]?\s*$|which\s+ones?\s*\?\s*$)",
    re.IGNORECASE,
)
EVENT_DETAIL_PATTERN = re.compile(
    r"\b(?:recall|withdrawal|incident|food\s+fraud\s+event)\b",
    re.IGNORECASE,
)
CONDITIONAL_DESCRIPTION_PATTERN = re.compile(
    r"^\s*if\s+(?:yes|no)\b.*\b(?:describe|explain|details?|how)\b",
    re.IGNORECASE,
)
GENERIC_OTHER_DETAIL_PATTERN = re.compile(
    r"^\s*other\s*:?\s*(?:(?:\(\s*)?please\s+specify(?:\s*\))?)?\s*$",
    re.IGNORECASE,
)
LEADING_COLUMN_FORM_MINIMUM = 4


def _merged_ranges_by_anchor(
        worksheet: Worksheet,
) -> dict[tuple[int, int], CellRange]:
    """Index merged ranges by their top-left worksheet coordinate."""
    return {
        (cell_range.min_row, cell_range.min_col): cell_range
        for cell_range in worksheet.merged_cells.ranges
    }


def _is_numbered_question_row(worksheet: Worksheet, row_index: int) -> bool:
    """Return whether column A contains an ordinary numeric question number."""
    value = worksheet.cell(row=row_index, column=1).value
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return True
    if isinstance(value, float):
        return value.is_integer()
    return isinstance(value, str) and value.strip().isdigit()


def _looks_like_question_row(
        worksheet: Worksheet,
        row_index: int,
        label: str,
        *,
        allow_leading_column_label: bool = False,
) -> bool:
    """Recognize a numbered form row or an explicit question."""
    return (
        allow_leading_column_label
        or _is_numbered_question_row(worksheet, row_index)
        or "?" in label
    )


def _infer_answer_type(
        label: str,
        context_labels: list[str] | None = None,
) -> AnswerType:
    """Keep composite, attachment, bank, and signature targets manual."""
    if PRODUCT_CATALOGUE_PATTERN.search(label):
        return AnswerType.TEXT

    requested_details = sum(
        bool(pattern.search(label)) for pattern in COMPOSITE_DETAIL_PATTERNS
    )
    is_address_block = (
        "address" in label.casefold()
        and sum(bool(pattern.search(label)) for pattern in ADDRESS_BLOCK_DETAILS)
        >= 3
    )
    is_contact_block = (
        CONTACT_BLOCK_ROLES.search(label) is not None
        and requested_details >= 2
    )
    if is_address_block or is_contact_block:
        return AnswerType.MULTILINE_TEXT

    if MANUAL_LABEL_PATTERN.search(label):
        return AnswerType.MANUAL_ONLY

    if CONDITIONAL_DESCRIPTION_PATTERN.search(label):
        # A negative answer to the preceding Yes/No question is not an answer
        # to its conditional prose field. Keep the field visible for review,
        # but never let semantic similarity copy Yes or No into it.
        return AnswerType.MANUAL_ONLY

    if GENERIC_OTHER_DETAIL_PATTERN.fullmatch(label):
        # "Other" is a free-text detail target, not the status of the option
        # immediately above it. Keep it out of semantic matching unless a
        # future structured rule can supply an explicit named detail.
        return AnswerType.MANUAL_ONLY

    combined_text = " ".join([*(context_labels or []), label])
    if (
            EVENT_DETAIL_PATTERN.search(combined_text)
            and re.search(
                r"\b(?:explain|elabora\w*|details?)\b",
                label,
                re.IGNORECASE,
            )
    ):
        # A general procedure fact must not stand in for a specific historical
        # event record merely because the follow-up asks for prose.
        return AnswerType.MANUAL_ONLY

    if requested_details >= 2:
        return AnswerType.MANUAL_ONLY
    return AnswerType.TEXT


def _leading_column_form_layout(
        worksheet: Worksheet,
        merged_by_anchor: dict[tuple[int, int], CellRange],
) -> bool:
    """Recognize a repeated label-in-A and styled-answer-in-B form layout."""
    matching_rows = 0
    for row_index in range(1, worksheet.max_row + 1):
        label_cell = worksheet.cell(row=row_index, column=1)
        if (
                label_cell.value is None
                or not str(label_cell.value).strip()
                or (row_index, 1) in merged_by_anchor
        ):
            continue
        answer_cell = worksheet.cell(row=row_index, column=2)
        if (
                isinstance(answer_cell, MergedCell)
                or not answer_cell.has_style
                or (
                    answer_cell.value is not None
                    and str(answer_cell.value).strip()
                )
        ):
            continue
        matching_rows += 1
        if matching_rows >= LEADING_COLUMN_FORM_MINIMUM:
            return True
    return False


def _section_contexts(
        worksheet: Worksheet,
        merged_by_anchor: dict[tuple[int, int], CellRange],
) -> dict[int, str]:
    """Map each row to its nearest numbered merged section heading."""
    contexts: dict[int, str] = {}
    active_heading: str | None = None
    for row_index in range(1, worksheet.max_row + 1):
        anchor = worksheet.cell(row=row_index, column=1)
        merged_range = merged_by_anchor.get((row_index, 1))
        text = str(anchor.value).strip() if anchor.value is not None else ""
        if (
                merged_range is not None
                and merged_range.max_col > 1
                and SECTION_HEADING_PATTERN.match(text)
        ):
            active_heading = text
        if active_heading is not None:
            contexts[row_index] = active_heading
    return contexts


def _unique_contexts(*labels: str | None) -> list[str]:
    """Keep ordered non-empty structural context without duplicates."""
    result: list[str] = []
    seen: set[str] = set()
    for label in labels:
        if not label:
            continue
        normalized = " ".join(label.split())
        key = normalized.casefold().rstrip(":")
        if key in seen:
            continue
        seen.add(key)
        result.append(normalized)
    return result


def extract_adjacent_form_fields(
        worksheet: Worksheet,
        sheet_index: int,
        stored_content_cells: set[str] | None = None,
) -> list[DocumentField]:
    """Extract active-sheet question rows with an adjacent answer area.

    A target must be the cell directly after the question's horizontal span and
    must already be styled or merged by the template. This rejects title rows
    whose merge merely ends before unused worksheet columns.
    """
    merged_by_anchor = _merged_ranges_by_anchor(worksheet)
    leading_column_layout = _leading_column_form_layout(
        worksheet,
        merged_by_anchor,
    )
    section_contexts = _section_contexts(worksheet, merged_by_anchor)
    form_columns = [
        cell.column
        for row in worksheet.iter_rows()
        for cell in row
        if not isinstance(cell, MergedCell) and cell.value is not None
    ]
    form_columns.extend(
        cell_range.max_col for cell_range in worksheet.merged_cells.ranges
    )
    form_end_column = max(form_columns, default=0)
    fields: list[DocumentField] = []
    active_contact_context: str | None = None
    previous_field_label: str | None = None
    previous_section: str | None = None

    for row_index in range(1, worksheet.max_row + 1):
        section = section_contexts.get(row_index)
        if section != previous_section:
            previous_field_label = None
            active_contact_context = None
            previous_section = section
        for cell in worksheet[row_index]:
            if isinstance(cell, MergedCell):
                continue
            if cell.value is None:
                continue

            label = str(cell.value).strip()
            allow_leading_column_label = (
                leading_column_layout
                and cell.column == 1
                and (row_index, cell.column) not in merged_by_anchor
            )
            if cell.column == 1 and not allow_leading_column_label:
                continue
            if not label or not _looks_like_question_row(
                    worksheet,
                    row_index,
                    label,
                    allow_leading_column_label=allow_leading_column_label,
            ):
                continue

            label_range = merged_by_anchor.get((row_index, cell.column))
            label_end_column = (
                label_range.max_col if label_range is not None else cell.column
            )
            answer_column = label_end_column + 1
            if answer_column > form_end_column:
                continue

            answer_cell = worksheet.cell(row=row_index, column=answer_column)
            if isinstance(answer_cell, MergedCell):
                continue
            answer_range = merged_by_anchor.get((row_index, answer_column))
            if answer_range is None and not answer_cell.has_style:
                continue

            if CONTACT_ROLE_LABEL_PATTERN.search(label):
                active_contact_context = label
            elif not CONTACT_DETAIL_LABEL_PATTERN.fullmatch(label.strip()):
                active_contact_context = None

            follow_up_context = (
                previous_field_label
                if previous_field_label is not None
                and FOLLOW_UP_LABEL_PATTERN.search(label)
                else None
            )
            context_labels = _unique_contexts(
                section_contexts.get(row_index),
                active_contact_context,
                follow_up_context,
            )
            answer_type = _infer_answer_type(label, context_labels)
            current_value = answer_cell.value
            if (
                    answer_type == AnswerType.MULTILINE_TEXT
                    and answer_cell.hyperlink is not None
                    and stored_content_cells is not None
                    and answer_cell.coordinate not in stored_content_cells
            ):
                # openpyxl exposes an empty hyperlink's target as the value.
                # The package helper proves whether the source stored content.
                current_value = None
            fields.append(
                DocumentField(
                    field_index=len(fields),
                    label=label,
                    current_value=(
                        str(current_value).strip()
                        if current_value is not None
                        else None
                    ),
                    answer_type=answer_type,
                    context_labels=context_labels,
                    sheet_index=sheet_index,
                    row_index=row_index - 1,
                    column_index=answer_column - 1,
                )
            )
            previous_field_label = label
            break

    return fields
