"""Safe DOCX write-back using locations produced during ingestion.

The writer reopens the original, changes only still-blank supported targets, and
saves to a different path. The LLM never supplies text written by this module.
"""

import re
from pathlib import Path
from typing import Mapping, Sequence

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from ingestion.docx.package import open_docx_document, save_docx_document
from filling.docx_formatting import (
    append_text_with_reference_format,
    nearest_visible_cell_paragraphs,
)
from ingestion.docx import DocxExtraction
from ingestion.docx.content_controls import is_empty, list_items, paragraph_controls, set_control_text
from ingestion.docx.form_fields import form_text_fields, write_form_text
from ingestion.docx.text_spans import visible_text_map
from filling.choices import yes_no_option_label as _yes_no_option_label
from filling.docx_anchors import fill_anchored_fields, is_content_control_field
from models.answers import FieldMatch
from models.questionnaire import (
    AnswerType,
    DocumentField,
    DocumentOption,
    FieldApplicability,
    OptionControlKind,
)

WRITABLE_TEXT_TYPES = {
    AnswerType.TEXT,
    AnswerType.MULTILINE_TEXT,
    AnswerType.DATE,
    AnswerType.NUMBER,
    AnswerType.TABLE_VALUE,
}
CONTENT_CONTROL_TAG = qn("w:sdt")
CONTENT_CONTROL_PROPERTIES_TAG = qn("w:sdtPr")
CONTENT_CONTROL_CONTENT_TAG = qn("w:sdtContent")
CHECKBOX_TAG = qn("w14:checkbox")
CHECKED_TAG = qn("w14:checked")
CHECKED_STATE_TAG = qn("w14:checkedState")
UNCHECKED_STATE_TAG = qn("w14:uncheckedState")
CHECKBOX_VALUE_ATTRIBUTE = qn("w14:val")
LEGACY_CHECKBOX_TAG = qn("w:checkBox")
LEGACY_CHECKED_TAG = qn("w:checked")
LEGACY_DEFAULT_TAG = qn("w:default")
LEGACY_VALUE_ATTRIBUTE = qn("w:val")
FIELD_CHAR_TAG = qn("w:fldChar")
FIELD_CHAR_TYPE_ATTRIBUTE = qn("w:fldCharType")
TEXT_TAG = qn("w:t")
BREAK_TAG = qn("w:br")
XML_SPACE_ATTRIBUTE = "{http://www.w3.org/XML/1998/namespace}space"
STATIC_SELECTED_MARKERS = frozenset("Xx☒☑")
STATIC_OPTION_PATTERN = re.compile(
    r"(?P<marker>[Oo○◯☐□Xx☒☑])\s*(?:yes|no|ja|nein|n/?a|not\s+applicable)\b",
    flags=re.IGNORECASE,
)


def _checkbox_controls(container) -> list[tuple[object, object]]:
    """Return native checkbox SDTs and their checkbox properties in order."""
    controls: list[tuple[object, object]] = []
    for content_control in container.iter(CONTENT_CONTROL_TAG):
        properties = content_control.find(CONTENT_CONTROL_PROPERTIES_TAG)
        if properties is None:
            continue
        checkbox = properties.find(CHECKBOX_TAG)
        if checkbox is not None:
            controls.append((content_control, checkbox))
    return controls


def _legacy_checkbox_controls(container) -> list[tuple[object, object]]:
    """Return old Word FORMCHECKBOX field starts and properties in order."""
    controls: list[tuple[object, object]] = []
    for field_char in container.iter(FIELD_CHAR_TAG):
        if field_char.get(FIELD_CHAR_TYPE_ATTRIBUTE) != "begin":
            continue
        checkbox = field_char.find(f".//{LEGACY_CHECKBOX_TAG}")
        if checkbox is not None:
            controls.append((field_char, checkbox))
    return controls


