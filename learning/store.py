"""Saved learning suggestions: one private file per exported questionnaire.

Suggestions must outlive the browser page and a server restart, because an
employee confirms them later in Knowledge → To review (docs/LEARNING.md). A file
keeps only the inputs: what the employee changed, the model's reading of each
change and its status. The Knowledge edit itself is planned and checked again by
Python every time the file is used (``plan_from``), so a suggestion never acts on
Knowledge that changed after it was read.

The folder ``data/learning/`` is Git-ignored: it holds company answers.
"""

from dataclasses import asdict, dataclass, field, replace
from datetime import date, datetime
from enum import Enum
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from threading import Lock

from knowledge.employees import eligible_assignments
from learning.checks import LearningItem, plan_items
from learning.holders import HolderSwitch
from learning.session import LearningPlan
from models.learning import (AppliesTo, ChangeKind, LearningAction, LearningProposal, NeverLearn, NewMeaning,
                             ReviewChange)

LEARNING_FOLDER = Path("data") / "learning"
FORMAT = 1
OPEN, SAVED, ONLY_HERE = "open", "saved", "only_here"
STATUSES = {OPEN, SAVED, ONLY_HERE}
BATCH_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")    # review IDs; never a path

_write_lock = Lock()     # one writer at a time for read-modify-write updates


@dataclass
class SavedEntry:
    """One change of the questionnaire with the model's reading and where it stands."""

    change_id: str
    change: ReviewChange
    proposal: LearningProposal
    status: str = OPEN
    event_id: str | None = None      # the History entry that saved it
    edited_answer: str | None = None # the employee's corrected answer from To review ("Change")


@dataclass
class SavedBatch:
    """Everything learning read from one exported questionnaire."""

    batch_id: str
    questionnaire: str
    read_at: str
    language: str
    roles: list[tuple[str, str, str]]
    entries: list[SavedEntry]
    unchanged: int = 0
    never_learned: int = 0
    waiting: int = 0
    issues: list[str] = field(default_factory=list)
    # Another holder written into a contact row (learning/holders.py), with "status" and "event_id".
    switches: list[dict] = field(default_factory=list)

    def statuses(self) -> dict[str, str]:
        return {**{entry.change_id: entry.status for entry in self.entries},
                **{switch["switch_id"]: switch["status"] for switch in self.switches}}


class LearningStore:
    def __init__(self, folder: Path):
        self.folder = folder

    def path(self, batch_id: str) -> Path:
        if not BATCH_ID.fullmatch(batch_id):
            raise ValueError("Unknown questionnaire.")
        return self.folder / f"{batch_id}.json"

    def write(self, batch_id: str, plan: LearningPlan, *, questionnaire: str, roles, language: str,
              read_at: datetime) -> SavedBatch:
        """Save a fresh reading. A reading never replaces suggestions that were already decided."""
        batch = SavedBatch(
            batch_id=batch_id, questionnaire=questionnaire, read_at=read_at.isoformat(), language=language,
            roles=[tuple(role) for role in roles],
            entries=[SavedEntry(item.change_id, item.change, item.proposal) for item in plan.items],
            unchanged=plan.unchanged, never_learned=plan.never_learned, waiting=plan.waiting, issues=list(plan.issues),
            switches=[{**switch.as_json(), "status": OPEN, "event_id": None} for switch in plan.switches])
        with _write_lock:
            previous = self.read(batch_id)
            if previous and any(status != OPEN for status in previous.statuses().values()):
                raise ValueError("Suggestions of this questionnaire were already decided.")
            self._write(batch)
        return batch

    def read(self, batch_id: str) -> SavedBatch | None:
        path = self.path(batch_id)
        if not path.is_file():
            return None
        return _batch_from_json(json.loads(path.read_text(encoding="utf-8")))

    def decide(self, batch_id: str, change_ids: set[str], status: str, *, event_id: str | None = None,
               edited_answer: str | None = None) -> None:
        """Record the employee's decision. Only open suggestions can be decided, and only once."""
        if status not in STATUSES - {OPEN}:
            raise ValueError("Unknown decision.")
        with _write_lock:
            batch = self.read(batch_id)
            if batch is None:
                raise ValueError("Unknown questionnaire.")
            entries = [entry for entry in batch.entries if entry.change_id in change_ids]
            switches = [switch for switch in batch.switches if switch["switch_id"] in change_ids]
            if (len(entries) + len(switches) != len(change_ids)
                    or any(entry.status != OPEN for entry in entries) or any(s["status"] != OPEN for s in switches)):
                raise ValueError("This suggestion was already decided.")
            for entry in entries:
                entry.status, entry.event_id = status, event_id
                if edited_answer is not None:
                    entry.edited_answer = edited_answer
            for switch in switches:
                switch["status"], switch["event_id"] = status, event_id
            self._write(batch)

    def batches(self) -> list[SavedBatch]:
        """Every saved reading, newest first."""
        found = [self.read(path.stem) for path in self.folder.glob("*.json") if BATCH_ID.fullmatch(path.stem)]
        return sorted((batch for batch in found if batch), key=lambda batch: batch.read_at, reverse=True)

    def _write(self, batch: SavedBatch) -> None:
        # Write a temporary file first and swap it in, so a crash never leaves half a file.
        self.folder.mkdir(parents=True, exist_ok=True)
        text = json.dumps({"format": FORMAT, **_plain(asdict(batch))}, ensure_ascii=False, indent=1) + "\n"
        with NamedTemporaryFile("w", encoding="utf-8", dir=self.folder, suffix=".tmp", delete=False) as temporary:
            temporary.write(text)
        os.replace(temporary.name, self.path(batch.batch_id))


