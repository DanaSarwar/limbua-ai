"""Extract safe text-answer targets from native DOCX structure."""

import re
from typing import Mapping, Sequence

from docx.document import Document as DocxDocument

from ingestion.docx.applicability import apply_applicability
from ingestion.docx.controls import (
    has_supported_checkbox,
    inline_table_text_fields,
    previous_controlled_row_context,
)
from ingestion.docx.structure import (
    _infer_text_answer_type,
    _normalized_text,
    _table_section_contexts,
    _top_level_blocks,
    _unique_context_labels,
    _visible_xml_text,
    looks_like_question,
)
from models.questionnaire import DocumentCell, DocumentField

CONTACT_GROUP_PATTERN = re.compile(
    r"\b(?:contact|person|representative)s?\b|\bkontakt|ansprechpartner",
    flags=re.IGNORECASE,
)
INTRODUCTORY_STATEMENT_PATTERN = re.compile(
    r"\bconsists?\s+of\b|^\s*in\s+case\s+you\s+are\b",
    flags=re.IGNORECASE,
)
YES_NO_COLUMN_PATTERN = re.compile(
    r"\b(?:yes|tak)\s*/\s*(?:no|nie)\b",
    flags=re.IGNORECASE,
)
COMMENT_COLUMN_PATTERN = re.compile(
    r"\b(?:comment|komentarz)\b",
    flags=re.IGNORECASE,
)
SUPPLIER_COMPLETION_CONTEXT = "Supplier completion signature section"


def _parallel_bilingual_targets(
        row_cells: Sequence[DocumentCell],
) -> list[tuple[DocumentCell, str]]:
    """Pair bilingual comma-separated labels with adjacent blank cells.

    For example, ``PLZ, Ort / Zip Code, City`` followed by two independent
    blank cells represents two answer targets, not one combined answer.
    """
    first_blank_position = next(
        (
            position
            for position, cell in enumerate(row_cells)
            if not cell.text.strip()
        ),
        None,
    )
    if first_blank_position is None:
        return []

    blank_cells = list(row_cells[first_blank_position:])
    if len(blank_cells) < 2 or any(cell.text.strip() for cell in blank_cells):
        return []

    label = _normalized_text(
        " ".join(cell.text for cell in row_cells[:first_blank_position])
    )
    languages = re.split(r"\s*/\s*", label)
    if len(languages) != 2:
        return []

    label_groups = [
        [part.strip(" :") for part in language.split(",")]
        for language in languages
    ]
    if any(
            len(group) != len(blank_cells) or not all(group)
            for group in label_groups
    ):
        return []

    return [
        (cell, f"{label_groups[0][index]} / {label_groups[1][index]}")
        for index, cell in enumerate(blank_cells)
    ]


def _looks_like_contact_group(label: str) -> bool:
    """Recognize a contact/person row that scopes following detail rows."""
    return bool(CONTACT_GROUP_PATTERN.search(label)) and not bool(
        _contact_detail_kind(label)
    )


def _looks_like_contact_detail(label: str) -> bool:
    """Recognize generic contact details that require surrounding context."""
    return _contact_detail_kind(label) is not None


def _row_text_targets(
        row_cells: Sequence[DocumentCell],
) -> list[tuple[DocumentCell, str]]:
    """Return blank table cells and their contiguous labels to the left."""
    parallel_targets = _parallel_bilingual_targets(row_cells)
    if parallel_targets:
        return parallel_targets

    targets: list[tuple[DocumentCell, str]] = []

    for position, cell in enumerate(row_cells):
        if cell.text or position == 0:
            continue

        label_parts: list[str] = []
        for left_cell in reversed(row_cells[:position]):
            if not left_cell.text:
                break
            label_parts.insert(0, left_cell.text)

        label = " ".join(label_parts).strip()
        if label:
            targets.append((cell, label))

    return targets


