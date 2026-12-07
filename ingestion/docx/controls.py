"""Read native Word checkbox controls without modifying the document."""

import re
from typing import Mapping, Sequence

from docx.document import Document as DocxDocument
from docx.oxml.ns import qn

from ingestion.docx.applicability import apply_applicability
from ingestion.docx.structure import (
    _infer_text_answer_type,
    _normalized_text,
    _table_section_contexts,
    _unique_context_labels,
    _visible_xml_text,
    looks_like_question,
)
from models.questionnaire import (
    AnswerType,
    DocumentField,
    DocumentOption,
    OptionControlKind,
)
from ingestion.docx.text_spans import choice_label

CHECKBOX_TAG = qn("w14:checkbox")
CHECKED_TAG = qn("w14:checked")
CHECKED_VALUE_ATTRIBUTE = qn("w14:val")
LEGACY_CHECKBOX_TAG = qn("w:checkBox")
LEGACY_CHECKED_TAG = qn("w:checked")
LEGACY_DEFAULT_TAG = qn("w:default")
LEGACY_VALUE_ATTRIBUTE = qn("w:val")
FIELD_CHAR_TAG = qn("w:fldChar")
FIELD_CHAR_TYPE_ATTRIBUTE = qn("w:fldCharType")
CONTENT_CONTROL_TAG = qn("w:sdt")
TEXT_TAG = qn("w:t")
PREVIOUS_CONTROL_CONTEXT_PREFIX = "Previous controlled question: "

LOCALIZED_YES_OPTION_PATTERN = re.compile(
    r"^(?:yes|ja)(?:\s*/\s*(?:yes|ja))?$",
    flags=re.IGNORECASE,
)
LOCALIZED_NO_OPTION_PATTERN = re.compile(
    r"^(?:no|nein)(?:\s*/\s*(?:no|nein))?$",
    flags=re.IGNORECASE,
)


def _checkbox_selected(checkbox) -> bool:
    """Return the native checked state of one Word checkbox control."""
    checked = checkbox.find(CHECKED_TAG)
    if checked is None:
        return False
    value = checked.get(CHECKED_VALUE_ATTRIBUTE, "0").casefold()
    return value not in {"0", "false", "off"}


def _legacy_checkbox_selected(checkbox) -> bool:
    """Return the selected state of an old Word FORMCHECKBOX field."""
    state = checkbox.find(LEGACY_CHECKED_TAG)
    if state is None:
        state = checkbox.find(LEGACY_DEFAULT_TAG)
    if state is None:
        return False
    value = state.get(LEGACY_VALUE_ATTRIBUTE, "0").casefold()
    return value not in {"0", "false", "off"}


def has_supported_checkbox(element) -> bool:
    """Return whether an element contains a modern or legacy checkbox."""
    return (
        next(element.iter(CHECKBOX_TAG), None) is not None
        or next(element.iter(LEGACY_CHECKBOX_TAG), None) is not None
    )


def _container_control_kind(element) -> OptionControlKind | None:
    """Return one unambiguous checkbox representation for a container."""
    modern = next(element.iter(CHECKBOX_TAG), None) is not None
    legacy = next(element.iter(LEGACY_CHECKBOX_TAG), None) is not None
    if modern == legacy:
        return None
    if legacy:
        return OptionControlKind.LEGACY_FORM_CHECKBOX
    return OptionControlKind.NATIVE_CHECKBOX


def _checkbox_tokens(element):
    """Yield checkbox markers and surrounding text without XML duplication."""
    if element.tag == CONTENT_CONTROL_TAG:
        checkbox = element.find(f".//{CHECKBOX_TAG}")
        if checkbox is not None:
            yield "checkbox", _checkbox_selected(checkbox)
            return

    if (
            element.tag == FIELD_CHAR_TAG
            and element.get(FIELD_CHAR_TYPE_ATTRIBUTE) == "begin"
    ):
        checkbox = element.find(f".//{LEGACY_CHECKBOX_TAG}")
        if checkbox is not None:
            yield "checkbox", _legacy_checkbox_selected(checkbox)
            return

    if element.tag == TEXT_TAG:
        if element.text:
            yield "text", element.text
        return

    for child in element:
        yield from _checkbox_tokens(child)


