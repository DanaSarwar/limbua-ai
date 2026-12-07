"""Load, validate, scope, and render the company's questionnaire knowledge.

The model chooses an intent. This module then resolves that intent against an
explicit document context and returns the exact approved fact value. Product,
entity, site, validity, privacy, and approval decisions are therefore enforced by
Python rather than delegated to the language model.
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Mapping

from pydantic import ValidationError

from knowledge.composition import compose_knowledge_candidates
from knowledge.locations import knowledge_path as configured_knowledge_path
from models.knowledge import (
    FactDefinition,
    FactScope,
    FactValue,
    IntentSemantics,
    KnowledgeBase,
    KnowledgeCandidate,
    RoleReference,
    ResolvedCertificate,
    RuntimeContext,
)

def _reject_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Reject duplicate JSON keys instead of silently keeping the last value."""
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Knowledge file contains duplicate JSON key: {key}")
        result[key] = value
    return result


def load_knowledge_base(path: str | Path | None = None) -> KnowledgeBase:
    """Load and fully validate the canonical JSON knowledge base (by default the configured company's)."""
    knowledge_path = Path(path) if path is not None else configured_knowledge_path()

    # Every normal reader must resolve an interrupted maintenance transaction
    # before using its values. A lazy import keeps resolution independent of
    # the maintenance UI and avoids a module-initialization cycle.
    if (knowledge_path.parent / "history").exists():
        from knowledge.maintenance import KnowledgeMaintenance
        return KnowledgeMaintenance(knowledge_path, root=knowledge_path.parent.parent).load()

    try:
        raw_knowledge = json.loads(
            knowledge_path.read_text(encoding="utf-8"),
            object_pairs_hook=_reject_duplicate_keys,
        )
    except FileNotFoundError:
        raise FileNotFoundError(f"Knowledge file not found: {knowledge_path}") from None
    except json.JSONDecodeError as error:
        raise ValueError(
            f"Knowledge file contains invalid JSON at line {error.lineno}."
        ) from error

    try:
        return KnowledgeBase.model_validate(raw_knowledge)
    except ValidationError as error:
        raise ValueError(f"Knowledge file failed validation: {error}") from error


def _catalog_for_kind(knowledge: KnowledgeBase, kind: str) -> Mapping[str, object]:
    """Return the catalog dictionary corresponding to a role-reference kind."""
    catalogs: dict[str, Mapping[str, object]] = {
        "entity": knowledge.catalog.entities,
        "site": knowledge.catalog.sites,
        "product": knowledge.catalog.products,
        "customer": knowledge.catalog.customers,
        "market": knowledge.catalog.markets,
        "person": knowledge.catalog.people,
    }
    return catalogs[kind]


def default_profile_id(knowledge: KnowledgeBase) -> str:
    """The setup used when nobody chose one, as Knowledge names it (contract 2.2.0)."""
    if knowledge.metadata.default_profile is None:
        raise ValueError("Knowledge names no default setup profile (metadata.default_profile). "
                         "Choose a profile explicitly, or migrate Knowledge to contract 2.2.")
    return knowledge.metadata.default_profile