def _compound_header_targets(
        rows: Mapping[tuple[int, int], Sequence[DocumentCell]],
) -> dict[tuple[int, int, int], tuple[str, list[str]]]:
    """Map answer cells below explicit Yes/No and Comment headers.

    Some Word forms vertically merge the question cell across a header row and
    its blank answer row. ``python-docx`` exposes the repeated merged question
    in both rows, which gives us a deterministic way to recognize the layout.
    """
    targets: dict[tuple[int, int, int], tuple[str, list[str]]] = {}

    for (table_index, row_index), row_cells in rows.items():
        if row_index == 0:
            continue
        previous_cells = rows.get((table_index, row_index - 1), ())
        if len(previous_cells) < 3 or len(row_cells) < 3:
            continue

        previous_by_index = {
            cell.cell_index: cell for cell in previous_cells
        }
        current_by_index = {cell.cell_index: cell for cell in row_cells}
        required_indexes = {0, 1, 2}
        if (
                not required_indexes.issubset(previous_by_index)
                or not required_indexes.issubset(current_by_index)
        ):
            continue

        question = _normalized_text(previous_by_index[0].text)
        repeated_question = _normalized_text(current_by_index[0].text)
        if not question or repeated_question != question:
            continue

        yes_no_header = _normalized_text(previous_by_index[1].text)
        comment_header = _normalized_text(previous_by_index[2].text)
        if (
                not YES_NO_COLUMN_PATTERN.search(yes_no_header)
                or not COMMENT_COLUMN_PATTERN.search(comment_header)
                or current_by_index[1].text.strip()
                or current_by_index[2].text.strip()
        ):
            continue

        targets[(table_index, row_index, 1)] = (
            question,
            [yes_no_header],
        )
        targets[(table_index, row_index, 2)] = (
            comment_header,
            [question],
        )

    return targets


def _contact_detail_kind(label: str) -> str | None:
    """Return the contact property represented by one short column heading."""
    normalized = _normalized_text(label).casefold()
    if re.search(r"\be-?mail\b", normalized):
        return "email"
    if re.search(
            r"\b(?:phone|telephone|telefon|tel\.?)\b",
            normalized,
    ):
        return "phone"
    if re.search(r"\bname\b", normalized):
        return "name"
    if re.search(r"\b(?:function|funktion|position|role)\b", normalized):
        return "role"
    if re.search(r"\bfax\b", normalized):
        return "fax"
    return None


def _contact_grid_headers(
        row_cells: Sequence[DocumentCell],
) -> dict[int, str]:
    """Recognize a row of reusable contact-column headings."""
    headers = {
        cell.cell_index: _normalized_text(cell.text)
        for cell in row_cells
        if cell.text and _contact_detail_kind(cell.text) is not None
    }
    detail_kinds = {
        _contact_detail_kind(label)
        for label in headers.values()
    }
    if len(headers) < 2 or len(detail_kinds) < 2:
        return {}
    if not detail_kinds.intersection({"name", "phone", "email"}):
        return {}
    return headers


def _contact_group_from_row(
        row_cells: Sequence[DocumentCell],
) -> str | None:
    """Return a merged contact-section label without mistaking data for one."""
    visible_labels = [
        _normalized_text(cell.text)
        for cell in row_cells
        if cell.text.strip()
    ]
    if len(visible_labels) != 1:
        return None
    label = visible_labels[0]
    return label if _looks_like_contact_group(label) else None


def _contact_row_context(ordinal: int) -> str:
    """Give repeated blank contact rows stable, answer-free context."""
    if ordinal == 1:
        return "Primary contact row"
    if ordinal == 2:
        return "Secondary contact row"
    return f"Contact row {ordinal}"


def _contact_grid_targets(
        rows: Mapping[tuple[int, int], Sequence[DocumentCell]],
) -> dict[tuple[int, int, int], tuple[str, list[str]]]:
    """Map blank cells below contact headers to their exact column labels."""
    targets: dict[tuple[int, int, int], tuple[str, list[str]]] = {}
    active_table_index: int | None = None
    active_headers: dict[int, str] = {}
    active_group: str | None = None
    group_row_ordinal = 0

    for (table_index, row_index), row_cells in rows.items():
        if table_index != active_table_index:
            active_table_index = table_index
            active_headers = {}
            active_group = None
            group_row_ordinal = 0

        new_group = _contact_group_from_row(row_cells)
        if new_group is not None:
            active_group = new_group
            group_row_ordinal = 0
            continue

        new_headers = _contact_grid_headers(row_cells)
        if new_headers:
            active_headers = new_headers
            group_row_ordinal = 0
            continue

        if not active_headers:
            continue

        cells_by_index = {cell.cell_index: cell for cell in row_cells}
        if not set(active_headers).issubset(cells_by_index):
            active_headers = {}
            active_group = None
            group_row_ordinal = 0
            continue

        blank_header_indexes = [
            cell_index
            for cell_index in active_headers
            if not cells_by_index[cell_index].text.strip()
        ]
        if not blank_header_indexes:
            continue

        group_row_ordinal += 1
        row_identity = _normalized_text(
            " ".join(
                cells_by_index[cell_index].text
                for cell_index in active_headers
                if _contact_detail_kind(active_headers[cell_index]) == "role"
                and cells_by_index[cell_index].text.strip()
            )
        )
        row_context = row_identity or _contact_row_context(group_row_ordinal)
        context_labels = _unique_context_labels(active_group, row_context)

        for cell_index in blank_header_indexes:
            targets[(table_index, row_index, cell_index)] = (
                active_headers[cell_index],
                context_labels,
            )

    return targets


