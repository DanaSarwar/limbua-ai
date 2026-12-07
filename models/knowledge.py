"""Versioned models for the company's long-lived questionnaire knowledge base.

The knowledge base deliberately separates four concerns:

* catalog objects identify real entities, sites, products, and customers;
* facts store approved, typed assertions about one catalog object;
* intents describe the many ways questionnaires ask for the same fact; and
* profiles provide the business context needed to resolve ambiguous questions.

This separation lets new products, sources, and question wordings be added without
changing the file format or duplicating answers across customer questionnaires.
"""

from __future__ import annotations

from datetime import date, datetime
import re
import unicodedata
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_serializer, model_validator


# The fixed reading order of Knowledge: every topic belongs to one section (contract 1.6.0).
# Sections are how people browse a company, site or product; they never change an answer.
KnowledgeSection = Literal["company", "certificates", "quality", "hygiene", "allergens",
                           "product", "operations", "responsibility"]
KNOWLEDGE_SECTIONS: tuple[str, ...] = get_args(KnowledgeSection)


def contract_at_least(version: str, minimum: str) -> bool:
    """Compare contract versions as numbers, so 1.10.0 counts as newer than 1.9.0."""
    return tuple(map(int, version.split("."))) >= tuple(map(int, minimum.split(".")))


# Contract 2.0: a record's ID says what it is: subject, meaning and (for a scoped
# fact) what it is limited to. A variant suffix is added only when that ID is
# already taken, and it says what differs, never which document it came from.
VARIANT = re.compile(r"\.(?:until|from|alt)-[a-z0-9_-]+")


def scope_qualifier(scope: "FactScope") -> str | None:
    """``for-a-b`` from every ID a scope is limited to, in a stable order."""
    ids = [identifier for values in scope.model_dump().values() for identifier in sorted(values)]
    return "for-" + "-".join(ids) if ids else None


def has_canonical_id(identifier: str, base: str) -> bool:
    """True for ``base`` itself or ``base`` plus one variant suffix."""
    return identifier == base or (identifier.startswith(base) and bool(VARIANT.fullmatch(identifier[len(base):])))


def variant_id(base: str, taken: set[str], *, valid_from: date | None = None, valid_until: date | None = None) -> str:
    """The first free ID: the base, then its end date, start date, then ``alt-n``."""
    candidates = [base]
    if valid_until:
        candidates.append(f"{base}.until-{valid_until.isoformat()}")
    if valid_from:
        candidates.append(f"{base}.from-{valid_from.isoformat()}")
    for candidate in candidates:
        if candidate not in taken:
            return candidate
    number = 2
    while f"{base}.alt-{number}" in taken:
        number += 1
    return f"{base}.alt-{number}"


class StrictModel(BaseModel):
    """Reject misspelled fields instead of silently ignoring knowledge errors."""

    model_config = ConfigDict(extra="forbid")


class NamedCatalogItem(StrictModel):
    """A stable, human-readable object that can be selected as context."""

    name: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    description: str | None = None


class EntityDefinition(NamedCatalogItem):
    """A legal or operating entity."""

    entity_type: Literal["legal_entity", "operating_group"]


class SiteDefinition(NamedCatalogItem):
    """A production, warehouse, or office location."""

    site_type: Literal[
        "office",
        "production",
        "warehouse",
        "production_and_warehouse",
        "general_location",
    ]
    operated_by: str | None = None
    external: bool = False


class ProductDefinition(NamedCatalogItem):
    """A product family or variant, optionally inheriting family-level facts."""

    parent_id: str | None = None
    default_manufacturer: str | None = None
    default_site: str | None = None
    approved_manufacturers: list[str] = Field(default_factory=list)
    approved_sites: list[str] = Field(default_factory=list)


class CustomerDefinition(NamedCatalogItem):
    """A customer whose approved overrides may differ from generic answers."""

    legal_name: str | None = None


class MarketDefinition(NamedCatalogItem):
    """A regulatory or commercial market such as EU, GB, or US."""

    pass


class PersonDefinition(NamedCatalogItem):
    """An employee who may be selected for a run-specific document role."""

    organization_id: str = Field(min_length=1)
    active: bool = True


class EmployeeRoleDefinition(NamedCatalogItem):
    """Value-free responsibility vocabulary shared by all of the company's offices."""

    aliases: list[str] = Field(default_factory=list)


def certificate_alias_key(value: str) -> str:
    """Compare names without case, punctuation, or spacing differences."""
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return " ".join(re.sub(r"[\W_]+", " ", normalized).split())