def plan_from(batch: SavedBatch, knowledge, *, today: date, answers: dict[str, str] | None = None) -> LearningPlan:
    """Plan and check every saved suggestion again against today's Knowledge.

    The whole questionnaire is planned together, so two of its answers can never
    change the same fact. ``answers`` holds corrected answers from To review
    ("Change"): they replace the employee's answer and go through the same checks.
    """
    corrected = {entry.change_id: entry.edited_answer for entry in batch.entries if entry.edited_answer is not None}
    corrected.update(answers or {})
    changes, proposals = {}, []
    for entry in batch.entries:
        change, proposal = entry.change, entry.proposal
        if entry.change_id in corrected:
            answer = corrected[entry.change_id].strip()
            change = replace(change, final_answer=answer)
            proposal = replace(proposal, value=answer)
        changes[entry.change_id] = change
        proposals.append(proposal)
    items = plan_items(changes, proposals, knowledge, batch.roles, today=today, language=batch.language)
    return LearningPlan(items=items, issues=list(batch.issues), unchanged=batch.unchanged,
                        never_learned=batch.never_learned, waiting=batch.waiting,
                        switches=[_switch(switch, knowledge, today) for switch in batch.switches])


def _switch(saved: dict, knowledge, today: date) -> HolderSwitch:
    """A kept switch with today's assignment: the person may have become a holder since the reading."""
    holders = eligible_assignments(knowledge, today).get(saved["role_id"], [])
    assignment = next((item["id"] for item in holders if item["person_id"] == saved["person_id"]), None)
    fields = {key: value for key, value in saved.items() if key not in {"status", "event_id"}}
    return HolderSwitch(**{**fields, "change_ids": tuple(fields["change_ids"]), "assignment_id": assignment})


@dataclass
class Suggestion:
    """An open suggestion that still passes the checks, as To review shows it."""

    batch: SavedBatch
    item: LearningItem | None = None
    switch: HolderSwitch | None = None                          # another holder written into a contact row
    repeats: list["Suggestion"] = field(default_factory=list)   # the same change in other questionnaires

    @property
    def suggestion_id(self) -> str:
        return self.switch.switch_id if self.switch else self.item.change_id


def open_suggestions(store: LearningStore, knowledge, *, today: date) -> list[Suggestion]:
    """Every open suggestion that can be saved today, newest questionnaire first.

    The same change made in several questionnaires (same fact, same value) is
    shown once, with the other questionnaires as repeats: saving it decides them all.
    """
    shown: dict[str, Suggestion] = {}
    for batch in store.batches():
        statuses = batch.statuses()
        if OPEN not in statuses.values():
            continue
        plan = plan_from(batch, knowledge, today=today)
        found = [Suggestion(batch, item=item) for item in plan.items
                 if statuses[item.change_id] == OPEN and item.outcome == "save"]
        found += [Suggestion(batch, switch=switch) for switch in plan.switches if statuses[switch.switch_id] == OPEN]
        for suggestion in found:
            key = _same_change(suggestion)
            if key in shown:
                shown[key].repeats.append(suggestion)
            else:
                shown[key] = suggestion
    return list(shown.values())


def _same_change(suggestion: Suggestion) -> str:
    """What makes two suggestions the same: the fact they would save and its value, or the holder."""
    if suggestion.switch:
        return json.dumps(["holder", suggestion.switch.role_id, suggestion.switch.person_id])
    item = suggestion.item
    if item.contact:
        return json.dumps(["contact", item.contact["person_id"], item.contact["detail"], item.contact["value"]])
    fact = item.fact or {}
    return json.dumps([fact.get("subject"), fact.get("predicate"), fact.get("scope"), fact.get("value")], sort_keys=True)


def _plain(value):
    """JSON-ready copy: enums become their text, tuples become lists."""
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _batch_from_json(data: dict) -> SavedBatch:
    if data.get("format") != FORMAT:
        raise ValueError("Saved learning suggestions have an unknown format.")
    entries = [SavedEntry(entry["change_id"], _change(entry["change"]), _proposal(entry["proposal"]),
                          entry["status"], entry.get("event_id"), entry.get("edited_answer"))
               for entry in data["entries"]]
    return SavedBatch(
        batch_id=data["batch_id"], questionnaire=data["questionnaire"], read_at=data["read_at"],
        language=data["language"], roles=[tuple(role) for role in data["roles"]], entries=entries,
        unchanged=data["unchanged"], never_learned=data["never_learned"], waiting=data["waiting"],
        issues=list(data["issues"]), switches=data.get("switches", []))


def _change(data: dict) -> ReviewChange:
    return ReviewChange(**{**data, "change": ChangeKind(data["change"]), "fact_ids": tuple(data["fact_ids"]),
                           "never_learn": NeverLearn(data["never_learn"]) if data["never_learn"] else None})


def _proposal(data: dict) -> LearningProposal:
    meaning = data["new_meaning"]
    return LearningProposal(**{**data, "action": LearningAction(data["action"]),
                               "applies_to": AppliesTo(data["applies_to"]),
                               "new_meaning": NewMeaning(**meaning) if meaning else None})
