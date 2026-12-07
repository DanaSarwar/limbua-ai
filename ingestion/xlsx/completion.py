"""Extract signer and completion targets from ordinary XLSX form lines."""

import re

from openpyxl.cell.cell import MergedCell
from openpyxl.worksheet.cell_range import CellRange
from openpyxl.worksheet.worksheet import Worksheet

from models.questionnaire import AnswerType, DocumentField

SIGNER_CONTEXT = "Questionnaire completed by"
SIGNATURE_SECTION_CONTEXT = "Signature section"
LINE_PLACEHOLDER_PATTERN = re.compile(r"^\s*[.…·_-]+\s*$")
INLINE_SIGNOFF_KINDS = {
    "signature": ("signature", "Signature", AnswerType.SIGNATURE),
    "name": ("name", "Signer name", AnswerType.TEXT),
    "position": ("function", "Signer position", AnswerType.TEXT),
    "function": ("function", "Signer function", AnswerType.TEXT),
    "date": ("date", "Date", AnswerType.DATE),
}


def is_line_placeholder(value: object) -> bool:
    """Return whether a cell contains only a dotted or underscored form line."""
    return (
        isinstance(value, str)
        and LINE_PLACEHOLDER_PATTERN.fullmatch(value) is not None
    )


def _normalized_label(value: object) -> str:
    """Normalize a short bilingual completion label for exact comparison."""
    if not isinstance(value, str):
        return ""
    words = re.sub(r"[^\w]+", " ", value.casefold())
    return " ".join(words.split())


def _completion_kind(label: str) -> tuple[str, AnswerType] | None:
    """Map a conservative completion label to its signer detail and type."""
    if "questionnaire was fulfilled by" in label or "questionnaire completed by" in label:
        return "name", AnswerType.TEXT
    if label in {"name and position", "nazwisko i stanowisko name and position"}:
        return "function", AnswerType.TEXT
    if label in {"adres e mail", "e mail", "e mail address"}:
        return "email", AnswerType.TEXT
    if label in {"tel no", "telephone", "phone", "phone no"}:
        return "phone", AnswerType.TEXT
    if label in {
        "podpis signature",
        "podpis signature dostawca supplier",
        "signature",
        "signature supplier",
    }:
        return "signature", AnswerType.SIGNATURE
    if label in {"data date", "date"}:
        return "date", AnswerType.DATE
    return None


def _merged_ranges_by_anchor(
        worksheet: Worksheet,
) -> dict[tuple[int, int], CellRange]:
    return {
        (cell_range.min_row, cell_range.min_col): cell_range
        for cell_range in worksheet.merged_cells.ranges
    }


def _target_above_label(
        worksheet: Worksheet,
        label_cell,
        merged_by_anchor: dict[tuple[int, int], CellRange],
):
    """Find the form-line cell directly above one completion label."""
    if label_cell.row <= 1:
        return None
    label_range = merged_by_anchor.get((label_cell.row, label_cell.column))
    start_column = (
        label_range.min_col if label_range is not None else label_cell.column
    )
    end_column = (
        label_range.max_col if label_range is not None else label_cell.column
    )
    candidates = [
        worksheet.cell(row=label_cell.row - 1, column=column)
        for column in range(start_column, end_column + 1)
    ]
    ordinary_cells = [
        cell for cell in candidates if not isinstance(cell, MergedCell)
    ]
    for cell in ordinary_cells:
        if is_line_placeholder(cell.value):
            return cell
    for cell in ordinary_cells:
        if cell.value is not None:
            return cell
    return None