def _normalize_option_label(label: str, option_index: int) -> str:
    """Use stable Yes/No names while preserving other visible option labels."""
    cleaned = _normalized_text(label).strip("☐☒☑ \t\n:")
    if choice_label(cleaned):
        return choice_label(cleaned)
    if LOCALIZED_YES_OPTION_PATTERN.fullmatch(cleaned):
        return "Yes"
    if LOCALIZED_NO_OPTION_PATTERN.fullmatch(cleaned):
        return "No"
    if re.match(r"^yes\b", cleaned, flags=re.IGNORECASE):
        return "Yes"
    if re.match(r"^no\b", cleaned, flags=re.IGNORECASE):
        return "No"
    if re.match(r"^(?:n/?a|not applicable|nicht zutreffend|nicht anwendbar)\b", cleaned, flags=re.IGNORECASE):
        return "N/A"
    return cleaned or f"Option {option_index + 1}"


def _choice_answer_type(raw_options: Sequence[tuple[str, bool]]) -> AnswerType:
    """Classify a normalized native checkbox group conservatively."""
    option_labels = {option_label for option_label, _ in raw_options}
    if len(raw_options) == 1:
        if re.fullmatch(r"[_\-.]{3,}", raw_options[0][0]):
            return AnswerType.MANUAL_ONLY
        return AnswerType.BOOLEAN_CHECKBOX
    if len(raw_options) in {2, 3} and option_labels in ({"Yes", "No"}, {"Yes", "No", "N/A"}):
        return AnswerType.SINGLE_CHOICE
    return AnswerType.MULTIPLE_CHOICE


def _is_underlined_frequency_response(
        label: str,
        raw_options: Sequence[tuple[str, bool]],
) -> bool:
    """Recognize a checked detail line that carries a frequency answer.

    Some Word forms use one checkbox followed by an underline as an ordinary
    text response target. Keep the general one-control layout manual, and only
    expose the recurring, explicit ``how often`` form as text.
    """
    if len(raw_options) != 1:
        return False
    option_label, _ = raw_options[0]
    if not re.fullmatch(r"[_\-.]{3,}", option_label):
        return False
    normalized_label = _normalized_text(label).casefold()
    return bool(re.search(r"\b(?:how often|wie oft)\b", normalized_label))


def _control_paragraph_index(cell, control_index: int) -> int | None:
    """Locate one cell-level control in its exact paragraph."""
    control_offset = 0
    for paragraph_index, paragraph in enumerate(cell.paragraphs):
        _, raw_options = _split_checkbox_content(paragraph._p)
        next_offset = control_offset + len(raw_options)
        if control_offset <= control_index < next_offset:
            return paragraph_index
        control_offset = next_offset
    return None


def _split_checkbox_content(element) -> tuple[str, list[tuple[str, bool]]]:
    """Split one XML container into prompt text and selectable options."""
    prompt_parts: list[str] = []
    option_parts: list[str] | None = None
    option_selected = False
    raw_options: list[tuple[str, bool]] = []

    for token_type, value in _checkbox_tokens(element):
        if token_type == "checkbox":
            if option_parts is not None:
                raw_options.append(("".join(option_parts), option_selected))
            option_parts = []
            option_selected = bool(value)
        elif option_parts is None:
            prompt_parts.append(str(value))
        else:
            option_parts.append(str(value))

    if option_parts is not None:
        raw_options.append(("".join(option_parts), option_selected))

    options = [
        (_normalize_option_label(label, index), selected)
        for index, (label, selected) in enumerate(raw_options)
    ]
    return _normalized_text("".join(prompt_parts)), options