def resolve_context(
        knowledge: KnowledgeBase,
        profile_id: str | None,
        role_overrides: Mapping[str, RoleReference | None] | None = None,
        language: str | None = None,
        as_of: date | None = None,
        completion_date: date | None = None,
        contact_selections: Mapping[str, str] | None = None,
) -> RuntimeContext:
    """Resolve a reusable profile plus safe command-line/UI overrides.

    Selecting a product may supply its declared default manufacturer and site,
    but an explicit profile or user override always wins. No product is guessed
    from a question such as ``shelf life`` or ``botanical name``.
    """
    profile_id = profile_id or default_profile_id(knowledge)
    try:
        profile = knowledge.profiles[profile_id]
    except KeyError:
        available = ", ".join(sorted(knowledge.profiles))
        raise ValueError(
            f"Unknown knowledge profile '{profile_id}'. Available profiles: {available}"
        ) from None

    roles = dict(profile.roles)

    for role, reference in (role_overrides or {}).items():
        if reference is None:
            roles.pop(role, None)
        else:
            roles[role] = reference

    product_reference = roles.get("product")
    if product_reference is not None:
        if product_reference.kind != "product":
            raise ValueError("The product role must reference a product.")
        product = knowledge.catalog.products.get(product_reference.id)
        if product is None:
            raise ValueError(f"Unknown product ID: {product_reference.id}")

        if product.default_manufacturer and "manufacturer" not in roles:
            roles["manufacturer"] = RoleReference(
                kind="entity",
                id=product.default_manufacturer,
            )
        if product.default_site and "production_site" not in roles:
            roles["production_site"] = RoleReference(
                kind="site",
                id=product.default_site,
            )

        manufacturer = roles.get("manufacturer")
        if product.approved_manufacturers and (
                manufacturer is None
                or manufacturer.kind != "entity"
                or manufacturer.id not in product.approved_manufacturers
        ):
            allowed = ", ".join(product.approved_manufacturers)
            raise ValueError(
                f"Product '{product_reference.id}' requires an approved "
                f"manufacturer context: {allowed}"
            )

        production_site = roles.get("production_site")
        if product.approved_sites and (
                production_site is None
                or production_site.kind != "site"
                or production_site.id not in product.approved_sites
        ):
            allowed = ", ".join(product.approved_sites)
            raise ValueError(
                f"Product '{product_reference.id}' requires an approved "
                f"production-site context: {allowed}"
            )

    for role, reference in roles.items():
        if reference.id not in _catalog_for_kind(knowledge, reference.kind):
            raise ValueError(
                f"Context role '{role}' references unknown {reference.kind} ID: "
                f"{reference.id}"
            )

    signer = roles.get("signer")
    if signer is not None:
        if signer.kind != "person":
            raise ValueError("The signer role must reference a person.")
        if not knowledge.catalog.people[signer.id].active:
            raise ValueError(f"Signer '{signer.id}' is not active.")

    context = RuntimeContext(
        roles=roles,
        language=language or profile.language or knowledge.metadata.default_language,
        as_of=as_of or date.today(),
        completion_date=completion_date or date.today(),
        contact_selections=dict(contact_selections or {}),
    )
    if knowledge.catalog.employee_roles:
        from knowledge.employees import selected_assignments
        selected_assignments(knowledge, context)
    elif contact_selections:
        raise ValueError("This knowledge has no employee responsibility directory.")
    return context


def product_lineage(knowledge: KnowledgeBase, product_id: str) -> list[str]:
    """Return a product followed by its parent families, most specific first."""
    lineage: list[str] = []
    current_id: str | None = product_id

    while current_id is not None:
        lineage.append(current_id)
        current_id = knowledge.catalog.products[current_id].parent_id

    return lineage


def _role_ids_by_kind(context: RuntimeContext, kind: str) -> set[str]:
    return {
        reference.id
        for reference in context.roles.values()
        if reference.kind == kind
    }


def _scope_matches(
        knowledge: KnowledgeBase,
        scope: FactScope,
        context: RuntimeContext,
) -> bool:
    """Return whether every populated scope dimension matches the context."""
    role_mapping = {
        "respondents": context.roles.get("respondent"),
        "manufacturers": context.roles.get("manufacturer"),
        "customers": context.roles.get("customer"),
        "markets": context.roles.get("market"),
    }

    for dimension, reference in role_mapping.items():
        allowed_ids = getattr(scope, dimension)
        if allowed_ids and (reference is None or reference.id not in allowed_ids):
            return False

    if scope.sites and not (_role_ids_by_kind(context, "site") & set(scope.sites)):
        return False

    if scope.products:
        product_reference = context.roles.get("product")
        if product_reference is None or product_reference.kind != "product":
            return False
        selected_products = set(product_lineage(knowledge, product_reference.id))
        if not selected_products.intersection(scope.products):
            return False

    return True


def _fact_is_usable(fact: FactDefinition, context: RuntimeContext) -> bool:
    """Apply approval, privacy, date, and review gates to one fact."""
    if fact.approval.status != "approved":
        return False
    if fact.sensitivity == "restricted":
        return False
    if fact.valid_from and context.as_of < fact.valid_from:
        return False
    if fact.valid_until and context.as_of > fact.valid_until:
        return False
    # Only certificate claims expire by an update date; ordinary facts stay until changed.
    update_due = fact.update_due()
    if update_due and context.as_of > update_due:
        return False
    return True


def _unusable_source_ids(knowledge: KnowledgeBase, as_of: date) -> set[str]:
    """Exclude restricted, future, expired, and replaced supporting sources.

    Replacement takes effect on the new source's issue date, or capture date
    when no issue date is known. An undated replacement blocks the predecessor
    conservatively. Later expiry of a replacement never revives the old source.
    """
    unusable = superseded_source_ids(knowledge, as_of)
    for source_id, source in knowledge.sources.items():
        if (
                source.confidentiality == "restricted"
                or (source.issued_on is not None and as_of < source.issued_on)
                or (source.valid_until is not None and as_of > source.valid_until)
        ):
            unusable.add(source_id)
    return unusable