class CertificateDefinition(StrictModel):
    """Certificate vocabulary, never an assertion that a certificate is held.

    Status links reuse existing intent selectors and their scope rules. An empty
    mapping describes a known name for which no status intent is available.
    """

    display_name: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    kind: Literal["certificate", "recognition"] = "certificate"
    status_intents: dict[str, str] = Field(default_factory=dict)
    # Only for a recognition such as GFSI: the catalogue IDs of the schemes it
    # recognises (IFS, BRC, ...). Vocabulary only; it grants no status.
    recognised_schemes: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_names(self) -> "CertificateDefinition":
        for name in [self.display_name, *self.aliases]:
            if not certificate_alias_key(name):
                raise ValueError("Certificate names and aliases must contain words.")
        if self.recognised_schemes and self.kind != "recognition":
            raise ValueError("Only a recognition can list recognised schemes.")
        return self


class TopicDefinition(StrictModel):
    """Shared meaning vocabulary; aliases identify a topic, never an answer."""

    label: str = Field(min_length=1)
    aliases: list[str] = Field(default_factory=list)
    conflicts_with: list[str] = Field(default_factory=list)
    # Where the topic appears when people browse Knowledge. Required from contract 1.6.0.
    section: KnowledgeSection | None = None


class IntentSemantics(StrictModel):
    """Meaning independent of the native cell/control used to write it."""

    topic: str = Field(min_length=1)
    answer_kind: Literal[
        "status", "frequency", "description", "name", "list", "number",
        "quantity", "date", "text", "object",
    ]
    requires_topic_context: bool = False


class Catalog(StrictModel):
    """Stable IDs for every object that may scope a fact."""

    entities: dict[str, EntityDefinition]
    sites: dict[str, SiteDefinition]
    products: dict[str, ProductDefinition]
    customers: dict[str, CustomerDefinition] = Field(default_factory=dict)
    markets: dict[str, MarketDefinition] = Field(default_factory=dict)
    people: dict[str, PersonDefinition] = Field(default_factory=dict)
    certificates: dict[str, CertificateDefinition] = Field(default_factory=dict)
    topics: dict[str, TopicDefinition] = Field(default_factory=dict)
    employee_roles: dict[str, EmployeeRoleDefinition] = Field(default_factory=dict)


class RoleReference(StrictModel):
    """One object assigned to a semantic role in a questionnaire context."""

    kind: Literal["entity", "site", "product", "customer", "market", "person"]
    id: str = Field(min_length=1)


class ContextDefinition(StrictModel):
    """A reusable questionnaire context.

    Roles are explicit because a respondent company and a manufacturer in another
    country may both appear in one document. A single ambiguous ``company`` field cannot model
    that safely.
    """

    label: str = Field(min_length=1)
    roles: dict[str, RoleReference] = Field(default_factory=dict)
    language: str = "en"
    description: str | None = None


class EmployeeConfirmation(StrictModel):
    """Server-attributed confirmation of employee information, not a login."""

    actor_name: str = Field(min_length=1)
    recorded_at: datetime
    explanation: str = Field(min_length=1)

    @model_validator(mode="after")
    def require_timestamp_zone(self) -> "EmployeeConfirmation":
        if self.recorded_at.tzinfo is None:
            raise ValueError("Employee confirmation requires an actual timezone-aware timestamp.")
        return self


class SourceDefinition(StrictModel):
    """Evidence metadata stored once and referenced by any number of facts."""

    title: str = Field(min_length=1)
    kind: Literal[
        "company_record",
        "filled_questionnaire",
        "product_specification",
        "customer_specification",
        "certificate",
        "declaration",
        "process_document",
        "internal_approval",
    ]
    authority: Literal["primary", "supporting", "customer_specific"]
    locator: str = Field(min_length=1)
    issuer: str | None = None
    revision: str | None = None
    issued_on: date | None = None
    valid_until: date | None = None
    captured_on: date | None = None
    file_hash_sha256: str | None = Field(
        default=None,
        pattern=r"^[a-fA-F0-9]{64}$",
    )
    supersedes: list[str] = Field(default_factory=list)
    confidentiality: Literal["public", "internal", "restricted"] = "internal"
    notes: str | None = None
    employee_confirmation: EmployeeConfirmation | None = None

    @model_validator(mode="after")
    def validate_dates(self) -> "SourceDefinition":
        if self.issued_on and self.valid_until and self.issued_on > self.valid_until:
            raise ValueError("Source issued_on must not be later than valid_until.")
        if self.employee_confirmation and self.kind != "internal_approval":
            raise ValueError("Employee confirmation must be an internal approval source.")
        return self