def _normalize_inline_choice_sentence(
        prompt: str,
        options: list[tuple[str, bool, int]],
) -> tuple[str, list[tuple[str, bool, int]]]:
    """Separate option labels from the rest of an inline question sentence."""
    if len(options) < 2 or not prompt.rstrip().endswith("("):
        return prompt, options

    last_label, last_selected, last_control_index = options[-1]
    if ")" not in last_label:
        return prompt, options

    option_label, sentence_tail = last_label.split(")", 1)
    option_label = _normalized_text(option_label)
    sentence_tail = _normalized_text(sentence_tail)
    if not option_label or not sentence_tail:
        return prompt, options

    cleaned_options = [
        *options[:-1],
        (option_label, last_selected, last_control_index),
    ]
    displayed_choices = " ".join(option[0] for option in cleaned_options)
    reconstructed_prompt = _normalized_text(
        f"{prompt}{displayed_choices}) {sentence_tail}"
    )
    return reconstructed_prompt, cleaned_options


def _table_row_label(row, target_cell_index: int) -> str:
    """Collect unique contiguous label cells to the left of a control cell."""
    label_parts: list[str] = []
    seen_cells: set[object] = set()

    for left_cell in reversed(row.cells[:target_cell_index]):
        cell_identity = left_cell._tc
        if cell_identity in seen_cells:
            continue
        seen_cells.add(cell_identity)

        label = _visible_xml_text(left_cell._tc)
        has_checkbox = has_supported_checkbox(left_cell._tc)
        if not label or has_checkbox:
            break
        label_parts.insert(0, label)

    return _normalized_text(" ".join(label_parts))


def _split_repeated_yes_no_pairs(
        options: list[tuple[str, bool, int]],
) -> list[list[tuple[str, bool, int]]]:
    """Split ``Yes, No, Yes, No`` into separate two-option groups."""
    if len(options) < 4 or len(options) % 2:
        return [options]

    pairs = [options[index:index + 2] for index in range(0, len(options), 2)]
    if all({option[0] for option in pair} == {"Yes", "No"} for pair in pairs):
        return pairs
    return [options]


def _cell_paragraph_control_groups(
        cell,
) -> list[tuple[str, list[tuple[str, bool, int]]]]:
    """Read independent checkbox groups from paragraphs inside one table cell."""
    groups: list[tuple[str, list[tuple[str, bool, int]]]] = []
    control_offset = 0

    previous_prompt = ""
    for paragraph in cell.paragraphs:
        prompt, raw_options = _split_checkbox_content(paragraph._p)
        if not raw_options:
            visible_text = _visible_xml_text(paragraph._p)
            if visible_text:
                previous_prompt = visible_text
            continue

        indexed_options = [
            (option_label, selected, control_offset + option_index)
            for option_index, (option_label, selected) in enumerate(raw_options)
        ]
        split_groups = _split_repeated_yes_no_pairs(indexed_options)
        groups.extend(
            (
                (prompt or previous_prompt) if len(split_groups) == 1 else "",
                option_group,
            )
            for option_group in split_groups
        )
        control_offset += len(raw_options)

    return groups


def _nearest_left_cell_prompts(row, target_cell_index: int) -> list[str]:
    """Return visible paragraph prompts from the closest label cell on the left."""
    seen_cells: set[object] = set()
    for left_cell in reversed(row.cells[:target_cell_index]):
        cell_identity = left_cell._tc
        if cell_identity in seen_cells:
            continue
        seen_cells.add(cell_identity)

        prompts: list[str] = []
        for paragraph in left_cell.paragraphs:
            visible_text = _visible_xml_text(paragraph._p)
            if visible_text:
                prompts.append(visible_text)
        if prompts:
            return prompts
    return []


def _nearest_left_inline_choice_prompt(row, target_cell_index: int) -> str:
    """Recover a question label from an inline-choice cell immediately left."""
    seen_cells: set[object] = set()
    for left_cell in reversed(row.cells[:target_cell_index]):
        cell_identity = left_cell._tc
        if cell_identity in seen_cells:
            continue
        seen_cells.add(cell_identity)

        groups = _cell_paragraph_control_groups(left_cell)
        if not groups:
            continue
        if len(groups) != 1:
            return ""
        prompt, options = _normalize_inline_choice_sentence(*groups[0])
        return prompt if prompt and options else ""
    return ""


