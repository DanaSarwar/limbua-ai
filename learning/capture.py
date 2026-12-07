"""Steps 1 and 2 of learning: what did the employee change, position by position?

The engine's draft (all its proposals written) and the exported file are read at
every answer position of the blank form, with the same native readers the
scorecard uses. Python only compares values here; what a change *means* is the
model's job in the next step.
"""

from datetime import date, datetime
from pathlib import Path
import re
from typing import Mapping

from ingestion.inventory import inventory_document
from ingestion.slots import added_text, read_layout, read_values, text_slot_id
from models.learning import ChangeKind, NeverLearn, ReviewChange
from questionnaire.interpretation import PROTECTED_QUESTION

# Facts the engine creates for one run only; an answer built on them is never learned.
RUN_FACT_PREFIXES = ("runtime.", "questionnaire.")
DATE_FORMATS = ("%d.%m.%Y", "%d/%m/%Y", "%Y-%m-%d", "%d.%m.%y", "%d-%m-%Y", "%m/%d/%Y")
PHONE_LIKE = re.compile(r"^[+\d\s()./-]{6,}$")


def capture_changes(blank: Path, draft: Path, exported: Path, *,
                    field_targets: Mapping[int, tuple[str, ...]],
                    field_facts: Mapping[int, tuple[str, ...]],
                    today: date | None = None) -> list[ReviewChange]:
    """Compare the engine's draft with the exported file at every answer position.

    ``field_targets`` maps each engine question to its native target IDs and
    ``field_facts`` to the Knowledge facts of its draft answer, so a change can
    be traced back to what the engine used.
    """
    today = today or date.today()
    layout = read_layout(blank)
    before, engine, final = read_values(blank), read_values(draft, same_sheet_as=blank), \
        read_values(exported, same_sheet_as=blank)
    fields_at = field_of_position(blank, field_targets)

    changes = []
    for slot in layout.text_slots:
        blank_text = before.texts.get(slot.slot_id, "")
        engine_answer = added_text(blank_text, engine.texts.get(slot.slot_id, ""))
        final_answer = added_text(blank_text, final.texts.get(slot.slot_id, ""))
        changes.append(_change(slot.slot_id, "text", slot.question, engine_answer, final_answer,
                               fields_at.get(slot.slot_id), field_facts, today))
    for group in layout.choice_groups:
        engine_answer = _ticked(group, engine.selected)
        final_answer = _ticked(group, final.selected)
        field_index = next((fields_at[choice.slot_id] for choice in group.slots
                            if choice.slot_id in fields_at), None)
        changes.append(_change(group.region_id, "choice", group.question, engine_answer, final_answer,
                               field_index, field_facts, today))
    return changes


def field_of_position(blank: Path, field_targets) -> dict[str, int]:
    """Text slot or choice target -> the engine question that wrote there."""
    inventory = inventory_document(blank)
    sources = {source.source_id: source for source in inventory.sources}
    targets = {target.target_id: target for target in inventory.targets}
    positions = {}
    for index, target_ids in field_targets.items():
        for target_id in target_ids:
            target = targets.get(target_id)
            if target is None:
                continue
            positions[target_id] = index
            if target.source_id in sources:
                positions.setdefault(text_slot_id(target.source_id, sources), index)
    return positions


def _ticked(group, selected) -> str:
    """The ticked options of one row, in document order ("Yes", "Yes, Halal")."""
    return ", ".join(choice.option or choice.slot_id for choice in group.slots if selected.get(choice.slot_id))


def _change(position, kind, question, engine_answer, final_answer, field_index, field_facts, today) -> ReviewChange:
    fact_ids = tuple(field_facts.get(field_index, ())) if field_index is not None else ()
    return ReviewChange(
        position=position, kind=kind, question=question,
        engine_answer=engine_answer, final_answer=final_answer,
        change=classify(engine_answer, final_answer),
        field_index=field_index, fact_ids=fact_ids,
        never_learn=never_learn(question, final_answer, fact_ids, today),
    )


def classify(engine_answer: str, final_answer: str) -> ChangeKind:
    """Sort one position by comparing values only, never by meaning."""
    engine_answer, final_answer = engine_answer.strip(), final_answer.strip()
    if engine_answer == final_answer:
        return ChangeKind.UNCHANGED
    if not engine_answer:
        return ChangeKind.NEW
    if not final_answer:
        return ChangeKind.CLEARED
    if same_value(engine_answer, final_answer):
        return ChangeKind.FORMAT_ONLY
    return ChangeKind.CHANGED


def same_value(first: str, second: str) -> bool:
    """Equal apart from writing: capitals, spaces, punctuation, phone or date format."""
    if _words(first) == _words(second):
        return True
    # Dates first: "25.11.2026" also looks like a phone number, but its digits
    # are in a different order than "2026-11-25".
    first_date, second_date = as_date(first), as_date(second)
    if first_date is not None or second_date is not None:
        return first_date == second_date
    if PHONE_LIKE.match(first) and PHONE_LIKE.match(second):
        return _same_phone(first, second)
    return False


def _same_phone(first: str, second: str) -> bool:
    """"+49 30 23125 101" and "030 23125 101" are one number: national format replaces the country code with a 0."""
    if _digits(first) == _digits(second):
        return True
    for national, international in ((first, second), (second, first)):
        local, written = _digits(national), international.strip()
        if not local.startswith("0") or local.startswith("00") or len(local) < 7:
            continue
        match = re.match(r"^(?:\+|00)(\d{1,3})(?=[\s()./-])", written)
        codes = [match.group(1)] if match else (
            [_digits(written)[2 if written.startswith("00") else 0:][:size] for size in (1, 2, 3)]
            if written.startswith(("+", "00")) else [])
        full = _digits(written)[2 if written.startswith("00") else 0:]
        if any(full == code + local[1:] for code in codes):
            return True
    return False


def never_learn(question: str, final_answer: str, fact_ids, today: date) -> NeverLearn | None:
    """Answers that belong to this questionnaire only, whatever was written."""
    if PROTECTED_QUESTION.search(question):
        return NeverLearn.PROTECTED
    if any(fact_id.startswith(RUN_FACT_PREFIXES) for fact_id in fact_ids):
        return NeverLearn.RUN_VALUE
    if as_date(final_answer) == today:
        return NeverLearn.DATE_OF_FILLING
    return None


def as_date(text: str) -> date | None:
    text = text.strip()
    for pattern in DATE_FORMATS:
        try:
            return datetime.strptime(text, pattern).date()
        except ValueError:
            continue
    return None


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", text.casefold())


def _digits(text: str) -> str:
    return re.sub(r"\D", "", text)
