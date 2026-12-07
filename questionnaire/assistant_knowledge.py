"""Authorized model context from the canonical company knowledge.

The developer permits the configured model to read company values, contacts,
procedures, certificate information and existing questionnaire answers. This
snapshot is temporary application data, never a public artifact or another store.
Reading a record does not make it an eligible answer for the selected run.
"""

from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import re
from typing import Any

from knowledge.base import (
    _candidate_fact_ids, _unusable_source_ids, compile_knowledge, format_fact_value,
)
from knowledge.base import further_holder_number
from knowledge.employees import further_holders, selected_assignments
from models.knowledge import KnowledgeBase, KnowledgeCandidate, RuntimeContext


# The Knowledge view may be larger than one request: a form whose whole request
# does not fit is read in sections, and each part receives only the Knowledge of
# its topics (questionnaire/sections.py). The ceiling therefore follows the
# model's window instead of a fixed number: 1.5 windows of characters (about
# 1.26 million characters for Qwen's 262,144 tokens). A fixed value set here
# (tests do) overrides it. Every request is still measured before it is sent.
KNOWLEDGE_WINDOW_SHARE = 1.5
MAX_KNOWLEDGE_CONTEXT_CHARS: int | None = None


def knowledge_context_limit(context_tokens: int | None = None) -> int:
    """Largest Knowledge view in characters for this run's model (default: the configured one)."""
    if MAX_KNOWLEDGE_CONTEXT_CHARS is not None:
        return MAX_KNOWLEDGE_CONTEXT_CHARS
    from questionnaire.request_budget import CHARS_PER_TOKEN
    if context_tokens is None:
        from questionnaire.model_client import model_settings
        context_tokens = model_settings().context_tokens
    return int(context_tokens * CHARS_PER_TOKEN * KNOWLEDGE_WINDOW_SHARE)
MANUAL_BANK_PREDICATE = re.compile(r"(?:^|[._-])(?:bank|banking|iban|bic|swift)(?:$|[._-])")


@dataclass(frozen=True)
class AssistantKnowledge:
    canonical: KnowledgeBase = field(repr=False)
    context: dict[str, Any] = field(repr=False)
    candidates: tuple[KnowledgeCandidate, ...] = field(repr=False)
    knowledge_revision: str
    # True when derived first/last names did not fit the Knowledge budget (see below).
    omitted_name_parts: bool = False

    @property
    def candidate_ids(self) -> frozenset[str]:
        return frozenset(candidate.id for candidate in self.candidates)

    @property
    def certificates(self):
        return self.canonical.catalog.certificates

    def request_context(self) -> dict[str, Any]:
        """Return the canonical JSON view for local callers and diagnostics.

        Model transport uses the verified handbook from this same snapshot.
        """
        return {**self.context, "knowledge_base": self.canonical.model_dump(
            mode="json", by_alias=True, exclude_defaults=True)}

    def with_document_conditions(self, conditions):
        return replace(self, context={**self.context, "document_conditions": dict(conditions)})