def superseded_source_ids(knowledge: KnowledgeBase, as_of: date) -> set[str]:
    """Sources that a newer source already replaces on ``as_of``."""
    superseded: set[str] = set()
    for source in knowledge.sources.values():
        replacement_date = source.issued_on or source.captured_on
        if replacement_date is None or replacement_date <= as_of:
            superseded.update(source.supersedes)
    return superseded


def _fact_evidence_is_usable(
        knowledge: KnowledgeBase,
        fact: FactDefinition,
        unusable_source_ids: set[str],
) -> bool:
    """Require every supporting reference; history cannot justify an answer.

    Restriction applies even to historical references. A public-looking fact
    must not bypass the confidentiality of the evidence from which it came.
    """
    has_support = False
    for evidence in fact.evidence:
        source = knowledge.sources[evidence.source_id]
        if source.confidentiality == "restricted":
            return False
        if evidence.purpose == "supporting":
            has_support = True
            if evidence.source_id in unusable_source_ids:
                return False
    return has_support


def format_fact_value(value: FactValue, language: str = "en") -> str:
    """Render a typed fact without allowing the model to rewrite it."""
    if language in value.display:
        return value.display[language]
    if "en" in value.display:
        return value.display["en"]

    if value.type == "boolean":
        if language == "de":
            return "Ja" if value.data else "Nein"
        return "Yes" if value.data else "No"
    if value.type == "list":
        return ", ".join(str(item) for item in value.data)
    if value.type == "quantity":
        return f"{value.data} {value.unit}"
    if value.type == "object":
        return json.dumps(value.data, ensure_ascii=False, sort_keys=True)
    return str(value.data)


def transform_fact_value(value: FactValue, transform: str) -> FactValue:
    """Apply an intent-level semantic transform before deterministic rendering.

    A stored fact such as ``gmo_free=true`` must answer ``Contains GMO?`` with
    ``No``. Keeping this polarity conversion declarative prevents the matcher or
    filler from reasoning about approved answer values.
    """
    if transform == "identity":
        return value
    if transform == "invert_boolean":
        if value.type != "boolean":
            raise ValueError("invert_boolean can only be applied to boolean facts.")
        return value.model_copy(update={"data": not value.data, "display": {}})
    raise ValueError(f"Unsupported value transform: {transform}")


def _group_production_sites(knowledge: KnowledgeBase) -> dict[str, str | None]:
    """The company's own production sites and the entity operating each one."""
    return {
        site_id: site.operated_by
        for site_id, site in knowledge.catalog.sites.items()
        if not site.external and site.site_type.startswith("production")
    }


def _uses_group_certificate_coverage(knowledge: KnowledgeBase, context: RuntimeContext) -> bool:
    """True when certificates should be resolved for the product, not one factory.

    The browser names a general producer location rather than a specific
    factory. Customers then ask about the product: the company's references answer
    a certificate as held when any of its own factories holds it for the
    selected product (developer decision 2026-11-19, to be confirmed by the company).
    Without a selected product nothing is widened.
    """
    site = context.roles.get("production_site")
    product = context.roles.get("product")
    if site is None or site.kind != "site" or product is None or product.kind != "product":
        return False
    catalog_site = knowledge.catalog.sites.get(site.id)
    return catalog_site is not None and catalog_site.site_type == "general_location"


def _group_certificate_scope_matches(knowledge: KnowledgeBase, scope: FactScope,
                                     context: RuntimeContext) -> bool:
    """A certificate fact counts for the group when it names the selected product
    and only the company's own production sites."""
    if not scope.products:
        return False   # a certificate without product scope cannot prove product coverage
    if not set(scope.sites) <= set(_group_production_sites(knowledge)):
        return False
    return _scope_matches(knowledge, scope.model_copy(update={"sites": []}), context)


