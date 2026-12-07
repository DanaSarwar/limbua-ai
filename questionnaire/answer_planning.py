"""Resolve eligible values while separating hard checks from interpretation review.

The model owns meaning and location associations. Mechanical faults and factual
eligibility block writes. Layout advice remains visible; uncertain interpretation
retains a source-backed suggestion separately from the executable write plan.
"""

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from models.answers import FieldMatch
from models.knowledge import KnowledgeCandidate
from models.processing import PreparationIssue
from models.interpretation import MINIMUM_CONFIDENCE, RequestedAnswer
from models.questionnaire import AnswerType, DocumentField, FieldApplicability
from questionnaire.assistant_knowledge import AssistantKnowledge
from questionnaire.claim_coverage import (
    company_identifier_issue, missing_claim_evidence, native_declaration_sources, physical_site_address_issue,
)
from questionnaire.affirmation import affirmation_issue, affirmed_candidate
from questionnaire.answer_components import compose_answer
from questionnaire.answer_requirements import evaluate_answer_plan
if TYPE_CHECKING:
    from questionnaire.discovery import DiscoveryResult
from questionnaire.choice_planning import plan_choice
from questionnaire.answer_checks import (
    answer_value_issue, alternative_activity_issue, excluded_whole_issue, food_safety_scheme_issue, boolean_polarity_issue, certificate_answer_issue, customer_section_issue,
    positive_question_absence_claim_issue, name_part_issue, botanical_name_issue, mixed_products_issue,
    contact_role_issue,
    literal_claim_issue, literal_topic_issue, other_standard_issue, requested_list_issue, requested_meaning_issue,
    requested_topic_issue,
)
from questionnaire.answer_scope import (
    native_contact_issue, native_quantity_scope_issue, delivery_scope_issue,
    indistinguishable_choice_fields, frequency_claim_issue, inspection_claim_issue, scattered_contact_details,
)


@dataclass(frozen=True)
class AssistedAnswers:
    fields: list[DocumentField] = field(repr=False)
    matches: list[FieldMatch]
    candidates: dict[str, KnowledgeCandidate] = field(repr=False)
    issues: tuple[PreparationIssue, ...]
    selections: dict[int, list[str]] = field(default_factory=dict)
    review_candidates: dict[int, str] = field(default_factory=dict, repr=False)
    requirements: dict[int, tuple[dict, ...]] = field(default_factory=dict, repr=False)


def _applicability(origin, candidates):
    if not origin.requires_condition and not origin.conditions:
        return FieldApplicability.APPLICABLE
    if not origin.conditions:
        return FieldApplicability.UNKNOWN
    results = []
    for condition in origin.conditions:
        candidate = candidates.get(condition.knowledge_id)
        if candidate is None or candidate.response_type != "boolean":
            return FieldApplicability.UNKNOWN
        value = candidate.value.strip().casefold()
        if value not in {"yes", "true", "ja", "no", "false", "nein"}:
            return FieldApplicability.UNKNOWN
        results.append((value in {"yes", "true", "ja"}) == condition.expected)
    applicable = all(results) if origin.condition_mode == "all" else any(results)
    return FieldApplicability.APPLICABLE if applicable else FieldApplicability.NOT_APPLICABLE


def _condition_issue(origin, candidates, knowledge, inventory):
    """Validate declared qualification identities independently of the field role."""
    sources = {source.source_id: source.text for source in inventory.sources} if inventory is not None else {}
    for condition in origin.conditions:
        grounded = replace(origin, knowledge_ids=(condition.knowledge_id,),
            choice_selections=(), conditions=(),
            request=RequestedAnswer(kind="status", subject_role=condition.subject_role or "unspecified"))
        issue = requested_meaning_issue(grounded, candidates, knowledge.context)
        if issue:
            return "condition_" + issue
        instruction = " ".join(sources.get(identifier, "") for identifier in condition.source_ids)
        # The same named-scheme guard applies to the model's qualification,
        # not only the ordinary answer. An unrelated boolean cannot prove GFSI.
        certificate = certificate_answer_issue(DocumentField(field_index=origin.field_index, label=instruction),
                                               grounded, knowledge)
        if certificate:
            return "condition_" + certificate.reason
    return None


def _cites_condition(origin, instruction, inventory):
    """Match only exact observed instruction text and explicit role evidence."""
    if inventory is None or not instruction or not origin.conditions:
        return False
    sources = {source.source_id: source.text for source in inventory.sources}
    expected = " ".join(instruction.split())
    return all(condition.subject_role in {"respondent", "manufacturer", "signer"}
               and " ".join(" ".join(sources.get(identifier, "") for identifier in condition.source_ids).split()) == expected
               for condition in origin.conditions)