def previous_controlled_row_context(
        document,
        table_index: int,
        row_index: int,
) -> str | None:
    """Return the preceding row's question when it ends in native controls."""
    if row_index <= 0:
        return None

    previous_row = document.tables[table_index].rows[row_index - 1]
    question_parts: list[str] = []
    found_controls = False
    seen_cells: set[object] = set()
    for cell in previous_row.cells:
        cell_identity = cell._tc
        if cell_identity in seen_cells:
            continue
        seen_cells.add(cell_identity)

        if has_supported_checkbox(cell._tc):
            found_controls = True
            break
        visible_text = _visible_xml_text(cell._tc)
        if visible_text:
            question_parts.append(visible_text)

    question = _normalized_text(" ".join(question_parts))
    if not found_controls or not re.search(r"[A-Za-zÀ-ÖØ-öø-ÿ]", question):
        return None
    return f"{PREVIOUS_CONTROL_CONTEXT_PREFIX}{question}"


def _table_cell_control_groups(
        row,
        cell_index: int,
        cell,
) -> list[tuple[str, list[tuple[str, bool, int]]]]:
    """Return only control groups whose individual labels are structurally clear."""
    groups = _cell_paragraph_control_groups(cell)
    if not groups:
        return []

    row_label = _table_row_label(row, cell_index)
    if len(groups) == 1:
        prompt, options = groups[0]
        prompt, options = _normalize_inline_choice_sentence(prompt, options)
        label = prompt or row_label
        if not label:
            label = _nearest_left_inline_choice_prompt(row, cell_index)
        return [(label, options)]

    if all(prompt for prompt, _ in groups):
        return groups

    left_prompts = _nearest_left_cell_prompts(row, cell_index)
    if len(left_prompts) == len(groups):
        return [
            (prompt or left_prompts[group_index], options)
            for group_index, (prompt, options) in enumerate(groups)
        ]

    prompt, raw_options = _split_checkbox_content(cell._tc)
    indexed_options = [
        (option_label, selected, option_index)
        for option_index, (option_label, selected) in enumerate(raw_options)
    ]
    return [(row_label or prompt, indexed_options)]


def _previous_cell_paragraph_prompt(cell, start_index: int) -> str:
    """Find the nearest visible prompt before a paragraph in the same cell."""
    for paragraph_index in range(start_index - 1, -1, -1):
        prompt = _visible_xml_text(cell.paragraphs[paragraph_index]._p)
        if prompt:
            return prompt
    return ""


def inline_table_text_fields(
        document,
        start_index: int,
) -> list[DocumentField]:
    """Detect exact text slots inside mixed prompt/control table cells."""
    fields: list[DocumentField] = []
    table_contexts = _table_section_contexts(document)

    for table_index, table in enumerate(document.tables):
        for row_index, row in enumerate(table.rows):
            seen_cells: set[object] = set()
            for cell_index, cell in enumerate(row.cells):
                cell_identity = cell._tc
                if cell_identity in seen_cells:
                    continue
                seen_cells.add(cell_identity)
                if not has_supported_checkbox(cell._tc):
                    continue

                paragraphs = cell.paragraphs
                for paragraph_index, paragraph in enumerate(paragraphs):
                    visible_text = _visible_xml_text(paragraph._p)
                    if not visible_text:
                        continue

                    has_checkbox = (
                        has_supported_checkbox(paragraph._p)
                    )
                    label = ""
                    target_index: int | None = None

                    if has_checkbox and visible_text.rstrip().endswith(":"):
                        _, raw_options = _split_checkbox_content(paragraph._p)
                        option_labels = {
                            option_label for option_label, _ in raw_options
                        }
                        previous_prompt = _previous_cell_paragraph_prompt(
                            cell,
                            paragraph_index,
                        )
                        if (
                                option_labels == {"Yes", "No"}
                                and looks_like_question(previous_prompt)
                        ):
                            label = previous_prompt
                            target_index = paragraph_index
                    elif looks_like_question(visible_text):
                        next_index = paragraph_index + 1
                        if next_index < len(paragraphs):
                            next_paragraph = paragraphs[next_index]
                            next_is_blank = (
                                not _visible_xml_text(next_paragraph._p)
                                and not has_supported_checkbox(next_paragraph._p)
                            )
                            if next_is_blank:
                                label = visible_text
                                target_index = next_index

                        if (
                                target_index is None
                                and paragraph.text != paragraph.text.rstrip()
                        ):
                            label = visible_text
                            target_index = paragraph_index

                    if not label or target_index is None:
                        continue

                    fields.append(
                        DocumentField(
                            field_index=start_index + len(fields),
                            label=label,
                            current_value=None,
                            context_labels=_unique_context_labels(
                                table_contexts.get(table_index)
                            ),
                            answer_type=_infer_text_answer_type(label),
                            table_index=table_index,
                            row_index=row_index,
                            cell_index=cell_index,
                            cell_paragraph_index=target_index,
                        )
                    )

    return fields


