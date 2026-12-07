"""Deterministic applicability rules shared by DOCX field extractors."""

import re
from typing import Mapping, Sequence

from models.questionnaire import DocumentField, FieldApplicability

from ingestion.docx.structure import (
    _normalized_section_name,
    _normalized_text,
    _top_level_blocks,
    _visible_xml_text,
)

GFSI_CERTIFIED_CONDITION = "gfsi_certified"
SUPPLIER_IS_FARM_CONDITION = "supplier_is_farm"
SECTION_REFERENCE_PATTERN = re.compile(
    r"\b((?:part|section)\s+[A-Za-z0-9]+)\b",
    flags=re.IGNORECASE,
)
SECTION_HEADING_PATTERN = re.compile(
    r"^\s*((?:part|section)\s+[A-Za-z0-9]+)\b",
    flags=re.IGNORECASE,
)
NUMBERED_RANGE_PATTERN = re.compile(
    r"\b(?:point|points|punkt|punkte)\s+(\d+)\s*[-–—]\s*(\d+)\b",
    flags=re.IGNORECASE,
)
REMAINDER_EXCLUSION_PATTERN = re.compile(
    r"\b(?:no\s+need|not\s+(?:necessary|required))\s+to\s+"
    r"(?:complete|fill(?:\s+in|\s+out)?)\s+(?:the\s+)?"
    r"(?:rest|remainder|remaining\s+part)\s+of\s+(?:the\s+)?"
    r"(?:form|questionnaire)\b",
    flags=re.IGNORECASE,
)


def _certificate_jump_target(text):
    """Recognize an explicit conditional jump, not a numbered question range."""
    if (not re.search(r"\b(?:if|with|in case of)\b", text, re.IGNORECASE)
            or not re.search(r"\b(?:certificat\w*|certified|gfsi)\b", text, re.IGNORECASE)):
        return None
    jump = re.search(r"\bgo\s+(?:directly\s+)?to\s+(?:sections?|parts?)\s+(\d+)\b", text, re.IGNORECASE)
    if jump:
        return int(jump.group(1))
    if re.search(r"\bgo\s+to\s+(?:the\s+)?end\s+of\s+(?:the\s+)?(?:questionnaire|form)\b", text, re.IGNORECASE):
        return "end"
    return None


def _numbered_section_heading(element):
    text = _visible_xml_text(element)
    named = SECTION_HEADING_PATTERN.match(text)
    if named:
        number = named.group(1).split()[-1]
        return int(number) if number.isdigit() else None
    # Numbered uppercase headings can sit at the start of a whole native table.
    # Ordinary numbered questions inside it do not become section boundaries.
    heading = re.match(r"^\s*(\d+)[.)]\s+[A-Z](?:[A-Z]|\s+[A-Z])", text)
    return int(heading.group(1)) if heading else None


def _certificate_jump_states(document, condition_values):
    """Keep skipped sections manual until the exact certificate condition holds.

    A generic GFSI flag cannot establish a condition naming particular schemes,
    holders or products. Unrecognized/ambiguous destination headings are not guessed.
    """
    blocks = list(_top_level_blocks(document))
    states = {}
    for index, (kind, _, element) in enumerate(blocks):
        if kind != "paragraph":
            continue
        instruction = _visible_xml_text(element)
        destination = _certificate_jump_target(instruction)
        if destination is None:
            continue
        if destination == "end":
            # In a form made of numbered section tables, the final table ends
            # the questions. Document/signature completion after it stays outside
            # this skip. Do not invent that boundary for other layouts.
            sections = [position for position in range(index + 1, len(blocks))
                        if _numbered_section_heading(blocks[position][2]) is not None]
            destinations = ([sections[-1] + 1] if sections and blocks[sections[-1]][0] == "table" else [])
        else:
            destinations = [position for position in range(index + 1, len(blocks))
                            if _numbered_section_heading(blocks[position][2]) == destination]
        if len(destinations) != 1:
            continue
        condition = _conditional_section_state(instruction, condition_values)
        state = {FieldApplicability.APPLICABLE: FieldApplicability.NOT_APPLICABLE,
                 FieldApplicability.NOT_APPLICABLE: FieldApplicability.APPLICABLE,
                 FieldApplicability.UNKNOWN: FieldApplicability.UNKNOWN}[condition]
        if state != FieldApplicability.APPLICABLE:
            for block_type, block_index, _ in blocks[index + 1:destinations[0]]:
                key = (block_type, block_index)
                states[key] = (FieldApplicability.UNKNOWN if key in states else state, instruction)
    return states


