"""Learning for one exported review: capture, sort, understand and check (steps 1-4).

Called after export by the browser. Nothing is saved to Knowledge here: the
reading is kept by ``learning.store``, the employee chooses in the browser and
``learning.save`` saves the chosen changes.
"""

from dataclasses import dataclass, field, replace
import re
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from knowledge.base import load_knowledge_base
from knowledge.changes import knowledge_revision
from learning.capture import capture_changes
from learning.checks import LearningItem, plan_items
from learning.holders import holder_switches
from learning.understand import understand_changes
from models.learning import ChangeKind

# Cleared answers come in a later step of the build order (docs/LEARNING.md).
SENT_TO_MODEL = {ChangeKind.NEW, ChangeKind.CHANGED}
MAX_CHANGES = 120     # one bounded request; more changes than this wait for a later step


@dataclass
class LearningPlan:
    items: list[LearningItem]
    issues: list[str] = field(default_factory=list)
    unchanged: int = 0               # answers the employee kept or only reformatted
    never_learned: int = 0           # signatures, bank details, dates of filling
    waiting: int = 0                 # cleared answers and changes over the limit
    knowledge_revision: str = ""
    switches: list = field(default_factory=list)   # another holder written into a contact row (learning/holders.py)


async def prepare_learning(prepared, exported: Path, *, api_key, configuration, notes=None,
                           knowledge=None, client=None, today: date | None = None) -> LearningPlan:
    """Compare the export with the engine's draft and propose what to learn."""
    from questionnaire.document_review import write_engine_draft
    today = today or date.today()
    knowledge = knowledge or load_knowledge_base()
    with TemporaryDirectory(prefix="limbua-learning-") as folder:
        draft = Path(folder) / ("engine-draft" + exported.suffix)
        write_engine_draft(prepared, draft)
        changes = capture_changes(
            prepared._plan.input_path, draft, exported,
            field_targets=prepared._plan.native_targets,
            field_facts={row.field_index: row.fact_ids for row in prepared.fields}, today=today)
    answers = _answer_ids(prepared._plan)
    # A table cell often has no question text of its own ("Name" under "Contact in case of crisis");
    # the engine's label for that cell gives the model and the employee the missing context.
    labels = {row.field_index: row.label for row in prepared.fields}
    changes = [replace(change, answer_id=answers.get(change.field_index, ""),
                       question=change.question or labels.get(change.field_index, "")) for change in changes]
    sendable = [change for change in changes if change.learnable and change.change in SENT_TO_MODEL]
    numbered = {f"C{number}": change for number, change in enumerate(sendable[:MAX_CHANGES], start=1)}
    # Another colleague written into a contact row is decided by Python from values, not by the model.
    switches = holder_switches(numbered, knowledge, today=today)
    handled = {change_id for switch in switches for change_id in switch.change_ids}
    numbered = {change_id: change for change_id, change in numbered.items() if change_id not in handled}
    plan = LearningPlan(
        items=[], knowledge_revision=knowledge_revision(knowledge),
        unchanged=sum(change.change in {ChangeKind.UNCHANGED, ChangeKind.FORMAT_ONLY} for change in changes),
        never_learned=sum(change.never_learn is not None and change.change != ChangeKind.UNCHANGED
                          for change in changes),
        waiting=sum(change.learnable and change.change not in SENT_TO_MODEL for change in changes)
        + max(0, len(sendable) - MAX_CHANGES), switches=switches)
    if not numbered:
        return plan
    proposals, issues = await _understand(numbered, knowledge, prepared.context_roles, api_key, configuration,
                                          client, notes)
    plan.items = plan_items(numbered, proposals, knowledge, prepared.context_roles, today=today,
                            language=prepared.language)
    plan.issues = issues
    return plan


def _position_name(position: str) -> str:
    """"Table 2, row 4, column 5" for "t1.r3.c4": a card always says where the answer is."""
    match = re.fullmatch(r"t(\d+)\.r(\d+)\.c(\d+)", position)
    if match is None:
        return position
    table, row, column = (int(number) + 1 for number in match.groups())
    return f"Table {table}, row {row}, column {column}"


def _answer_ids(plan) -> dict[int, str]:
    """Field -> the engine's answer ("contact.quality.name"), written or held for review."""
    answers = {match.field_index: match.knowledge_id for match in plan.matches if match.knowledge_id}
    return {**getattr(plan, "review_candidates", {}), **answers}


async def _understand(numbered, knowledge, roles, api_key, configuration, client, notes):
    if client is not None:
        return await understand_changes(numbered, knowledge=knowledge, roles=roles, client=client,
                                        configuration=configuration, notes=notes)
    from questionnaire.discovery import create_discovery_client
    async with create_discovery_client(api_key, configuration) as connected:
        return await understand_changes(numbered, knowledge=knowledge, roles=roles, client=connected,
                                        configuration=configuration, notes=notes)


def plan_json(plan: LearningPlan, statuses: dict[str, str] | None = None) -> dict:
    """What the browser shows: one card per change, in plain words.

    ``statuses`` comes from the saved suggestions (learning/store.py): "open" or "saved".
    """
    statuses = statuses or {}
    return {
        "items": [item_json(item, statuses.get(item.change_id, "open")) for item in plan.items],
        "unchanged": plan.unchanged, "never_learned": plan.never_learned, "waiting": plan.waiting,
        "issues": plan.issues,
        "switches": [switch_json(switch, statuses.get(switch.switch_id, "open")) for switch in plan.switches],
    }


def switch_json(switch, status: str = "open") -> dict:
    """Another holder written into a contact row, in plain words."""
    if switch.assignment_id:
        summary = f"{switch.person} is now filled first for {switch.role}."
    else:
        summary = f"Add {switch.person} as another {switch.role} contact, filled first from now on."
    return {"id": switch.switch_id, "role": switch.role, "previous": switch.previous, "person": switch.person,
            "holds": bool(switch.assignment_id), "summary": summary, "status": status}


def item_json(item: LearningItem, status: str = "open") -> dict:
    """One change in plain words, for the export panel and for To review."""
    return {
        "id": item.change_id, "question": item.title or item.change.question or _position_name(item.change.position),
        "engine_answer": item.change.engine_answer, "employee_answer": item.change.final_answer,
        "change": item.change.change.value, "outcome": item.outcome, "summary": item.summary,
        "reason": item.proposal.reason, "replaces": item.previous_value,
        "new_meaning": item.meaning[1]["label"] if item.meaning else None,
        "status": status,
    }
