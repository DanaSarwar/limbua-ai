"""An employee's note to Knowledge becomes To review suggestions (developer, 2026-11-29).

A note may stand beside a questionnaire answer ("new telefon number of alex"
next to 123456) or stand alone in To review ("Sam is also our 24/7 contact"). One model request reads every note and proposes what it states:
a fact for a known question, a new kind of question, a person's changed detail,
or another holder of a responsibility. Python then checks each proposal with the
same rules as any learned change:

* every value is copied from the note or from the answer written beside it;
* a person's detail changes the person in all of their responsibilities
  (``learning/contacts.py``), a holder goes through ``learning/holders.py``;
* nothing is saved here. Every proposal waits in To review for the employee's
  confirmation, even a change of who is filled first.
"""

from dataclasses import dataclass
from datetime import date
import json
import re

from knowledge.employees import eligible_assignments, first_holder
from learning.capture import same_value
from learning.checks import LearningItem, plan_items
from learning.contacts import current_detail_facts
from learning.holders import HolderSwitch
from learning.understand import NEW_MEANING_TYPES, _enum, _nullable, meaning_index
from models.learning import AppliesTo, ChangeKind, LearningAction, LearningProposal, NewMeaning, ReviewChange

NOTE_REPLY_TOKENS = 4000
MAX_PER_NOTE = 5
DETAILS = {"phone": "phone", "email": "email", "position": "role"}
KINDS = ("person_detail", "holder", "fact", "new_meaning", "no_change")

NOTE_PROMPT = """An employee of the company wrote notes for the company Knowledge, which answers supplier
questionnaires. A note may stand beside a questionnaire answer (cell_question and
employee_answer show what was written there) or stand alone. Turn every lasting
company fact the notes state into one proposal:
- person_detail: an employee's own phone, email or position. Give person_id, detail
  and value ("new number of Max" beside 123456: Max's phone is 123456).
- holder: an employee holds a responsibility too, or should be named first for it
  ("Erika is also our 24/7 contact"). Give role_id and person_id; value is null.
- fact: a known meaning (meaning_id) gets this value.
- new_meaning: a lasting fact that no meaning fits; describe it and give value.
- no_change: the note only explains this one questionnaire or states nothing lasting.

Rules:
- value is copied exactly from the note or from employee_answer, never invented,
  completed or reformatted. For a yes/no meaning give "Yes" or "No".
- Use only the ids in people, roles and meanings. Several people may hold one role.
- One note may give several proposals (at most five). When unsure, use no_change.
- reason: one short sentence the employee will read."""


@dataclass(frozen=True)
class Note:
    note_id: str
    text: str
    question: str = ""          # the questionnaire cell the note was written beside
    employee_answer: str = ""


@dataclass(frozen=True)
class NoteProposal:
    note_id: str
    kind: str
    reason: str
    meaning_id: str | None = None
    new_meaning: NewMeaning | None = None
    person_id: str | None = None
    detail: str | None = None
    role_id: str | None = None
    value: str | None = None
    applies_to: AppliesTo = AppliesTo.COMPANY


@dataclass
class NoteSuggestions:
    items: list[LearningItem]
    switches: list[HolderSwitch]
    refused: list[str]          # plain reasons for proposals that could not become a suggestion


def notes_payload(notes: list[Note], knowledge, roles, *, today: date) -> dict:
    holders = eligible_assignments(knowledge, today)
    responsibilities = {person_id: sorted(role for role, items in holders.items()
                                          if any(item["person_id"] == person_id for item in items))
                        for person_id in knowledge.catalog.people}
    return {
        "run": {role: identifier for role, _, identifier in roles},
        "people": {person_id: {"name": person.name, "responsibilities": responsibilities[person_id]}
                   for person_id, person in knowledge.catalog.people.items() if person.active},
        "roles": {role_id: role.name for role_id, role in knowledge.catalog.employee_roles.items()},
        "topics": sorted(knowledge.catalog.topics), "meanings": meaning_index(knowledge),
        "notes": [{"id": note.note_id, "note": note.text, "cell_question": note.question or None,
                   "employee_answer": note.employee_answer or None} for note in notes],
    }


