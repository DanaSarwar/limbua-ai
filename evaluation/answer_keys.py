"""Answer keys: what a correctly filled questionnaire contains.

A key is built once per questionnaire by comparing the blank form with the
version an employee filled in. The developer then reviews it. When two
references disagree, the most recently filled one wins.

Each slot of the blank form ends up in exactly one list of the key:

- ``answers``: text the reference wrote, plus the Knowledge facts with the same value;
- ``choices``: checkbox groups and which boxes the reference ticked;
- ``manual``: fields that must stay blank for a person (signatures, stamps, bank data);
- ``blank``: slots the reference left empty;
- ``todo``: slots not reviewed yet (for references that are only available as PDF).

Keys live in ``evaluation/keys/`` of the data root (``knowledge/locations.py``) and are evaluation data only. The application
never reads them, so they cannot become a hidden answer database.
"""

from datetime import date
import json
from pathlib import Path
import re

from evaluation.compare import CORRECT, as_boolean, as_date, compare
from ingestion.slots import added_text, read_layout, read_values, text_at
from knowledge.locations import data_root

SCHEMA_VERSION = 1

# Signature and stamp lines: manual when the reference typed nothing there.
_SIGNATURE_LABEL = re.compile(r"unterschrift|signatur|signed by|\bstamp|stempel", re.I)
# Bank details always stay manual: the application never fills them.
_BANK_LABEL = re.compile(r"\biban\b|\bbic\b|\bswift\b|\bbank", re.I)
_DATE_LABEL = re.compile(r"\bdat(e|um)\b", re.I)
_NOT_COMPLETION_DATE = re.compile(r"valid|expir|gültig|\bbis\b|until|issue|ausstell|birth|geburt|seit|since", re.I)


def keys_folder() -> Path:
    """The answer keys of the configured company (``knowledge/locations.py``)."""
    return data_root() / "evaluation" / "keys"


def key_path(name: str) -> Path:
    return keys_folder() / f"{name}.json"


def load_key(name: str) -> dict:
    key = json.loads(key_path(name).read_text(encoding="utf-8"))
    if key.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"Answer key {name} uses an unknown schema version.")
    return key


def save_key(name: str, key: dict, *, overwrite: bool = False) -> Path:
    path = key_path(name)
    if path.exists() and not overwrite:
        existing = json.loads(path.read_text(encoding="utf-8"))
        if existing.get("status") == "reviewed":
            raise FileExistsError(f"{path} is already reviewed. Use --force to replace it.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(key, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def build_key(name: str, blank: Path, reference: Path | None = None, *,
              held_out: bool = False, knowledge_values=None) -> dict:
    """Draft a key from a blank form and, if available, a filled DOCX/XLSX reference.

    ``knowledge_values`` maps fact IDs to their current display values. It is
    loaded from the live Knowledge when not given (tests pass a small dict).
    """
    layout = read_layout(blank)
    blank_values = read_values(blank)
    reference_values = read_values(reference, same_sheet_as=blank) if reference else None
    if knowledge_values is None:
        knowledge_values = current_fact_values()

    key = {
        "schema_version": SCHEMA_VERSION,
        "form": name,
        "blank_file": _relative(blank),
        "reference_file": _relative(reference) if reference else None,
        "reference_date": _document_date(reference) if reference else None,
        "status": "draft",
        "held_out": held_out,
        "notes": "",
        "answers": [], "choices": [], "manual": [], "blank": [], "todo": [],
    }

    for slot in layout.text_slots:
        if reference_values is None:
            key["todo"].append({"slot": slot.slot_id, "question": slot.question})
            continue
        written = added_text(text_at(blank_values, slot.slot_id), text_at(reference_values, slot.slot_id))
        if _BANK_LABEL.search(slot.question) or (not written and _SIGNATURE_LABEL.search(slot.question)):
            # A signature or stamp is never typed text. When the reference typed
            # something into such a line (for example the position), it is an answer.
            key["manual"].append({"slot": slot.slot_id, "question": slot.question})
        elif not written:
            key["blank"].append(slot.slot_id)
        else:
            key["answers"].append({
                "slot": slot.slot_id,
                "question": slot.question,
                "expect": written,
                "type": _answer_type(slot.question, written),
                "facts": matching_facts(written, knowledge_values),
            })

    for group in layout.choice_groups:
        ticked = None
        if reference_values is not None:
            ticked = [choice.slot_id for choice in group.slots
                      if reference_values.selected.get(choice.slot_id)
                      and not blank_values.selected.get(choice.slot_id)]
        key["choices"].append({
            "group": group.region_id,
            "question": group.question,
            "options": {choice.slot_id: choice.option for choice in group.slots},
            "expect": ticked,
        })
    return key


def matching_facts(text: str, knowledge_values: dict[str, list[str]], limit: int = 5) -> list[str]:
    """Facts whose current value says the same as the reference text.

    Yes/No answers are not linked: hundreds of facts have the value "Yes", so a
    link would say nothing. Both directions must match, so a short fact such
    as a town name does not match a whole address.
    """
    if as_boolean(text) is not None:
        return []
    found = []
    for fact_id, values in knowledge_values.items():
        if any(compare(text, value) == CORRECT and compare(value, text) == CORRECT for value in values):
            found.append(fact_id)
            if len(found) == limit:
                break
    return found