def invoice_recipient_text_fields(document, start_index: int) -> list[DocumentField]:
    """Expose an empty invoice-recipient slot beside native delivery controls.

    This is a separate answer from selecting email delivery. Require a labelled
    invoice row, email/post controls, and a trailing ``to:`` prompt; an ordinary
    company email elsewhere in the document is never treated as the recipient.
    """
    fields: list[DocumentField] = []
    table_contexts = _table_section_contexts(document)
    for table_index, table in enumerate(document.tables):
        for row_index, row in enumerate(table.rows):
            seen_cells: set[object] = set()
            for cell_index, cell in enumerate(row.cells):
                if cell._tc in seen_cells:
                    continue
                seen_cells.add(cell._tc)
                row_label = _table_row_label(row, cell_index)
                if not re.search(r"\b(?:invoice|invoicing|rechnung\w*)\b", row_label, re.IGNORECASE):
                    continue
                option_labels = [
                    label.casefold()
                    for _, options in _table_cell_control_groups(row, cell_index, cell)
                    for label, _, _ in options
                ]
                if not (
                    any("e-mail" in label or "email" in label for label in option_labels)
                    and any("post" in label or "by mail" in label for label in option_labels)
                ):
                    continue
                for paragraph_index, paragraph in enumerate(cell.paragraphs):
                    if not has_supported_checkbox(paragraph._p):
                        continue
                    visible_text = _visible_xml_text(paragraph._p)
                    if not re.search(r"\b(?:an\s*/\s*to|to|recipient)\s*:\s*$", visible_text, re.IGNORECASE):
                        continue
                    fields.append(DocumentField(
                        field_index=start_index + len(fields),
                        label="Invoice recipient email",
                        context_labels=_unique_context_labels(
                            table_contexts.get(table_index), row_label,
                        ),
                        answer_type=AnswerType.TEXT,
                        table_index=table_index,
                        row_index=row_index,
                        cell_index=cell_index,
                        cell_paragraph_index=paragraph_index,
                    ))
    return fields


def _previous_paragraph_prompt(paragraphs, start_index: int) -> str:
    """Find the nearest earlier visible paragraph for a choice-group label."""
    for paragraph_index in range(start_index - 1, -1, -1):
        label = _visible_xml_text(paragraphs[paragraph_index]._p)
        if label:
            return label
    return "Checkbox group"