def _remainder_exclusion_instruction(text: str) -> bool:
    """Recognize an explicit GFSI rule that skips the remaining form."""
    normalized = _normalized_text(text)
    return bool(
        re.search(r"\bif\b", normalized, re.IGNORECASE)
        and re.search(r"\bgfsi\b", normalized, re.IGNORECASE)
        and REMAINDER_EXCLUSION_PATTERN.search(normalized)
    )


def _applicability_maps(
        document,
        condition_values: Mapping[str, bool] | None = None,
) -> tuple[
    dict[int, tuple[FieldApplicability, str | None]],
    dict[int, tuple[FieldApplicability, str | None]],
]:
    """Mark fields in explicitly conditional sections as unknown.

    A recognized condition may be resolved from approved runtime knowledge.
    Unknown conditions remain conservative and therefore stay blank.
    """
    conditional_sections: dict[str, str] = {}

    for paragraph in document.paragraphs:
        instruction = _normalized_text(paragraph.text)
        if not instruction or not re.search(r"\bif\b", instruction, re.IGNORECASE):
            continue
        if _certificate_jump_target(instruction) is not None:
            continue  # The destination is required, not itself a conditional section.

        for reference in SECTION_REFERENCE_PATTERN.finditer(instruction):
            section_name = _normalized_section_name(reference.group(1))
            conditional_sections[section_name] = instruction

    paragraph_map: dict[int, tuple[FieldApplicability, str | None]] = {}
    table_map: dict[int, tuple[FieldApplicability, str | None]] = {}
    active_section_condition: str | None = None
    active_remainder_condition: str | None = None
    jump_states = _certificate_jump_states(document, condition_values)

    for block_type, block_index, element in _top_level_blocks(document):
        if block_type == "paragraph":
            visible_text = _visible_xml_text(element)
            if _remainder_exclusion_instruction(visible_text):
                active_remainder_condition = visible_text
            heading = SECTION_HEADING_PATTERN.match(visible_text)
            if heading is not None:
                section_name = _normalized_section_name(heading.group(1))
                active_section_condition = conditional_sections.get(
                    section_name
                )

        active_condition = (
            active_remainder_condition or active_section_condition
        )
        state = _conditional_section_state(active_condition, condition_values)
        value = (state, active_condition)
        value = jump_states.get((block_type, block_index), value)
        if block_type == "paragraph":
            paragraph_map[block_index] = value
        else:
            table_map[block_index] = value

    return paragraph_map, table_map


def _conditional_section_state(
        instruction: str | None,
        condition_values: Mapping[str, bool] | None,
) -> FieldApplicability:
    """Resolve supported section instructions without asking the language model."""
    if instruction is None:
        return FieldApplicability.APPLICABLE

    normalized = _normalized_text(instruction).casefold()
    gfsi_certified = (condition_values or {}).get(GFSI_CERTIFIED_CONDITION)
    if _remainder_exclusion_instruction(instruction):
        supplier_is_farm = (condition_values or {}).get(
            SUPPLIER_IS_FARM_CONDITION
        )
        if gfsi_certified is True or (
                supplier_is_farm is True and re.search(r"\bfarm\b", normalized)):
            return FieldApplicability.NOT_APPLICABLE
        # "No need" is an exemption, not a prohibition on answering. Unknown
        # exemption status cannot make independently grounded ordinary answers
        # unsafe. This does not assert that either qualification is false.
        # Explicit conditional branches and jump instructions remain separate.
        return FieldApplicability.APPLICABLE

    missing_valid_certificate = bool(
        re.search(
            r"if\s+you\s+do\s+not\s+have\s+a\s+valid\s+certificate"
            r"|wenn\s+kein\s+gültiges\s+zertifikat",
            normalized,
        )
    )
    if (
            gfsi_certified is None
            or (
                "gfsi certified" not in normalized
                and not missing_valid_certificate
            )
    ):
        return FieldApplicability.UNKNOWN

    requires_not_certified = bool(
        re.search(r"\bif\s+you\s+are\s+not\s+gfsi\s+certified\b", normalized)
    ) or missing_valid_certificate
    requires_certified = bool(
        re.search(r"\bif\s+you\s+are\s+gfsi\s+certified\b", normalized)
    )
    if not requires_not_certified and not requires_certified:
        return FieldApplicability.UNKNOWN

    condition_is_met = (
        not gfsi_certified if requires_not_certified else gfsi_certified
    )
    return (
        FieldApplicability.APPLICABLE
        if condition_is_met
        else FieldApplicability.NOT_APPLICABLE
    )