def _option_container(document, option: DocumentOption, field_index: int):
    """Resolve one option's stored coordinates against the reopened document."""
    if option.paragraph_index is not None:
        if any(
                coordinate is not None
                for coordinate in (
                        option.table_index,
                        option.row_index,
                        option.cell_index,
                )
        ):
            raise ValueError(
                f"DOCX choice field {field_index} has conflicting coordinates."
            )
        try:
            return document.paragraphs[option.paragraph_index]._p
        except IndexError as error:
            raise ValueError(
                f"DOCX choice field {field_index} points outside the document."
            ) from error

    if (
            option.table_index is None
            or option.row_index is None
            or option.cell_index is None
    ):
        raise ValueError(
            f"DOCX choice field {field_index} has incomplete coordinates."
        )
    try:
        cell = document.tables[option.table_index].rows[option.row_index].cells[
            option.cell_index
        ]
        if option.cell_paragraph_index is not None:
            return cell.paragraphs[option.cell_paragraph_index]._p
        return cell._tc
    except IndexError as error:
        raise ValueError(
            f"DOCX choice field {field_index} points outside the document."
        ) from error


def _resolve_option_control(document, field: DocumentField, option: DocumentOption):
    """Return the exact native checkbox selected by one normalized option."""
    container = _option_container(document, option, field.field_index)
    if option.control_kind == OptionControlKind.LEGACY_FORM_CHECKBOX:
        controls = _legacy_checkbox_controls(container)
    else:
        controls = _checkbox_controls(container)
    try:
        return controls[option.control_index]
    except IndexError as error:
        raise ValueError(
            f"DOCX choice field {field.field_index} points to a missing control."
        ) from error


def _checkbox_is_selected(checkbox) -> bool:
    if checkbox.tag == LEGACY_CHECKBOX_TAG:
        state = checkbox.find(LEGACY_CHECKED_TAG)
        if state is None:
            state = checkbox.find(LEGACY_DEFAULT_TAG)
        if state is None:
            return False
        value = state.get(LEGACY_VALUE_ATTRIBUTE, "0").casefold()
        return value not in {"0", "false", "off"}

    checked = checkbox.find(CHECKED_TAG)
    if checked is None:
        return False
    value = checked.get(CHECKBOX_VALUE_ATTRIBUTE, "0").casefold()
    return value not in {"0", "false", "off"}


def _checkbox_glyph(checkbox, selected: bool) -> str:
    state_tag = CHECKED_STATE_TAG if selected else UNCHECKED_STATE_TAG
    default = "☒" if selected else "☐"
    state = checkbox.find(state_tag)
    if state is None:
        return default
    value = state.get(CHECKBOX_VALUE_ATTRIBUTE)
    if value is None:
        return default
    try:
        return chr(int(value, 16))
    except ValueError:
        return default


def _set_checkbox_state(content_control, checkbox, selected: bool) -> None:
    """Update both Word's logical state and the visible cached checkbox glyph."""
    if checkbox.tag == LEGACY_CHECKBOX_TAG:
        checked = checkbox.find(LEGACY_CHECKED_TAG)
        if checked is None:
            checked = OxmlElement("w:checked")
            checkbox.append(checked)
        checked.set(LEGACY_VALUE_ATTRIBUTE, "1" if selected else "0")
        return

    checked = checkbox.find(CHECKED_TAG)
    if checked is None:
        checked = OxmlElement("w14:checked")
        checkbox.insert(0, checked)
    checked.set(CHECKBOX_VALUE_ATTRIBUTE, "1" if selected else "0")

    content = content_control.find(CONTENT_CONTROL_CONTENT_TAG)
    text_nodes = list(content.iter(TEXT_TAG)) if content is not None else []
    if not text_nodes:
        raise ValueError("Native DOCX checkbox has no visible text state.")
    text_nodes[0].text = _checkbox_glyph(checkbox, selected)


def _static_text_markers(container) -> list[tuple[object, int, str]]:
    """Locate O/X markers paired with Yes/No text across Word runs."""
    combined_text, character_locations = visible_text_map(container)

    markers: list[tuple[object, int, str]] = []
    for match in STATIC_OPTION_PATTERN.finditer(combined_text):
        location = character_locations[match.start("marker")]
        if location is None:
            continue
        text_node, character_index = location
        markers.append((text_node, character_index, match.group("marker")))
    return markers