def notes_format(note_ids, meaning_ids, topics, people, roles, subject_roles) -> dict:
    new_meaning = {"type": "object", "additionalProperties": False,
                   "required": ["label", "topic", "subject_role", "response_type"],
                   "properties": {"label": {"type": "string", "maxLength": 120}, "topic": _enum(topics),
                                  "subject_role": _enum(subject_roles), "response_type": _enum(NEW_MEANING_TYPES)}}
    item = {"type": "object", "additionalProperties": False,
            "required": ["note_id", "kind", "reason", "meaning_id", "new_meaning", "person_id", "detail", "role_id",
                         "value", "applies_to"],
            "properties": {"note_id": _enum(note_ids), "kind": _enum(KINDS), "reason": {"type": "string", "maxLength": 200},
                           "meaning_id": _nullable(_enum(meaning_ids)), "new_meaning": _nullable(new_meaning),
                           "person_id": _nullable(_enum(people)), "detail": _nullable(_enum(DETAILS)),
                           "role_id": _nullable(_enum(roles)), "value": _nullable({"type": "string", "maxLength": 500}),
                           "applies_to": _enum(scope.value for scope in AppliesTo)}}
    return {"type": "json_schema", "json_schema": {"name": "note_proposals", "strict": True, "schema": {
        "type": "object", "additionalProperties": False, "required": ["proposals"],
        "properties": {"proposals": {"type": "array", "maxItems": MAX_PER_NOTE * len(note_ids), "items": item}}}}}