def _numbered_range_conditions(document) -> list[tuple[int, int, str]]:
    """Read explicit conditional question ranges from paragraphs and cells."""
    instructions: list[str] = [
        _visible_xml_text(paragraph._p) for paragraph in document.paragraphs
    ]
    for table in document.tables:
        for row in table.rows:
            seen_cells: set[object] = set()
            for cell in row.cells:
                cell_identity = cell._tc
                if cell_identity in seen_cells:
                    continue
                seen_cells.add(cell_identity)
                instructions.append(_visible_xml_text(cell._tc))

    conditions: list[tuple[int, int, str]] = []
    seen_conditions: set[tuple[int, int, str]] = set()
    for instruction in instructions:
        if not instruction:
            continue
        for match in NUMBERED_RANGE_PATTERN.finditer(instruction):
            start, end = (int(match.group(1)), int(match.group(2)))
            condition = (start, end, instruction)
            if start <= end and condition not in seen_conditions:
                seen_conditions.add(condition)
                conditions.append(condition)
    return conditions


def _field_question_number(field: DocumentField) -> int | None:
    """Read a leading question number even when Word split its digits.

    A number followed directly by a letter is a quantity, not a question number:
    "24h Kontakt" is the 24-hour contact, never question 24 (customer form 2026-11-29:
    its 24-hour row fell into "points 14-26 only without a certificate" and was held).
    """
    match = re.match(r"^\s*(\d(?:\s*\d){0,2})(?![^\W\d_]|\d)", field.label)
    if match is None:
        return None
    return int(re.sub(r"\s+", "", match.group(1)))


def _table_row_question_numbers(document) -> dict[tuple[int, int], int]:
    """Map rows whose first visible cell is an explicit question number."""
    question_numbers: dict[tuple[int, int], int] = {}
    for table_index, table in enumerate(document.tables):
        for row_index, row in enumerate(table.rows):
            seen_cells: set[object] = set()
            for cell in row.cells:
                cell_identity = cell._tc
                if cell_identity in seen_cells:
                    continue
                seen_cells.add(cell_identity)
                visible_text = _visible_xml_text(cell._tc)
                if not visible_text:
                    continue
                number_text = re.sub(r"\s+", "", visible_text)
                if number_text.isdigit():
                    question_numbers[(table_index, row_index)] = int(number_text)
                break
    return question_numbers


def _field_table_coordinate(field: DocumentField) -> tuple[int, int] | None:
    """Return the table row containing a field or its first native option."""
    if field.table_index is not None and field.row_index is not None:
        return field.table_index, field.row_index
    if field.options:
        first_option = field.options[0]
        if first_option.table_index is not None and first_option.row_index is not None:
            return first_option.table_index, first_option.row_index
    return None


def _field_location_for_applicability(
        field: DocumentField,
) -> tuple[str, int] | None:
    """Return the top-level block containing a field or its first option."""
    if field.paragraph_index is not None:
        return "paragraph", field.paragraph_index
    if field.table_index is not None:
        return "table", field.table_index
    if field.options:
        first_option = field.options[0]
        if first_option.paragraph_index is not None:
            return "paragraph", first_option.paragraph_index
        if first_option.table_index is not None:
            return "table", first_option.table_index
    return None


def apply_applicability(
        document,
        fields: Sequence[DocumentField],
        condition_values: Mapping[str, bool] | None = None,
) -> list[DocumentField]:
    """Attach conservative section applicability to normalized fields."""
    paragraph_map, table_map = _applicability_maps(document, condition_values)
    range_conditions = _numbered_range_conditions(document)
    row_question_numbers = _table_row_question_numbers(document)
    updated_fields: list[DocumentField] = []

    for field in fields:
        location = _field_location_for_applicability(field)
        state = FieldApplicability.APPLICABLE
        reason = None
        if location is not None:
            block_type, block_index = location
            applicability_map = (
                paragraph_map if block_type == "paragraph" else table_map
            )
            state, reason = applicability_map.get(
                block_index,
                (FieldApplicability.APPLICABLE, None),
            )

        question_number = _field_question_number(field)
        if question_number is None:
            table_coordinate = _field_table_coordinate(field)
            if table_coordinate is not None:
                question_number = row_question_numbers.get(table_coordinate)
        if question_number is not None:
            matching_ranges = [
                instruction
                for start, end, instruction in range_conditions
                if start <= question_number <= end
            ]
            if len(matching_ranges) == 1:
                reason = matching_ranges[0]
                state = _conditional_section_state(reason, condition_values)
            elif len(matching_ranges) > 1:
                reason = "Multiple conditional instructions apply to this range."
                state = FieldApplicability.UNKNOWN

        updated_fields.append(
            field.model_copy(
                update={
                    "applicability": state,
                    "applicability_reason": reason,
                }
            )
        )

    return updated_fields
