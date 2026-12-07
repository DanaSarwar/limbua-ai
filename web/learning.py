"""Learning after export: propose what to learn, keep it, and decide each suggestion in To review.

Each reading is kept in ``data/learning/`` (learning/store.py), so the suggestions
survive a closed page or a server restart. Knowledge → To review lists every open
suggestion; saving one plans and checks it again against today's Knowledge before
anything is written. Deciding needs no open review.
"""

from dataclasses import replace
from datetime import date, datetime, timezone
from threading import Lock
from uuid import uuid4
from typing import Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from learning.save import save_learning
from learning.holders import switch_request
from learning.notes import Note, suggest_from_notes
from learning.session import LearningPlan, item_json, plan_json, prepare_learning, switch_json
from questionnaire.service import setup_roles
from learning.store import (LEARNING_FOLDER, ONLY_HERE, OPEN, SAVED, LearningStore, Suggestion,
                            open_suggestions, plan_from)
from models.maintenance import Principal
from models.answers import QuestionnaireError
from knowledge.maintenance import EXTEND_MEANINGS
from web.admin import DATA_ROOT, editing_principal, maintenance, maintenance_call

MAX_LEARNING_RUNS = 3      # the first reading plus two "Explain" rounds per review


class LearningInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notes: dict[str, str] = Field(default_factory=dict, max_length=200)


class SuggestionChoice(BaseModel):
    """Save one suggestion, sent only from the confirmation step; ``answer`` is the employee's correction."""
    model_config = ConfigDict(extra="forbid")
    confirmed: bool = False
    answer: str | None = Field(default=None, min_length=1, max_length=1000)


class CorrectedAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str = Field(min_length=1, max_length=1000)


class NoteInput(BaseModel):
    """A note to Knowledge, written in To review."""
    model_config = ConfigDict(extra="forbid")
    text: str = Field(min_length=3, max_length=2000)


class NoBody(BaseModel):
    model_config = ConfigDict(extra="forbid")


_deciding = Lock()     # one decision at a time: a save and its repeats must not interleave with another


def suggestion_json(suggestion: Suggestion) -> dict:
    if suggestion.switch:
        switch = switch_json(suggestion.switch)
        shown = {"id": switch["id"], "question": f'{switch["role"]} contact', "engine_answer": switch["previous"],
                 "employee_answer": switch["person"], "change": "changed", "outcome": "save",
                 "summary": switch["summary"], "reason": "", "replaces": None, "new_meaning": None,
                 "status": "open", "kind": "holder"}
    else:
        shown = {**item_json(suggestion.item), "kind": "answer"}
    return {**shown, "batch_id": suggestion.batch.batch_id,
            "questionnaire": suggestion.batch.questionnaire, "read_at": suggestion.batch.read_at,
            "repeats": [{"batch_id": repeat.batch.batch_id, "id": repeat.suggestion_id,
                         "questionnaire": repeat.batch.questionnaire} for repeat in suggestion.repeats]}


async def _add_note_suggestions(plan, notes: dict[str, str], session, key, configuration) -> list[str]:
    """Read the export's notes as suggestions and add them to the plan; returns messages for the employee."""
    if not notes:
        return []
    changes = {item.change_id: item.change for item in plan.items}
    written = [Note(note_id, text, question=changes[note_id].question, employee_answer=changes[note_id].final_answer)
               if note_id in changes else Note(note_id, text) for note_id, text in notes.items()]
    try:
        found, issues = await suggest_from_notes(
            written, knowledge=maintenance().load(), roles=session.prepared.context_roles, api_key=key,
            configuration=configuration, today=date.today(), language=session.prepared.language)
    except (QuestionnaireError, TimeoutError, OSError):
        return ["The notes could not be read this time. The other suggestions are kept."]
    plan.items.extend(found.items)
    plan.switches.extend(found.switches)
    plan.issues.extend(issues)
    return found.refused


def save_switch(switch, *, questionnaire: str, principal: Principal) -> dict:
    """One holder switch through the maintenance service (one History entry)."""
    store = maintenance()
    request = switch_request(switch, store.load(), questionnaire=questionnaire, today=date.today())
    if request is None:
        return {"event_id": None}        # already filled first today: nothing to save
    return store.save(request, principal)