def _model_context(knowledge, context, candidates):
    """Put every current answer and qualification in a readable initial view.

    This is a per-request projection, not another knowledge store or a lexical
    shortlist. Each model step supplies the complete canonical reading view
    alongside these answers. Encoding belongs to the request boundary.
    """
    answers = []
    fact_context = {}
    for candidate in candidates:
        fact_ids = candidate.component_fact_ids or [candidate.fact_id]
        facts = {identifier: knowledge.facts[identifier] for identifier in fact_ids if identifier in knowledge.facts}
        intent = knowledge.intents.get(candidate.intent_id)
        answer: dict[str, Any] = {"id": candidate.id, "label": candidate.label, "value": candidate.value,
                  "response_type": candidate.response_type, "fact_ids": fact_ids,
                  "source_ids": list(dict.fromkeys(evidence.source_id for fact in facts.values() for evidence in fact.evidence))}
        if intent is not None:
            answer["meaning"] = {"role": intent.selector.subject_role, "predicate": intent.selector.predicate}
            if intent.semantics is not None:
                answer["meaning"].update(intent.semantics.model_dump(mode="json"))
            if intent.description:
                answer["meaning"]["description"] = intent.description
            if intent.selector.employee_role:
                answer["meaning"]["employee_role"] = intent.selector.employee_role
        elif facts:
            # Compound values retain every component's meaning, not just the
            # first name/address field. Exact subjects and scope are below.
            answer["meaning"] = {"predicates": list(dict.fromkeys(fact.predicate for fact in facts.values()))}
        for identifier, fact in facts.items():
            if identifier in fact_context:
                continue
            details = {"subject": fact.subject.model_dump(mode="json"), "predicate": fact.predicate}
            scope = fact.scope.model_dump(exclude_defaults=True)
            if scope:
                details["scope"] = scope
            if fact.notes:
                details["notes"] = fact.notes
            for name, value in (("valid_from", fact.valid_from), ("valid_until", fact.valid_until),
                                ("review_due", fact.update_due())):
                if value is not None:
                    details[name] = value.isoformat()
            fact_context[identifier] = details
        if candidate.certificate is not None:
            answer["certificate"] = candidate.certificate.model_dump(mode="json")
        if candidate.group_coverage:
            answer["coverage"] = ("Held by one of the company's own production entities or factories for the "
                                  "selected product. It answers certificate questions about the supplier, "
                                  "the company or the manufacturer of that product.")
        if candidate.product_id:
            answer["product"] = candidate.product_id
        if candidate.name_part:
            # A name part repeats its full name's facts and sources: send only what tells it apart.
            meaning = {key: value for key, value in (answer.get("meaning") or {}).items()
                       if key in {"topic", "employee_role"}}
            answer = {"id": candidate.id, "label": candidate.label, "value": candidate.value,
                      "response_type": candidate.response_type, "name_part": candidate.name_part, "fact_ids": fact_ids, **({"meaning": meaning} if meaning else {})}
        answers.append(answer)
    return {
        "run_context": context.model_dump(mode="json"),
        "reference_names": {kind: {identifier: {
            "name": item.name,
            **({"description": item.description} if item.description else {}),
        } for identifier, item in getattr(knowledge.catalog, collection).items()}
            for kind, collection in (("entity", "entities"), ("site", "sites"), ("product", "products"),
                                     ("customer", "customers"), ("market", "markets"), ("person", "people"))},
        "current_contacts": _current_contacts(knowledge, context, candidates),
        "topic_vocabulary": {identifier: {"label": topic.label, "aliases": topic.aliases}
            for identifier, topic in knowledge.catalog.topics.items()},
        "eligible_answers": answers,
        "fact_context": fact_context,
        "certificate_vocabulary": {identifier: {"name": certificate.display_name,
            "aliases": certificate.aliases, "kind": certificate.kind}
            for identifier, certificate in knowledge.catalog.certificates.items()},
    }


def _current_contacts(knowledge, context, candidates):
    """Bind current responsibilities to people and the offered answer IDs only.

    Shared names or numbers never establish identity here. The existing dated
    directory resolver supplies each selected assignment and eligible attributes.
    """
    contacts = {}
    holders = [(role, 1, assignment) for role, assignment in selected_assignments(knowledge, context).items()]
    # Several people may hold one responsibility (2026-11-29): the second holder is the contact
    # "emergency#2" with its own answers ("contact.emergency.name.2"), so a form with two crisis
    # rows can name both, and every check compares a row with that person's own details.
    holders += [(role, number, assignment) for role, further in further_holders(knowledge, context).items()
                for number, assignment in enumerate(further, start=2)]
    for role, number, assignment in holders:
        answer_ids = []
        for candidate in candidates:
            intent = knowledge.intents.get(candidate.intent_id)
            if further_holder_number(candidate.id) != number:
                continue
            if ((intent and intent.selector.employee_role == role)
                    or (candidate.component_fact_ids and candidate.id == f"contact.{role}.block")):
                answer_ids.append(candidate.id)
        if not answer_ids:
            continue
        name = knowledge.catalog.employee_roles[role].name
        contacts[role if number == 1 else f"{role}#{number}"] = {
            "responsibility": name if number == 1 else f"{name} ({number}. contact)",
            "person_id": assignment["person_id"],
            "person_name": knowledge.catalog.people[assignment["person_id"]].name,
            "assignment_id": assignment["id"],
            "detail_fact_ids": assignment["fact_ids"],
            "answer_ids": answer_ids,
            "valid_from": assignment["valid_from"], "valid_until": assignment["valid_until"],
        }
    return contacts


