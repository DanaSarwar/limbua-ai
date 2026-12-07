"""Ground native selections in eligible answers, keeping missing knowledge blank."""

from ingestion.docx.text_spans import choice_label
from models.knowledge import KnowledgeCandidate
from models.questionnaire import AnswerType, FieldApplicability
from questionnaire.answer_components import distinct_components
from questionnaire.semantics import is_absence_answer, is_negative_option, negated_pair


def plan_choice(field, origin, candidates, applicability):
    """Return a sourced selection; N/A requires a proven document condition."""
    options = {option.label: identifier for option, identifier in zip(field.options, origin.target_ids, strict=True)}
    labels = set(options)
    selected = []
    used_ids = []
    knowledge_ids = origin.knowledge_ids
    if all(identifier in candidates for identifier in knowledge_ids):
        knowledge_ids = tuple(component.id for component in distinct_components([candidates[item] for item in knowledge_ids]))
    if applicability == FieldApplicability.NOT_APPLICABLE:
        if "N/A" not in labels:
            return None, [], "condition_not_met"
        selected = ["N/A"]
        used_ids = [condition.knowledge_id for condition in origin.conditions]
    elif applicability == FieldApplicability.UNKNOWN:
        return None, [], "condition_unresolved"
    elif labels in ({"Yes", "No"}, {"Yes", "No", "N/A"}) or (_yes_no_captions(labels) and not origin.choice_selections):
        # Also a list such as "Oui / Yes", "Non / No", "non précisé": the yes/no fact
        # picks the matching Yes or No item; the other items are never chosen here.
        if not knowledge_ids:
            return None, [], 'no_eligible_knowledge_selected'
        if len(knowledge_ids) != 1:
            return None, [], "choice_requires_one_boolean_answer"
        candidate = candidates.get(knowledge_ids[0])
        if candidate is None or candidate.response_type != "boolean":
            return None, [], "choice_requires_boolean_answer"
        desired = choice_label(candidate.value)
        if desired not in {"Yes", "No"}:
            return None, [], "choice_requires_boolean_answer"
        desired = _yes_no_captions(labels)[desired]
        if origin.choice_selections and (
                len(origin.choice_selections) != 1 or origin.choice_selections[0].target_id != options[desired]):
            return None, [], "choice_conflicts_with_boolean_answer"
        selected = [desired]
        used_ids = list(knowledge_ids)
    elif field.answer_type == AnswerType.BOOLEAN_CHECKBOX:
        if len(knowledge_ids) != 1:
            return None, [], "checkbox_requires_boolean_answer"
        candidate = candidates.get(knowledge_ids[0])
        # A box that confirms its own statement is ticked by a Yes fact; a box that
        # states absence ("Not added and not expected to be present") by a No fact.
        needed = "No" if all(is_negative_option(label) for label in labels) else "Yes"
        if candidate is None or candidate.response_type != "boolean" or choice_label(candidate.value) != needed:
            return None, [], "unchecked_checkbox_is_not_an_answer"
        selected = list(options)
        used_ids = list(knowledge_ids)
    else:
        if not origin.choice_selections:
            return None, [], "choice_selection_missing"
        if field.answer_type == AnswerType.SINGLE_CHOICE and len(origin.choice_selections) != 1:
            return None, [], "single_choice_requires_one_selection"
        by_target = {identifier: label for label, identifier in options.items()}
        # A list offering Yes and No ("Oui / Yes", "Non / No", "not specified") is a
        # Yes/No question: only Yes or No may be chosen, and only from a yes/no fact.
        yes_no_list = {"Yes", "No"} <= {choice_label(label) for label in labels}
        for selection in origin.choice_selections:
            label = by_target[selection.target_id]
            if label == "N/A":
                return None, [], "na_requires_document_condition"
            cited = [candidates.get(identifier) for identifier in selection.knowledge_ids]
            if yes_no_list and choice_label(label) not in {"Yes", "No"}:
                return None, [], "yes_no_list_other_option_needs_review"
            if yes_no_list and any(item is not None and item.response_type != "boolean" for item in cited):
                return None, [], "choice_requires_boolean_answer"
            problem = _polarity_problem(label, cited)
            if problem:
                return None, [], problem
            selected.append(label)
            used_ids.extend(selection.knowledge_ids)
        # One yes/no fact answers one option: "customer audits allowed: Yes" may tick
        # "By the buyer" but not also "The buyer's customer". Each option needs its own evidence.
        boolean_sets = [frozenset(selection.knowledge_ids) for selection in origin.choice_selections
                        if all(getattr(candidates.get(item), "response_type", None) == "boolean"
                               for item in selection.knowledge_ids)]
        if len(boolean_sets) != len(set(boolean_sets)):
            return None, [], "one_fact_for_several_options"
        # A bare "None" or "Not contained" next to another ticked box contradicts itself.
        # A negative column ("Not added") beside "Used in the facility" does not.
        if len(set(selected)) > 1 and any(is_absence_answer(label) for label in selected):
            return None, [], "negative_option_with_other_selection"
    if not used_ids or any(identifier not in candidates for identifier in used_ids):
        return None, [], "knowledge_reference_not_eligible"
    facts = list(dict.fromkeys(fact for identifier in used_ids
                              for fact in (candidates[identifier].component_fact_ids or [candidates[identifier].fact_id])))
    identifier = f"runtime.assisted.choice.{field.field_index}"
    candidate = KnowledgeCandidate(id=identifier, intent_id=identifier, label="Grounded document selection",
                                   category="document_choice", questions={}, response_type="choice",
                                   fact_id=identifier, component_fact_ids=facts, value="\n".join(selected))
    return candidate, selected, None


def _polarity_problem(label, cited):
    """A selected option must agree with the Yes/No of every fact cited for it.

    A negative option ("Not contained", "None") needs a fact whose value is No,
    the way an employee ticks "Not contained" from the declaration's "no" row.
    A missing or non-boolean fact never proves absence.
    """
    if any(candidate is None for candidate in cited):
        return "knowledge_reference_not_eligible"
    answers = [choice_label(candidate.value) for candidate in cited if candidate.response_type == "boolean"]
    if is_negative_option(label) or choice_label(label) == "No":
        if not answers or len(answers) != len(cited):
            return "negative_option_requires_negative_fact"
        if any(answer != "No" for answer in answers):
            return "positive_fact_cannot_select_negative_option"
    elif any(answer != "Yes" for answer in answers):
        return "negative_fact_cannot_select_positive_option"
    return None


def _yes_no_captions(labels):
    """{"Yes": label, "No": label} when exactly one option means Yes and one means No, else {}.

    Two captions that differ only by a negation word ("wird umgesetzt" / "wird
    nicht umgesetzt") are such a pair too.
    """
    pair = negated_pair(sorted(labels))
    if pair:
        return pair
    meanings = {}
    for label in labels:
        meaning = choice_label(label)
        if meaning in {"Yes", "No"}:
            if meaning in meanings:
                return {}
            meanings[meaning] = label
    return meanings if len(meanings) == 2 else {}