def _supplier_completion_labels(
        row_cells: Sequence[DocumentCell],
) -> tuple[str, str] | None:
    """Recognize labels below a three-part supplier sign-off line.

    The blank line must have matching labels for place/date, position/name,
    and signature/stamp directly beneath it. Requiring the complete pattern
    keeps unrelated blank rows and customer-only review blocks out of scope.
    """
    if len(row_cells) != 3:
        return None

    place_date, position_name, signature_stamp = (
        _normalized_text(cell.text).casefold() for cell in row_cells
    )
    if not (
            re.search(r"\b(?:ort|place)\b", place_date)
            and re.search(r"\b(?:datum|date)\b", place_date)
            and re.search(r"\bposition\b", position_name)
            and re.search(r"\bname\b", position_name)
            and re.search(r"\b(?:signatur|signature)\b", signature_stamp)
            and re.search(r"\b(?:stempel|stamp)\b", signature_stamp)
    ):
        return None
    return row_cells[0].text, row_cells[1].text


def extract_supplier_completion_fields(
        document: DocxDocument,
        cells: Sequence[DocumentCell],
        start_index: int,
) -> list[DocumentField]:
    """Extract approved signer values written above a labelled footer line."""
    rows: dict[tuple[int, int], list[DocumentCell]] = {}
    for cell in cells:
        rows.setdefault((cell.table_index, cell.row_index), []).append(cell)

    fields: list[DocumentField] = []
    table_contexts = _table_section_contexts(document)
    for (table_index, row_index), row_cells in rows.items():
        if len(row_cells) != 3 or any(cell.text.strip() for cell in row_cells):
            continue
        next_row = rows.get((table_index, row_index + 1), ())
        labels = _supplier_completion_labels(next_row)
        if labels is None:
            continue

        for cell, label in zip(row_cells[:2], labels, strict=True):
            fields.append(
                DocumentField(
                    field_index=start_index + len(fields),
                    label=label,
                    context_labels=_unique_context_labels(
                        table_contexts.get(table_index),
                        SUPPLIER_COMPLETION_CONTEXT,
                    ),
                    answer_type=_infer_text_answer_type(label),
                    table_index=table_index,
                    row_index=row_index,
                    cell_index=cell.cell_index,
                )
            )
    return fields


def _paragraph_candidate_is_safe(document, field: DocumentField) -> bool:
    """Reject paragraph candidates that introduce later structured answers."""
    if field.paragraph_index is None:
        return True
    if INTRODUCTORY_STATEMENT_PATTERN.search(field.label):
        return False
    if field.label.count("?") >= 2:
        return True

    blocks = list(_top_level_blocks(document))
    target_position = next(
        (
            position
            for position, (block_type, block_index, _) in enumerate(blocks)
            if block_type == "paragraph"
               and block_index == field.paragraph_index
        ),
        None,
    )
    if target_position is None:
        return False

    for block_type, _, element in blocks[target_position + 1:]:
        if block_type == "table":
            return False
        if has_supported_checkbox(element):
            return False
        if _visible_xml_text(element):
            return True

    return True


