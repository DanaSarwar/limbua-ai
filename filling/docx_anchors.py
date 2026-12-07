"""Write observed Word marker/blank ranges without rebuilding their paragraphs."""

from collections import defaultdict

from ingestion.docx.text_spans import choice_label, replace_text_span, span_is_writable
from models.questionnaire import AnswerType, FieldApplicability, OptionControlKind


def is_content_control_field(field):
    """A Word content control (text box or dropdown item); its text range is checked, not edited directly."""
    return field.content_control_index is not None or any(
        option.control_kind == OptionControlKind.CONTENT_CONTROL_ITEM for option in field.options)


def fill_anchored_fields(document, fields, matches, values, selections, resolve_container):
    """Validate all edits first, then apply separate ranges from right to left."""
    matches_by_index = {match.field_index: match for match in matches}
    groups = {}
    for field in fields:
        if field.applicability != FieldApplicability.APPLICABLE or (field.current_value and field.current_value.strip()):
            continue
        if is_content_control_field(field):
            continue    # written by the content-control writer, which also ends placeholder display
        match = matches_by_index.get(field.field_index)
        value = values.get(match.knowledge_id) if match and match.knowledge_id else None
        edits = []
        if field.options and all(option.text_span is not None for option in field.options):
            if any(option.current_selected for option in field.options):
                continue
            labels = list(selections.get(field.field_index, ()))
            if not labels and value is not None:
                desired = choice_label(value)
                labels = [desired or value]
            desired = {label.casefold() for label in labels}
            available = {option.label.casefold() for option in field.options}
            if not desired or not desired <= available:
                continue
            if field.answer_type != AnswerType.MULTIPLE_CHOICE and len(desired) != 1:
                continue
            valid = True
            for option in field.options:
                container = resolve_container(document, option, field.field_index)
                span = option.text_span
                if not span_is_writable(container, span.start, span.end, span.expected):
                    valid = False
                    break
                # An exact blank anchor is required, including for unselected options.
                if span.expected.strip() in {"X", "x", "☒", "☑", "✓", "✔"}:
                    valid = False
                    break
                if option.label.casefold() in desired:
                    mark = "☒" if span.expected in {"☐", "□"} else "X"
                    edits.append((container, span, mark))
            if not valid:
                continue
        elif field.text_span is not None and value is not None:
            if "\n" in value or "\r" in value:
                continue
            container = resolve_container(document, field, field.field_index)
            span = field.text_span
            if not span_is_writable(container, span.start, span.end, span.expected):
                continue
            if span.start == span.end:
                value = " " + value
            edits.append((container, span, value))
        if edits:
            groups[field.field_index] = edits

    by_container = defaultdict(list)
    for index, edits in groups.items():
        for container, span, value in edits:
            by_container[container].append((index, span, value))
    collisions = set()
    for edits in by_container.values():
        for position, (index, span, _) in enumerate(edits):
            for other_index, other, _ in edits[position + 1:]:
                if max(span.start, other.start) < min(span.end, other.end) or span.start == other.start:
                    collisions.update((index, other_index))
    for container, edits in by_container.items():
        for index, span, value in sorted(edits, key=lambda edit: edit[1].start, reverse=True):
            if index not in collisions and not replace_text_span(container, span.start, span.end, span.expected, value):
                raise ValueError("Word response anchor changed while writing; output was not completed.")
    return set(groups) - collisions
