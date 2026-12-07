"""Shared, read-only helpers for understanding native DOCX structure.

This module owns low-level document traversal and text normalization. It does
not decide which checkbox represents an answer and it never edits a document.
"""

import re
from typing import Sequence

from docx.document import Document as DocxDocument
from docx.oxml.ns import qn

from models.questionnaire import AnswerType, DocumentCell

TEXT_TAG = qn("w:t")
PARAGRAPH_TAG = qn("w:p")
TABLE_TAG = qn("w:tbl")


def looks_like_question(text: str) -> bool:
    """Conservatively decide whether paragraph text looks like a form prompt."""
    return text.rstrip().endswith(("?", ":"))


def _normalized_text(text: str) -> str:
    """Collapse document whitespace into one readable line of text."""
    return " ".join(text.split())


def _visible_xml_text(element, *, excluded_tags: frozenset[str] = frozenset()) -> str:
    """Read text inside normal runs and content controls in document order."""
    def included_nodes(node):
        if node.tag in excluded_tags:
            return
        yield node
        for child in node:
            yield from included_nodes(child)

    parts = []
    separators = {PARAGRAPH_TAG, qn("w:tab"), qn("w:br"), qn("w:cr")}
    nodes = included_nodes(element) if excluded_tags else element.iter()
    for node in nodes:
        if node.tag in separators:
            parts.append(" ")
        elif node.tag == TEXT_TAG and node.text:
            # Formatting runs can split a word or number. Word displays these
            # runs contiguously; only actual document breaks add whitespace.
            parts.append(node.text)
    return _normalized_text("".join(parts))


def _normalized_section_name(value: str) -> str:
    """Normalize a section reference so headings and instructions can match."""
    return _normalized_text(value).casefold()


def _top_level_blocks(document):
    """Yield top-level paragraphs and tables in their real document order."""
    paragraph_index = 0
    table_index = 0

    for child in document.element.body.iterchildren():
        if child.tag == PARAGRAPH_TAG:
            yield "paragraph", paragraph_index, child
            paragraph_index += 1
        elif child.tag == TABLE_TAG:
            yield "table", table_index, child
            table_index += 1


def _table_section_contexts(document) -> dict[int, str]:
    """Map each top-level table to its nearest earlier visible paragraph."""
    contexts: dict[int, str] = {}
    previous_visible_paragraph = ""

    for block_type, block_index, element in _top_level_blocks(document):
        if block_type == "paragraph":
            visible_text = _visible_xml_text(element)
            if visible_text:
                previous_visible_paragraph = visible_text
        elif previous_visible_paragraph:
            contexts[block_index] = previous_visible_paragraph

    return contexts


def _unique_context_labels(*labels: str | None) -> list[str]:
    """Return readable context labels without blanks or duplicates."""
    context_labels: list[str] = []
    seen: set[str] = set()

    for label in labels:
        if not label:
            continue
        normalized = _normalized_text(label)
        comparison_key = normalized.casefold().rstrip(":")
        if not normalized or comparison_key in seen:
            continue
        seen.add(comparison_key)
        context_labels.append(normalized)

    return context_labels


def _infer_text_answer_type(label: str) -> AnswerType:
    """Recognize answer types that are unsafe to treat as ordinary text."""
    normalized_label = _normalized_text(label).casefold()
    if re.search(r"\bsignature\b", normalized_label):
        return AnswerType.SIGNATURE
    if re.search(r"\b(?:company\s+stamp|official\s+stamp)\b", normalized_label):
        return AnswerType.MANUAL_ONLY
    if re.search(
            r"\b(?:please\s+)?(?:attach|send\s+us\s+a\s+copy)\b",
            normalized_label,
    ):
        return AnswerType.MANUAL_ONLY
    recent_event = re.search(
        r"\b(?:last|latest|most\s+recent)\b.*"
        r"\b(?:recall|withdrawal|incident|non-?conform\w*)\b",
        normalized_label,
    )
    requested_details = set(
        re.findall(
            r"\b(?:product|reason|date|details?|description)\b",
            normalized_label,
        )
    )
    if recent_event and len(requested_details) >= 2:
        # This asks for a specific event record, not whether a general recall
        # procedure exists. Without an approved incident record it must remain
        # blank instead of accepting a tempting boolean "Yes" fact.
        return AnswerType.MANUAL_ONLY
    date_labels = {
        "date",
        "date of completion",
        "completion date",
        "fill date",
        "filling date",
        "questionnaire date",
        "signature date",
        "date signed",
        "today's date",
        "datum",
        "data wypełnienia",
    }
    label_parts = {
        part.strip(" .:-")
        for part in re.split(r"\s+/\s+", normalized_label)
    }
    if label_parts.intersection(date_labels):
        return AnswerType.DATE
    return AnswerType.TEXT


def extract_table_cells(document: DocxDocument) -> list[DocumentCell]:
    """Return text and coordinates for each top-level cell in one document."""
    extracted_cells: list[DocumentCell] = []

    for table_index, table in enumerate(document.tables):
        for row_index, row in enumerate(table.rows):
            seen_cells: set[object] = set()
            for cell_index, cell in enumerate(row.cells):
                cell_identity = cell._tc
                if cell_identity in seen_cells:
                    continue
                seen_cells.add(cell_identity)

                extracted_cells.append(
                    DocumentCell(
                        table_index=table_index,
                        row_index=row_index,
                        cell_index=cell_index,
                        text=cell.text.strip(),
                    )
                )

    return extracted_cells


def format_table_structure(cells: Sequence[DocumentCell]) -> str:
    """Create a readable table map for diagnostics or future layout analysis."""
    lines: list[str] = []
    previous_table_index: int | None = None
    previous_row_index: int | None = None

    for cell in cells:
        if cell.table_index != previous_table_index:
            if lines:
                lines.append("")
            lines.append(f"TABLE {cell.table_index}")
            previous_table_index = cell.table_index
            previous_row_index = None

        if cell.row_index != previous_row_index:
            if previous_row_index is not None:
                lines.append("")
            lines.append(f"ROW {cell.row_index}")
            previous_row_index = cell.row_index

        lines.append(f"CELL {cell.cell_index}: {cell.text}")

    return "\n".join(lines)
