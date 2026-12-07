"""Score an answer from newer Knowledge as correct when it updates the reference's value.

An older reference questionnaire can name a contact or value that the company
has since replaced. An employee filling the same form today would write the
current value, so the engine should not be marked wrong for doing the same.

The rule is narrow on purpose. The engine's answer counts as an update only when:

* it came from a current Knowledge fact (the engine trace names that fact), and
* the reference's value is the value of another fact with the **same meaning**
  (the same predicate for the same subject, or the same employee responsibility
  and detail, for example "emergency contact name"), and
* that other fact's evidence is not newer than the fact that was used.

So an emergency-contact slot filled with the quality contact is still wrong:
those are different responsibilities.
"""

from dataclasses import dataclass

from evaluation.compare import CORRECT, best_match
from questionnaire.semantics import SALUTATION

# Contact predicates on entities: contact.<role>.<detail>, for example
# contact.emergency.after_hours.name. Their meaning is the responsibility, not the company.
CONTACT_PREFIX = "contact."


@dataclass(frozen=True)
class KnowledgeHistory:
    values: dict[str, list[str]]          # fact id -> display values
    meanings: dict[str, frozenset]        # fact id -> what the fact means (see _meanings)
    dates: dict[str, str]                 # fact id -> newest evidence date (ISO), "" when unknown


def load_history() -> KnowledgeHistory:
    from knowledge.base import format_fact_value, load_knowledge_base
    knowledge = load_knowledge_base()
    values = {}
    for fact_id, fact in knowledge.facts.items():
        rendered = {format_fact_value(fact.value, language) for language in ("en", "de")}
        values[fact_id] = sorted(value for value in rendered if value)
    return history_from(knowledge, values)


def history_from(knowledge, values) -> KnowledgeHistory:
    meanings = {fact_id: set() for fact_id in knowledge.facts}
    for fact_id, fact in knowledge.facts.items():
        if fact.predicate.startswith(CONTACT_PREFIX):
            role, _, detail = fact.predicate[len(CONTACT_PREFIX):].rpartition(".")
            meanings[fact_id].add(("role", role, detail))
        elif not fact.predicate.startswith("person."):
            meanings[fact_id].add(("fact", fact.subject.kind, fact.subject.id, fact.predicate))
    # A person's details mean the responsibilities they were recorded for.
    for assignment in knowledge.employee_assignments.values():
        for detail, fact_id in assignment.attributes.items():
            if fact_id in meanings:
                meanings[fact_id].add(("role", assignment.role_id, detail))
    issued = {identifier: source.issued_on.isoformat() if getattr(source, "issued_on", None) else ""
              for identifier, source in knowledge.sources.items()}
    dates = {fact_id: max((issued.get(item.source_id, "") for item in fact.evidence), default="")
             for fact_id, fact in knowledge.facts.items()}
    return KnowledgeHistory(values, {key: frozenset(value) for key, value in meanings.items()}, dates)


def renamed_fact_ids() -> dict[str, str]:
    """Old -> current fact IDs from every recorded contract migration (data/migrations).

    Saved run traces keep the IDs they were recorded with; scoring them later must
    translate those IDs, or a renamed fact would look unknown.
    """
    import json
    from knowledge.locations import data_root
    mapping: dict[str, str] = {}
    for path in sorted((data_root() / "data" / "migrations").glob("contract-*-fact-ids.json")):
        mapping.update(json.loads(path.read_text(encoding="utf-8"))["fact_ids"])
    return mapping


def is_update(found: str, expected: str, used_fact_ids, history: KnowledgeHistory) -> bool:
    """True when ``found`` is current Knowledge replacing the reference's older ``expected`` value."""
    for used in used_fact_ids:
        if used not in history.meanings or not _matches(found, history.values.get(used, [])):
            continue
        for other, meanings in history.meanings.items():
            if other == used or not meanings & history.meanings[used]:
                continue
            if history.dates.get(other, "") > history.dates.get(used, ""):
                continue                      # the reference's value has newer evidence: no update
            if _matches(expected, history.values.get(other, [])):
                return True
    return False


def _matches(text: str, values) -> bool:
    """The whole value, or one word of a name ("Mustermann" in "Mr. Max Mustermann")."""
    if best_match(text, values) == CORRECT:
        return True
    words = [word for value in values for word in value.split() if not SALUTATION.match(word)]
    return len(text.split()) == 1 and best_match(text, words) == CORRECT