async def read_notes(notes: list[Note], *, knowledge, roles, client, configuration, today: date,
                     timeout=120) -> tuple[list[NoteProposal], list[str]]:
    """One request for all notes of one export (or one note from To review)."""
    from questionnaire.model_request import request_model
    if not notes:
        return [], []
    payload = notes_payload(notes, knowledge, roles, today=today)
    reply = await request_model(
        client=client, configuration=configuration,
        messages=[{"role": "system", "content": NOTE_PROMPT},
                  {"role": "user", "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False)}]}],
        response_format=notes_format({note.note_id for note in notes}, set(payload["meanings"]), set(payload["topics"]),
                                     set(payload["people"]), set(payload["roles"]),
                                     {role for role, _, _ in roles} | {"product"}),
        timeout=timeout, max_tokens=NOTE_REPLY_TOKENS, allow_partial=False)
    if reply.text is None:
        return [], ["note_request_failed"]
    return parse_note_proposals(reply.text, notes=notes, knowledge=knowledge)


def parse_note_proposals(reply_text, *, notes, knowledge) -> tuple[list[NoteProposal], list[str]]:
    try:
        data = json.loads(reply_text)
    except (TypeError, ValueError):
        return [], ["note_reply_unreadable"]
    known_notes = {note.note_id for note in notes}
    proposals, issues = [], []
    for item in data.get("proposals", []) if isinstance(data, dict) else []:
        try:
            proposal = NoteProposal(
                note_id=item["note_id"], kind=item["kind"], reason=str(item.get("reason") or "")[:200],
                meaning_id=item.get("meaning_id"), person_id=item.get("person_id"), detail=item.get("detail"),
                role_id=item.get("role_id"), value=(item.get("value") or None),
                new_meaning=NewMeaning(**item["new_meaning"]) if item.get("new_meaning") else None,
                applies_to=AppliesTo(item.get("applies_to", "company")))
        except (KeyError, TypeError, ValueError):
            issues.append("note_proposal_malformed")
            continue
        if proposal.note_id not in known_notes or proposal.kind not in KINDS:
            issues.append("note_proposal_unknown")
            continue
        if proposal.meaning_id is not None and proposal.meaning_id not in knowledge.intents:
            issues.append("note_proposal_unknown_meaning")
            continue
        proposals.append(proposal)
    return proposals, issues


def plan_note_suggestions(notes: list[Note], proposals: list[NoteProposal], knowledge, roles, *,
                          today: date, language: str = "en", first_number: int = 1) -> NoteSuggestions:
    """Python's checks: grounded values only, then the same planning as any learned change."""
    by_id = {note.note_id: note for note in notes}
    changes, learning, switches, refused = {}, [], [], []
    number = first_number
    for proposal in proposals:
        note = by_id[proposal.note_id]
        if proposal.kind == "no_change":
            continue
        if proposal.kind == "holder":
            switch = _holder(proposal, knowledge, today, f"NH{len(switches) + 1}")
            if isinstance(switch, str):
                refused.append(switch)
            else:
                switches.append(switch)
            continue
        if not proposal.value or not _grounded(proposal.value, note):
            refused.append(f'"{proposal.value or ""}" is not written in the note, so it is not suggested.')
            continue
        change_id = f"N{number}"
        number += 1
        question = f"Note: {note.text}"[:300]
        if proposal.kind == "person_detail":
            fact = current_detail_facts(knowledge, proposal.person_id or "", today).get(DETAILS.get(proposal.detail or "", ""))
            if fact is None:
                refused.append("The note names no known detail of an employee.")
                continue
            changes[change_id] = ReviewChange(f"note.{change_id}", "text", question, fact[1], proposal.value,
                                              ChangeKind.CHANGED, fact_ids=(fact[0],))
            learning.append(LearningProposal(change_id, LearningAction.SAVE_FACT, proposal.reason, value=proposal.value))
            continue
        changes[change_id] = ReviewChange(f"note.{change_id}", "text", question, "", proposal.value, ChangeKind.NEW)
        action = LearningAction.NEW_MEANING if proposal.kind == "new_meaning" else LearningAction.SAVE_FACT
        learning.append(LearningProposal(change_id, action, proposal.reason, meaning_id=proposal.meaning_id,
                                         new_meaning=proposal.new_meaning, value=proposal.value,
                                         applies_to=proposal.applies_to))
    items = plan_items(changes, learning, knowledge, roles, today=today, language=language) if learning else []
    return NoteSuggestions(items=items, switches=switches, refused=refused)


def _holder(proposal: NoteProposal, knowledge, today: date, switch_id: str) -> HolderSwitch | str:
    role_id, person_id = proposal.role_id, proposal.person_id
    if role_id not in knowledge.catalog.employee_roles or person_id not in knowledge.catalog.people:
        return "The note names no known responsibility or employee."
    holders = eligible_assignments(knowledge, today).get(role_id, [])
    assignment = next((item["id"] for item in holders if item["person_id"] == person_id), None)
    if assignment and first_holder(holders)["person_id"] == person_id:
        return f"{knowledge.catalog.people[person_id].name} is already filled first for {knowledge.catalog.employee_roles[role_id].name}."
    previous = knowledge.catalog.people[first_holder(holders)["person_id"]].name if holders else ""
    return HolderSwitch(switch_id, role_id, knowledge.catalog.employee_roles[role_id].name, previous, person_id,
                        knowledge.catalog.people[person_id].name, (), assignment)


def _grounded(value: str, note: Note) -> bool:
    """The value is written in the note or is the answer the note stands beside."""
    if note.employee_answer and same_value(value, note.employee_answer):
        return True
    text, wanted = _normal(note.text), _normal(value)
    if wanted and wanted in text:
        return True
    digits = re.sub(r"\D", "", value)
    return len(digits) >= 6 and digits in re.sub(r"\D", "", note.text)


def _normal(text: str) -> str:
    return " ".join(re.findall(r"\w+", text.casefold()))


async def suggest_from_notes(notes: list[Note], *, knowledge, roles, api_key, configuration, today: date,
                             language: str = "en", client=None) -> tuple[NoteSuggestions, list[str]]:
    """Read the notes with the model, then plan the suggestions with Python's checks."""
    if not notes:
        return NoteSuggestions([], [], []), []
    if client is None:
        from questionnaire.discovery import create_discovery_client
        async with create_discovery_client(api_key, configuration) as connected:
            proposals, issues = await read_notes(notes, knowledge=knowledge, roles=roles, client=connected,
                                                 configuration=configuration, today=today)
    else:
        proposals, issues = await read_notes(notes, knowledge=knowledge, roles=roles, client=client,
                                             configuration=configuration, today=today)
    return plan_note_suggestions(notes, proposals, knowledge, roles, today=today, language=language), issues