def current_fact_values(knowledge=None) -> dict[str, list[str]]:
    """Display values of every fact in Knowledge (the live file unless given), in English and German."""
    from knowledge.base import format_fact_value, load_knowledge_base
    knowledge = knowledge or load_knowledge_base()
    values = {}
    for fact_id, fact in knowledge.facts.items():
        rendered = {format_fact_value(fact.value, language) for language in ("en", "de")}
        values[fact_id] = sorted(value for value in rendered if value)
    return values


def review_notes(key: dict) -> list[str]:
    """Lines for the developer: answers that no current Knowledge fact supports."""
    notes = []
    for answer in key["answers"]:
        if not answer["facts"] and as_boolean(answer["expect"]) is None and answer["type"] == "text":
            notes.append(f"{answer['slot']:<22} {answer['question'][:50]!r:<54} -> {answer['expect'][:70]!r}")
    return notes


def _answer_type(question: str, written: str) -> str:
    if _DATE_LABEL.search(question) and not _NOT_COMPLETION_DATE.search(question) and as_date(written):
        return "completion_date"     # any date is fine: it is the day the form is filled in
    return "text"


def _document_date(path: Path) -> str | None:
    """When the reference was last saved, used for "the newest reference wins"."""
    modified = None
    try:
        if path.suffix.lower() == ".docx":
            from docx import Document
            modified = Document(path).core_properties.modified
        elif path.suffix.lower() == ".xlsx":
            from openpyxl import load_workbook
            book = load_workbook(path, read_only=True)
            modified = book.properties.modified
            book.close()
    except Exception:  # an unreadable date must not stop key building
        modified = None
    if isinstance(modified, date):
        return modified.date().isoformat() if hasattr(modified, "date") else modified.isoformat()
    return None


def _relative(path: Path) -> str:
    path = Path(path).resolve()
    root = data_root()
    try:
        return str(path.relative_to(root))
    except ValueError:
        return str(path)


def apply_answers(key: dict, reviewed: dict, knowledge_values=None) -> dict:
    """Fill a todo key with answers read from a reference PDF.

    ``reviewed`` looks like::

        {"answers": {"t0.r1.c1": "Wolkenbohne GmbH",
                     "t0.r9.c1": {"expect": "18.10.2023", "type": "completion_date"}},
         "choices": {"t3.r2": ["Yes"]},          # option captions or slot IDs
         "manual": ["t9.r1.c1"],
         "keep_todo": ["s0.r39", "s0.r44.c0"]}   # whole rows or single slots

    Every todo slot that is not mentioned becomes ``blank``; every choice row
    that is not mentioned expects no ticked box. ``keep_todo`` lists slots
    that could not be read from the reference (for example drawn tick marks);
    they stay unscored instead of wrongly expecting a blank.
    """
    if knowledge_values is None:
        knowledge_values = current_fact_values()
    keep = reviewed.get("keep_todo", [])

    def kept(slot):
        return any(slot == item or slot.startswith(item + ".") for item in keep)

    todo = {item["slot"]: item["question"] for item in key["todo"]}
    unknown = (set(reviewed.get("answers", {})) | set(reviewed.get("manual", []))) - set(todo)
    if unknown:
        raise ValueError(f"Not todo slots of this key: {sorted(unknown)}")
    for slot, value in reviewed.get("answers", {}).items():
        entry = value if isinstance(value, dict) else {"expect": value}
        expect = entry["expect"]
        key["answers"].append({
            "slot": slot, "question": todo[slot], "expect": expect,
            "type": entry.get("type") or _answer_type(todo[slot], expect),
            "facts": matching_facts(expect, knowledge_values),
            **({"accept": entry["accept"]} if entry.get("accept") else {}),
        })
    for slot in reviewed.get("manual", []):
        key["manual"].append({"slot": slot, "question": todo[slot]})
    used = set(reviewed.get("answers", {})) | set(reviewed.get("manual", []))
    key["blank"].extend(slot for slot in todo if slot not in used and not kept(slot))
    key["todo"] = [{"slot": slot, "question": question} for slot, question in todo.items()
                   if slot not in used and kept(slot)]

    chosen = reviewed.get("choices", {})
    groups = {group["group"]: group for group in key["choices"]}
    if set(chosen) - set(groups):
        raise ValueError(f"Unknown choice rows: {sorted(set(chosen) - set(groups))}")
    for group in key["choices"]:
        picks = chosen.get(group["group"], [])
        by_caption = {caption.casefold(): slot for slot, caption in group["options"].items()}
        expect = []
        for pick in picks:
            slot = pick if pick in group["options"] else by_caption.get(pick.casefold())
            if slot is None:
                raise ValueError(f"{group['group']}: no option {pick!r} in {list(group['options'].values())}")
            expect.append(slot)
        group["expect"] = expect
    key["notes"] = (key.get("notes") or "") + " Answers read from the reference PDF."
    return key