def _candidate_fact_ids(
        knowledge: KnowledgeBase,
        context: RuntimeContext,
        subject_role: str,
        predicate: str,
        inherit_product_facts: bool,
        unusable_source_ids: set[str],
        group_coverage: bool = False,
) -> list[tuple[str, FactDefinition, int]]:
    """Return eligible facts and their subject-specificity rank.

    ``group_coverage`` adds, for a certificate question about the manufacturer
    or production site, the product-scoped facts of every own production entity
    and site; see ``_uses_group_certificate_coverage``. Facts that match the
    normal way still count. All candidates then rank equally.
    """
    subject = context.roles.get(subject_role)
    if subject is None:
        return []

    subject_ids = [subject.id]
    if subject.kind == "product" and inherit_product_facts:
        subject_ids = product_lineage(knowledge, subject.id)

    subject_rank = {
        subject_id: len(subject_ids) - index
        for index, subject_id in enumerate(subject_ids)
    }
    group_holders = set()
    if group_coverage:
        sites = _group_production_sites(knowledge)
        group_holders = set(sites) if subject.kind == "site" else {subject.id, *filter(None, sites.values())}

    def matches(fact: FactDefinition) -> bool:
        if fact.subject.id in subject_rank and _scope_matches(knowledge, fact.scope, context):
            return True
        return (fact.subject.id in group_holders
                and _group_certificate_scope_matches(knowledge, fact.scope, context))
    candidates: list[tuple[str, FactDefinition, int]] = []

    for fact_id, fact in knowledge.facts.items():
        if fact.predicate != predicate:
            continue
        if fact.subject.kind != subject.kind:
            continue
        if fact.subject.id not in subject_rank and fact.subject.id not in group_holders:
            continue
        if not _fact_is_usable(fact, context):
            continue
        if not _fact_evidence_is_usable(knowledge, fact, unusable_source_ids):
            continue
        if not matches(fact):
            continue
        candidates.append((fact_id, fact, 1 if group_coverage else subject_rank[fact.subject.id]))

    return candidates


FURTHER_HOLDER_SUFFIX = re.compile(r"\.(\d+)(?=\.|$)")      # ".2" in "contact.emergency.name.2.first_name"


def further_holder_number(candidate_id: str) -> int:
    """2 for "contact.emergency.name.2" (and its ".first_name"), 1 for the first holder's "contact.emergency.name"."""
    match = FURTHER_HOLDER_SUFFIX.search(candidate_id) if candidate_id.startswith("contact.") else None
    return int(match.group(1)) if match else 1


def _further_holder_candidates(knowledge: KnowledgeBase, context: RuntimeContext,
                               resolved: list[KnowledgeCandidate]) -> list[KnowledgeCandidate]:
    """The same contact answers for the second, third ... holder of a responsibility.

    A form may list two crisis contacts in two rows (developer, 2026-11-29). Each further
    holder's answer copies the first holder's meaning and checks, with that person's own
    fact: "contact.emergency.name.2" is Erika when Max is filled first.
    """
    from knowledge.employees import further_holders
    further = further_holders(knowledge, context) if knowledge.catalog.employee_roles else {}
    extra = []
    for candidate in resolved:
        intent = knowledge.intents.get(candidate.intent_id)
        role = intent.selector.employee_role if intent else None
        if not role or role not in further or candidate.id != candidate.intent_id:
            continue
        detail = intent.selector.predicate.rsplit(".", 1)[-1]
        for number, holder in enumerate(further[role], start=2):
            fact_id = holder["fact_ids"].get(detail)
            if fact_id is None:
                continue
            extra.append(candidate.model_copy(update={
                "id": f"{candidate.intent_id}.{number}", "fact_id": fact_id,
                "label": f"{candidate.label} ({number}. contact: {knowledge.catalog.people[holder['person_id']].name})",
                "value": format_fact_value(transform_fact_value(knowledge.facts[fact_id].value, intent.value_transform),
                                           context.language)}))
    return extra