def _fill_static_yes_no_field(
        document,
        field: DocumentField,
        selected_option: DocumentOption,
) -> bool:
    """Replace one O marker with X in a supported static Yes/No group."""
    container = _option_container(document, selected_option, field.field_index)
    markers = _static_text_markers(container)
    if len(markers) != len(field.options):
        return False
    if any(marker in STATIC_SELECTED_MARKERS for _, _, marker in markers):
        return False

    try:
        text_node, character_index, _ = markers[selected_option.control_index]
    except IndexError:
        return False
    current_text = text_node.text or ""
    text_node.text = (
        current_text[:character_index]
        + "X"
        + current_text[character_index + 1:]
    )
    return True


def _fill_yes_no_field(
        document,
        field: DocumentField,
        value: str,
        selected_labels: Sequence[str] = (),
) -> bool:
    """Select exactly one option in a supported blank Yes/No group."""
    if field.answer_type not in {AnswerType.SINGLE_CHOICE, AnswerType.BOOLEAN_CHECKBOX}:
        return False

    options_by_label = {option.label.casefold(): option for option in field.options}
    if len(options_by_label) != len(field.options):
        return False
    if selected_labels:
        if len(selected_labels) != 1:
            return False
        desired_label = selected_labels[0].casefold()
    elif field.answer_type == AnswerType.BOOLEAN_CHECKBOX and len(field.options) == 1:
        desired_label = next(iter(options_by_label)) if _yes_no_option_label(value) == "yes" else None
    else:
        desired_label = _yes_no_option_label(value)
    if desired_label is None:
        return False
    if desired_label not in options_by_label:
        return False

    control_kinds = {option.control_kind for option in field.options}
    if control_kinds == {OptionControlKind.CONTENT_CONTROL_ITEM}:
        return _fill_content_control_item(document, field, options_by_label[desired_label])
    if control_kinds == {OptionControlKind.STATIC_TEXT_MARKER}:
        return _fill_static_yes_no_field(
            document,
            field,
            options_by_label[desired_label],
        )
    if control_kinds == {OptionControlKind.BLANK_CELL_MARKER}:
        return _fill_blank_cell_multiple_choice_field(document, options_by_label, {desired_label})
    if not control_kinds <= {OptionControlKind.NATIVE_CHECKBOX, OptionControlKind.LEGACY_FORM_CHECKBOX}:
        return False

    resolved_controls = {
        label: _resolve_option_control(document, field, option)
        for label, option in options_by_label.items()
    }
    if any(
            _checkbox_is_selected(checkbox)
            for _, checkbox in resolved_controls.values()
    ):
        # Any existing selection is treated as an existing customer/supplier
        # answer and is never overwritten.
        return False

    for label, (content_control, checkbox) in resolved_controls.items():
        _set_checkbox_state(
            content_control,
            checkbox,
            selected=label == desired_label,
        )
    return True


def _fill_blank_cell_multiple_choice_field(
        document,
        options_by_label: Mapping[str, DocumentOption],
        normalized_selected: set[str],
) -> bool:
    """Write X only into selected blank marker cells beside option labels."""
    resolved_cells: dict[str, tuple[object, object]] = {}
    for label, option in options_by_label.items():
        if (
                option.table_index is None
                or option.row_index is None
                or option.cell_index is None
        ):
            return False
        try:
            row = document.tables[option.table_index].rows[option.row_index]
            cell = row.cells[option.cell_index]
        except IndexError:
            return False
        resolved_cells[label] = (row, cell)

    if any(cell.text.strip() for _, cell in resolved_cells.values()):
        return False

    for label in normalized_selected:
        option = options_by_label[label]
        row, cell = resolved_cells[label]
        append_text_with_reference_format(
            cell.paragraphs[0],
            "X",
            nearest_visible_cell_paragraphs(
                row,
                option.cell_index,
                prefer_right=True,
            ),
        )
    return True


