"""Measure learning on a filled reference questionnaire (docs/LEARNING.md, step 8).

The engine fills the blank form with the live model. The company's own answers from
the answer key then play the employee's edits: wherever they differ from the
engine's draft, that is a change to learn from. Learning reads the changes with
the live model, Python checks them, and the result is saved into a *temporary
copy* of Knowledge, never into ``data/knowledge.json``. With ``--rerun`` the same
form is filled again with that copy and scored, to show whether the next form
needs fewer edits.

    python -m evaluation.learning_check muster_roesterei [--rerun] [--transfer sample_roasters example_foods]
"""

import argparse
import asyncio
from collections import Counter
from dataclasses import replace
from datetime import date, datetime, timezone
from pathlib import Path

from evaluation.answer_keys import load_key
from evaluation.scorecard import ROOT, format_report, key_setup, score_file
from knowledge.locations import data_root
from ingestion.slots import added_text, read_layout, read_values
from learning.capture import classify, field_of_position, never_learn
from learning.checks import plan_items
from learning.holders import holder_switches
from learning.session import LearningPlan, _answer_ids
from learning.store import LearningStore
from learning.understand import understand_changes
from models.learning import ChangeKind, ReviewChange

RUN_ANSWER_TYPES = {"completion_date", "signer_and_date"}


def reference_changes(key: dict, blank: Path, draft: Path, prepared, today: date) -> list[ReviewChange]:
    """What an employee typing the company's reference answers would have changed in the draft."""
    before, engine = read_values(blank), read_values(draft, same_sheet_as=blank)
    fields_at = field_of_position(blank, prepared._plan.native_targets)
    facts = {row.field_index: row.fact_ids for row in prepared.fields}
    layout = {slot.slot_id: slot.question for slot in read_layout(blank).text_slots}
    changes = []
    for answer in key["answers"]:
        slot = answer["slot"]
        engine_answer = added_text(before.texts.get(slot, ""), engine.texts.get(slot, ""))
        final = "" if answer["type"] in RUN_ANSWER_TYPES else str(answer["expect"])
        changes.append(_change(slot, "text", layout.get(slot, answer["question"]), engine_answer, final,
                               fields_at.get(slot), facts, today, run_value=answer["type"] in RUN_ANSWER_TYPES))
    for group in key["choices"]:
        ticked = [caption for target, caption in group["options"].items() if engine.selected.get(target)]
        wanted = [group["options"].get(target, target) for target in group["expect"]]
        index = next((fields_at[target] for target in group["options"] if target in fields_at), None)
        changes.append(_change(group["group"], "choice", group["question"], ", ".join(ticked), ", ".join(wanted),
                               index, facts, today))
    return changes


def _change(position, kind, question, engine_answer, final, index, facts, today, run_value=False) -> ReviewChange:
    fact_ids = tuple(facts.get(index, ())) if index is not None else ()
    change = ReviewChange(position, kind, question, engine_answer, final, classify(engine_answer, final),
                          index, fact_ids, never_learn(question, final, fact_ids, today))
    return change if not run_value else ReviewChange(position, kind, question, engine_answer, final,
                                                     ChangeKind.UNCHANGED, index, fact_ids)


