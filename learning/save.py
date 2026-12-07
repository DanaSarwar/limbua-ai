"""Step 6 of learning: save what the employee chose, with a small learning report as evidence.

The report (who, when, which questionnaire, and per change the question and both
answers) is written to ``data/evidence/learned/`` and registered as a source with
its checksum. Every chosen fact cites it. The whole export is one maintenance
save, so History shows one entry that can be undone; if the save fails, the
report file is removed again.
"""

from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from knowledge.changes import knowledge_revision
from learning.checks import REPORT_SOURCE, LearningItem
from learning.contacts import contact_request
from models.maintenance import KnowledgeChangeRequest, RecordEdit

LEARNED_FOLDER = Path("data") / "evidence" / "learned"


def learning_report(items: list[LearningItem], *, questionnaire: str, employee: str, exported_at: datetime) -> dict:
    """The evidence document: only what was saved, never the whole questionnaire."""
    return {
        "questionnaire": questionnaire, "employee": employee, "exported_at": exported_at.isoformat(),
        "changes": [{"number": number, "question": item.change.question,
                     "engine_answer": item.change.engine_answer, "employee_answer": item.change.final_answer,
                     "saved_as": item.fact_id, "replaces": item.replaces, "reason": item.proposal.reason}
                    for number, item in enumerate(items, start=1)],
    }


def save_learning(store, items: list[LearningItem], *, questionnaire: str, principal,
                  today: date | None = None, allow_new_meanings: bool = False) -> dict:
    """Save the chosen items in one History entry. Returns the maintenance result."""
    today = today or date.today()
    chosen = [item for item in items if item.outcome == "save"]
    if not chosen:
        raise ValueError("Choose at least one change to save.")
    if any(item.meaning for item in chosen) and not allow_new_meanings:
        raise ValueError("New question meanings need the developer's permission.")
    knowledge = store.load()
    token = uuid4().hex[:8]
    relative = Path("learned") / f"{today.isoformat()}-{token}.json"
    report_path = store.root / "data" / "evidence" / relative
    report = learning_report(chosen, questionnaire=questionnaire, employee=principal.display_name,
                             exported_at=datetime.now(timezone.utc))
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    source_id = f"learned.{today.isoformat()}.{token}"
    try:
        request = KnowledgeChangeRequest(
            expected_revision=knowledge_revision(knowledge), approved_for_reuse=True,
            reason=f"Learned from {questionnaire} ({len(chosen)} change{'s' if len(chosen) != 1 else ''})",
            edits=[_source_edit(source_id, relative, report_path, questionnaire, principal.display_name, today),
                   *_edits(chosen, knowledge, source_id),
                   *_contact_edits(chosen, knowledge, questionnaire, principal, today)])
        if allow_new_meanings:
            return store.extend_meanings(request, principal, today=today)
        return store.save(request, principal, today=today)
    except Exception:
        report_path.unlink(missing_ok=True)
        raise


def _source_edit(source_id, relative, path, questionnaire, employee, today) -> RecordEdit:
    return RecordEdit(collection="sources", identifier=source_id, create=True, record={
        "title": f"Learned from {questionnaire}", "kind": "filled_questionnaire", "authority": "supporting",
        "locator": relative.as_posix(), "issued_on": today.isoformat(), "captured_on": today.isoformat(),
        "file_hash_sha256": sha256(path.read_bytes()).hexdigest(), "confidentiality": "internal",
        "notes": f"Answers reviewed and confirmed by {employee}."})


def _contact_edits(items, knowledge, questionnaire, principal, today) -> list[RecordEdit]:
    """A person's changed detail, saved the way the People page saves it (learning/contacts.py)."""
    edits = []
    for item in items:
        if item.contact:
            reason = f"Learned from {questionnaire}: {item.change.engine_answer} → {item.change.final_answer}"
            edits.extend(contact_request(knowledge, item.contact, principal, reason=reason, today=today).edits)
    return edits


def _edits(items, knowledge, source_id) -> list[RecordEdit]:
    edits = []
    for item in items:
        if item.contact:
            continue
        if item.meaning:
            meaning_id, meaning = item.meaning
            edits.append(RecordEdit(collection="intents", identifier=meaning_id, record=meaning, create=True))
        fact = {**item.fact, "evidence": [{**evidence, "source_id": source_id} if evidence["source_id"] == REPORT_SOURCE
                                          else evidence for evidence in item.fact["evidence"]]}
        edits.append(RecordEdit(collection="facts", identifier=item.fact_id, record=fact, create=True))
        if item.replaces:
            old = knowledge.facts[item.replaces].model_dump(mode="json")
            old["approval"] = {**old["approval"], "status": "retired"}
            edits.append(RecordEdit(collection="facts", identifier=item.replaces, record=old))
    return edits