def compile_knowledge(
        knowledge: KnowledgeBase,
        context: RuntimeContext,
) -> list[KnowledgeCandidate]:
    """Resolve every unambiguous intent into one safe runtime candidate.

    Ranking prefers the selected product over an inherited family fact, then a
    more narrowly scoped customer/market override over a generic fact. Equal top
    candidates are deliberately omitted because ambiguity requires manual review.
    """
    resolved: list[KnowledgeCandidate] = []
    unusable_source_ids = _unusable_source_ids(knowledge, context.as_of)
    certificate_links = {}
    from knowledge.employees import selected_assignments
    contacts = selected_assignments(knowledge, context) if knowledge.catalog.employee_roles else {}
    for certificate_id, certificate in knowledge.catalog.certificates.items():
        for role, intent_id in certificate.status_intents.items():
            if intent_id in certificate_links:
                raise ValueError("Certificate status intents must have one owner.")
            certificate_links[intent_id] = (certificate_id, certificate, role)

    group_coverage = _uses_group_certificate_coverage(knowledge, context)
    for intent_id, intent in knowledge.intents.items():
        # Certificate facts are recognised by their predicate, not by the
        # certificate vocabulary, which only names schemes.
        widened = (group_coverage and intent.selector.predicate.startswith("certification.")
                   and intent.selector.subject_role in ("manufacturer", "production_site"))
        if intent.selector.employee_role:
            assignment = contacts.get(intent.selector.employee_role)
            detail = intent.selector.predicate.rsplit(".", 1)[-1]
            fact_id = assignment["fact_ids"].get(detail) if assignment else None
            candidates = [(fact_id, knowledge.facts[fact_id], 0)] if fact_id else []
        else:
            candidates = _candidate_fact_ids(
                knowledge=knowledge,
                context=context,
                subject_role=intent.selector.subject_role,
                predicate=intent.selector.predicate,
                inherit_product_facts=intent.selector.inherit_product_facts,
                unusable_source_ids=unusable_source_ids,
                group_coverage=widened,
            )
        if not candidates:
            continue
        if widened:
            # Several factories may hold the same certificate. They must agree;
            # a Yes from one and a No from another stays manual.
            if len({format_fact_value(fact.value, "en") for _, fact, _ in candidates}) != 1:
                continue
            candidates = [min(candidates, key=lambda item: item[0])]

        ranked = sorted(
            candidates,
            key=lambda item: (item[2], item[1].scope.specificity()),
            reverse=True,
        )
        best_rank = (ranked[0][2], ranked[0][1].scope.specificity())
        best = [
            item
            for item in ranked
            if (item[2], item[1].scope.specificity()) == best_rank
        ]
        if len(best) != 1:
            continue

        fact_id, fact, _ = best[0]
        certificate_status = None
        if intent_id in certificate_links and fact.value.type == "boolean":
            certificate_id, certificate, role = certificate_links[intent_id]
            certificate_status = ResolvedCertificate(
                certificate_id=certificate_id,
                display_name=certificate.display_name,
                aliases=certificate.aliases,
                kind=certificate.kind,
                subject_role=role,
                active=fact.value.data,
                recognised_by={recognition_id: [recognition.display_name, *recognition.aliases]
                               for recognition_id, recognition in knowledge.catalog.certificates.items()
                               if certificate_id in recognition.recognised_schemes},
            )
        resolved.append(
            KnowledgeCandidate(
                id=intent_id,
                intent_id=intent_id,
                label=intent.label,
                category=intent.category,
                questions=intent.questions,
                response_type=intent.response_type,
                semantics=intent.semantics,
                topic_aliases=(
                    knowledge.catalog.topics[intent.semantics.topic].aliases
                    if intent.semantics is not None else []
                ),
                conflicting_topic_aliases=[
                    alias
                    for topic_id in (
                        knowledge.catalog.topics[intent.semantics.topic].conflicts_with
                        if intent.semantics is not None else []
                    )
                    for alias in knowledge.catalog.topics[topic_id].aliases
                ],
                fact_id=fact_id,
                certificate=certificate_status,
                group_coverage=widened,
                value=format_fact_value(
                    transform_fact_value(fact.value, intent.value_transform),
                    context.language,
                ),
            )
        )

    resolved.extend(_further_holder_candidates(knowledge, context, resolved))

    # A completion date is run-specific rather than a long-lived company fact.
    # It is exposed only when a human signer was explicitly selected.
    if "signer" in context.roles:
        resolved.append(
            KnowledgeCandidate(
                id="questionnaire.signer.date",
                intent_id="questionnaire.signer.date",
                label="Questionnaire completion date",
                category="questionnaire_completion",
                questions={
                    "en": [
                        "Date in the signature section",
                        "Date completed",
                        "Completion date",
                        "Fill date",
                    ],
                    "de": [
                        "Datum im Unterschriftsfeld",
                        "Ausfülldatum",
                    ],
                    "pl": ["Data wypełnienia"],
                },
                response_type="date",
                semantics=IntentSemantics(topic="questionnaire_completion", answer_kind="date"),
                fact_id="runtime.completion_date",
                value=context.completion_date.strftime("%d.%m.%Y"),
            )
        )

    return compose_knowledge_candidates(resolved)