def _extract_inline_signoff_fields(
        worksheet: Worksheet,
        sheet_index: int,
        start_index: int,
        merged_by_anchor: dict[tuple[int, int], CellRange],
) -> list[DocumentField]:
    """Extract a compact signature/name/position/date block in shared cells.

    The complete four-part cluster is required. This prevents ordinary contact
    labels named ``Name`` or ``Position`` from being mistaken for sign-off
    targets. A line directly above a label belongs to the established
    above-label layout and therefore excludes the cluster from this rule.
    """
    candidates: list[tuple[object, str, str, AnswerType]] = []
    for row in worksheet.iter_rows():
        for cell in row:
            if isinstance(cell, MergedCell):
                continue
            kind = INLINE_SIGNOFF_KINDS.get(_normalized_label(cell.value))
            if kind is not None:
                detail, label, answer_type = kind
                candidates.append((cell, detail, label, answer_type))

    signature_cells = [
        cell for cell, detail, _, _ in candidates if detail == "signature"
    ]
    for signature_cell in signature_cells:
        nearby = [
            item for item in candidates
            if item[0].column == signature_cell.column
            and abs(item[0].row - signature_cell.row) <= 6
        ]
        details = {detail for _, detail, _, _ in nearby}
        if not {"signature", "name", "function", "date"}.issubset(details):
            continue
        uses_above_label_line = False
        for cell, detail, _, _ in nearby:
            if detail == "signature":
                continue
            target = _target_above_label(worksheet, cell, merged_by_anchor)
            if target is not None and is_line_placeholder(target.value):
                uses_above_label_line = True
                break
        if uses_above_label_line:
            continue

        fields: list[DocumentField] = []
        seen_details: set[str] = set()
        for cell, detail, label, answer_type in sorted(
                nearby,
                key=lambda item: (item[0].row, item[0].column),
        ):
            if detail in seen_details:
                continue
            seen_details.add(detail)
            prefix = f"{str(cell.value).rstrip()} "
            fields.append(
                DocumentField(
                    field_index=start_index + len(fields),
                    label=label,
                    current_value=None,
                    context_labels=[SIGNER_CONTEXT, SIGNATURE_SECTION_CONTEXT],
                    write_prefix=prefix,
                    answer_type=answer_type,
                    sheet_index=sheet_index,
                    row_index=cell.row - 1,
                    column_index=cell.column - 1,
                )
            )
        return fields
    return []


def extract_completion_fields(
        worksheet: Worksheet,
        sheet_index: int,
        start_index: int,
) -> list[DocumentField]:
    """Extract a compact completed-by block without relying on fixed rows."""
    merged_by_anchor = _merged_ranges_by_anchor(worksheet)
    recognized: list[tuple[object, str, AnswerType]] = []

    for row in worksheet.iter_rows():
        for cell in row:
            if isinstance(cell, MergedCell):
                continue
            normalized = _normalized_label(cell.value)
            completion_kind = _completion_kind(normalized)
            if completion_kind is not None:
                detail, answer_type = completion_kind
                recognized.append((cell, detail, answer_type))

    anchor_rows = [
        cell.row
        for cell, detail, _ in recognized
        if detail == "name"
    ]
    fields: list[DocumentField] = []
    if anchor_rows:
        anchor_row = min(anchor_rows)
        for label_cell, detail, answer_type in recognized:
            if not anchor_row <= label_cell.row <= anchor_row + 15:
                continue
            target_cell = _target_above_label(
                worksheet,
                label_cell,
                merged_by_anchor,
            )
            if target_cell is None:
                continue
            current_value = target_cell.value
            if is_line_placeholder(current_value):
                current_value = None
            label = {
                "name": "Completed by name",
                "function": "Completed by position",
                "email": "Completed by email",
                "phone": "Completed by phone",
                "signature": "Signature",
                "date": "Date",
            }[detail]
            fields.append(
                DocumentField(
                    field_index=start_index + len(fields),
                    label=label,
                    current_value=(
                        str(current_value).strip()
                        if current_value is not None
                        else None
                    ),
                    context_labels=[SIGNER_CONTEXT],
                    answer_type=answer_type,
                    sheet_index=sheet_index,
                    row_index=target_cell.row - 1,
                    column_index=target_cell.column - 1,
                )
            )
    fields.extend(
        _extract_inline_signoff_fields(
            worksheet,
            sheet_index,
            start_index + len(fields),
            merged_by_anchor,
        )
    )
    return fields