def _fill_multiple_choice_field(
        document,
        field: DocumentField,
        selected_labels: Sequence[str],
) -> bool:
    """Select approved options in one completely blank supported group."""
    if field.answer_type != AnswerType.MULTIPLE_CHOICE:
        return False

    options_by_label = {
        option.label.strip().casefold(): option for option in field.options
    }
    normalized_selected = {
        label.strip().casefold() for label in selected_labels
    }
    if not normalized_selected or not normalized_selected <= set(options_by_label):
        return False

    control_kinds = {option.control_kind for option in field.options}
    if control_kinds == {OptionControlKind.BLANK_CELL_MARKER}:
        return _fill_blank_cell_multiple_choice_field(
            document,
            options_by_label,
            normalized_selected,
        )
    if not control_kinds <= {OptionControlKind.NATIVE_CHECKBOX, OptionControlKind.LEGACY_FORM_CHECKBOX}:
        return False

    resolved_controls = {
        label: _resolve_option_control(document, field, option)
        for label, option in options_by_label.items()
    }
    if any(
            _checkbox_is_selected(checkbox)
            for _, checkbox in resolved_controls.values()
    ):
        # Preserve an existing answer to the group rather than partially adding
        # selections that could change the respondent's intended meaning.
        return False

    for label, (content_control, checkbox) in resolved_controls.items():
        _set_checkbox_state(
            content_control,
            checkbox,
            selected=label in normalized_selected,
        )
    return True


def _remove_redundant_blank_cell_paragraphs(cell) -> None:
    """Keep one target paragraph so a short answer does not add blank lines.

    Word table cells always need at least one paragraph. Some questionnaire
    templates contain two or three empty paragraphs to create handwriting
    space. Once Limbua AI supplies a typed answer, retaining those extra empty
    paragraphs unnecessarily increases the row height and can change pagination.
    This helper is called only after the filler has confirmed that the entire
    target cell is blank.
    """
    for paragraph in cell.paragraphs[1:]:
        paragraph._element.getparent().remove(paragraph._element)


def _visible_paragraph_text(paragraph) -> str:
    """Read normal and content-control text from one Word paragraph."""
    return " ".join(
        " ".join(
            text_node.text
            for text_node in paragraph._p.iter(TEXT_TAG)
            if text_node.text
        ).split()
    )


def _inline_text_target_is_blank(paragraph) -> bool:
    """Recheck that an exact within-cell answer slot is still unused."""
    visible_text = _visible_paragraph_text(paragraph)
    return not visible_text or visible_text.rstrip().endswith(":")


def _append_inline_text(paragraph, value: str) -> None:
    """Add an answer while retaining labels, native controls, and line breaks."""
    visible_text = _visible_paragraph_text(paragraph)
    text_before_manual_break = paragraph.text.rstrip("\r\n")
    already_has_spacing = bool(
        text_before_manual_break
        and text_before_manual_break[-1].isspace()
    )
    prefix = " " if visible_text and not already_has_spacing else ""

    # A checkbox answer line can finish with a manual line break. Put the value
    # before that break so it remains on the intended line instead of creating
    # extra vertical space that changes pagination.
    if next(paragraph._p.iter(CHECKBOX_TAG), None) is not None:
        breaks = list(paragraph._p.iter(BREAK_TAG))
        if breaks:
            trailing_break = breaks[-1]
            parent = trailing_break.getparent()
            text_element = OxmlElement("w:t")
            text_element.set(XML_SPACE_ATTRIBUTE, "preserve")
            text_element.text = f"{prefix}{value}"
            parent.insert(parent.index(trailing_break), text_element)
            return

    append_text_with_reference_format(
        paragraph,
        f"{prefix}{value}",
        (paragraph,),
    )


def _underlined_checkbox_text_target_is_blank(
        document,
        field: DocumentField,
        paragraph,
) -> bool:
    """Check the supported checkbox-plus-underline text response layout."""
    if len(field.options) != 1:
        return False
    option = field.options[0]
    if not re.fullmatch(r"[_\-.]{3,}", option.label):
        return False
    _, checkbox = _resolve_option_control(document, field, option)
    if _checkbox_is_selected(checkbox):
        return False
    return any(
        re.fullmatch(r"\s*[_\-.]{3,}\s*", text_node.text or "")
        for text_node in paragraph._p.iter(TEXT_TAG)
    )