class FactValue(StrictModel):
    """A typed value plus optional approved language-specific renderings.

    ``data`` retains machine-readable meaning. ``display`` is used when exact
    approved wording matters, for example ``24 months`` or a policy statement.
    """

    type: Literal[
        "text",
        "boolean",
        "number",
        "quantity",
        "date",
        "enum",
        "list",
        "object",
    ]
    data: Any
    unit: str | None = None
    display: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_value_shape(self) -> "FactValue":
        """Catch common authoring mistakes while allowing future object values."""
        if self.type == "boolean" and not isinstance(self.data, bool):
            raise ValueError("Boolean facts must store true or false in data.")
        if self.type in {"number", "quantity"} and (
                isinstance(self.data, bool) or not isinstance(self.data, (int, float))
        ):
            raise ValueError("Number and quantity facts must store a number in data.")
        if self.type == "quantity" and not self.unit:
            raise ValueError("Quantity facts require a unit.")
        if self.type == "list" and not isinstance(self.data, list):
            raise ValueError("List facts must store a JSON array in data.")
        if self.type == "object" and not isinstance(self.data, dict):
            raise ValueError("Object facts must store a JSON object in data.")
        return self


class FactScope(StrictModel):
    """Optional extra conditions beyond the fact's subject.

    Values within one dimension are alternatives; populated dimensions are all
    required. Omitting a dimension means that it does not constrain the fact.
    """

    respondents: list[str] = Field(default_factory=list)
    manufacturers: list[str] = Field(default_factory=list)
    sites: list[str] = Field(default_factory=list)
    products: list[str] = Field(default_factory=list)
    customers: list[str] = Field(default_factory=list)
    markets: list[str] = Field(default_factory=list)

    def specificity(self) -> int:
        """Return how many context dimensions this fact explicitly constrains."""
        return sum(
            bool(values)
            for values in (
                self.respondents,
                self.manufacturers,
                self.sites,
                self.products,
                self.customers,
                self.markets,
            )
        )


class EvidenceReference(StrictModel):
    """A precise pointer from one fact to supporting evidence."""

    source_id: str = Field(min_length=1)
    locator: str | None = None
    purpose: Literal["supporting", "historical"] = "supporting"


class FactApproval(StrictModel):
    """Lifecycle and ownership information used by the auto-fill safety gate."""

    status: Literal["approved", "needs_review", "retired"]
    owner: Literal["quality", "regulatory", "commercial", "finance", "management"]
    verified_on: date | None = None
    review_due: date | None = None