def _candidate(document_field, origin, candidates, applicability, inventory, planned_answer=None):
    """Retrieve a value; its existence does not authorize applying it."""
    if planned_answer is not None and applicability == FieldApplicability.APPLICABLE:
        if document_field.options:
            planned_candidates = {**candidates, planned_answer.id:planned_answer}
            return plan_choice(document_field, replace(origin, knowledge_ids=(planned_answer.id,)),
                               planned_candidates, applicability)
        reason = answer_value_issue(document_field, origin, candidates, inventory)
        return (None, [], reason) if reason else (planned_answer, [], None)
    if document_field.options:
        return plan_choice(document_field, origin, candidates, applicability)
    if applicability != FieldApplicability.APPLICABLE:
        return None, [], "condition_unresolved" if applicability == FieldApplicability.UNKNOWN else "condition_not_met"
    if not origin.knowledge_ids:
        return None, [], "no_eligible_knowledge_selected"
    if any(identifier not in candidates for identifier in origin.knowledge_ids):
        return None, [], "knowledge_reference_not_eligible"
    reason = answer_value_issue(document_field, origin, candidates, inventory)
    if reason:
        return None, [], reason
    candidate, reason = compose_answer(document_field, [candidates[item] for item in origin.knowledge_ids])
    return candidate, [], reason


def _requirement_evidence_issue(document_field, origin, candidates, knowledge):
    if origin.answer_plan is None:
        return None
    for requirement in origin.answer_plan.requirements:
        field = document_field.model_copy(update={'label':requirement.quote})
        selected = replace(origin, knowledge_ids=requirement.knowledge_ids, choice_selections=(), answer_plan=None)
        certificate = certificate_answer_issue(field, selected, knowledge)
        reason = (requested_meaning_issue(selected, candidates, knowledge.context, has_choices=bool(field.options))
            or literal_claim_issue(field, selected, candidates, knowledge.context)
            or ('compound_claim_evidence_incomplete' if missing_claim_evidence(
                field, selected, candidates, knowledge.context) else None)
            or (certificate.reason if certificate else None))
        if reason:
            return reason
    return None


def _with_affirmation(origin, candidates, issues):
    """Answer with the derived Yes of a valid confirming quote; every check below still applies.

    An invalid quote changes nothing: the text fact then meets the ordinary checks,
    which refuse it for a Yes/No question.
    """
    reason = affirmation_issue(origin, candidates)
    if reason:
        issues.append(PreparationIssue("knowledge", reason, origin.field_index, severity="advisory"))
        return origin
    affirmed = affirmed_candidate(origin, candidates)
    candidates[affirmed.id] = affirmed
    source = origin.knowledge_ids[0]
    selections = tuple(selection.model_copy(update={"knowledge_ids": tuple(
        affirmed.id if identifier == source else identifier for identifier in selection.knowledge_ids)})
        for selection in origin.choice_selections)
    return replace(origin, knowledge_ids=(affirmed.id,), choice_selections=selections)


def _hold_scattered_contact_details(discovery, matches, candidates, context, inventory, selections,
                                    review_candidates, issues) -> None:
    """A person's detail placed apart from their other details is held for review (answer_scope.py)."""
    targets = {origin.field_index: origin.target_ids for origin in discovery.validated.origins}
    placed = [(match.field_index, targets.get(match.field_index, ()), match.knowledge_id)
              for match in matches if match.knowledge_id]
    scattered = scattered_contact_details(placed, candidates, context, inventory)
    for position, match in enumerate(matches):
        if match.field_index not in scattered:
            continue
        review_candidates[match.field_index] = match.knowledge_id
        selections.pop(match.field_index, None)
        matches[position] = FieldMatch(field_index=match.field_index, knowledge_id=None, confidence=match.confidence)
        issues.append(PreparationIssue("interpretation", "contact_detail_apart_from_contact", match.field_index,
                                       severity="review"))