def _fill_underlined_checkbox_text_target(
        document,
        field: DocumentField,
        paragraph,
        value: str,
) -> bool:
    """Select the detail marker and replace its underline with approved text."""
    if not _underlined_checkbox_text_target_is_blank(
            document, field, paragraph,
    ):
        return False
    option = field.options[0]
    content_control, checkbox = _resolve_option_control(document, field, option)
    line_node = next(
        text_node
        for text_node in paragraph._p.iter(TEXT_TAG)
        if re.fullmatch(r"\s*[_\-.]{3,}\s*", text_node.text or "")
    )
    _set_checkbox_state(content_control, checkbox, selected=True)
    line_node.text = f" {value}"
    line_node.set(XML_SPACE_ATTRIBUTE, "preserve")
    return True


def _content_control(document, location, field_index, number):
    paragraph = _option_container(document, location, field_index)
    if paragraph.tag != qn("w:p"):
        raise ValueError(f"DOCX field {field_index} content control needs a paragraph location.")
    controls = paragraph_controls(paragraph, document)
    if number >= len(controls):
        raise ValueError(f"DOCX field {field_index} content control is missing.")
    return controls[number]


def _fill_content_control_text(document, field: DocumentField, value: str) -> bool:
    """Replace a content control's placeholder with the value; an existing answer stays."""
    sdt, holders = _content_control(document, field, field.field_index, field.content_control_index)
    return is_empty(sdt, holders) and set_control_text(sdt, holders, value)


def _fill_content_control_item(document, field: DocumentField, option: DocumentOption) -> bool:
    """Choose one item of a dropdown or combo box by writing that item's exact text."""
    number, item = divmod(option.control_index, 1000)
    sdt, holders = _content_control(document, option, field.field_index, number)
    items = list_items(sdt)
    if item >= len(items) or not is_empty(sdt, holders):
        return False
    return set_control_text(sdt, holders, items[item])


def _fill_form_text_field(document, field: DocumentField, value: str) -> bool:
    """Write inside an old Word input box; its paragraph text stays untouched."""
    paragraph = _option_container(document, field, field.field_index)
    if paragraph.tag != qn("w:p"):
        raise ValueError(f"DOCX field {field.field_index} input box needs a paragraph location.")
    boxes = form_text_fields(paragraph)
    if field.form_field_index >= len(boxes):
        raise ValueError(f"DOCX field {field.field_index} input box is missing.")
    # Recheck the real box: an answer typed after preparation is preserved.
    return write_form_text(boxes[field.form_field_index], value)


