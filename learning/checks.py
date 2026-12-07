"""Step 4 of learning: Python checks each proposal and plans the exact Knowledge edit.

The model only says what a change means. Python decides whether that can be
saved: the value must be copied from the employee's answer, the subject must be
set in this run, bank data, restricted facts and certificates are refused, and
an existing current value is replaced, never duplicated. Nothing is written
here; the employee sees every planned edit first (step 5).
"""

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import date
import re

from ingestion.docx.text_spans import choice_label
from knowledge.base import format_fact_value
from learning.capture import same_value
from learning.contacts import ContactRefused, contact_title, person_detail, plan_contact, summary as contact_summary
from models.knowledge import FactScope, FactValue, scope_qualifier, variant_id
from models.learning import AppliesTo, LearningAction, LearningProposal, ReviewChange
from questionnaire.assistant_knowledge import MANUAL_BANK_PREDICATE

# The learning report does not exist until the employee saves; facts point to it by this ID.
REPORT_SOURCE = "learning_report"
SAVED_TYPES = {"text", "boolean", "number", "quantity"}
NOT_LEARNED = {
    LearningAction.ONLY_THIS_QUESTIONNAIRE: "Only for this questionnaire",
    LearningAction.CONTACT_SWAP: "Another colleague chosen for this form",
    LearningAction.ATTACHMENT_REFERENCE: "Points to an attached document",
}


@dataclass(frozen=True)
class LearningItem:
    """One change as the employee will see it, with its planned Knowledge edit."""

    change_id: str
    change: ReviewChange
    proposal: LearningProposal
    outcome: str                           # "save", "known", "not_learned" or "refused"
    summary: str
    fact_id: str | None = None
    fact: dict | None = field(default=None, repr=False)
    replaces: str | None = None            # the current fact that this one replaces
    previous_value: str | None = None
    meaning: tuple[str, dict] | None = field(default=None, repr=False)   # a new meaning (ID, record)
    contact: dict | None = None            # a person's changed detail (learning/contacts.py)
    title: str = ""                        # what the employee reads as the question


def plan_items(changes: dict[str, ReviewChange], proposals: list[LearningProposal], knowledge, roles,
               *, today: date, language: str = "en") -> list[LearningItem]:
    """Check every proposal; IDs stay unique across the whole export."""
    taken = set(knowledge.facts)
    taken_meanings = set(knowledge.intents)
    planned: dict[str, str] = {}      # fact identity (base ID) -> value already planned in this export
    items = []
    for number, proposal in enumerate(proposals, start=1):
        change = changes[proposal.change_id]
        try:
            item = _plan(change, proposal, knowledge, dict(_role_map(roles)), taken, taken_meanings, planned,
                         today=today, language=language, number=number)
        except LearningRefused as refusal:
            item = LearningItem(proposal.change_id, change, proposal, "refused", str(refusal))
        # A contact table cell often has no question text of its own: name the person and detail instead.
        item = replace(item, title=change.question or contact_title(knowledge, change.fact_ids))
        if item.fact_id:
            taken.add(item.fact_id)
        if item.meaning:
            taken_meanings.add(item.meaning[0])
        items.append(item)
    return items


class LearningRefused(ValueError):
    """A proposal that cannot be saved safely; the reason is shown to the employee."""


