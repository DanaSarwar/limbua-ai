"""Compose selected answers without repeating the same rendered fact.

References can be redundant; canonical records remain distinct. Partial fact
overlaps and different renderings of the same facts are still conflicts.
"""

from collections.abc import Sequence

from models.knowledge import KnowledgeCandidate
from models.questionnaire import AnswerType, DocumentField


def distinct_components(components: Sequence[KnowledgeCandidate]) -> list[KnowledgeCandidate]:
    """Keep original order; remove only identical or fully rendered components."""
    unique = []
    signatures = set()
    for component in components:
        facts = frozenset(component.component_fact_ids or [component.fact_id])
        signature = (facts, component.response_type, component.value)
        if signature not in signatures:
            unique.append(component)
            signatures.add(signature)

    def covered(part, container):
        part_facts = set(part.component_fact_ids or [part.fact_id])
        container_facts = set(container.component_fact_ids or [container.fact_id])
        if (not part_facts < container_facts or not part.value.strip()
                or part.response_type == "object" or container.response_type == "object"):
            return False
        # Match complete rendered lines, never substrings such as a short name
        # inside a different name/address. Facts alone do not prove that an
        # issuer summary also renders its prerequisite certificate statuses.
        lines, other_lines = part.value.splitlines(), container.value.splitlines()
        return any(other_lines[index:index + len(lines)] == lines
                   for index in range(len(other_lines) - len(lines) + 1))

    return [component for component in unique if not any(covered(component, other) for other in unique)]


def compose_answer(document_field: DocumentField, components: Sequence[KnowledgeCandidate]) -> tuple[KnowledgeCandidate | None, str | None]:
    components = distinct_components(components)
    if document_field.text_span is not None and any(
            character in component.value for component in components for character in "\r\n"):
        return None, "inline_answer_requires_single_line"
    if document_field.answer_type == AnswerType.DATE and (
            len(components) != 1 or components[0].response_type != "date"):
        return None, "answer_type_mismatch"
    if document_field.answer_type == AnswerType.NUMBER and (
            len(components) != 1 or components[0].response_type not in {"number", "quantity"}):
        return None, "answer_type_mismatch"
    if any(component.response_type == "object" or not component.value.strip() for component in components):
        return None, "unsupported_answer_value"
    fact_ids = [identifier for component in components
                for identifier in (component.component_fact_ids or [component.fact_id])]
    if len(set(fact_ids)) != len(fact_ids):
        return None, "overlapping_answer_components"
    if len(components) == 1:
        return components[0], None
    if all(component.response_type == "boolean" for component in components):
        # Independent statuses cannot be turned into one Yes/No claim by
        # concatenation, voting or an implicit AND/OR. Same-fact aliases were
        # already removed above; the model must select a directly grounded fact.
        return None, "ambiguous_status_components"
    identifier = f"runtime.assisted.{document_field.field_index}"
    return KnowledgeCandidate(
        id=identifier, intent_id=identifier, label="Combined approved facts",
        category="compound_answer", questions={}, response_type="text",
        fact_id=identifier, component_fact_ids=fact_ids,
        value=("; " if document_field.text_span is not None else "\n").join(component.value for component in components),
    ), None
