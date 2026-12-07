"""Read-only checks of stored question wording against registered meanings.

This is a Knowledge maintenance audit, not an answer matcher or an Assisted
eligibility gate. It never selects a replacement answer or writes a document.
"""

import re

from models.knowledge import KnowledgeCandidate
from models.questionnaire import DocumentField
from questionnaire.semantics import normalized_words, requested_answer_kind, is_generic_detail


def _contains(text: str, aliases: list[str]) -> bool:
    words = f" {normalized_words(text)} "
    # Recognize explicit system compounds such as Rückverfolgbarkeitssystem;
    # keep word boundaries so arbitrary substrings cannot supply a topic cue.
    return any(
        re.search(rf" {re.escape(normalized_words(alias))}(?:s?system(?:e|s)?)? ", words)
        for alias in aliases if alias.strip()
    )


def semantic_mismatch(field: DocumentField, candidate: KnowledgeCandidate) -> str | None:
    """Return a value-free reason, or None when this guard finds no conflict."""
    semantics = candidate.semantics
    requested = requested_answer_kind(field)
    if is_generic_detail(field.label) and not _contains(
            " ".join(field.context_labels), candidate.topic_aliases):
        return "missing_followup_topic_context"
    if requested == "status" and candidate.response_type != "boolean":
        return "requested_status_not_supported"
    if requested and requested != "status" and candidate.response_type == "boolean":
        return "requested_detail_but_boolean_fact"
    if requested == "frequency" and (semantics is None or semantics.answer_kind != "frequency"):
        return "requested_frequency_not_supported"
    if requested in {"list", "name", "description"} and semantics is not None:
        allowed = {
            "list": {"list", "name"},
            "name": {"name", "list"},
            "description": {"description"},
        }
        if semantics.answer_kind not in allowed[requested]:
            return "requested_answer_kind_conflict"
        # These two recognised object requests must not cross domains just
        # because both answers happen to be names.
        if requested == "list" and semantics.topic not in {"certifications", "environment"}:
            return "requested_certificate_names_not_supported"
        if requested == "name" and semantics.topic not in {"laboratory_external", "laboratory_internal", "testing"}:
            return "requested_laboratory_name_not_supported"

    if semantics is None:
        return None  # Legacy knowledge retains its existing non-topic checks.

    # Explicit subject in the question takes priority over a broad section.
    # Generic wording must rely on the preserved document context instead.
    own_in_label = _contains(field.label, candidate.topic_aliases)
    conflict_in_label = _contains(field.label, candidate.conflicting_topic_aliases)
    if conflict_in_label:
        return "conflicting_question_topic"
    if own_in_label:
        return None
    context = " ".join(field.context_labels)
    if _contains(context, candidate.conflicting_topic_aliases):
        return "conflicting_section_topic"
    if semantics.requires_topic_context and not _contains(context, candidate.topic_aliases):
        return "missing_required_topic_context"
    return None
