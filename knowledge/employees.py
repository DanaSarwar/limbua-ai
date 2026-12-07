"""Shared, sourced employee responsibilities; all answer values stay local."""

from datetime import date, datetime, timedelta, timezone
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from models.knowledge import KnowledgeBase, RuntimeContext, contract_at_least, variant_id
from models.maintenance import KnowledgeChangeRequest, Principal, RecordEdit


DETAILS = {"name": "name", "email": "email", "phone": "phone", "role": "function"}


def role_intents(role_id: str, name: str, aliases: list[str]) -> dict:
    """Generate only contact meanings from explicit value-free vocabulary."""
    terms = list(dict.fromkeys([name, *aliases]))
    result = {}
    for detail in DETAILS:
        wording = "position" if detail == "role" else detail
        german = {"name": "Ansprechpartner", "email": "E-Mail", "phone": "Telefon", "role": "Position"}[detail]
        result[f"contact.{role_id}.{detail}"] = {
            "label": f"{name} contact {wording}", "category": "contacts",
            "questions": {"en": [f"{term} contact {wording}" for term in terms],
                          "de": [f"{german} {term}" for term in terms]},
            "selector": {"subject_role": "respondent", "predicate": f"contact.{role_id}.{detail}",
                         "employee_role": role_id},
            "response_type": "text", "semantics": {"topic": "contacts", "answer_kind": "name" if detail == "name" else "text"},
        }
    return result


def eligible_assignments(knowledge: KnowledgeBase, as_of: date) -> dict[str, list[dict]]:
    from knowledge.base import _fact_is_usable, _unusable_source_ids, format_fact_value
    context = RuntimeContext(roles={}, as_of=as_of, completion_date=as_of)
    blocked = _unusable_source_ids(knowledge, as_of)
    choices = {role: [] for role in knowledge.catalog.employee_roles}
    for identifier, assignment in knowledge.employee_assignments.items():
        if assignment.superseded:
            continue
        if assignment.valid_from and as_of < assignment.valid_from:
            continue
        if assignment.valid_until and as_of > assignment.valid_until:
            continue
        person = knowledge.catalog.people[assignment.person_id]
        if not person.active and assignment.valid_until is None:
            continue
        attributes = {}
        fact_ids = {}
        for detail, fact_id in assignment.attributes.items():
            fact = knowledge.facts.get(fact_id)
            if fact is None:
                continue  # Invalid stored references still fail canonical validation.
            if not _fact_is_usable(fact, context):
                continue
            if any(e.source_id in blocked for e in fact.evidence):
                continue
            attributes[detail] = format_fact_value(fact.value, "en")
            fact_ids[detail] = fact_id
        if "name" not in attributes:
            continue
        sources = list(dict.fromkeys(knowledge.sources[e.source_id].title
                      for fid in fact_ids.values() for e in knowledge.facts[fid].evidence
                      if e.purpose == "supporting"))
        choices[assignment.role_id].append({
            "id": identifier, "person_id": assignment.person_id, "name": attributes["name"],
            "email": attributes.get("email"), "phone": attributes.get("phone"),
            "position": attributes.get("role"), "valid_from": assignment.valid_from.isoformat() if assignment.valid_from else None,
            "valid_until": assignment.valid_until.isoformat() if assignment.valid_until else None,
            "last_used_on": assignment.last_used_on.isoformat() if assignment.last_used_on else None,
            "sources": sources, "fact_ids": fact_ids,
        })
    return choices


def contact_choices(knowledge: KnowledgeBase, as_of: date) -> list[dict]:
    options = eligible_assignments(knowledge, as_of)
    return [{"id": role, "name": definition.name,
             "options": [{key: value for key, value in item.items() if key != "fact_ids"} for item in options[role]]}
            for role, definition in knowledge.catalog.employee_roles.items()]


def validate_contact_holders(knowledge: KnowledgeBase, as_of: date) -> None:
    """A responsibility may have several current holders (developer, 2026-11-28), but one
    person holds one responsibility only once at any given time."""
    periods: dict[tuple[str, str], list[tuple[date, date]]] = {}
    for assignment in knowledge.employee_assignments.values():
        if assignment.superseded or not knowledge.catalog.people[assignment.person_id].active:
            continue
        start = max(assignment.valid_from or date.min, as_of)
        end = assignment.valid_until or date.max
        if end < start:
            continue
        key = (assignment.person_id, assignment.role_id)
        for other_start, other_end in periods.get(key, []):
            if start <= other_end and other_start <= end:
                raise ValueError("This person already holds that responsibility. End the earlier assignment first.")
        periods.setdefault(key, []).append((start, end))


