"""Another holder of a responsibility: the employee wrote a different colleague into a contact row.

A responsibility may have several current holders (developer, 2026-11-28). When
the engine filled one holder and the employee wrote another person's details
there, nothing about either person changed:

* the person already holds the responsibility: they are now its holder used
  last, so the engine fills them first. Saved automatically with a notice
  (developer, 2026-11-29);
* the person does not hold it yet: a To review card proposes adding them as
  another holder.

Python decides this from values alone, before the model is asked: every changed
detail of the row must be that person's detail, and the name must be among
them. Anything less stays with the normal learning steps.
"""

from dataclasses import asdict, dataclass
import re
from datetime import date
from uuid import uuid4

from knowledge.changes import knowledge_revision
from knowledge.employees import eligible_assignments
from learning.contacts import NAME_PARTS, current_detail_facts, detail_matches, detail_values
from models.learning import ReviewChange
from models.maintenance import KnowledgeChangeRequest, RecordEdit


@dataclass(frozen=True)
class HolderSwitch:
    switch_id: str                 # "H1", "H2" within one questionnaire
    role_id: str
    role: str                      # "Quality", as the People page names it
    previous: str                  # who the engine filled
    person_id: str
    person: str                    # who the employee wrote
    change_ids: tuple[str, ...]
    assignment_id: str | None      # their current assignment; None when they do not hold it yet

    def as_json(self) -> dict:
        return asdict(self)


def responsibility_of(answer_id: str, knowledge) -> tuple[str, str] | None:
    """("quality", "phone") for "contact.quality.phone"; the longest role wins ("emergency.after_hours")."""
    for role_id in sorted(knowledge.catalog.employee_roles, key=len, reverse=True):
        prefix = f"contact.{role_id}."
        if answer_id.startswith(prefix):
            # "name.2" is the second holder's name: the detail is "name".
            return role_id, re.sub(r"\.\d+(?=\.|$)", "", answer_id[len(prefix):])
    return None


def holder_switches(changes: dict[str, ReviewChange], knowledge, *, today: date) -> list[HolderSwitch]:
    """The contact rows where the employee wrote another known colleague instead of the engine's holder."""
    rows: dict[str, list[tuple[str, str, ReviewChange]]] = {}
    for change_id, change in changes.items():
        found = responsibility_of(change.answer_id, knowledge)
        if found and change.final_answer.strip():
            role_id, detail = found
            rows.setdefault(role_id, []).append((change_id, detail, change))
    holders = eligible_assignments(knowledge, today)
    switches = []
    for role_id, row in _contact_rows(rows):
        if not any(detail in NAME_PARTS for _, detail, _ in row):
            continue          # without the name it could be the same person's new detail (learning/contacts.py)
        previous = _engine_person(row, knowledge)
        written = [person_id for person_id in knowledge.catalog.people
                   if person_id != previous and knowledge.catalog.people[person_id].active
                   and all(detail_matches(detail, change.final_answer, detail_values(knowledge, person_id, today))
                           for _, detail, change in row)]
        if len(written) != 1:
            continue          # nobody, or several people fit: not decided by values
        person_id = written[0]
        assignment = next((item["id"] for item in holders.get(role_id, []) if item["person_id"] == person_id), None)
        switches.append(HolderSwitch(
            f"H{len(switches) + 1}", role_id, knowledge.catalog.employee_roles[role_id].name,
            knowledge.catalog.people[previous].name if previous else "", person_id,
            knowledge.catalog.people[person_id].name, tuple(change_id for change_id, _, _ in row), assignment))
    return switches


def _contact_rows(rows: dict) -> list[tuple[str, list]]:
    """One group per written contact.

    Usually all changed cells of a responsibility are one contact, also when its
    details stand one below the other. A detail that appears twice means the form
    lists several holders (two crisis rows): those cells are then split by their
    native row, so one person's row is never judged together with the next
    person's (learning check 2026-12-01).
    """
    groups = []
    for role_id, row in rows.items():
        details = [detail for _, detail, _ in row]
        if len(details) == len(set(details)):
            groups.append((role_id, row))
            continue
        by_native_row: dict[str, list] = {}
        for item in row:
            by_native_row.setdefault(_native_row(item[2].position), []).append(item)
        groups.extend((role_id, cells) for cells in by_native_row.values())
    return groups


def _native_row(position: str) -> str:
    """"t1.r2" for the Word cell "t1.r2.c0", "s0.r4" for the sheet cell "s0.r4.c1"; anything else stays whole."""
    match = re.fullmatch(r"([ts]\d+\.r\d+)\.c\d+", position)
    return match.group(1) if match else position


def _engine_person(row, knowledge) -> str | None:
    for _, _, change in row:
        for fact_id in change.fact_ids:
            fact = knowledge.facts.get(fact_id)
            if fact is not None and fact.subject.kind == "person":
                return fact.subject.id
    return None


def switch_request(switch: HolderSwitch, knowledge, *, questionnaire: str, today: date) -> KnowledgeChangeRequest | None:
    """The Knowledge change for one switch: "used last" today, or a new assignment for a new holder.

    None when the holder is already marked as used today: nothing is left to save
    (live check 2026-11-29: a second questionnaire on the same day).
    """
    if switch.assignment_id:
        if knowledge.employee_assignments[switch.assignment_id].last_used_on == today:
            return None
        record = knowledge.employee_assignments[switch.assignment_id].model_dump(mode="json")
        record["last_used_on"] = today.isoformat()
        edit = RecordEdit(collection="employee_assignments", identifier=switch.assignment_id, record=record)
        reason = f"{switch.person} is filled first for {switch.role}: used in {questionnaire}"
    else:
        attributes = {detail: fact_id for detail, (fact_id, _) in current_detail_facts(
            knowledge, switch.person_id, today).items() if detail in {"name", "email", "phone", "role"}}
        if "name" not in attributes:
            raise ValueError(f"{switch.person} has no current name in Knowledge. Add the responsibility on the People page.")
        edit = RecordEdit(collection="employee_assignments", create=True,
                          identifier=f"{switch.person_id}.{switch.role_id}.{uuid4().hex}", record={
                              "person_id": switch.person_id, "role_id": switch.role_id, "attributes": attributes,
                              "valid_from": today.isoformat(), "last_used_on": today.isoformat(),
                              "notes": f"Added as another {switch.role} contact from {questionnaire}."})
        reason = f"{switch.person} added as another {switch.role} contact, filled first: from {questionnaire}"
    return KnowledgeChangeRequest(expected_revision=knowledge_revision(knowledge), edits=[edit],
                                  approved_for_reuse=True, reason=reason)