def extract_docx_control_fields(
        document: DocxDocument,
        start_index: int = 0,
        condition_values: Mapping[str, bool] | None = None,
) -> list[DocumentField]:
    """Detect native Word checkbox groups in one already-loaded document."""
    fields: list[DocumentField] = []
    table_contexts = _table_section_contexts(document)

    for table_index, table in enumerate(document.tables):
        for row_index, row in enumerate(table.rows):
            seen_cells: set[object] = set()
            for cell_index, cell in enumerate(row.cells):
                cell_identity = cell._tc
                if cell_identity in seen_cells:
                    continue
                seen_cells.add(cell_identity)

                control_kind = _container_control_kind(cell._tc)
                if control_kind is None:
                    continue

                for label, indexed_options in _table_cell_control_groups(
                        row,
                        cell_index,
                        cell,
                ):
                    if not label:
                        continue

                    raw_options = [
                        (option_label, selected)
                        for option_label, selected, _ in indexed_options
                    ]
                    options = [
                        DocumentOption(
                            label=option_label,
                            current_selected=selected,
                            control_kind=control_kind,
                            control_index=control_index,
                            table_index=table_index,
                            row_index=row_index,
                            cell_index=cell_index,
                        )
                        for option_label, selected, control_index in indexed_options
                    ]
                    answer_type = _choice_answer_type(raw_options)
                    field_coordinates: dict[str, int] = {}
                    if _is_underlined_frequency_response(label, raw_options):
                        target_paragraph_index = _control_paragraph_index(
                            cell,
                            indexed_options[0][2],
                        )
                        if target_paragraph_index is not None:
                            answer_type = AnswerType.TEXT
                            field_coordinates = {
                                "table_index": table_index,
                                "row_index": row_index,
                                "cell_index": cell_index,
                                "cell_paragraph_index": target_paragraph_index,
                            }
                    fields.append(
                        DocumentField(
                            field_index=start_index + len(fields),
                            label=label,
                            context_labels=_unique_context_labels(
                                table_contexts.get(table_index)
                            ),
                            answer_type=answer_type,
                            options=options,
                            **field_coordinates,
                        )
                    )

    paragraphs = document.paragraphs
    paragraph_index = 0
    while paragraph_index < len(paragraphs):
        prompt, raw_options = _split_checkbox_content(
            paragraphs[paragraph_index]._p
        )
        if not raw_options:
            paragraph_index += 1
            continue

        if len(raw_options) >= 2:
            control_kind = _container_control_kind(paragraphs[paragraph_index]._p)
            if control_kind is None:
                paragraph_index += 1
                continue
            options = [
                DocumentOption(
                    label=option_label,
                    current_selected=selected,
                    control_kind=control_kind,
                    control_index=control_index,
                    paragraph_index=paragraph_index,
                )
                for control_index, (option_label, selected) in enumerate(
                    raw_options
                )
            ]
            fields.append(
                DocumentField(
                    field_index=start_index + len(fields),
                    label=prompt or _previous_paragraph_prompt(
                        paragraphs, paragraph_index
                    ),
                    answer_type=_choice_answer_type(raw_options),
                    options=options,
                )
            )
            paragraph_index += 1
            continue

        if prompt:
            option_label, selected = raw_options[0]
            control_kind = _container_control_kind(paragraphs[paragraph_index]._p)
            if control_kind is None:
                paragraph_index += 1
                continue
            fields.append(
                DocumentField(
                    field_index=start_index + len(fields),
                    label=prompt,
                    answer_type=AnswerType.BOOLEAN_CHECKBOX,
                    options=[
                        DocumentOption(
                            label=option_label,
                            current_selected=selected,
                            control_kind=control_kind,
                            control_index=0,
                            paragraph_index=paragraph_index,
                        )
                    ],
                )
            )
            paragraph_index += 1
            continue

        group_start = paragraph_index
        grouped_options: list[DocumentOption] = []
        while paragraph_index < len(paragraphs):
            option_prompt, paragraph_options = _split_checkbox_content(
                paragraphs[paragraph_index]._p
            )
            if len(paragraph_options) != 1 or option_prompt:
                break

            option_label, selected = paragraph_options[0]
            control_kind = _container_control_kind(
                paragraphs[paragraph_index]._p
            )
            if control_kind is None:
                break
            grouped_options.append(
                DocumentOption(
                    label=option_label,
                    current_selected=selected,
                    control_kind=control_kind,
                    control_index=0,
                    paragraph_index=paragraph_index,
                )
            )
            paragraph_index += 1

        answer_type = (
            AnswerType.BOOLEAN_CHECKBOX
            if len(grouped_options) == 1
            else AnswerType.MULTIPLE_CHOICE
        )
        fields.append(
            DocumentField(
                field_index=start_index + len(fields),
                label=_previous_paragraph_prompt(paragraphs, group_start),
                answer_type=answer_type,
                options=grouped_options,
            )
        )

    return apply_applicability(document, fields, condition_values)