def extract_docx_field_candidates(
        document: DocxDocument,
        cells: Sequence[DocumentCell],
        condition_values: Mapping[str, bool] | None = None,
        excluded_table_cells: set[tuple[int, int, int]] | None = None,
) -> list[DocumentField]:
    """Return broad candidates from one already-loaded document."""
    excluded_table_cells = excluded_table_cells or set()
    rows: dict[tuple[int, int], list[DocumentCell]] = {}
    for cell in cells:
        row_key = (cell.table_index, cell.row_index)
        rows.setdefault(row_key, []).append(cell)

    fields: list[DocumentField] = []
    table_contexts = _table_section_contexts(document)
    contact_grid_targets = _contact_grid_targets(rows)
    compound_header_targets = _compound_header_targets(rows)
    active_contact_groups: dict[int, str] = {}

    for (table_index, row_index), row_cells in rows.items():
        previous_control_context = previous_controlled_row_context(
            document,
            table_index,
            row_index,
        )
        grid_target_coordinates = {
            cell_index
            for target_table, target_row, cell_index in contact_grid_targets
            if target_table == table_index and target_row == row_index
        }
        compound_target_coordinates = {
            cell_index
            for target_table, target_row, cell_index in compound_header_targets
            if target_table == table_index and target_row == row_index
        }
        row_targets = [
            (cell, label, [])
            for cell, label in _row_text_targets(row_cells)
            if (
                cell.cell_index not in grid_target_coordinates
                and cell.cell_index not in compound_target_coordinates
                and (
                    table_index,
                    row_index,
                    cell.cell_index,
                ) not in excluded_table_cells
            )
        ]
        for cell in row_cells:
            grid_target = contact_grid_targets.get(
                (table_index, row_index, cell.cell_index)
            )
            if grid_target is None:
                continue
            label, grid_context = grid_target
            row_targets.append((cell, label, grid_context))
        for cell in row_cells:
            compound_target = compound_header_targets.get(
                (table_index, row_index, cell.cell_index)
            )
            if compound_target is None:
                continue
            label, compound_context = compound_target
            row_targets.append((cell, label, compound_context))
        row_targets.sort(key=lambda target: target[0].cell_index)

        row_labels = [label for _, label, _ in row_targets]
        new_contact_group = next(
            (
                label
                for label in row_labels
                if _looks_like_contact_group(label)
            ),
            None,
        )
        inherited_contact_group = active_contact_groups.get(table_index)

        for cell, label, grid_context in row_targets:
            contact_group = None
            context_labels: list[str] = []
            if grid_context:
                context_labels = _unique_context_labels(
                    table_contexts.get(table_index),
                    *grid_context,
                )
            elif new_contact_group and label != new_contact_group:
                if _looks_like_contact_detail(label):
                    contact_group = new_contact_group
            elif (
                    inherited_contact_group
                    and _looks_like_contact_detail(label)
            ):
                contact_group = inherited_contact_group

            if not grid_context:
                context_labels = _unique_context_labels(
                    table_contexts.get(table_index),
                    contact_group,
                    previous_control_context,
                )

            fields.append(
                DocumentField(
                    field_index=len(fields),
                    label=label,
                    current_value=None,
                    context_labels=context_labels,
                    answer_type=_infer_text_answer_type(label),
                    table_index=cell.table_index,
                    row_index=cell.row_index,
                    cell_index=cell.cell_index,
                )
            )

        if new_contact_group:
            active_contact_groups[table_index] = new_contact_group
        elif row_labels and not all(
                _looks_like_contact_detail(label) for label in row_labels
        ):
            active_contact_groups.pop(table_index, None)

    fields.extend(inline_table_text_fields(document, start_index=len(fields)))

    for paragraph_index in range(1, len(document.paragraphs)):
        paragraph = document.paragraphs[paragraph_index]
        previous_paragraph = document.paragraphs[paragraph_index - 1]
        label = previous_paragraph.text.strip()

        if paragraph.text.strip() or not looks_like_question(label):
            continue

        fields.append(
            DocumentField(
                field_index=len(fields),
                label=label,
                current_value=None,
                answer_type=_infer_text_answer_type(label),
                paragraph_index=paragraph_index,
            )
        )

    return apply_applicability(document, fields, condition_values)


def extract_docx_fields(
        document: DocxDocument,
        candidates: Sequence[DocumentField],
) -> list[DocumentField]:
    """Filter broad candidates to structurally safe production text fields."""
    return [
        field
        for field in candidates
        if _paragraph_candidate_is_safe(document, field)
    ]