def _plan(change, proposal, knowledge, roles, taken, taken_meanings, planned, *, today, language, number) -> LearningItem:
    if proposal.action in NOT_LEARNED:
        return LearningItem(proposal.change_id, change, proposal, "not_learned", NOT_LEARNED[proposal.action])
    holder = person_detail(knowledge, change.fact_ids)
    if holder:
        # The engine answered with a person's detail: the person changes, whatever meaning the model named.
        return _contact_item(change, proposal, knowledge, holder, today)
    meaning_id, meaning = _meaning(proposal, knowledge, taken_meanings, change.question, language)
    _same_meaning_as_engine(change, meaning, knowledge)
    if meaning["response_type"] == "text" and choice_label((proposal.value or "").strip()) in {"Yes", "No"}:
        # A Yes/No never overwrites a description: it gets its own yes/no question beside it.
        meaning_id, meaning = _yes_no_beside(meaning_id, meaning, change.question, knowledge, taken_meanings, language)
    predicate = meaning["selector"]["predicate"]
    response_type = meaning["response_type"]
    if response_type not in SAVED_TYPES:
        raise LearningRefused("This kind of answer is not learned yet. Change it on the Knowledge page.")
    if MANUAL_BANK_PREDICATE.search(predicate):
        raise LearningRefused("Bank details are never learned.")
    if predicate.startswith("certification.") and predicate.split(".")[1] in knowledge.catalog.certificates:
        raise LearningRefused("Certificates are changed on their certificate page.")
    if meaning_id not in knowledge.intents and meaning["category"] == "certifications":
        # Holder, issuer and dates live in the certificate records; a copy would go stale at renewal.
        raise LearningRefused("Certificate details are kept on the certificate pages, not as new questions.")
    if any(fact.predicate == predicate and fact.sensitivity == "restricted" for fact in knowledge.facts.values()):
        raise LearningRefused("This information is restricted and stays manual.")
    subject = _subject(meaning["selector"]["subject_role"], proposal, roles)
    scope = _scope(proposal, roles)
    unit = _unit(knowledge, predicate) if response_type == "quantity" else None
    data = typed_value(proposal.value, change.final_answer, response_type)
    value = FactValue(type=response_type, data=data, unit=unit)
    shown = format_fact_value(value, language)
    if response_type == "text" and choice_label(shown) in {"Yes", "No"}:
        raise LearningRefused("A plain Yes or No does not fit this question meaning, which needs a description.")
    if response_type == "text" and any(record.issuer and same_value(record.issuer, shown)
                                       for record in knowledge.certifications.values()):
        # "Auditor: DNV" repeats a certificate's issuer, which changes with each renewal.
        raise LearningRefused("This is a certificate's issuer. It is kept on the certificate page.")

    retired = _retired_reason(knowledge, subject, predicate, shown, language)
    if retired is not None:
        # Learning check 2026-12-01: an older reference brought back the retired tax number.
        raise LearningRefused(f'Knowledge retired "{shown}" here on purpose. {retired}'.strip())
    owner = _other_owner(knowledge, subject, predicate, shown, language)
    if owner is not None:
        # Learning check 2026-12-01: the factory's pest-control provider replaced the parent company's.
        raise LearningRefused(f'"{shown}" is already the answer of {owner} for this, so it belongs to them. '
                              f"The value of this company stays; change it on the Knowledge page if it really changed.")
    current = _current_facts(knowledge, subject, predicate, scope, today)
    if len(current) > 1:
        raise LearningRefused("Knowledge already has several current values for this. Resolve them on the Knowledge page.")
    replaces = previous = None
    if current:
        replaces, old = current[0]
        previous = format_fact_value(old.value, language)
        # A shorter way of writing what Knowledge already says is not a correction.
        if same_value(previous, shown) or _normal(shown) in _normal(previous) or _abbreviates(shown, previous):
            return LearningItem(proposal.change_id, change, proposal, "known", "Already in Knowledge")
        added = _only_added(shown, previous) if value.type == "text" else None
        if added is not None:
            # Learning check 2026-12-01: "<provider>, <country> Monatlich", "siehe https://…", a city with
            # ", Deutschland" and an address with opening hours replaced Knowledge's clean value.
            raise LearningRefused(f'Knowledge already says "{previous}"; this answer only adds "{added}", which '
                                  "belongs to this questionnaire. Change it on the Knowledge page if every answer "
                                  "should say it.")
        if value.type == "text" and _looks_german(shown) and not _looks_german(previous):
            # Learning check 2026-12-01: German references replaced English descriptions and
            # "Monthly"; every English questionnaire would then answer in German.
            raise LearningRefused("This answer is German; Knowledge keeps its English text so English questionnaires "
                                  "stay English. Change it on the Knowledge page if the English text is out of date.")
        if old.value.type != value.type:
            raise LearningRefused(f'Knowledge holds a different kind of answer here ("{previous}"); it is not replaced.')
        if old.value.type == "boolean":
            raise LearningRefused(f'This would reverse "{previous}". If that really changed, change it on the Knowledge page.')

    base = f"{subject['kind']}.{subject['id']}.{predicate}"
    qualifier = scope_qualifier(FactScope.model_validate(scope))
    base = f"{base}.{qualifier}" if qualifier else base
    # Two answers of one questionnaire may not save the same fact twice.
    if base in planned:
        if same_value(planned[base], shown):
            return LearningItem(proposal.change_id, change, proposal, "known", "Saved by another change of this questionnaire")
        raise LearningRefused("Another answer in this questionnaire gives a different value for the same thing.")
    planned[base] = shown
    fact_id = variant_id(base, taken, valid_from=today if replaces else None)
    fact = {
        "subject": subject, "predicate": predicate, "value": value.model_dump(mode="json"),
        "scope": scope, "evidence": [{"source_id": REPORT_SOURCE, "locator": f"Change {number}: {change.question[:120]}",
                                      "purpose": "supporting"}],
        "approval": {"status": "approved", "owner": _owner(knowledge, predicate),
                     "verified_on": today.isoformat(), "review_due": None},
        "sensitivity": "internal", "valid_from": today.isoformat() if replaces else None, "valid_until": None,
        "notes": f"Learned from a reviewed questionnaire: {change.question[:200]}",
    }
    summary = f'Save "{shown}" as {meaning["label"]}' + (f' (replaces "{previous}")' if replaces else "")
    new_meaning = (meaning_id, meaning) if meaning_id not in knowledge.intents else None
    return LearningItem(proposal.change_id, change, proposal, "save", summary, fact_id, fact,
                        replaces, previous, new_meaning)