def _holder_rank(item: dict) -> tuple:
    return item.get("last_used_on") or "", item.get("valid_from") or "", item["id"]


def first_holder(items: list[dict]) -> dict:
    """Of several current holders, the one used last is filled first; never used: the newest start."""
    return max(items, key=_holder_rank)


def further_holders(knowledge: KnowledgeBase, context: RuntimeContext) -> dict[str, list[dict]]:
    """The second, third ... current holder of each responsibility, in the order they are filled.

    A form with two crisis-contact rows needs both people (developer, 2026-11-29). An explicit
    contact choice (CLI or benchmark) keeps exactly the chosen person, so nobody else is offered.
    """
    further = {}
    for role, items in eligible_assignments(knowledge, context.as_of).items():
        if role in context.contact_selections or len(items) < 2:
            continue
        further[role] = sorted(items, key=_holder_rank, reverse=True)[1:]
    return further


def selected_assignments(knowledge: KnowledgeBase, context: RuntimeContext) -> dict[str, dict]:
    choices = eligible_assignments(knowledge, context.as_of)
    selected = {}
    for role, identifier in context.contact_selections.items():
        if role not in choices:
            raise ValueError("Unknown employee responsibility selected.")
        if identifier and not any(item["id"] == identifier for item in choices[role]):
            raise ValueError("Selected contact is no longer eligible at the reference date. Refresh the contact choices.")
    for role, items in choices.items():
        if role in context.contact_selections:
            chosen = next((item for item in items if item["id"] == context.contact_selections[role]), None)
        else:
            chosen = first_holder(items) if items else None
        if chosen:
            selected[role] = chosen
    return selected


class ResponsibilityInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    role_id: str = Field(pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
    name: str = Field(default="", max_length=200)
    aliases: list[str] = Field(default_factory=list, max_length=30)
    valid_from: date
    valid_until: date | None = None
    shared: bool = False      # older clients only: other holders are never replaced (several holders, 2026-11-29)

    @field_validator("aliases")
    @classmethod
    def safe_aliases(cls, aliases):
        if any(not term.strip() or len(term) > 100 or any(ord(c) < 32 for c in term) for term in aliases):
            raise ValueError("Responsibility wording must be non-empty ordinary text, up to 100 characters.")
        return list(dict.fromkeys(term.strip() for term in aliases))

    @model_validator(mode="after")
    def valid_period(self):
        if self.valid_until and self.valid_until < self.valid_from:
            raise ValueError("Responsibility end must not be before its start.")
        return self


class EmployeeInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    identifier: str = Field(pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
    create: bool = False
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(default="", max_length=200)
    phone: str = Field(default="", max_length=100)
    position: str = Field(default="", max_length=200)
    effective_from: date
    responsibilities: list[ResponsibilityInput] = Field(default_factory=list, max_length=40)
    reason: str = Field(min_length=1, max_length=2000)
    confirmed: bool = False

    @field_validator("name", "email", "phone", "position")
    @classmethod
    def ordinary_contact_text(cls, value):
        if any(ord(c) < 32 for c in value):
            raise ValueError("Employee contact details must be ordinary single-line text.")
        return value.strip()


def employee_change(knowledge: KnowledgeBase, request: EmployeeInput, principal: Principal,
                    *, today: date | None = None) -> KnowledgeChangeRequest:
    """Build a complete, attributed proposal; the existing service saves it."""
    if not contract_at_least(knowledge.schema_version, "1.5.0"):
        raise ValueError("Migrate the knowledge to the shared employee directory before using this form.")
    if not request.confirmed or not request.reason.strip() or not request.name.strip():
        raise ValueError("Confirm the employee information and explain the change.")
    if request.email and ("@" not in request.email or any(c.isspace() for c in request.email)):
        raise ValueError("Enter an email address or leave it blank.")
    existing = knowledge.catalog.people.get(request.identifier)
    if request.create == (existing is not None):
        raise ValueError("That employee already exists, or the selected employee no longer exists.")
    roles = [item.role_id for item in request.responsibilities]
    if len(set(roles)) != len(roles):
        raise ValueError("Choose each responsibility once in this employee form.")
    terms_in_use = {term.strip().casefold() for definition in knowledge.catalog.employee_roles.values()
                    for term in [definition.name, *definition.aliases]}
    for role in request.responsibilities:
        if role.role_id in knowledge.catalog.employee_roles:
            continue
        if any(ord(c) < 32 for c in role.name):
            raise ValueError("Responsibility names must be ordinary single-line text.")
        terms = {term.strip().casefold() for term in [role.name, *role.aliases] if term.strip()}
        if terms & terms_in_use:
            raise ValueError("That responsibility wording already exists. Select its existing responsibility.")
        terms_in_use |= terms
    today = today or date.today()
    token = uuid4().hex
    source_id = f"employee_confirmation.{token}"
    source = {"title": f"Employee confirmation: {request.name.strip()}", "kind": "internal_approval",
              "authority": "primary", "locator": "Named team confirmation in the employee record",
              "issued_on": today.isoformat(), "captured_on": today.isoformat(), "confidentiality": "internal",
              "employee_confirmation": {"actor_name": principal.display_name,
                    "recorded_at": datetime.now(timezone.utc).isoformat(), "explanation": request.reason.strip()}}
    edits = [RecordEdit(collection="sources", identifier=source_id, record=source, create=True)]
    organizations = {person.organization_id for person in knowledge.catalog.people.values()}
    if not existing and len(organizations) != 1:
        raise ValueError("The employee directory's recorded organization needs clarification before adding an employee.")
    person = existing.model_dump(mode="json") if existing else {
        "name": request.name.strip(), "organization_id": next(iter(organizations)),
        "aliases": [], "description": None, "active": True}
    person.update(name=request.name.strip(), active=True)
    edits.append(RecordEdit(collection="people", identifier=request.identifier, record=person, create=request.create))
    # Every update creates a sourced bundle. Old values retain their old periods.
    attributes = {}
    taken = set(knowledge.facts)
    for detail, value in {"name": request.name, "email": request.email, "phone": request.phone, "role": request.position}.items():
        if not value.strip():
            continue
        if contract_at_least(knowledge.schema_version, "2.0.0"):
            # The ID says what it is: this person's detail, from its effective date when an older one exists.
            fact_id = variant_id(f"person.{request.identifier}.person.{DETAILS[detail]}", taken, valid_from=request.effective_from)
            taken.add(fact_id)
        else:
            fact_id = f"person.{request.identifier}.{token}.{DETAILS[detail]}"
        attributes[detail] = fact_id
        edits.append(RecordEdit(collection="facts", identifier=fact_id, create=True, record={
            "subject": {"kind": "person", "id": request.identifier}, "predicate": f"person.{DETAILS[detail]}",
            "value": {"type": "text", "data": value.strip()}, "evidence": [{"source_id": source_id, "locator": "Employee confirmation"}],
            "approval": {"status": "approved", "owner": "management", "verified_on": today.isoformat()},
            "valid_from": request.effective_from.isoformat(), "notes": request.reason.strip(), "sensitivity": "internal"}))
    for fact_id, fact in knowledge.facts.items():
        if (fact.subject.kind != "person" or fact.subject.id != request.identifier
                or fact.predicate not in {"person.name", "person.email", "person.phone", "person.function"}
                or fact.approval.status != "approved"):
            continue
        if fact.valid_until and fact.valid_until < request.effective_from:
            continue
        if fact.valid_from and fact.valid_from > request.effective_from:
            raise ValueError("The new effective date must follow the existing employee detail period.")
        record = fact.model_dump(mode="json")
        if fact.valid_from == request.effective_from:
            record["approval"]["status"] = "retired"
        else:
            record["valid_until"] = (request.effective_from - timedelta(days=1)).isoformat()
        edits.append(RecordEdit(collection="facts", identifier=fact_id, record=record))
    replacements = {}
    for role in request.responsibilities:
        if role.valid_from < request.effective_from:
            raise ValueError("A responsibility cannot start before this contact bundle becomes effective.")
        if role.role_id not in knowledge.catalog.employee_roles:
            if not role.name.strip():
                raise ValueError("Give the new responsibility a name.")
            edits.append(RecordEdit(collection="employee_roles", identifier=role.role_id, create=True,
                                    record={"name": role.name.strip(), "aliases": role.aliases}))
            for intent_id, intent in role_intents(role.role_id, role.name.strip(), role.aliases).items():
                edits.append(RecordEdit(collection="intents", identifier=intent_id, create=True, record=intent))
        carried = []    # facts beside the contact details (a person's 24/7 availability) stay with the responsibility
        last_used = None    # and so does when this holder was last used
        for assignment_id, assignment in knowledge.employee_assignments.items():
            # Other holders of the responsibility stay: a responsibility may have several current holders.
            own = assignment.person_id == request.identifier and assignment.role_id == role.role_id
            if assignment.superseded or not own or (assignment.valid_until and assignment.valid_until < role.valid_from):
                continue
            if role.valid_until and assignment.valid_from and assignment.valid_from > role.valid_until:
                continue
            if assignment.valid_from and assignment.valid_from > role.valid_from:
                raise ValueError("The replacement must follow the existing assignment's start. Remove a planned assignment first.")
            record = assignment.model_dump(mode="json")
            if assignment.valid_from == role.valid_from:
                record["superseded"] = True
            else:
                record["valid_until"] = (role.valid_from - timedelta(days=1)).isoformat()
            replacements[assignment_id] = record
            carried.extend(assignment.additional_facts)
            last_used = max(filter(None, [last_used, assignment.last_used_on]), default=None)
        assignment_id = f"{request.identifier}.{role.role_id}.{token}"
        edits.append(RecordEdit(collection="employee_assignments", identifier=assignment_id, create=True, record={
            "person_id": request.identifier, "role_id": role.role_id, "attributes": attributes,
            "additional_facts": list(dict.fromkeys(carried)),
            **({"last_used_on": last_used.isoformat()} if last_used else {}),
            "valid_from": role.valid_from.isoformat(), "valid_until": role.valid_until.isoformat() if role.valid_until else None,
            "notes": request.reason.strip()}))
    # Removing a responsibility from the form ends its old assignment too.
    for assignment_id, assignment in knowledge.employee_assignments.items():
        if assignment.superseded or assignment.person_id != request.identifier or assignment_id in replacements:
            continue
        if assignment.valid_until and assignment.valid_until < request.effective_from:
            continue
        if assignment.valid_from and assignment.valid_from > request.effective_from:
            raise ValueError("The change must follow the existing assignment's start.")
        record = assignment.model_dump(mode="json")
        if assignment.valid_from == request.effective_from:
            record["superseded"] = True
        else:
            record["valid_until"] = (request.effective_from - timedelta(days=1)).isoformat()
        replacements[assignment_id] = record
    edits.extend(RecordEdit(collection="employee_assignments", identifier=key, record=value) for key, value in replacements.items())
    return KnowledgeChangeRequest(expected_revision=request.expected_revision, reason=request.reason,
                                  approved_for_reuse=True, edits=edits)


def deletion_edits(knowledge: KnowledgeBase, collection: str, identifier: str) -> list[RecordEdit]:
    """Remove one record or the complete owned employee bundle; validate later."""
    if collection == "people":
        if identifier not in knowledge.catalog.people:
            raise ValueError("Employee no longer exists.")
        assignments = {key: item for key, item in knowledge.employee_assignments.items() if item.person_id == identifier}
        owned = {fid for assignment in assignments.values() for fid in [*assignment.attributes.values(), *assignment.additional_facts]}
        owned |= {key for key, fact in knowledge.facts.items() if fact.subject.kind == "person" and fact.subject.id == identifier}
        elsewhere = {fid for key, assignment in knowledge.employee_assignments.items() if key not in assignments for fid in [*assignment.attributes.values(), *assignment.additional_facts]}
        owned -= elsewhere
        edits = [RecordEdit(collection="employee_assignments", identifier=key, record=None) for key in assignments]
        edits.extend(RecordEdit(collection="facts", identifier=key, record=None) for key in sorted(owned))
        edits.append(RecordEdit(collection="people", identifier=identifier, record=None))
        # Remove only unused employee confirmations, never ordinary source files.
        sources = {e.source_id for fid in owned for e in knowledge.facts[fid].evidence}
        used = {e.source_id for fid, fact in knowledge.facts.items() if fid not in owned for e in fact.evidence}
        for source_id in sources - used:
            if knowledge.sources[source_id].employee_confirmation and not any(source_id in s.supersedes for s in knowledge.sources.values()):
                edits.append(RecordEdit(collection="sources", identifier=source_id, record=None))
        return edits
    if collection == "employee_roles":
        edits = [RecordEdit(collection="intents", identifier=key, record=None) for key, intent in knowledge.intents.items()
                 if intent.selector.employee_role == identifier]
        return [*edits, RecordEdit(collection="employee_roles", identifier=identifier, record=None)]
    return [RecordEdit(collection=collection, identifier=identifier, record=None)]
