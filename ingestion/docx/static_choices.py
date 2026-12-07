"""Extract reusable choice controls represented by ordinary Word text.

Some questionnaires draw choices with typed characters instead of native Word
controls. This module recognizes two conservative layouts: an inline
``O Yes / O No`` pair and a repeated blank marker column beside option labels.
It never edits the document.
"""

import re
from collections import defaultdict
from typing import Mapping

from docx.document import Document as DocxDocument
from docx.oxml.ns import qn

from ingestion.docx.applicability import apply_applicability
from ingestion.docx.text_spans import choice_label
from ingestion.docx.structure import (
    _normalized_text,
    _table_section_contexts,
    _unique_context_labels,
    _visible_xml_text,
)
from models.questionnaire import (
    AnswerType,
    DocumentField,
    DocumentOption,
    OptionControlKind,
    TextSpan,
)

STATIC_MARKERS = "Oo○◯☐□Xx☒☑"
SELECTED_MARKERS = frozenset("Xx☒☑")
OPTION_PATTERN = re.compile(
    rf"(?P<marker>[{re.escape(STATIC_MARKERS)}])\s*"
    r"(?P<label>yes|no|ja|nein|n/?a|not\s+applicable)\b",
    flags=re.IGNORECASE,
)
PAREN_OPTION_PATTERN = re.compile(
    r"(?P<label>yes|no|ja|nein|n/?a|not\s+applicable)\s*\(\s*(?P<marker>[Xx✓✔]?)\s*\)",
    flags=re.IGNORECASE,
)
GROUP_PROMPT_PATTERN = re.compile(
    r"\b(?:select|choose|which|what|certificat|applicable|mark|tick)\w*\b",
    flags=re.IGNORECASE,
)
SIMPLE_MARKER_PATTERN = re.compile(
    rf"^[{re.escape(STATIC_MARKERS)}]$",
    flags=re.IGNORECASE,
)
NATIVE_CHECKBOX_TAG = qn("w14:checkbox")


def _unique_row_cells(row) -> list[tuple[int, object]]:
    """Return physical row cells once, retaining their first grid index."""
    cells: list[tuple[int, object]] = []
    seen_cells: set[object] = set()
    for cell_index, cell in enumerate(row.cells):
        if cell._tc in seen_cells:
            continue
        seen_cells.add(cell._tc)
        cells.append((cell_index, cell))
    return cells


def _normalized_option_label(label: str) -> str:
    """Normalize the supported English and German boolean labels."""
    return choice_label(label)


def _choice_pattern(text):
    return PAREN_OPTION_PATTERN if PAREN_OPTION_PATTERN.search(text) else OPTION_PATTERN


def _option_span(text, index):
    pattern = _choice_pattern(text)
    match = list(pattern.finditer(text))[index]
    start, end = match.span("marker")
    return TextSpan(start=start, end=end, expected=text[start:end])


def _static_yes_no_options(text: str) -> list[tuple[str, bool, int]]:
    """Return a complete Yes/No(/N/A) marker group or an empty list."""
    normalized = _normalized_text(text)
    pattern = _choice_pattern(normalized)
    matches = list(pattern.finditer(normalized))
    if len(matches) not in {2, 3}:
        return []

    remainder = pattern.sub("", normalized)
    if re.sub(r"[\s|/,;:\-]", "", remainder):
        return []

    options = [
        (
            _normalized_option_label(match.group("label")),
            match.group("marker") in SELECTED_MARKERS,
            option_index,
        )
        for option_index, match in enumerate(matches)
    ]
    if {label for label, _, _ in options} not in ({"Yes", "No"}, {"Yes", "No", "N/A"}):
        return []
    return options


def _nearest_left_label(
        row_cells: list[tuple[int, object]],
        target_position: int,
) -> str:
    """Return the closest visible non-choice cell to the left."""
    for _, cell in reversed(row_cells[:target_position]):
        text = _visible_xml_text(cell._tc)
        if text and not _static_yes_no_options(text):
            return text
    return ""


def _marker_cell_state(cell) -> bool | None:
    """Return a blank/selected marker state, or None for ordinary content."""
    marker = _normalized_text(cell.text)
    if not marker:
        return False
    if not SIMPLE_MARKER_PATTERN.fullmatch(marker):
        return None
    return marker in SELECTED_MARKERS


def _looks_like_vertical_group_prompt(text: str) -> bool:
    """Require explicit choice language before grouping blank marker cells."""
    return "?" in text or bool(GROUP_PROMPT_PATTERN.search(text))