def typed_value(value: str | None, answer: str, response_type: str):
    """The value to store, only if it is copied from the employee's answer."""
    if not value or not value.strip():
        raise LearningRefused("The proposal has no value.")
    value = value.strip()
    if response_type == "boolean":
        said = choice_label(value)
        answered = choice_label(answer) or choice_label(answer.split(",")[0].split()[0] if answer.split() else "")
        if said not in {"Yes", "No"} or said != answered:
            raise LearningRefused("A yes/no answer must be exactly what the employee ticked or wrote.")
        return said == "Yes"
    if response_type in {"number", "quantity"}:
        number = value.replace(",", ".")
        if not re.fullmatch(r"-?\d+(?:\.\d+)?", number) or _digits(value) not in _digits(answer):
            raise LearningRefused("The number is not the one the employee wrote.")
        return float(number) if "." in number else int(number)
    if _normal(value) not in _normal(answer):
        raise LearningRefused("The value is not copied from the employee's answer.")
    return value


def _same_meaning_as_engine(change: ReviewChange, meaning: dict, knowledge) -> None:
    """A corrected answer belongs to the meaning the engine answered from, never to a neighbour.

    Live check 2026-11-29: a changed answer was proposed under a neighbouring
    meaning ("Emergency contact availability" for a phone). Contact details are
    planned by learning/contacts.py before this check.
    """
    engine_facts = [knowledge.facts[fact_id] for fact_id in change.fact_ids if fact_id in knowledge.facts]
    if engine_facts and meaning["selector"]["predicate"] not in {fact.predicate for fact in engine_facts}:
        raise LearningRefused(f'The suggested answer came from another question in Knowledge, not from '
                              f'"{meaning["label"]}". If it changed, change it on the Knowledge page.')


def _contact_item(change, proposal, knowledge, holder, today) -> LearningItem:
    person_id, detail = holder
    try:
        contact = plan_contact(person_id, detail, change.final_answer, knowledge, today=today)
    except ContactRefused as refusal:
        raise LearningRefused(str(refusal)) from None
    if contact is None:
        return LearningItem(proposal.change_id, change, proposal, "known", "Already in Knowledge")
    return LearningItem(proposal.change_id, change, proposal, "save", contact_summary(contact),
                        previous_value=" / ".join(contact["replaces"]) or None, contact=contact)