def fill_docx_fields(
        input_path: str | Path,
        output_path: str | Path,
        fields: Sequence[DocumentField],
        matches: Sequence[FieldMatch],
        knowledge_values: Mapping[str, str],
        multiple_choice_selections: Mapping[int, Sequence[str]] | None = None,
        extraction: DocxExtraction | None = None,
) -> list[int]:
    """Fill blank DOCX targets and return indexes filled with approved values.

    A safely matched field receives its exact value from ``knowledge_values``.
    Missing, unsafe, conditional, and unsupported fields remain blank for
    manual review. Fields that became non-empty after ingestion are preserved.
    A shared ``extraction`` reuses the already-parsed document after confirming
    that its source file did not change during matching.
    """
    source_path = Path(input_path)
    destination_path = Path(output_path)

    if source_path.resolve() == destination_path.resolve():
        raise ValueError("Output path must be different from the input path.")

    if destination_path.suffix.lower() != ".docx":
        raise ValueError("DOCX output path must end with .docx.")

    if extraction is None:
        document = open_docx_document(source_path)
    else:
        if extraction.source_path.resolve() != source_path.resolve():
            raise ValueError("DOCX extraction does not belong to the input path.")
        extraction.require_unchanged_source()
        document = extraction.document
    # Matching by index is clearer and faster than repeatedly scanning matches.
    matches_by_index = {match.field_index: match for match in matches}
    multiple_choice_selections = multiple_choice_selections or {}
    anchored = fill_anchored_fields(document, fields, matches, knowledge_values,
                                    multiple_choice_selections, _option_container)
    filled_indexes: list[int] = sorted(anchored)

    for field in fields:
        if field.field_index in anchored or (not is_content_control_field(field) and (
                field.text_span is not None or any(option.text_span is not None for option in field.options))):
            continue
        if field.applicability != FieldApplicability.APPLICABLE:
            continue
        if field.answer_type == AnswerType.MULTIPLE_CHOICE:
            selected_labels = multiple_choice_selections.get(field.field_index, ())
            if _fill_multiple_choice_field(document, field, selected_labels):
                filled_indexes.append(field.field_index)
            continue
        match = matches_by_index.get(field.field_index)
        value = None
        if match is not None and match.knowledge_id is not None:
            value = knowledge_values.get(match.knowledge_id)

        if field.answer_type in {AnswerType.SINGLE_CHOICE, AnswerType.BOOLEAN_CHECKBOX}:
            if value is not None and _fill_yes_no_field(document, field, value,
                                                       multiple_choice_selections.get(field.field_index, ())):
                filled_indexes.append(field.field_index)
            continue
        if field.answer_type not in WRITABLE_TEXT_TYPES:
            continue
        if field.content_control_index is not None:
            if value is not None and _fill_content_control_text(document, field, value):
                filled_indexes.append(field.field_index)
            continue
        if field.form_field_index is not None:
            if value is not None and _fill_form_text_field(document, field, value):
                filled_indexes.append(field.field_index)
            continue

        # A DOCX target is a top-level paragraph, a whole table cell, or one
        # exact paragraph inside a mixed-content table cell.
        if field.paragraph_index is not None:
            if any(
                    coordinate is not None
                    for coordinate in (
                            field.table_index,
                            field.row_index,
                            field.cell_index,
                            field.cell_paragraph_index,
                    )
            ):
                raise ValueError(
                    f"DOCX field {field.field_index} has conflicting coordinates."
                )

            try:
                target_paragraph = document.paragraphs[field.paragraph_index]
            except IndexError as error:
                raise ValueError(
                    f"DOCX field {field.field_index} points outside the document."
                ) from error

            # Recheck the real document immediately before writing.
            if target_paragraph.text.strip():
                continue
        else:
            if (
                    field.table_index is None
                    or field.row_index is None
                    or field.cell_index is None
            ):
                raise ValueError(
                    f"DOCX field {field.field_index} has incomplete coordinates."
                )

            try:
                target_row = document.tables[field.table_index].rows[
                    field.row_index
                ]
                target_cell = target_row.cells[field.cell_index]
            except IndexError as error:
                raise ValueError(
                    f"DOCX field {field.field_index} points outside the document."
                ) from error

            if field.cell_paragraph_index is not None:
                try:
                    target_paragraph = target_cell.paragraphs[
                        field.cell_paragraph_index
                    ]
                except IndexError as error:
                    raise ValueError(
                        f"DOCX field {field.field_index} points outside the cell."
                    ) from error
                underlined_checkbox_target = (
                    _underlined_checkbox_text_target_is_blank(
                        document,
                        field,
                        target_paragraph,
                    )
                )
                if (
                        not underlined_checkbox_target
                        and not _inline_text_target_is_blank(target_paragraph)
                ):
                    continue
            else:
                # Existing supplier/customer content is authoritative and preserved.
                if target_cell.text.strip():
                    continue

        # Manual review is a report state, not text that belongs in a customer's
        # questionnaire. An unresolved field therefore stays untouched.
        if value is None:
            continue

        if (
                field.cell_paragraph_index is not None
                and _fill_underlined_checkbox_text_target(
                    document,
                    field,
                    target_paragraph,
                    value,
                )
        ):
            filled_indexes.append(field.field_index)
            continue

        if field.paragraph_index is not None:
            reference_paragraphs = (
                (document.paragraphs[field.paragraph_index - 1],)
                if field.paragraph_index > 0
                else ()
            )
            append_text_with_reference_format(
                target_paragraph,
                value,
                reference_paragraphs,
            )
        elif field.cell_paragraph_index is not None:
            _append_inline_text(target_paragraph, value)
        else:
            _remove_redundant_blank_cell_paragraphs(target_cell)
            append_text_with_reference_format(
                target_cell.paragraphs[0],
                value,
                nearest_visible_cell_paragraphs(
                    target_row,
                    field.cell_index,
                ),
            )

        filled_indexes.append(field.field_index)

    # Saving happens only after every field has been validated and processed.
    destination_path.parent.mkdir(parents=True, exist_ok=True)
    save_docx_document(document, destination_path)   # restores wrapping content controls
    written = set(filled_indexes)
    return [field.field_index for field in fields if field.field_index in written]