def _unused_fact_candidates(knowledge, context):
    """Expose unambiguous facts that have no intent, using the existing gates.

    Existing intent/employee resolution keeps its policy. Other facts must belong
    to an explicitly selected subject; product inheritance is not inferred here.
    A tie stays unavailable even when the two stored display values happen to match.
    """
    covered = {(context.roles[intent.selector.subject_role].kind,
                context.roles[intent.selector.subject_role].id, intent.selector.predicate)
               for intent in knowledge.intents.values()
               if intent.selector.subject_role in context.roles}
    unusable = _unusable_source_ids(knowledge, context.as_of)
    seen = set()
    for role, subject in context.roles.items():
        if subject.kind == "person":
            # The normal resolver already supplies selected current contacts/signers.
            continue
        predicates = {fact.predicate for fact in knowledge.facts.values() if fact.subject == subject}
        for predicate in sorted(predicates):
            if (subject.kind, subject.id, predicate) in covered:
                continue
            facts = _candidate_fact_ids(knowledge, context, role, predicate, False, unusable)
            if not facts:
                continue
            best_rank = max((rank, fact.scope.specificity()) for _, fact, rank in facts)
            best = [(identifier, fact) for identifier, fact, rank in facts
                    if (rank, fact.scope.specificity()) == best_rank]
            if len(best) != 1:
                continue
            identifier, fact = best[0]
            if identifier in seen or fact.value.type == "object":
                continue
            seen.add(identifier)
            yield KnowledgeCandidate(
                id=f"facts.{identifier}", intent_id=f"facts.{identifier}",
                label=f"{role}: {predicate}", category="company_fact", questions={},
                response_type=fact.value.type, fact_id=identifier,
                value=format_fact_value(fact.value, context.language),
            )


NAME_PREDICATE = re.compile(r"^(?:contact\.[\w.]+|person)\.name$")
NAME_WORD = re.compile(r"[^\W\d_][\w'’-]*")


def name_part_candidates(candidates, facts):
    """First and last name answers derived from one approved person-name fact.

    Contact grids ask "Vorname | Nachname" while Knowledge stores the whole
    name. Only a name of exactly two plain words after its salutation
    ("Ms. Erika Mustermann") is split: the first word is the first name, the
    second the last name. Anything longer or unusual ("Maria de la Cruz",
    "Mustermann, Erika") is not split, because the split would be a guess.
    The parts keep the same fact and evidence as the whole name.
    """
    from questionnaire.semantics import SALUTATION
    derived = []
    for candidate in candidates:
        fact_ids = candidate.component_fact_ids or [candidate.fact_id]
        if candidate.name_part is not None or len(fact_ids) != 1 or fact_ids[0] not in facts:
            continue
        if not NAME_PREDICATE.match(facts[fact_ids[0]].predicate):
            continue
        words = [word for word in candidate.value.split() if not SALUTATION.match(word)]
        if len(words) != 2 or not all(NAME_WORD.fullmatch(word) for word in words):
            continue
        for part, value in (("first", words[0]), ("last", words[1])):
            derived.append(candidate.model_copy(update={
                "id": f"{candidate.id}.{part}_name", "label": f"{candidate.label} ({part} name only)",
                "value": value, "name_part": part}))
    return derived