def _meaning(proposal, knowledge, taken_meanings, question, language) -> tuple[str, dict]:
    if proposal.action == LearningAction.SAVE_FACT:
        if proposal.meaning_id is None or proposal.meaning_id not in knowledge.intents:
            raise LearningRefused("No known question meaning was given.")
        intent = knowledge.intents[proposal.meaning_id]
        if intent.selector.employee_role:
            raise LearningRefused("Contact details are changed in the employee directory.")
        return proposal.meaning_id, intent.model_dump(mode="json")
    meaning = proposal.new_meaning
    if meaning is None or meaning.response_type not in SAVED_TYPES or meaning.topic not in knowledge.catalog.topics:
        raise LearningRefused("The new question meaning is incomplete.")
    identifier = _free_meaning_id(f"{meaning.topic}.{_slug(meaning.label)}", taken_meanings)
    answer_kind = {"boolean": "status", "number": "number", "text": "text"}[meaning.response_type]
    return identifier, {
        "label": meaning.label.strip(), "category": meaning.topic, "questions": {language: [_question_text(question)]},
        "selector": {"subject_role": meaning.subject_role, "predicate": identifier},
        "response_type": meaning.response_type, "semantics": {"topic": meaning.topic, "answer_kind": answer_kind}}


def _yes_no_beside(parent_id, parent, question, knowledge, taken_meanings, language) -> tuple[str, dict]:
    """The yes/no meaning next to a description meaning, labelled with the form's own question.

    "Do you carry out mock recall drills?" answered Yes belongs beside "How often
    mock recall drills are carried out"; the description stays as it is. A yes/no
    meaning learned earlier for the same description is reused.
    """
    identifier = f"{parent_id}.yes_no"
    if identifier in knowledge.intents:
        return identifier, knowledge.intents[identifier].model_dump(mode="json")
    identifier = _free_meaning_id(identifier, taken_meanings)
    label = _question_text(question)
    topic = parent.get("semantics", {}).get("topic") or parent["category"]
    return identifier, {
        "label": label, "category": parent["category"], "questions": {language: [label]},
        "selector": {"subject_role": parent["selector"]["subject_role"], "predicate": identifier},
        "response_type": "boolean", "semantics": {"topic": topic, "answer_kind": "status"},
        "description": f'Yes/No beside "{parent["label"]}".'}


def _question_text(question: str) -> str:
    """The question of a row such as "Yes No | Are trucks inspected?", without its box captions."""
    parts = [part.strip() for part in question.split("|") if part.strip()]
    asked = [part for part in parts if "?" in part] or parts or [question]
    return max(asked, key=len)[:200]


def _subject(subject_role, proposal, roles) -> dict:
    if subject_role == "product" and proposal.product_id:
        return {"kind": "product", "id": proposal.product_id}
    if subject_role == "signer" or subject_role not in roles:
        raise LearningRefused(f"This questionnaire's setup has no {subject_role.replace('_', ' ')}.")
    kind, identifier = roles[subject_role]
    return {"kind": kind, "id": identifier}


def _scope(proposal, roles) -> dict:
    scope = {name: [] for name in FactScope.model_fields}
    if proposal.applies_to == AppliesTo.PRODUCT:
        product = proposal.product_id or (roles["product"][1] if "product" in roles else None)
        if product is None:
            raise LearningRefused("No product was chosen for this questionnaire.")
        scope["products"] = [product]
    elif proposal.applies_to == AppliesTo.CUSTOMER:
        if "customer" not in roles:
            raise LearningRefused("This questionnaire has no recorded customer.")
        scope["customers"] = [roles["customer"][1]]
    return scope


def _current_facts(knowledge, subject, predicate, scope, today):
    wanted = FactScope.model_validate(scope)
    return [(identifier, fact) for identifier, fact in knowledge.facts.items()
            if fact.subject.kind == subject["kind"] and fact.subject.id == subject["id"]
            and fact.predicate == predicate and fact.scope == wanted and fact.approval.status != "retired"
            and (fact.valid_from is None or fact.valid_from <= today)
            and (fact.valid_until is None or fact.valid_until >= today)]


def _owner(knowledge, predicate) -> str:
    """The team that owns this kind of fact today, else the team of its topic, else quality."""
    topic = predicate.split(".")[0]
    same_predicate = Counter(fact.approval.owner for fact in knowledge.facts.values() if fact.predicate == predicate)
    same_topic = Counter(fact.approval.owner for fact in knowledge.facts.values()
                         if fact.predicate.split(".")[0] == topic)
    for owners in (same_predicate, same_topic):
        if owners:
            return owners.most_common(1)[0][0]
    return "quality"


def _role_map(roles):
    return {role: (kind, identifier) for role, kind, identifier in roles}