def learning_store() -> LearningStore:
    return LearningStore(DATA_ROOT / LEARNING_FOLDER)


def make_learning_router(get_session: Callable, model_connection: Callable) -> APIRouter:
    router = APIRouter()

    def saved_plan(review_id: str, store: LearningStore):
        """The kept reading, checked again against today's Knowledge, or None."""
        batch = store.read(review_id)
        if batch is None:
            return None, None
        return batch, plan_from(batch, maintenance().load(), today=date.today())

    @router.get("/api/reviews/{review_id}/learning")
    def kept(review_id: str) -> dict:
        get_session(review_id)
        batch, plan = saved_plan(review_id, learning_store())
        if batch is None:
            raise HTTPException(404, "This questionnaire has not been read for learning yet.")
        return plan_json(plan, batch.statuses())

    @router.post("/api/reviews/{review_id}/learning")
    async def propose(review_id: str, submitted: LearningInput, http_request: Request,
                      principal: Principal = Depends(editing_principal)) -> dict:
        session = get_session(review_id)
        if not session.exported or not session.output_path.is_file():
            raise HTTPException(409, "Export the questionnaire before learning from it.")
        store = learning_store()
        previous = store.read(review_id)
        if previous and any(status != OPEN for status in previous.statuses().values()):
            raise HTTPException(409, "Suggestions of this questionnaire were already decided in To review.")
        if session.learning_runs >= MAX_LEARNING_RUNS:
            raise HTTPException(429, "This questionnaire was read often enough. Decide the suggestions in To review.")
        notes = {key: value.strip()[:1000] for key, value in submitted.notes.items() if value.strip()}
        configuration, key = model_connection(http_request)
        session.learning_runs += 1
        try:
            plan = await prepare_learning(session.prepared, session.output_path, api_key=key,
                                          configuration=configuration, notes=notes)
        except (QuestionnaireError, TimeoutError, OSError):
            raise HTTPException(503, "The AI service could not read the changes. Your export is unaffected.") from None
        except ValueError as error:
            raise HTTPException(422, str(error)) from None
        cell_switches = list(plan.switches)
        # Every note may also state something lasting ("new number of Erika"): read as suggestions too.
        messages = await _add_note_suggestions(plan, notes, session, key, configuration)
        try:
            batch = store.write(review_id, plan, questionnaire=session.filename, roles=session.prepared.context_roles,
                                language=session.prepared.language, read_at=datetime.now(timezone.utc))
        except ValueError as error:
            raise HTTPException(409, str(error)) from None
        # Another current holder written into a contact row only changes who is filled first:
        # saved right away, with a notice (developer, 2026-11-29). A failed save stays in To review.
        # A holder named in a note is never saved without confirmation.
        switched = []
        with _deciding:
            for switch in cell_switches:
                if not switch.assignment_id:
                    continue
                try:
                    result = save_switch(switch, questionnaire=session.filename, principal=principal)
                except (ValueError, PermissionError, OSError):
                    continue
                store.decide(review_id, {switch.switch_id}, SAVED, event_id=result.get("event_id"))
                switched.append(switch_json(switch, SAVED))
        return {**plan_json(plan, store.read(review_id).statuses()), "switched": switched, "note_messages": messages}

    @router.post("/api/learning/notes", status_code=201)
    async def note(submitted: NoteInput, http_request: Request,
                   principal: Principal = Depends(editing_principal)) -> dict:
        """A note written in To review: its lasting facts become suggestions there, nothing is saved."""
        configuration, key = model_connection(http_request)
        knowledge = maintenance().load()
        _, chosen = setup_roles(knowledge)
        roles = tuple((role, reference.kind, reference.id) for role, reference in chosen.items() if reference)
        try:
            found, issues = await suggest_from_notes([Note("note", submitted.text.strip())], knowledge=knowledge,
                                                     roles=roles, api_key=key, configuration=configuration,
                                                     today=date.today())
        except (QuestionnaireError, TimeoutError, OSError):
            raise HTTPException(503, "The AI service could not read the note. Nothing was changed.") from None
        plan = LearningPlan(items=found.items, switches=found.switches, issues=issues)
        batch_id = f"note-{uuid4().hex[:20]}"
        learning_store().write(batch_id, plan, questionnaire=f"Note by {principal.display_name}", roles=roles,
                               language="en", read_at=datetime.now(timezone.utc))
        suggested = sum(item.outcome == "save" for item in found.items) + len(found.switches)
        return {"suggested": suggested, "messages": found.refused + [item.summary for item in found.items
                                                                     if item.outcome != "save"]}

    @router.get("/api/learning")
    def suggestions() -> dict:
        """Every open suggestion of every exported questionnaire that still passes the checks."""
        found = open_suggestions(learning_store(), maintenance().load(), today=date.today())
        return {"items": [suggestion_json(suggestion) for suggestion in found]}

    def planned(store: LearningStore, batch_id: str, change_id: str, answer: str | None = None) -> Suggestion:
        """The open suggestion planned against today's Knowledge, with the corrected answer if any."""
        try:
            batch = store.read(batch_id)
        except ValueError:
            batch = None
        status = batch.statuses().get(change_id) if batch else None
        if status is None:
            raise HTTPException(404, "This suggestion no longer exists.")
        if status != OPEN:
            raise HTTPException(409, "This suggestion was already decided.")
        if answer is not None and not answer.strip():
            raise HTTPException(422, "Write the answer for all future questionnaires.")
        answers = {change_id: answer} if answer is not None else None
        plan = plan_from(batch, maintenance().load(), today=date.today(), answers=answers)
        switch = next((switch for switch in plan.switches if switch.switch_id == change_id), None)
        if switch:
            if answer is not None:
                raise HTTPException(422, "Another contact is saved as it was written. Change the person on the People page.")
            return Suggestion(batch, switch=switch)
        return Suggestion(batch, item=next(item for item in plan.items if item.change_id == change_id))

    @router.post("/api/learning/{batch_id}/{change_id}/preview")
    def preview(batch_id: str, change_id: str, corrected: CorrectedAnswer) -> dict:
        """What saving a corrected answer would do ("Change"); nothing is written."""
        return suggestion_json(planned(learning_store(), batch_id, change_id, corrected.answer))

    @router.post("/api/learning/{batch_id}/{change_id}/save")
    def save(batch_id: str, change_id: str, choice: SuggestionChoice,
             principal: Principal = Depends(editing_principal)) -> dict:
        if not choice.confirmed:
            raise HTTPException(422, "Check the summary and confirm it before saving.")
        store = learning_store()
        with _deciding:
            suggestion = planned(store, batch_id, change_id, choice.answer)
            item, batch = suggestion.item, suggestion.batch
            if item and item.outcome != "save":
                # Also when Knowledge changed since the reading and the suggestion no longer fits.
                raise HTTPException(422, item.summary or "This suggestion cannot be saved any more.")
            repeats = next((found.repeats for found in open_suggestions(store, maintenance().load(), today=date.today())
                            if found.batch.batch_id == batch_id and found.suggestion_id == change_id), [])
            if suggestion.switch:
                result = maintenance_call(lambda: save_switch(
                    suggestion.switch, questionnaire=batch.questionnaire, principal=principal))
            else:
                # New question meanings are open to every employee here (developer, 2026-11-25),
                # because this save follows the employee's second, explained confirmation.
                confirmed = replace(principal, capabilities=principal.capabilities | {EXTEND_MEANINGS})
                result = maintenance_call(lambda: save_learning(
                    maintenance(), [item], questionnaire=batch.questionnaire, principal=confirmed,
                    allow_new_meanings=True))
            event_id = result.get("event_id")
            store.decide(batch_id, {change_id}, SAVED, event_id=event_id, edited_answer=choice.answer)
            for repeat in repeats:       # the same change in other questionnaires is now in Knowledge too
                store.decide(repeat.batch.batch_id, {repeat.suggestion_id}, SAVED, event_id=event_id)
        return {"event_id": event_id, "repeats": len(repeats)}

    @router.post("/api/learning/{batch_id}/{change_id}/only-here")
    def only_here(batch_id: str, change_id: str, _: NoBody, principal: Principal = Depends(editing_principal)) -> dict:
        """Keep the answer for its questionnaire only: nothing is saved to Knowledge."""
        store = learning_store()
        with _deciding:
            planned(store, batch_id, change_id)
            store.decide(batch_id, {change_id}, ONLY_HERE)
        return {"status": ONLY_HERE}

    return router
