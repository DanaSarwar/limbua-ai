"""Learning a changed contact detail: the person changes, in every responsibility at once.

An employee is one person with one name, email, phone and position. Each
responsibility (emergency contact, purchasing, ...) points to that person's
details, so a questionnaire that asks for the 24/7 contact gets the same phone
as one that asks for purchasing. When an employee corrects a phone, email or
position that the engine filled from a person, Python plans the same change
the People page makes (``knowledge.employees.employee_change``): a new set of
details from today, used by all of the person's current responsibilities. The
old details stay in History.

A changed name is never learned: writing another name is a different person
(a contact swap) or a rename, both decided on the person's page.
"""

from datetime import date
import re

from knowledge.base import _fact_is_usable, format_fact_value
from knowledge.changes import knowledge_revision
from knowledge.employees import DETAILS, EmployeeInput, ResponsibilityInput, eligible_assignments, employee_change
from learning.capture import same_value
from models.knowledge import RuntimeContext

LEARNED_DETAILS = {"phone": "phone", "email": "email", "role": "position"}
PHONE = re.compile(r"\+?[\d\s()./-]{6,40}")
NAME_PARTS = {"name", "name.first_name", "name.last_name"}
TITLES = re.compile(r"^(?:(?:mr|mrs|ms|dr|herr|frau)\.?\s+)+", re.IGNORECASE)


class ContactRefused(ValueError):
    """A contact change that is not learned; the reason is shown to the employee."""


def person_detail(knowledge, fact_ids) -> tuple[str, str] | None:
    """(person, detail) when the engine's answer came from a person's contact detail."""
    for fact_id in fact_ids:
        fact = knowledge.facts.get(fact_id)
        if fact is None or fact.subject.kind != "person":
            continue
        for assignment in knowledge.employee_assignments.values():
            detail = next((key for key, value in assignment.attributes.items() if value == fact_id), None)
            if detail:
                return fact.subject.id, detail
        detail = next((key for key, name in DETAILS.items() if fact.predicate == f"person.{name}"), None)
        return fact.subject.id, detail or "other"
    return None


def contact_title(knowledge, fact_ids) -> str:
    """ "Max Mustermann · phone" when the engine answered with a person's detail, else ""."""
    holder = person_detail(knowledge, fact_ids)
    if not holder:
        return ""
    person_id, detail = holder
    return f'{knowledge.catalog.people[person_id].name} · {LEARNED_DETAILS.get(detail, detail)}'


def plan_contact(person_id: str, detail: str, answer: str, knowledge, *, today: date) -> dict | None:
    """The planned change of one person's detail; None when Knowledge already says so everywhere.

    Raises ContactRefused when the change is not learned.
    """
    person = knowledge.catalog.people[person_id]
    if detail not in LEARNED_DETAILS:
        raise ContactRefused(f"A different name is another person or a rename. Change it on {person.name}'s page under People.")
    value = " ".join(answer.split())
    _check_value(detail, value)
    other = written_by_another_person(person_id, detail, value, knowledge, today=today)
    if other:
        # Another colleague's detail is a different contact, never this person's new detail.
        raise ContactRefused(f"This is {other}'s {LEARNED_DETAILS[detail]}, so another person was written here. "
                             f"{person.name}'s details stay as they are.")
    roles = current_roles(knowledge, person_id, today)
    if not roles:
        raise ContactRefused(f"{person.name} holds no current responsibility. Change it on the page under People.")
    old_values = list(dict.fromkeys(item[detail] for item in roles.values() if item.get(detail)))
    if old_values and all(same_value(old, value) for old in old_values):
        return None
    return {"person_id": person_id, "person": person.name, "detail": detail, "value": value,
            "roles": list(roles), "role_names": [knowledge.catalog.employee_roles[role].name for role in roles],
            "replaces": old_values}


def current_roles(knowledge, person_id: str, today: date) -> dict[str, dict]:
    """The person's current responsibilities with the details each one answers with today."""
    return {role: item for role, items in eligible_assignments(knowledge, today).items()
            for item in items if item["person_id"] == person_id}


