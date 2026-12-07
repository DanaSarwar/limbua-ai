"""Validate explicit question components and derive bounded native answers.

The model owns meaning and decomposition. Exact quotations, eligible evidence,
known truth values and final per-component verdicts are all required. This module
never selects a replacement fact or accepts a semantic claim by keyword overlap.
"""

from dataclasses import dataclass, field
import re

from ingestion.docx.text_spans import choice_label
from models.interpretation import MINIMUM_CONFIDENCE
from models.knowledge import KnowledgeCandidate
from models.questionnaire import AnswerType
from questionnaire.answer_components import compose_answer
from questionnaire.claim_coverage import native_declaration_sources
from questionnaire.semantics import normalized_words


@dataclass(frozen=True)
class RequirementResult:
    candidate: KnowledgeCandidate | None = field(default=None, repr=False)
    issue: str | None = None
    requirements: tuple[dict, ...] = field(default=(), repr=False)


LIST_NUMBER = re.compile(r'\(?(?:\d{1,3}(?:\.\d{1,3})*|[a-zA-Z]|[ivxIVX]{1,4})[.)]\s+')


def _normalized(text):
    return ' '.join(text.split())


YES_NO_GROUPS = ({'Yes', 'No'}, {'Yes', 'No', 'N/A'})
# The legal name of one allergen category, not a request joining two things:
# "Crustaceans and products thereof", "Peanuts and peanut derivatives",
# "Milch und Erzeugnisse daraus".
ALLERGEN_CATEGORY = re.compile(
    r'\b(?:and|&)\s+(?:(?:its|their)\s+)?(?:[\w-]+\s+){0,2}(?:products\s+thereof|derivatives(?:\s+thereof)?)\b'
    r'|\bund\s+(?:daraus\s+gewonnene\s+)?erzeugnisse(?:\s+daraus)?\b', re.IGNORECASE)


def joins_requests(text):
    """True when the wording joins requests with and/or; an allergen category name does not."""
    return bool(re.search(r'\b(?:and|or|und|oder)\b', ALLERGEN_CATEGORY.sub(' ', text), re.IGNORECASE))


def asks_separate_requests(origin, text):
    """Whether the question joins separate requests, as the model read it.

    "Do you register glass and hard plastic items?" asks one thing; "Is there a
    policy and is training given?" asks two. Only the model can tell (it owns
    comprehension). An older reply without that reading falls back to the
    cautious word rule. Either way the final check must confirm that the cited
    evidence covers the whole question.
    """
    request = getattr(origin, 'request', None)
    separate = getattr(request, 'separate_requests', None)
    return joins_requests(text) if separate is None else separate


def _other_option_group(document_field):
    """A choice among several boxes that is not Yes/No(/N/A), for example Contained / Not contained.

    A single confirming box ("I confirm X and Y") is not one: it still needs a plan.
    """
    labels = {option.label for option in document_field.options}
    # A list with a Yes and a No ("Oui / Yes", "Non / No", "not specified") is a yes/no question.
    meanings = {choice_label(label) for label in labels}
    return (document_field.answer_type in {AnswerType.SINGLE_CHOICE, AnswerType.MULTIPLE_CHOICE}
            and len(labels) >= 2 and labels not in YES_NO_GROUPS and not {"Yes", "No"} <= meanings)