def _static_choice_extraction(
        document: DocxDocument,
        start_index: int,
) -> tuple[list[DocumentField], set[tuple[int, int, int]]]:
    """Return static fields and cells reserved for their choice markers."""
    fields: list[DocumentField] = []
    reserved_cells: set[tuple[int, int, int]] = set()
    table_contexts = _table_section_contexts(document)

    # Inline O/X Yes/No groups.
    for table_index, table in enumerate(document.tables):
        for row_index, row in enumerate(table.rows):
            row_cells = _unique_row_cells(row)
            for cell_position, (cell_index, cell) in enumerate(row_cells):
                if next(cell._tc.iter(NATIVE_CHECKBOX_TAG), None) is not None:
                    continue
                indexed_options = _static_yes_no_options(
                    _visible_xml_text(cell._tc)
                )
                if not indexed_options:
                    continue
                label = _nearest_left_label(row_cells, cell_position)
                if not label:
                    continue

                fields.append(
                    DocumentField(
                        field_index=start_index + len(fields),
                        label=label,
                        context_labels=_unique_context_labels(
                            table_contexts.get(table_index)
                        ),
                        answer_type=AnswerType.SINGLE_CHOICE,
                        options=[
                            DocumentOption(
                                label=option_label,
                                current_selected=selected,
                                control_kind=(
                                    OptionControlKind.PARENTHESIZED_MARKER if _choice_pattern(_visible_xml_text(cell._tc)) == PAREN_OPTION_PATTERN
                                    else OptionControlKind.STATIC_TEXT_MARKER
                                ),
                                text_span=_option_span(_visible_xml_text(cell._tc), control_index),
                                control_index=control_index,
                                table_index=table_index,
                                row_index=row_index,
                                cell_index=cell_index,
                            )
                            for option_label, selected, control_index
                            in indexed_options
                        ],
                    )
                )

                # A complete choice group already owns the answer for this row.
                # Unlabelled blank cells after it are layout space, not another
                # free-text answer target.
                for trailing_index, trailing_cell in row_cells[cell_position + 1:]:
                    if not _visible_xml_text(trailing_cell._tc):
                        reserved_cells.add(
                            (table_index, row_index, trailing_index)
                        )

    # Repeated blank marker cells beside vertically listed option labels.
    vertical_groups: dict[
        tuple[int, object, int, int],
        list[tuple[int, object, str]],
    ] = defaultdict(list)
    for table_index, table in enumerate(document.tables):
        for row_index, row in enumerate(table.rows):
            row_cells = _unique_row_cells(row)
            for marker_position in range(1, len(row_cells) - 1):
                marker_index, marker_cell = row_cells[marker_position]
                option_index, option_cell = row_cells[marker_position + 1]
                marker_state = _marker_cell_state(marker_cell)
                option_label = _visible_xml_text(option_cell._tc)
                if marker_state is None or not option_label:
                    continue
                if len(option_label) > 80 or option_label.rstrip().endswith(("?", ":")):
                    continue

                anchor_index, anchor_cell = row_cells[marker_position - 1]
                anchor_label = _visible_xml_text(anchor_cell._tc)
                if (
                        anchor_index >= marker_index
                        or not anchor_label
                        or not _looks_like_vertical_group_prompt(anchor_label)
                ):
                    continue

                vertical_groups[
                    (table_index, anchor_cell._tc, marker_index, option_index)
                ].append((row_index, marker_cell, option_label))

    for (
            table_index,
            anchor_identity,
            marker_index,
            option_index,
    ), option_rows in vertical_groups.items():
        unique_option_labels = {
            option_label.casefold() for _, _, option_label in option_rows
        }
        if len(option_rows) < 2 or len(unique_option_labels) != len(option_rows):
            continue

        first_row_index = option_rows[0][0]
        anchor_cell = document.tables[table_index].rows[first_row_index].cells[
            marker_index - 1
        ]
        label = _visible_xml_text(anchor_cell._tc)
        fields.append(
            DocumentField(
                field_index=start_index + len(fields),
                label=label,
                context_labels=_unique_context_labels(
                    table_contexts.get(table_index)
                ),
                answer_type=AnswerType.MULTIPLE_CHOICE,
                options=[
                    DocumentOption(
                        label=option_label,
                        current_selected=bool(_marker_cell_state(marker_cell)),
                        control_kind=OptionControlKind.BLANK_CELL_MARKER,
                        control_index=0,
                        table_index=table_index,
                        row_index=row_index,
                        cell_index=marker_index,
                    )
                    for row_index, marker_cell, option_label in option_rows
                ],
            )
        )

        # Reserve every marker cell covered by the same merged prompt,
        # including optional trailing spacer rows without an option label.
        table = document.tables[table_index]
        for row_index, row in enumerate(table.rows):
            if row.cells[marker_index - 1]._tc is not anchor_identity:
                continue
            marker_cell = row.cells[marker_index]
            if _marker_cell_state(marker_cell) is not None:
                reserved_cells.add((table_index, row_index, marker_index))

    return fields, reserved_cells


def extract_static_choice_fields(
        document: DocxDocument,
        start_index: int = 0,
        condition_values: Mapping[str, bool] | None = None,
) -> list[DocumentField]:
    """Extract supported plain-text and blank-cell choice groups."""
    fields, _ = _static_choice_extraction(document, start_index)
    return apply_applicability(document, fields, condition_values)


def static_choice_reserved_cells(
        document: DocxDocument,
) -> set[tuple[int, int, int]]:
    """Return blank cells owned by supported static choice groups."""
    _, reserved_cells = _static_choice_extraction(document, start_index=0)
    return reserved_cells