def current_details(knowledge, person_id: str, today: date) -> dict[str, str]:
    """name, email, phone and role as the People page holds them: the person's own current details."""
    details = {detail: value for detail, (_, value) in current_detail_facts(knowledge, person_id, today).items()}
    details.setdefault("name", knowledge.catalog.people[person_id].name)
    return details


def current_detail_facts(knowledge, person_id: str, today: date) -> dict[str, tuple[str, str]]:
    """detail -> (fact ID, value) of the person's current details."""
    context = RuntimeContext(roles={}, as_of=today, completion_date=today)
    found: dict[str, tuple[date, str, str]] = {}
    for fact_id, fact in knowledge.facts.items():
        if fact.subject.kind != "person" or fact.subject.id != person_id or not _fact_is_usable(fact, context):
            continue
        detail = next((key for key, name in DETAILS.items() if fact.predicate == f"person.{name}"), None)
        start = fact.valid_from or date.min
        if detail and (detail not in found or start > found[detail][0]):
            found[detail] = (start, fact_id, format_fact_value(fact.value, "en"))
    details = {detail: (fact_id, value) for detail, (_, fact_id, value) in found.items()}
    # Details only recorded on a responsibility (older imports) still belong to the person.
    for item in current_roles(knowledge, person_id, today).values():
        for detail, fact_id in item["fact_ids"].items():
            if detail not in details:
                details[detail] = (fact_id, item["position" if detail == "role" else detail])
    return details


def contact_request(knowledge, contact: dict, principal, *, reason: str, today: date):
    """The People page's change for this person: new details from today for all current responsibilities."""
    details = current_details(knowledge, contact["person_id"], today)
    details[contact["detail"]] = contact["value"]
    request = EmployeeInput(
        expected_revision=knowledge_revision(knowledge), identifier=contact["person_id"],
        name=details["name"], email=details.get("email", ""), phone=details.get("phone", ""),
        position=details.get("role", ""), effective_from=today, reason=reason, confirmed=True,
        responsibilities=[ResponsibilityInput(role_id=role, valid_from=today) for role in contact["roles"]])
    return employee_change(knowledge, request, principal, today=today)


def summary(contact: dict) -> str:
    wording = LEARNED_DETAILS[contact["detail"]]
    return (f'Change {contact["person"]}\'s {wording} to "{contact["value"]}" for all '
            f'{len(contact["roles"])} responsibilities: {", ".join(contact["role_names"])}')


def _check_value(detail: str, value: str) -> None:
    if detail == "phone" and (not PHONE.fullmatch(value) or len(re.sub(r"\D", "", value)) < 6):
        raise ContactRefused("This does not look like a phone number.")
    if detail == "email" and (value.count("@") != 1 or " " in value or "." not in value.split("@")[1]):
        raise ContactRefused("This does not look like an email address.")
    if not value or len(value) > 200:
        raise ContactRefused("The answer is empty or too long for a contact detail.")


def detail_values(knowledge, person_id: str, today: date) -> dict[str, set[str]]:
    """Every current value of each detail: the person's own and those on their responsibilities
    (older imports keep a mobile on the emergency role and an office number on the person)."""
    values: dict[str, set[str]] = {detail: {value} for detail, value in current_details(knowledge, person_id, today).items()}
    for item in current_roles(knowledge, person_id, today).values():
        for detail in DETAILS:
            value = item.get("position" if detail == "role" else detail)
            if value:
                values.setdefault(detail, set()).add(value)
    return values


def detail_matches(detail: str, written: str, values: dict[str, set[str]]) -> bool:
    """Whether a written value is this detail of a person ("Ms. Erika Mustermann" is her name)."""
    written = TITLES.sub("", written.strip())
    if detail in NAME_PARTS:
        names = [TITLES.sub("", name) for name in values.get("name", ())]
        if detail == "name":
            return any(name and same_value(written, name) for name in names)
        return bool(written) and any(same_value(written, part) for name in names for part in name.split())
    return any(value and same_value(written, value) for value in values.get(detail, ()))


def written_by_another_person(person_id: str, detail: str, value: str, knowledge, *, today: date) -> str | None:
    """The other employee whose detail this value is ("Erika Mustermann"), or None."""
    for other_id, other in knowledge.catalog.people.items():
        if other_id != person_id and other.active and detail_matches(detail, value, detail_values(knowledge, other_id, today)):
            return other.name
    return None
