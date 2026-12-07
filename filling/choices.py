"""Which options of a planned choice to mark, shared by the DOCX and XLSX writers.

The answer plan already decided the selection from approved Knowledge. A writer
only turns that decision into option labels it can find in the document; it
never chooses an option on its own.
"""

from typing import Sequence

from models.questionnaire import AnswerType, DocumentField

CHOICE_ANSWER_TYPES = {AnswerType.SINGLE_CHOICE, AnswerType.BOOLEAN_CHECKBOX, AnswerType.MULTIPLE_CHOICE}


def yes_no_option_label(value: str) -> str | None:
    """Convert an exact rendered boolean into the document's Yes/No option."""
    normalized = value.strip().casefold()
    if normalized in {"yes", "true", "ja"}:
        return "yes"
    if normalized in {"no", "false", "nein"}:
        return "no"
    return None


def labels_to_mark(field: DocumentField, value: str | None, selected_labels: Sequence[str] = ()) -> set[str] | None:
    """Return the casefolded labels to mark, or None when nothing safe can be marked.

    The planned selection wins. Without one (a reviewer typed "Yes" or "No"),
    a Yes/No group takes the matching option and a lone checkbox is ticked
    only for "Yes". An unchecked box is not an answer, so "No" marks nothing.
    """
    options = {option.label.strip().casefold() for option in field.options}
    if len(options) != len(field.options):
        return None                                   # two options with one label: ambiguous
    if selected_labels:
        wanted = {label.strip().casefold() for label in selected_labels}
        if field.answer_type != AnswerType.MULTIPLE_CHOICE and len(wanted) != 1:
            return None
    elif value is None or field.answer_type == AnswerType.MULTIPLE_CHOICE:
        return None
    elif field.answer_type == AnswerType.BOOLEAN_CHECKBOX and len(options) == 1:
        wanted = set(options) if yes_no_option_label(value) == "yes" else set()
    else:
        label = yes_no_option_label(value)
        wanted = {label} if label else set()
    if not wanted or not wanted <= options:
        return None
    return wanted