def prepare_assistant_knowledge(
        knowledge: KnowledgeBase, context: RuntimeContext,
        *, include_unused_facts: bool = False, context_tokens: int | None = None,
        product_contexts: tuple[RuntimeContext, ...] = (),
) -> AssistantKnowledge:
    """Expose complete validated knowledge and every eligible answer value.

    No lexical shortlist or confidentiality-based reading filter is applied.
    Approval, expiry, evidence and scope still determine which records can be
    selected for automatic filling. The model can read unavailable records to
    understand why they are not current answers. File contents are not opened.
    """
    snapshot = knowledge.model_copy(deep=True)
    document = snapshot.model_dump(mode="json", by_alias=True)
    canonical = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    def eligible(run_context):
        found = compile_knowledge(snapshot, run_context)
        if include_unused_facts:
            found.extend(_unused_fact_candidates(snapshot, run_context))
        return found

    candidates = eligible(context)
    if product_contexts:
        candidates = merge_product_candidates(snapshot, [(context, candidates), *(
            (other, eligible(other)) for other in product_contexts)])
    # Bank details remain manual even when their question uses an indirect label.
    # Their actual records are still readable in the complete authorized context.
    candidates = [candidate for candidate in candidates if not any(
        identifier in snapshot.facts and MANUAL_BANK_PREDICATE.search(snapshot.facts[identifier].predicate)
        for identifier in (candidate.component_fact_ids or [candidate.fact_id])
    )]
    # Measure the Knowledge part that is actually sent: the eligible answers and
    # their fact details, not the whole stored file. The complete file grows with
    # every extracted questionnaire, but only scoped, eligible records reach the
    # model. Nothing is ever truncated: a context over the budget stops the run.
    # Name parts are derived conveniences, not records: when they do not fit,
    # the run goes on without them and split name fields wait for review.
    name_parts = name_part_candidates(candidates, snapshot.facts)
    model_context = _model_context(snapshot, context, candidates + name_parts)
    omitted_name_parts = False
    limit = knowledge_context_limit(context_tokens)
    if name_parts and _size(model_context) > limit:
        model_context, omitted_name_parts = _model_context(snapshot, context, candidates), True
    else:
        candidates = candidates + name_parts
    if product_contexts:
        # The model must know which products this questionnaire covers.
        products = [reference.id for reference in (run.roles.get("product") for run in (context, *product_contexts))
                    if reference is not None]
        model_context["run_context"] = {**model_context["run_context"], "products": products}
    if _size(model_context) > limit:
        raise ValueError("Knowledge context exceeds the model input budget; no records were truncated.")
    return AssistantKnowledge(
        canonical=snapshot,
        context=model_context,
        candidates=tuple(candidates),
        knowledge_revision=sha256(canonical.encode("utf-8")).hexdigest(),
        omitted_name_parts=omitted_name_parts,
    )


def merge_product_candidates(knowledge, compiled):
    """One answer list for a questionnaire about several products.

    An answer that is the same for every product (company, contacts, group-wide
    certificates) stays one answer. One that differs (allergens, shelf life,
    manufacturer) becomes one variant per product, with the product in its ID
    and label, so the model picks the variant for the product a question is about.
    """
    def product_of(run_context):
        reference = run_context.roles.get("product")
        return reference.id if reference is not None else None

    def signature(candidate):
        return (candidate.value, tuple(candidate.component_fact_ids or [candidate.fact_id]), candidate.response_type)

    by_id = {}
    for run_context, found in compiled:
        for candidate in found:
            by_id.setdefault(candidate.id, []).append((product_of(run_context), candidate))
    merged = []
    for identifier, versions in by_id.items():
        if len(versions) == len(compiled) and len({signature(item) for _, item in versions}) == 1:
            merged.append(versions[0][1])
            continue
        for product, candidate in versions:
            name = knowledge.catalog.products[product].name if product in knowledge.catalog.products else product
            merged.append(candidate.model_copy(update={
                "id": f"{identifier}@{product}", "label": f"{name} · {candidate.label}", "product_id": product}))
    return merged


def _size(model_context):
    return len(json.dumps(model_context, ensure_ascii=False, separators=(",", ":")))