def evaluate_answer_plan(document_field, origin, candidates, inventory):
    """Unknown/partial/contradictory proofs never become automatic answers."""
    plan = getattr(origin, 'answer_plan', None)
    if plan is not None and _other_option_group(document_field):
        # A plan yields only Yes or No and cannot answer this row; its ticked boxes
        # are checked one by one (choice_planning), so an unrequested plan is ignored.
        plan = None
    if inventory is None:
        return RequirementResult(issue='answer_requirement_source_unavailable' if plan else None)
    sources = {source.source_id: source for source in inventory.sources
               if not source.hidden and not source.has_formula}
    governing = native_declaration_sources(origin, inventory) or tuple(
        sources[identifier] for identifier in origin.question_source_ids if identifier in sources)
    full_text = _normalized(' '.join(source.text for source in governing))
    if plan is None:
        # This is a necessary completeness check, not a decomposition or match.
        # The model must show how its selected evidence covers separate requests.
        # A plan yields only Yes or No, so it cannot answer a row of other boxes
        # (Contained / Traces / Not contained); each ticked box is checked on its own.
        needs_plan = (origin.knowledge_ids and not _other_option_group(document_field)
                      and asks_separate_requests(origin, full_text))
        return RequirementResult(issue='answer_requirement_plan_missing' if needs_plan else None)
    governing_ids = {source.source_id for source in governing}

    def citation_owner(identifier):
        source = sources.get(identifier)
        parent = sources.get(source.parent_id) if source is not None else None
        return parent.source_id if parent is not None and source.text == parent.text else identifier

    governing_ids = {citation_owner(identifier) for identifier in governing_ids}
    covered, seen = set(), set()
    identifiers, truth, observations, issues = [], [], [], []
    for index, requirement in enumerate(plan.requirements):
        issue = None
        quote = _normalized(requirement.quote)
        selected = [candidates[identifier] for identifier in requirement.knowledge_ids if identifier in candidates]
        signature = (requirement.source_ids, quote, requirement.knowledge_ids, requirement.expected)
        if signature in seen:
            issue = 'duplicate_answer_requirement'
        seen.add(signature)
        if (any(identifier not in sources for identifier in requirement.source_ids)
                or not {citation_owner(identifier) for identifier in requirement.source_ids} <= governing_ids):
            issue = issue or 'answer_requirement_source_mismatch'
        else:
            cited = _normalized(' '.join(sources[identifier].text for identifier in requirement.source_ids))
            start = full_text.find(quote)
            if not quote or quote not in cited or start < 0:
                issue = issue or 'answer_requirement_quote_mismatch'
            else:
                covered.update(range(start, start + len(quote)))
        if requirement.confidence < MINIMUM_CONFIDENCE:
            issue = issue or 'answer_requirement_uncertain'
        if not requirement.knowledge_ids:
            issue = issue or 'answer_requirement_evidence_missing'
        elif len(selected) != len(requirement.knowledge_ids):
            issue = issue or 'knowledge_reference_not_eligible'
        identifiers.extend(requirement.knowledge_ids)
        actual = None
        satisfied = None
        if plan.operation == 'compose':
            if requirement.expected is not None or any(candidate.response_type == 'boolean' for candidate in selected):
                issue = issue or 'answer_requirement_value_type_mismatch'
        else:
            if (requirement.expected is None or len(selected) != 1
                    or selected[0].response_type != 'boolean'
                    or choice_label(selected[0].value) not in {'Yes', 'No'}):
                issue = issue or 'answer_requirement_requires_boolean'
            else:
                actual = choice_label(selected[0].value) == 'Yes'
                satisfied = actual == requirement.expected
                truth.append(satisfied)
            if requirement.expected is False and not re.search(
                    r'\b(?:not|no|never|without|free of|free from|absence of|nicht|ohne|frei von|kein\w*)\b',
                    normalized_words(quote)):
                issue = issue or 'answer_requirement_negation_unproven'
        observations.append({
            'number': index + 1, 'source_ids': list(requirement.source_ids),
            'quote': requirement.quote, 'knowledge_ids': list(requirement.knowledge_ids),
            # The wording's polarity, in the words the model writes (see WIRE_POLARITY).
            'negative_wording': None if requirement.expected is None else not requirement.expected,
            'actual': actual,
            'satisfied': satisfied, 'issue': issue,
        })
        if issue:
            issues.append(issue)
    # The explicit operation supplies the connector between quoted parts.
    # Omitting "and" between two sourced values is harmless; omitting a duty,
    # qualifier or negation still fails full-question coverage below.
    connectors = r'\b(?:or|oder)\b' if plan.operation == 'any' else r'\b(?:and|und)\b'
    for match in re.finditer(connectors, full_text, flags=re.IGNORECASE):
        covered.update(range(match.start(), match.end()))
    # A leading list number ("1.", "2.3", "b)") is numbering, not part of the
    # request, so a quote of the question itself need not repeat it.
    numbering = LIST_NUMBER.match(full_text)
    if numbering:
        covered.update(range(numbering.start(), numbering.end()))
    if not full_text or any(character.isalnum() and index not in covered
                            for index, character in enumerate(full_text)):
        issues.append('answer_requirements_incomplete')
    identifiers = tuple(dict.fromkeys(identifiers))
    if set(identifiers) != set(origin.knowledge_ids):
        issues.append('answer_requirement_evidence_mismatch')
    if plan.operation == 'any' and not re.search(r'\b(?:or|oder)\b', normalized_words(full_text)):
        issues.append('answer_requirement_operator_unproven')
    if issues:
        return RequirementResult(issue=issues[0], requirements=tuple(observations))
    if plan.operation == 'compose':
        if document_field.options:
            return RequirementResult(issue='answer_requirement_value_type_mismatch', requirements=tuple(observations))
        candidate, issue = compose_answer(document_field, [candidates[identifier] for identifier in identifiers])
        return RequirementResult(candidate, issue, tuple(observations))
    if (origin.request is None or origin.request.kind != 'status'
            or document_field.answer_type not in {AnswerType.TEXT, AnswerType.MULTILINE_TEXT,
                                                 AnswerType.SINGLE_CHOICE, AnswerType.BOOLEAN_CHECKBOX}
            or document_field.options and {option.label for option in document_field.options}
                not in ({'Yes', 'No'}, {'Yes', 'No', 'N/A'})):
        return RequirementResult(issue='answer_requirement_requires_status', requirements=tuple(observations))
    result = all(truth) if plan.operation == 'all' else any(truth)
    facts = tuple(dict.fromkeys(fact for identifier in identifiers
        for fact in (candidates[identifier].component_fact_ids or [candidates[identifier].fact_id])))
    identifier = f'runtime.assisted.plan.{document_field.field_index}'
    candidate = KnowledgeCandidate(
        id=identifier, intent_id=identifier, label='Question requirement result',
        category='document_answer', questions={}, response_type='boolean', fact_id=identifier,
        component_fact_ids=facts, value='Yes' if result else 'No',
    )
    return RequirementResult(candidate, requirements=tuple(observations))