async def check(form: str, rerun: bool, transfer: list[str]) -> None:
    from knowledge.base import load_knowledge_base
    from knowledge.maintenance import KnowledgeMaintenance
    from knowledge.serialization import knowledge_json_bytes
    from questionnaire.discovery import create_discovery_client
    from questionnaire.model_client import model_api_key, model_settings

    key = load_key(form)
    blank = data_root() / key["blank_file"]
    today = date.today()
    configuration, api_key = model_settings(), model_api_key()
    # Kept in the Git-ignored output folder so a surprising result can be inspected.
    folder = ROOT / "output" / "learning_checks" / f"{form}-{datetime.now():%Y%m%d-%H%M%S}"
    folder.mkdir(parents=True)
    print(f"1/4 Filling {blank.name} with the live model ...")
    prepared, draft = await _fill(key, folder, "first", api_key, None)
    changes = reference_changes(key, blank, draft, prepared, today)
    print("    Positions:", dict(Counter(change.change.value for change in changes)),
          "never learned:", sum(change.never_learn is not None for change in changes))

    # The same reading as after a real export (learning/session.py): answer IDs and cell labels,
    # colleagues written into contact rows found by Python, the rest read by the model.
    answers = _answer_ids(prepared._plan)
    labels = {row.field_index: row.label for row in prepared.fields}
    changes = [replace(change, answer_id=answers.get(change.field_index, ""),
                       question=change.question or labels.get(change.field_index, "")) for change in changes]
    learnable = [change for change in changes if change.learnable and change.change in {ChangeKind.NEW, ChangeKind.CHANGED}]
    numbered = {f"C{number}": change for number, change in enumerate(learnable, start=1)}
    knowledge = load_knowledge_base()
    switches = holder_switches(numbered, knowledge, today=today)
    handled = {change_id for switch in switches for change_id in switch.change_ids}
    asked = {change_id: change for change_id, change in numbered.items() if change_id not in handled}
    print(f"2/4 Reading {len(asked)} changes with the live model ({len(switches)} colleague switches found by Python) ...")
    async with create_discovery_client(api_key, configuration) as client:
        proposals, issues = await understand_changes(asked, knowledge=knowledge, roles=prepared.context_roles,
                                                     client=client, configuration=configuration)
    items = plan_items(asked, proposals, knowledge, prepared.context_roles, today=today, language=prepared.language)
    print("    Issues:", issues or "none")
    print("    Outcomes:", dict(Counter(item.outcome for item in items)))
    for item in items:
        print(f"\n  [{item.change_id}] {item.change.question[:70]!r}")
        print(f"      engine {item.change.engine_answer[:60]!r} -> reference {item.change.final_answer[:60]!r}")
        print(f"      {item.proposal.action.value} / {item.outcome}: {item.summary}")
        if item.proposal.reason:
            print(f"      reason: {item.proposal.reason}")
    for switch in switches:
        print(f"\n  [{switch.switch_id}] {switch.role}: {switch.previous or 'nobody'} -> {switch.person}"
              f" ({'already a holder' if switch.assignment_id else 'new holder'})")

    print("\n3/4 Saving every suggestion into a temporary copy of Knowledge, as an employee in To review would ...")
    (folder / "data").mkdir()
    copy = folder / "data" / "knowledge.json"
    copy.write_bytes(knowledge_json_bytes(knowledge))
    store = KnowledgeMaintenance(copy, root=folder)
    suggestions = LearningStore(folder / "learning")
    suggestions.write("reference", LearningPlan(items=items, switches=switches), questionnaire=blank.name,
                      roles=prepared.context_roles, language=prepared.language, read_at=datetime.now(timezone.utc))
    saved = _save_all(suggestions, store, blank.name, today)
    if not saved:
        print("    Nothing to save.")
        return
    learned = store.load()
    print(f"    Saved {len(saved)} suggestions:")
    for line in saved:
        print("     -", line)
    learned_fact_ids = set(learned.facts) - set(knowledge.facts)
    if rerun:
        print("4/4 Filling the same form again with the learned Knowledge ...")
        again, second = await _fill(key, folder, "second", api_key, learned)
        _compare(key, draft, second, again, learned_fact_ids)
    for other in transfer:
        print(f"\nTransfer: filling {other} with today's Knowledge and with the learned copy ...")
        other_key = load_key(other)
        _, plain = await _fill(other_key, folder, f"{other}-before", api_key, None)
        learned_run, taught = await _fill(other_key, folder, f"{other}-after", api_key, learned)
        _compare(other_key, plain, taught, learned_run, learned_fact_ids)


def _save_all(suggestions, store, questionnaire: str, today: date) -> list[str]:
    """Save every open suggestion one by one, each planned again against the copy (like To review)."""
    from learning.holders import switch_request
    from learning.save import save_learning
    from learning.store import SAVED, open_suggestions
    from models.maintenance import Principal
    developer = Principal("evaluation:learning", "Learning check", frozenset({"knowledge.write", "knowledge.extend_meanings"}))
    saved = []
    while True:
        found = open_suggestions(suggestions, store.load(), today=today)
        if not found:
            return saved
        suggestion = found[0]
        if suggestion.switch:
            request = switch_request(suggestion.switch, store.load(), questionnaire=questionnaire, today=today)
            if request is not None:
                store.save(request, developer, today=today)
            text = f"{suggestion.switch.person} for {suggestion.switch.role}"
        else:
            save_learning(store, [suggestion.item], questionnaire=questionnaire, principal=developer, today=today,
                          allow_new_meanings=True)
            text = f"{suggestion.item.change.question[:50]!r}: {suggestion.item.summary}"
        for done in [suggestion, *suggestion.repeats]:
            suggestions.decide(done.batch.batch_id, {done.suggestion_id}, SAVED)
        saved.append(text)


async def _fill(key, folder, name, api_key, knowledge):
    """One live fill of a key's blank form; returns the prepared review and its engine draft."""
    from questionnaire.document_review import write_engine_draft
    from questionnaire.service import current_questionnaire_request, prepare_assisted_with_model
    blank = data_root() / key["blank_file"]
    signer, product = key_setup(key)
    request = current_questionnaire_request(blank, folder / f"{name}{blank.suffix}", signer_id=signer,
                                            product_id=product,   # as the scorecard
                                            respondent_id=key.get("respondent"),
                                            additional_product_ids=key.get("more_products", []))
    prepared = await prepare_assisted_with_model(request, api_key=api_key, knowledge=knowledge)
    draft = folder / f"{name}-draft{blank.suffix}"
    write_engine_draft(prepared, draft)
    return prepared, draft


def _compare(key, before_draft, after_draft, after_prepared, learned_fact_ids) -> None:
    for label, path in (("Before learning", before_draft), ("After learning", after_draft)):
        print(f"\n{label}:\n" + format_report(score_file(key, path), max_missed=0))
    used = {fact for row in after_prepared.fields for fact in row.fact_ids}
    print("\nLearned facts used:", sorted(used & learned_fact_ids) or "none")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("form")
    parser.add_argument("--rerun", action="store_true", help="Fill the form again with the learned Knowledge copy")
    parser.add_argument("--transfer", nargs="*", default=[], metavar="FORM",
                        help="Other forms to fill with and without the learned copy (does learning help elsewhere?)")
    arguments = parser.parse_args()
    asyncio.run(check(arguments.form, arguments.rerun, arguments.transfer))


if __name__ == "__main__":
    from questionnaire.local_settings import load_local_settings
    load_local_settings()          # .env: model server and optional data root
    main()