class FactDefinition(StrictModel):
    """One atomic assertion about one catalog subject."""

    subject: RoleReference
    predicate: str = Field(pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
    value: FactValue
    scope: FactScope = Field(default_factory=FactScope)
    evidence: list[EvidenceReference] = Field(min_length=1)
    approval: FactApproval
    sensitivity: Literal["public", "internal", "restricted"] = "internal"
    valid_from: date | None = None
    valid_until: date | None = None
    notes: str | None = None

    def base_id(self) -> str:
        """Subject, meaning and scope: what this fact is (contract 2.0 identity)."""
        base = f"{self.subject.kind}.{self.subject.id}.{self.predicate}"
        qualifier = scope_qualifier(self.scope)
        return f"{base}.{qualifier}" if qualifier else base

    def update_due(self) -> date | None:
        """The day after which this fact needs a newer document, or None.

        Only certificate claims have one (for example an annual certificate
        update). Ordinary information stays valid until a person or the learning
        step changes it, so its stored review date is ignored.
        """
        return self.approval.review_due if self.predicate.startswith("certification.") else None

    @model_validator(mode="after")
    def validate_dates(self) -> "FactDefinition":
        if self.valid_from and self.valid_until and self.valid_from > self.valid_until:
            raise ValueError("Fact valid_from must not be later than valid_until.")
        if self.approval.status == "approved" and self.approval.verified_on is None:
            raise ValueError("Approved facts require approval.verified_on.")
        if self.approval.status == "approved" and not any(
                evidence.purpose == "supporting" for evidence in self.evidence
        ):
            raise ValueError("Approved facts require supporting evidence.")
        return self


class CertificationDefinition(StrictModel):
    """One certificate status of one holder: held or (sourced) not held.

    Contract 2.0 stores certificates once, here. The engine's familiar facts
    ``certification.<scheme>.active`` and ``.issuer`` are derived from this record
    in memory (see ``KnowledgeBase``), so dates and evidence live in one place.
    """

    scheme: str = Field(pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
    holder: RoleReference
    held: bool
    scope: FactScope = Field(default_factory=FactScope)
    issuer: str | None = None
    certificate_number: str | None = None
    valid_from: date | None = None
    valid_until: date | None = None
    evidence: list[EvidenceReference] = Field(min_length=1)
    approval: FactApproval
    sensitivity: Literal["public", "internal", "restricted"] = "internal"
    notes: str | None = None

    @model_validator(mode="after")
    def validate_holder(self) -> "CertificationDefinition":
        if self.holder.kind not in ("entity", "site"):
            raise ValueError("A certificate is held by a company or a site.")
        for text in (self.issuer, self.certificate_number):
            if text is not None and not text.strip():
                raise ValueError("Leave the issuer or certificate number empty instead of blank.")
        return self

    def base_id(self) -> str:
        return f"{self.scheme}.{self.holder.kind}.{self.holder.id}"

    def derived_facts(self, identifier: str) -> dict[str, "FactDefinition"]:
        """The facts the engine reads, built from this record only."""
        shared = dict(subject=self.holder, scope=self.scope, evidence=self.evidence, approval=self.approval,
                      sensitivity=self.sensitivity, valid_from=self.valid_from, valid_until=self.valid_until,
                      notes=self.notes)
        facts = {f"certification.{identifier}.active": FactDefinition(
            predicate=f"certification.{self.scheme}.active", value=FactValue(type="boolean", data=self.held), **shared)}
        if self.issuer:
            facts[f"certification.{identifier}.issuer"] = FactDefinition(
                predicate=f"certification.{self.scheme}.issuer", value=FactValue(type="text", data=self.issuer), **shared)
        return facts


class EmployeeAssignment(StrictModel):
    """One dated responsibility with an exact, indivisible contact bundle."""

    person_id: str
    role_id: str
    attributes: dict[Literal["name", "email", "phone", "role"], str]
    additional_facts: list[str] = Field(default_factory=list)
    valid_from: date | None = None
    valid_until: date | None = None
    notes: str | None = None
    superseded: bool = False
    # Contract 2.1.0: when this holder was last used in an exported questionnaire.
    # Of several current holders of one responsibility, the one used last is filled first.
    last_used_on: date | None = None

    @model_validator(mode="after")
    def validate_period(self) -> "EmployeeAssignment":
        if "name" not in self.attributes:
            raise ValueError("A responsibility assignment needs its exact name fact.")
        if self.valid_from and self.valid_until and self.valid_from > self.valid_until:
            raise ValueError("Responsibility start must not be after its end.")
        return self


class IntentSelector(StrictModel):
    """Declarative instruction for resolving an intent to a fact."""

    subject_role: str = Field(min_length=1)
    predicate: str = Field(pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
    inherit_product_facts: bool = True
    employee_role: str | None = None


class IntentDefinition(StrictModel):
    """A canonical questionnaire meaning and its observed language variants."""

    label: str = Field(min_length=1)
    category: str = Field(min_length=1)
    questions: dict[str, list[str]]
    selector: IntentSelector
    response_type: Literal[
        "text",
        "boolean",
        "number",
        "quantity",
        "date",
        "choice",
        "list",
        "object",
    ]
    value_transform: Literal["identity", "invert_boolean"] = "identity"
    description: str | None = None
    semantics: IntentSemantics | None = None

    @model_validator(mode="after")
    def validate_transform(self) -> "IntentDefinition":
        if self.value_transform == "invert_boolean" and self.response_type != "boolean":
            raise ValueError("invert_boolean requires boolean response_type.")
        for language, examples in self.questions.items():
            if not language.strip() or not examples or any(not item.strip() for item in examples):
                raise ValueError("Every question language needs non-empty examples.")
        return self


class ResolutionPolicy(StrictModel):
    """Non-negotiable conditions for deterministic auto-fill."""

    on_missing_context: Literal["manual_review"] = "manual_review"
    on_missing_fact: Literal["manual_review"] = "manual_review"
    on_ambiguous_fact: Literal["manual_review"] = "manual_review"
    on_expired_fact: Literal["manual_review"] = "manual_review"
    on_review_overdue: Literal["manual_review"] = "manual_review"
    on_restricted_fact: Literal["manual_review"] = "manual_review"
    preserve_existing_answers: bool = True
    model_may_generate_answers: Literal[False] = False


class GovernanceDefinition(StrictModel):
    """Human ownership and default maintenance expectations."""

    source_of_truth: Literal["knowledge.json"] = "knowledge.json"
    restricted_data_policy: str
    certification_policy: str
    product_context_policy: str


class KnowledgeMetadata(StrictModel):
    """Identity and governance for the complete knowledge base."""

    knowledge_base_id: str = Field(min_length=1)
    title: str = Field(min_length=1)
    default_language: str = "en"
    updated_on: date
    governance: GovernanceDefinition
    # Contract 2.2.0: the setup used when the employee chooses nothing (who answers, manufacturer, site).
    # It lives with the company's data so the code names no company (open-source demo, 2026-12-01).
    default_profile: str | None = None


class KnowledgeBase(StrictModel):
    """The complete stable v1 knowledge contract."""

    schema_uri: str = Field(alias="$schema")
    schema_version: str = Field(pattern=r"^[12]\.[0-9]+\.[0-9]+$")
    metadata: KnowledgeMetadata
    catalog: Catalog
    profiles: dict[str, ContextDefinition]
    sources: dict[str, SourceDefinition]
    facts: dict[str, FactDefinition]
    intents: dict[str, IntentDefinition]
    resolution_policy: ResolutionPolicy
    employee_assignments: dict[str, EmployeeAssignment] = Field(default_factory=dict)
    certifications: dict[str, CertificationDefinition] = Field(default_factory=dict)
    # Facts derived from certifications live in ``facts`` while loaded, never in the file.
    _derived_fact_ids: set[str] = PrivateAttr(default_factory=set)

    @model_serializer(mode="wrap")
    def omit_derived_facts(self, handler):
        """Every dump (file, revision, History) holds only stored records."""
        data = handler(self)
        if self._derived_fact_ids and isinstance(data, dict) and isinstance(data.get("facts"), dict):
            data["facts"] = {key: value for key, value in data["facts"].items() if key not in self._derived_fact_ids}
        return data

    def is_derived_fact(self, fact_id: str) -> bool:
        """True for a fact built from a certification (edit the certification instead)."""
        return fact_id in self._derived_fact_ids

    def certification_of_fact(self, fact_id: str) -> str | None:
        """The certification a derived fact comes from."""
        if fact_id not in self._derived_fact_ids:
            return None
        return fact_id.removeprefix("certification.").rsplit(".", 1)[0]

    def _derive_certification_facts(self) -> None:
        for identifier, certification in self.certifications.items():
            for fact_id, fact in certification.derived_facts(identifier).items():
                if fact_id in self.facts:
                    raise ValueError(f"Fact ID {fact_id} is reserved for certification {identifier}.")
                self.facts[fact_id] = fact
                self._derived_fact_ids.add(fact_id)

    def _validate_contract_2(self) -> None:
        """Contract 2.0: canonical IDs, certificate status only in certifications, person bundles."""
        stored = {key: fact for key, fact in self.facts.items() if key not in self._derived_fact_ids}
        for fact_id, fact in stored.items():
            if fact_id.startswith("certification."):
                raise ValueError(f"Fact ID {fact_id} uses the reserved certification prefix.")
            parts = fact.predicate.split(".")
            if parts[0] == "certification" and parts[-1] == "active" and parts[1] in self.catalog.certificates:
                # A named standard's status lives in one certification record. A general
                # claim (for example "any environmental standard") stays an ordinary fact.
                raise ValueError(f"Fact {fact_id}: the {parts[1]} status belongs in certifications.")
            if not has_canonical_id(fact_id, fact.base_id()):
                raise ValueError(f"Fact ID {fact_id} must be {fact.base_id()}, with at most one variant suffix (contract 2.0).")
        for identifier, certification in self.certifications.items():
            if certification.scheme not in self.catalog.certificates:
                raise ValueError(f"Certification {identifier} names an unknown scheme: {certification.scheme}")
            if not has_canonical_id(identifier, certification.base_id()):
                raise ValueError(f"Certification ID {identifier} must be {certification.base_id()}, with at most one variant suffix.")
        for assignment_id, assignment in self.employee_assignments.items():
            for fact_id in [*assignment.attributes.values(), *assignment.additional_facts]:
                fact = self.facts.get(fact_id)
                if fact is not None and (fact.subject.kind != "person" or fact.subject.id != assignment.person_id):
                    raise ValueError(f"Employee assignment {assignment_id}: contact details must be about that person.")

    @model_validator(mode="after")
    def validate_references(self) -> "KnowledgeBase":
        """Validate every cross-reference and prevent product inheritance loops."""
        if self.certifications and not contract_at_least(self.schema_version, "2.0.0"):
            raise ValueError("Certifications require knowledge contract 2.0.0.")
        if not contract_at_least(self.schema_version, "2.1.0") and any(
                assignment.last_used_on for assignment in self.employee_assignments.values()):
            raise ValueError("A last-used date on a responsibility requires knowledge contract 2.1.0.")
        if self.metadata.default_profile is not None:
            if not contract_at_least(self.schema_version, "2.2.0"):
                raise ValueError("A default profile requires knowledge contract 2.2.0.")
            if self.metadata.default_profile not in self.profiles:
                raise ValueError(f"The default profile {self.metadata.default_profile} is not a known profile.")
        self._derive_certification_facts()
        if contract_at_least(self.schema_version, "2.0.0"):
            self._validate_contract_2()
        if tuple(map(int, self.schema_version.split("."))) < (1, 5, 0) and (
                self.employee_assignments or self.catalog.employee_roles
                or any(source.employee_confirmation for source in self.sources.values())
                or any(intent.selector.employee_role for intent in self.intents.values())):
            raise ValueError("Employee directory and employee confirmation require knowledge contract 1.5.0.")
        sections_required = contract_at_least(self.schema_version, "1.6.0")
        for topic_id, topic in self.catalog.topics.items():
            if sections_required and topic.section is None:
                raise ValueError(f"Topic {topic_id} needs a section (knowledge contract 1.6.0).")
            if not sections_required and topic.section is not None:
                raise ValueError("Topic sections require knowledge contract 1.6.0.")
        identifier_pattern = re.compile(r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
        identifier_groups = {
            "entity": self.catalog.entities,
            "site": self.catalog.sites,
            "product": self.catalog.products,
            "customer": self.catalog.customers,
            "market": self.catalog.markets,
            "person": self.catalog.people,
            "certificate": self.catalog.certificates,
            "topic": self.catalog.topics,
            "profile": self.profiles,
            "source": self.sources,
            "fact": self.facts,
            "intent": self.intents,
            "employee_role": self.catalog.employee_roles,
            "employee_assignment": self.employee_assignments,
            "certification": self.certifications,
        }
        for group_name, records in identifier_groups.items():
            for identifier in records:
                if not identifier_pattern.fullmatch(identifier):
                    raise ValueError(
                        f"Invalid stable {group_name} ID: {identifier}"
                    )

        catalog_ids = {
            "entity": set(self.catalog.entities),
            "site": set(self.catalog.sites),
            "product": set(self.catalog.products),
            "customer": set(self.catalog.customers),
            "market": set(self.catalog.markets),
            "person": set(self.catalog.people),
        }

        def require_reference(reference: RoleReference, owner: str) -> None:
            if reference.id not in catalog_ids[reference.kind]:
                raise ValueError(
                    f"{owner} references unknown {reference.kind} ID: {reference.id}"
                )

        for profile_id, profile in self.profiles.items():
            for role_name, reference in profile.roles.items():
                if not identifier_pattern.fullmatch(role_name):
                    raise ValueError(
                        f"Profile {profile_id} has invalid role name: {role_name}"
                    )
                require_reference(reference, f"Profile {profile_id}")

        for site_id, site in self.catalog.sites.items():
            if site.operated_by and site.operated_by not in self.catalog.entities:
                raise ValueError(
                    f"Site {site_id} references unknown entity: {site.operated_by}"
                )

        for person_id, person in self.catalog.people.items():
            if person.organization_id not in self.catalog.entities:
                raise ValueError(
                    f"Person {person_id} references unknown organization: "
                    f"{person.organization_id}"
                )

        for product_id, product in self.catalog.products.items():
            if product.parent_id and product.parent_id not in self.catalog.products:
                raise ValueError(
                    f"Product {product_id} references unknown parent: {product.parent_id}"
                )
            if (
                    product.default_manufacturer
                    and product.default_manufacturer not in self.catalog.entities
            ):
                raise ValueError(
                    f"Product {product_id} references unknown manufacturer: "
                    f"{product.default_manufacturer}"
                )
            if product.default_site and product.default_site not in self.catalog.sites:
                raise ValueError(
                    f"Product {product_id} references unknown site: "
                    f"{product.default_site}"
                )
            for manufacturer_id in product.approved_manufacturers:
                if manufacturer_id not in self.catalog.entities:
                    raise ValueError(
                        f"Product {product_id} references unknown approved "
                        f"manufacturer: {manufacturer_id}"
                    )
            for site_id in product.approved_sites:
                if site_id not in self.catalog.sites:
                    raise ValueError(
                        f"Product {product_id} references unknown approved site: "
                        f"{site_id}"
                    )
            if (
                    product.default_manufacturer
                    and product.approved_manufacturers
                    and product.default_manufacturer not in product.approved_manufacturers
            ):
                raise ValueError(
                    f"Product {product_id} default manufacturer is not approved."
                )
            if (
                    product.default_site
                    and product.approved_sites
                    and product.default_site not in product.approved_sites
            ):
                raise ValueError(f"Product {product_id} default site is not approved.")

        for product_id in self.catalog.products:
            visited: set[str] = set()
            current_id: str | None = product_id
            while current_id is not None:
                if current_id in visited:
                    raise ValueError(
                        f"Product inheritance cycle detected at: {current_id}"
                    )
                visited.add(current_id)
                current_id = self.catalog.products[current_id].parent_id

        scope_catalogs = {
            "respondents": self.catalog.entities,
            "manufacturers": self.catalog.entities,
            "sites": self.catalog.sites,
            "products": self.catalog.products,
            "customers": self.catalog.customers,
            "markets": self.catalog.markets,
        }

        for fact_id, fact in self.facts.items():
            require_reference(fact.subject, f"Fact {fact_id}")
            for evidence in fact.evidence:
                if evidence.source_id not in self.sources:
                    raise ValueError(
                        f"Fact {fact_id} references unknown source: "
                        f"{evidence.source_id}"
                    )
            for dimension, catalog in scope_catalogs.items():
                for scoped_id in getattr(fact.scope, dimension):
                    if scoped_id not in catalog:
                        raise ValueError(
                            f"Fact {fact_id} has unknown {dimension} ID: {scoped_id}"
                        )

        for source_id, source in self.sources.items():
            for superseded_id in source.supersedes:
                if superseded_id not in self.sources:
                    raise ValueError(
                        f"Source {source_id} supersedes unknown source: "
                        f"{superseded_id}"
                    )

        self.validate_source_supersession()
        for assignment_id, assignment in self.employee_assignments.items():
            if assignment.person_id not in self.catalog.people or assignment.role_id not in self.catalog.employee_roles:
                raise ValueError(f"Employee assignment {assignment_id} has an unknown person or responsibility.")
            if any(fid not in self.facts for fid in assignment.additional_facts):
                raise ValueError(f"Employee assignment {assignment_id} has an unknown additional fact.")
            if any(not self.facts[fid].predicate.startswith(("contact.", "person."))
                   for fid in assignment.additional_facts):
                raise ValueError(f"Employee assignment {assignment_id} links unrelated company facts.")
            for detail, fact_id in assignment.attributes.items():
                fact = self.facts.get(fact_id)
                if fact is None or not fact.predicate.startswith(("contact.", "person.")):
                    raise ValueError(f"Employee assignment {assignment_id} has an invalid contact fact reference.")
                expected = "function" if detail == "role" and fact.predicate.startswith("person.") else detail
                if not fact.predicate.endswith(f".{expected}"):
                    raise ValueError(f"Employee assignment {assignment_id} has a mismatched contact attribute.")
                if fact.subject.kind == "person" and fact.subject.id != assignment.person_id:
                    raise ValueError(f"Employee assignment {assignment_id} mixes people.")
        for intent_id, intent in self.intents.items():
            if not any(intent.questions.values()):
                raise ValueError(f"Intent {intent_id} has no question examples.")
            if intent.selector.employee_role and intent.selector.employee_role not in self.catalog.employee_roles:
                raise ValueError(f"Intent {intent_id} has an unknown employee responsibility.")
            if intent.selector.employee_role:
                stem = f"contact.{intent.selector.employee_role}."
                if (not intent_id.startswith(stem) or intent_id[len(stem):] not in {"name", "email", "phone", "role"}
                        or intent.selector.predicate != intent_id or intent.response_type != "text"
                        or intent.value_transform != "identity" or not intent.semantics or intent.semantics.topic != "contacts"):
                    raise ValueError(f"Intent {intent_id} is not an ordinary employee contact meaning.")

        self.validate_certificate_references()
        self.validate_topic_references()
        return self

    def validate_topic_references(self) -> None:
        """Require explicit meaning metadata for 1.4+; still read older files."""
        requires_semantics = tuple(map(int, self.schema_version.split("."))) >= (1, 4, 0)
        for topic_id, topic in self.catalog.topics.items():
            for other in topic.conflicts_with:
                if other == topic_id or other not in self.catalog.topics:
                    raise ValueError(f"Topic {topic_id} has invalid conflict: {other}")
        for intent_id, intent in self.intents.items():
            semantics = intent.semantics
            if semantics is None:
                if requires_semantics:
                    raise ValueError(f"Intent {intent_id} requires semantic metadata.")
                continue
            if semantics.topic not in self.catalog.topics:
                raise ValueError(f"Intent {intent_id} has unknown topic: {semantics.topic}")
            if semantics.requires_topic_context and not self.catalog.topics[semantics.topic].aliases:
                raise ValueError(f"Intent {intent_id} requires topic aliases.")
            if (semantics.answer_kind == "status") != (intent.response_type == "boolean"):
                raise ValueError(f"Intent {intent_id} has inconsistent status semantics.")

    def validate_source_supersession(self) -> None:
        """Reject self-replacement and cycles in evidence history."""
        checked: set[str] = set()
        visiting: set[str] = set()

        def visit(source_id: str) -> None:
            if source_id in visiting:
                raise ValueError(f"Source supersession cycle detected at: {source_id}")
            if source_id in checked:
                return
            visiting.add(source_id)
            for previous_id in self.sources[source_id].supersedes:
                visit(previous_id)
            visiting.remove(source_id)
            checked.add(source_id)

        for source_id in self.sources:
            visit(source_id)

    def validate_certificate_references(self) -> None:
        """Reject ambiguous vocabulary and invalid links to status intents."""
        alias_owners: dict[str, str] = {}
        predicate_owners: dict[str, str] = {}
        for certificate_id, certificate in self.catalog.certificates.items():
            for scheme in certificate.recognised_schemes:
                recognised = self.catalog.certificates.get(scheme)
                if recognised is None or recognised.kind != "certificate" or scheme == certificate_id:
                    raise ValueError(f"Recognition {certificate_id} lists an unknown scheme: {scheme}")
            for name in [certificate.display_name, *certificate.aliases]:
                key = certificate_alias_key(name)
                owner = alias_owners.get(key)
                if owner is not None and owner != certificate_id:
                    raise ValueError(
                        f"Certificate alias '{name}' is ambiguous between "
                        f"{owner} and {certificate_id}."
                    )
                alias_owners[key] = certificate_id

            predicates: set[str] = set()
            for role, intent_id in certificate.status_intents.items():
                intent = self.intents.get(intent_id)
                if intent is None:
                    raise ValueError(
                        f"Certificate {certificate_id} references unknown "
                        f"status intent: {intent_id}"
                    )
                if (
                        not re.fullmatch(r"[a-z0-9]+(?:[._-][a-z0-9]+)*", role)
                        or role != intent.selector.subject_role
                ):
                    raise ValueError(
                        f"Certificate {certificate_id} status role '{role}' "
                        f"does not match intent {intent_id}."
                    )
                if (
                        intent.response_type != "boolean"
                        or intent.value_transform != "identity"
                        or not intent.selector.predicate.startswith("certification.")
                        or not intent.selector.predicate.endswith(".active")
                ):
                    raise ValueError(
                        f"Certificate {certificate_id} requires a positive boolean "
                        f"certification status intent: {intent_id}"
                    )
                predicates.add(intent.selector.predicate)
                owner = predicate_owners.setdefault(
                    intent.selector.predicate, certificate_id,
                )
                if owner != certificate_id:
                    raise ValueError("Certificate status predicates must have one owner.")
            if len(predicates) > 1:
                raise ValueError(
                    f"Certificate {certificate_id} status intents must use "
                    "the same predicate across roles."
                )


class RuntimeContext(StrictModel):
    """Resolved context used for one questionnaire run."""

    roles: dict[str, RoleReference]
    language: str = "en"
    as_of: date
    completion_date: date
    contact_selections: dict[str, str] = Field(default_factory=dict)


class ResolvedCertificate(StrictModel):
    """Local certificate vocabulary attached only to an approved status fact."""

    certificate_id: str
    display_name: str
    aliases: list[str]
    kind: Literal["certificate", "recognition"]
    subject_role: str
    active: bool
    # Recognitions (e.g. "gfsi") that recognise this scheme, with their names.
    recognised_by: dict[str, list[str]] = Field(default_factory=dict)


class KnowledgeCandidate(StrictModel):
    """One eligible intent/fact pair with exact local value and provenance."""

    id: str
    intent_id: str
    label: str
    category: str
    questions: dict[str, list[str]]
    response_type: Literal[
        "text",
        "boolean",
        "number",
        "quantity",
        "date",
        "choice",
        "list",
        "object",
    ] = "text"
    fact_id: str
    value: str
    certificate: ResolvedCertificate | None = None
    # True when a certificate status was resolved for the selected product across
    # the company's own factories, because the run names no specific factory.
    group_coverage: bool = False
    component_fact_ids: list[str] = Field(default_factory=list)
    # Set on a first or last name derived from one approved two-word name fact.
    name_part: Literal["first", "last"] | None = None
    # Set when the answer differs between the questionnaire's products (several-product runs).
    product_id: str | None = None
    semantics: IntentSemantics | None = None
    topic_aliases: list[str] = Field(default_factory=list)
    conflicting_topic_aliases: list[str] = Field(default_factory=list)