def plan_assisted_answers(discovery: "DiscoveryResult", knowledge: AssistantKnowledge,
                         *, explicit_applicability=None, inventory=None) -> AssistedAnswers:
    """Retain valid mappings and review suggestions without weakening hard checks."""
    candidates = {candidate.id: candidate.model_copy(deep=True) for candidate in knowledge.candidates}
    context = knowledge.context
    issues = [PreparationIssue(issue.stage if issue.stage != "discovery" else "knowledge" if issue.reason in {
        "knowledge_reference_not_eligible", "condition_knowledge_not_eligible"
    } else "interpretation" if issue.reason.endswith("not_offered") else "discovery", issue.reason,
                               reference_ids=issue.reference_ids) for issue in discovery.issues]
    by_proposal = {origin.proposal_index: origin.field_index for origin in discovery.validated.origins
                   if origin.proposal_index is not None}
    for issue in discovery.validated.issues:
        proposal = discovery.interpretation.fields[issue.proposal_index] if issue.proposal_index is not None else None
        issues.append(PreparationIssue(
            "writing" if issue.reason.startswith("unsupported_") else "interpretation", issue.reason,
            field_index=by_proposal.get(issue.proposal_index),
            reference_ids=proposal.question_source_ids + proposal.target_ids if proposal else (),
            severity=issue.severity))
    issues.extend(PreparationIssue("discovery", "unresolved_document_source", reference_ids=(identifier,))
                  for identifier in discovery.validated.unresolved_source_ids)
    pending = {item.target_id for item in discovery.coverage if item.state in {"unprocessed", "needs_review", "failed"}}
    unclaimed = tuple(identifier for identifier in discovery.validated.unclaimed_target_ids
                      if not discovery.coverage or identifier in pending)
    if unclaimed:
        issues.append(PreparationIssue("discovery", "unassessed_native_targets", reference_ids=unclaimed))
    excluded = tuple(item.target_id for item in discovery.coverage if item.state == "not_question")
    if excluded:
        issues.append(PreparationIssue("discovery", "excluded_native_targets", reference_ids=excluded))
    issues.extend(PreparationIssue("writing", limitation) for limitation in discovery.validated.limitations)
    fields, matches, selections, review_candidates, requirements = [], [], {}, {}, {}
    ambiguous = indistinguishable_choice_fields(discovery.validated.fields, discovery.validated.origins, inventory)
    verification_results = dict(discovery.verification_results)
    for document_field, origin in zip(discovery.validated.fields, discovery.validated.origins, strict=True):
        index = document_field.field_index
        if origin.affirming_quote is not None:
            origin = _with_affirmation(origin, candidates, issues)
        applicability = _applicability(origin, candidates)
        native = (explicit_applicability or {}).get(index)
        if native and native[0] != applicability:
            proven = applicability != FieldApplicability.UNKNOWN and _cites_condition(origin, native[1], inventory)
            issues.append(PreparationIssue("applicability", "native_condition_assumption", index,
                                           severity="advisory" if proven else "review"))
            if not proven:
                applicability = FieldApplicability.UNKNOWN
        document_field = document_field.model_copy(deep=True, update={
            "applicability": applicability,
            "applicability_reason": (None if applicability == FieldApplicability.APPLICABLE else
                "Condition needs interpretation review." if applicability == FieldApplicability.UNKNOWN
                else "The model's grounded document condition does not hold."),
        })
        fields.append(document_field)
        declaration = native_declaration_sources(origin, inventory)
        validation_field = document_field.model_copy(update={
            'label': ' '.join(source.text for source in declaration)}) if declaration else document_field
        requirement_plan = evaluate_answer_plan(document_field, origin, candidates, inventory)
        if requirement_plan.requirements:
            requirements[index] = requirement_plan.requirements
        hard_issue = None
        if document_field.answer_type == AnswerType.MANUAL_ONLY:
            hard_issue = "unsupported_target_kind"
        else:
            certificate = certificate_answer_issue(validation_field, origin, knowledge, inventory)
            hard_issue = (customer_section_issue(origin, inventory, context,
                                                 customer_target_ids=discovery.customer_target_ids)
                or requested_meaning_issue(origin, candidates, context, has_choices=bool(document_field.options))
                or literal_claim_issue(validation_field, origin, candidates, context)
                or excluded_whole_issue(validation_field, origin, context)
                or ('compound_claim_evidence_incomplete' if missing_claim_evidence(
                    document_field, origin, candidates, context, inventory) else None)
                or physical_site_address_issue(validation_field, origin, candidates, context)
                or company_identifier_issue(validation_field, origin, candidates, context)
                or other_standard_issue(document_field, origin, candidates, inventory)
                or food_safety_scheme_issue(document_field, origin, candidates)
                or (requirement_plan.issue if requirement_plan.issue != 'answer_requirement_plan_missing' else None)
                or _requirement_evidence_issue(document_field, origin, candidates, knowledge)
                or _condition_issue(origin, candidates, knowledge, inventory)
                or (certificate.reason if certificate else None))
        if any(option.current_selected for option in document_field.options):
            matches.append(FieldMatch(field_index=index, knowledge_id=None, confidence=origin.confidence))
            continue
        if hard_issue:
            issues.append(PreparationIssue("writing" if hard_issue.startswith("unsupported_") else "knowledge", hard_issue, index))
            matches.append(FieldMatch(field_index=index, knowledge_id=None, confidence=origin.confidence))
            continue
        reviews = [
            requirement_plan.issue if requirement_plan.issue == 'answer_requirement_plan_missing' else None,
            "uncertain_mapping_or_answer" if origin.confidence < MINIMUM_CONFIDENCE else None,
            "indistinguishable_choice_questions" if index in ambiguous else None,
            native_contact_issue(origin, candidates, context, inventory),
            native_quantity_scope_issue(document_field, origin, candidates, inventory),
            delivery_scope_issue(validation_field, origin, candidates, context),
            frequency_claim_issue(validation_field, origin, candidates, context),
            inspection_claim_issue(validation_field, origin, candidates, context),
            requested_list_issue(validation_field, origin, candidates),
            boolean_polarity_issue(validation_field, origin, candidates) if requirement_plan.candidate is None else None,
            # Also with a plan: "not irradiated: Yes" can never prove "Is irradiation used?".
            positive_question_absence_claim_issue(validation_field, origin, candidates),
            alternative_activity_issue(validation_field, origin, candidates),
            name_part_issue(document_field, origin, candidates),
            botanical_name_issue(document_field, origin, candidates),
            mixed_products_issue(origin, candidates),
            contact_role_issue(document_field, origin, candidates),
        ]
        issues.extend(PreparationIssue("interpretation", reason, index, severity="review")
                      for reason in dict.fromkeys(reviews) if reason)
        for topic in (requested_topic_issue(origin, candidates, context),
                      literal_topic_issue(document_field, origin, candidates, context)):
            if topic:
                issues.append(PreparationIssue("interpretation", topic, index, severity="advisory"))
        needs_review = applicability == FieldApplicability.UNKNOWN or any(
            issue.field_index == index and issue.severity == "review" for issue in issues)
        candidate, selected, reason = _candidate(document_field, origin, candidates,
            FieldApplicability.APPLICABLE if needs_review else applicability, inventory, requirement_plan.candidate)
        if candidate is not None and candidate.id in candidates and candidates[candidate.id] != candidate:
            candidate, reason = None, "answer_candidate_collision"
        if candidate is None:
            if reason:
                issues.append(PreparationIssue("knowledge", reason, index))
            matches.append(FieldMatch(field_index=index, knowledge_id=None, confidence=origin.confidence))
            continue
        if discovery.verification_required and not needs_review:
            verification = verification_results.get(index, "agent_verification_missing")
            if verification != "supported":
                hard = verification in {"agent_evidence_not_supported", "agent_draft_mismatch"}
                issues.append(PreparationIssue("knowledge" if hard else "interpretation", verification,
                                               index, severity="blocking" if hard else "review"))
                if hard:
                    matches.append(FieldMatch(field_index=index, knowledge_id=None, confidence=origin.confidence))
                    continue
                needs_review = True
        candidates[candidate.id] = candidate
        if needs_review:
            if candidate.id.startswith("runtime.assisted."):
                labels = [candidates[item].label for item in origin.knowledge_ids if item in candidates]
                candidate = candidate.model_copy(update={"label": " / ".join(labels) or candidate.label})
                candidates[candidate.id] = candidate
            review_candidates[index] = candidate.id
            if applicability == FieldApplicability.UNKNOWN:
                issues.append(PreparationIssue("applicability", "condition_unresolved", index, severity="review"))
            matches.append(FieldMatch(field_index=index, knowledge_id=None, confidence=origin.confidence))
            continue
        if selected:
            selections[index] = selected
        if applicability == FieldApplicability.NOT_APPLICABLE:
            fields[-1] = document_field.model_copy(update={"applicability": FieldApplicability.APPLICABLE})
            issues.append(PreparationIssue("applicability", "condition_not_met_na_proposed", index, severity="advisory"))
        matches.append(FieldMatch(field_index=index, knowledge_id=candidate.id, confidence=origin.confidence))
    _hold_scattered_contact_details(discovery, matches, candidates, context, inventory, selections,
                                    review_candidates, issues)
    return AssistedAnswers(fields=fields, matches=matches, candidates=candidates, issues=tuple(issues),
                           selections=selections, review_candidates=review_candidates, requirements=requirements)