def _unit(knowledge, predicate) -> str:
    """A learned quantity uses the unit Knowledge already uses for it ("employees")."""
    units = Counter(fact.value.unit for fact in knowledge.facts.values()
                    if fact.predicate == predicate and fact.value.unit)
    if not units:
        raise LearningRefused("Knowledge has no unit for this number yet. Add it on the Knowledge page.")
    return units.most_common(1)[0][0]


def _free_meaning_id(base, taken) -> str:
    identifier, number = base, 2
    while identifier in taken:
        identifier, number = f"{base}_{number}", number + 1
    return identifier


def _slug(text: str) -> str:
    # Cut first, then strip: a cut can end on "_", which Knowledge IDs never do (live check 2026-11-29).
    return re.sub(r"[^a-z0-9]+", "_", text.casefold())[:60].strip("_") or "answer"


_GERMAN_WORDS = {"der", "die", "das", "und", "ist", "mit", "wir", "unsere", "unser", "von", "für", "sind", "wird",
                 "werden", "eine", "ein", "nicht", "auch", "bei", "durch", "jeweils", "oder", "zu", "im", "den"}


def _looks_german(text: str) -> bool:
    """Umlauts or ß, or at least two common German words."""
    words = re.findall(r"\w+", text.casefold())
    return bool(re.search(r"[äöüß]", text.casefold())) or sum(word in _GERMAN_WORDS for word in words) >= 2


def _abbreviates(new: str, old: str) -> bool:
    """"Musterstadt a. Mustersee" abbreviates "Musterstadt am Mustersee": every word starts the old one."""
    new_words, old_words = re.findall(r"\w+", new.casefold()), re.findall(r"\w+", old.casefold())
    return (len(new_words) == len(old_words) > 1 and new_words != old_words
            and all(old_word.startswith(new_word) for new_word, old_word in zip(new_words, old_words)))


KEPT_SHARE = 0.8      # an answer keeping at least this share of Knowledge's words only adds to it


def _only_added(new: str, old: str) -> str | None:
    """The words an answer adds when it keeps (nearly) all of Knowledge's words, else None.

    A word counts as kept when the answer has it or a shortening of it ("a." for
    "am"). The added words usually answer another part of the question (how often,
    opening hours, "see"), so they are not a new value for every questionnaire.
    """
    new_words, old_words = re.findall(r"\w+", new.casefold()), re.findall(r"\w+", old.casefold())
    unused = list(new_words)
    missing = []
    for old_word in old_words:                      # the same word first ...
        if old_word in unused:
            unused.remove(old_word)
        else:
            missing.append(old_word)
    kept = len(old_words) - len(missing)
    for old_word in missing:                        # ... then a shortening of it
        short = next((word for word in unused if old_word.startswith(word) and not word.isdigit()), None)
        if short is not None:
            unused.remove(short)
            kept += 1
    if not old_words or not unused or kept < KEPT_SHARE * len(old_words):
        return None
    shown = []
    for word in re.findall(r"\w+", new):            # the added words as the employee wrote them
        if word.casefold() in unused:
            unused.remove(word.casefold())
            shown.append(word)
    return " ".join(shown)


def _other_owner(knowledge, subject: dict, predicate: str, shown: str, language: str) -> str | None:
    """The name of another company, site or product whose approved answer to this is this value."""
    for fact in knowledge.facts.values():
        if (fact.predicate == predicate and fact.approval.status == "approved"
                and (fact.subject.kind, fact.subject.id) != (subject["kind"], subject["id"])
                and same_value(format_fact_value(fact.value, language), shown)
                and fact.value.type == "text" and len(shown) > 3):
            collection = {"entity": "entities", "site": "sites", "product": "products"}.get(fact.subject.kind)
            item = getattr(knowledge.catalog, collection, {}).get(fact.subject.id) if collection else None
            return getattr(item, "name", fact.subject.id)
    return None


def _retired_reason(knowledge, subject: dict, predicate: str, shown: str, language: str) -> str | None:
    """The note of a retired fact with this same value for this subject, or None."""
    for fact in knowledge.facts.values():
        if (fact.approval.status == "retired" and fact.predicate == predicate
                and fact.subject.kind == subject["kind"] and fact.subject.id == subject["id"]
                and same_value(format_fact_value(fact.value, language), shown)):
            return (fact.notes or "").split(". ")[0][:160]
    return None


def _normal(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)
