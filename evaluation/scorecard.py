"""Score a filled questionnaire against its answer key.

Usage (from the project folder):

    python -m evaluation.scorecard list
    python -m evaluation.scorecard run muster_roesterei         # live model run, then score
    python -m evaluation.scorecard score muster_roesterei FILE  # score a file you already have
    python -m evaluation.scorecard summary               # latest result of every form
    python -m evaluation.scorecard build-key NAME --blank B [--reference R] [--held-out]

Scoring only looks at the output *file*, so it works for any engine version and
for files downloaded from the browser (accept all suggestions, then export).
Every slot of the key gets one outcome:

    correct   the expected answer is there
    partial   only part of it is there (for example the name but not the VAT number)
    wrong     a different answer, or something written into a manual-only field
    moved     the right answer, but in another cell of the same row: check the placement
    missed    the key has an answer, but the file is blank there
    extra     the reference left this blank, but the file has something: review it

After a live ``run``, every missed slot also gets a *cause* (see
evaluation/miss_causes.py), so engine misses and Knowledge gaps can be told
apart. Files scored with ``score`` have causes only when a trace exists.

Results are saved under output/scorecards/ of the company's data root
(Git-ignored), because they contain company values. Each company keeps its own,
so the summary never mixes the demo company with a real one.
"""

import argparse
import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys

from evaluation.answer_keys import (
    apply_answers, keys_folder, build_key, current_fact_values, load_key, review_notes, save_key,
)
from evaluation import miss_causes
from evaluation.compare import CORRECT, PARTIAL, WRONG, as_date, best_match
from ingestion.slots import added_text, read_values, text_at
from knowledge.locations import data_root

ROOT = Path(__file__).resolve().parent.parent
MISSED, EXTRA, MOVED = "missed", "extra", "moved"


def key_setup(key: dict, *, signer: str | None = None, product: str | None = None) -> tuple[str | None, str | None]:
    """The signer and product a reference was filled with: the key says it, an explicit choice wins.

    "none" means no signer or no product. The company's own IDs live in its keys,
    never in this code (open-source demo, 2026-12-01).
    """
    signer = signer or key.get("signer")
    product = product or key.get("product")
    return (None if signer in (None, "none") else signer), (None if product in (None, "none") else product)


@dataclass
class SlotResult:
    slot: str
    question: str
    outcome: str
    found: str = ""
    expected: str = ""
    cause: str = ""     # missed slots only: where the answer got lost
    detail: str = ""


@dataclass
class Scorecard:
    form: str
    file: str
    key_status: str
    held_out: bool
    results: list[SlotResult] = field(default_factory=list)
    unreviewed_slots: int = 0

    def count(self, outcome: str) -> int:
        return sum(result.outcome == outcome for result in self.results)

    def missed_causes(self) -> dict[str, int]:
        """How many missed slots each cause explains, largest first."""
        counts = {}
        for result in self.results:
            if result.outcome == MISSED:
                counts[result.cause] = counts.get(result.cause, 0) + 1
        return dict(sorted(counts.items(), key=lambda item: -item[1]))

    @property
    def answerable(self) -> int:
        return sum(result.outcome in (CORRECT, PARTIAL, WRONG, MOVED, MISSED) and result.expected != "(manual)"
                   for result in self.results)

    @property
    def precision(self) -> float | None:
        """Of everything the engine wrote, how much was right."""
        written = self.count(CORRECT) + self.count(PARTIAL) + self.count(WRONG)
        return self.count(CORRECT) / written if written else None

    @property
    def coverage(self) -> float | None:
        """Of everything that should be answered, how much is right."""
        return self.count(CORRECT) / self.answerable if self.answerable else None


def score_file(key: dict, output_path: Path, *, knowledge_values=None, trace=None) -> Scorecard:
    """Compare one filled file with its answer key, slot by slot.

    ``trace`` is the engine trace of a live run. With it, missed slots are
    labelled with their cause.
    """
    blank = read_values(data_root() / key["blank_file"])
    output = read_values(output_path, same_sheet_as=data_root() / key["blank_file"])
    if knowledge_values is None:
        knowledge_values = current_fact_values()
    card = Scorecard(key["form"], str(output_path), key["status"], key["held_out"],
                     unreviewed_slots=len(key["todo"]))

    def written(slot):
        return added_text(text_at(blank, slot), text_at(output, slot))

    # Text written where the reference left the slot empty, by row. Used below
    # to recognise a right answer that landed in the neighbouring cell.
    extras = {slot: written(slot) for slot in key["blank"]}
    extras = {slot: text for slot, text in extras.items() if text}

    for answer in key["answers"]:
        found = written(answer["slot"])
        acceptable = [answer["expect"], *answer.get("accept", [])]
        for fact_id in answer["facts"]:
            acceptable.extend(knowledge_values.get(fact_id, []))
        if found:
            outcome = _text_outcome(answer, found, acceptable)
            detail = ""
            if outcome != CORRECT and trace and _updated_by_knowledge(trace, answer, found):
                # Newer Knowledge replaced the reference's value: what an employee would write today.
                outcome, detail = CORRECT, "newer Knowledge than the reference"
            card.results.append(SlotResult(answer["slot"], answer["question"], outcome, found, answer["expect"],
                                           detail=detail))
            continue
        neighbour = _moved_from(answer, acceptable, extras)
        if neighbour:
            card.results.append(SlotResult(answer["slot"], answer["question"], MOVED,
                                           f"{extras.pop(neighbour)}  [in {neighbour}]", answer["expect"]))
        else:
            missed = SlotResult(answer["slot"], answer["question"], MISSED, "", answer["expect"])
            _explain_text_miss(missed, answer, acceptable, trace, knowledge_values)
            card.results.append(missed)

    for manual in key["manual"]:
        found = written(manual["slot"])
        if found:
            card.results.append(SlotResult(manual["slot"], manual["question"], WRONG, found, "(manual)"))

    for slot, found in extras.items():
        card.results.append(SlotResult(slot, "", EXTRA, found, "(blank in reference)"))

    for group in key["choices"]:
        if group["expect"] is None:
            card.unreviewed_slots += 1
            continue
        ticked = {slot for slot in group["options"]
                  if output.selected.get(slot) and not blank.selected.get(slot)}
        expected = set(group["expect"])
        # A key may name other acceptable selections when the company's own reference is
        # ambiguous (documented in the key's notes); a match on one of them is correct.
        for alternative in group.get("accept", ()):
            if ticked == set(alternative):
                expected = set(alternative)
        result = _choice_result(group, ticked, expected)
        if result.outcome == MISSED:
            result.cause, result.detail, _ = miss_causes.explain(trace, list(group["options"]))
        card.results.append(result)
    return card


_HISTORY = []


def _updated_by_knowledge(trace, answer, found) -> bool:
    from evaluation.newer_knowledge import is_update, load_history, renamed_fact_ids
    if not _HISTORY:
        _HISTORY.append(load_history())
        _HISTORY.append(renamed_fact_ids())
    targets = miss_causes.targets_of_text_slot(trace, answer["slot"])
    fields = {trace["targets"][target]["field"] for target in targets if trace["targets"][target]["field"] is not None}
    # A trace saved before a contract migration names facts by their old IDs.
    used = [_HISTORY[1].get(fact, fact) for index in fields for fact in trace["fields"].get(str(index), {}).get("fact_ids", [])]
    return is_update(found, answer["expect"], used, _HISTORY[0])


def _explain_text_miss(missed: SlotResult, answer: dict, acceptable: list[str], trace, knowledge_values) -> None:
    """Label a missed text slot with its cause, separating Knowledge gaps from engine misses."""
    targets = miss_causes.targets_of_text_slot(trace, answer["slot"]) if trace else []
    cause, detail, field = miss_causes.explain(trace, targets)
    if cause == miss_causes.NO_KNOWLEDGE and not answer["facts"] and not answer.get("accept") \
            and not miss_causes.knowledge_has_value(answer["expect"], knowledge_values):
        cause = miss_causes.KNOWLEDGE_GAP
    if cause == miss_causes.HELD_FOR_REVIEW:
        detail = f"{detail}  {miss_causes.held_answer_quality(field, acceptable)}".strip()
    missed.cause, missed.detail = cause, detail


_DATE = re.compile(r"\b\d{1,2}[./-]\d{1,2}[./-]\d{2,4}\b")


def _text_outcome(answer: dict, found: str, acceptable: list[str]) -> str:
    if answer["type"] == "completion_date":
        return CORRECT if as_date(found) else WRONG   # the day of filling, any date is right
    if answer["type"] == "signer_and_date":
        # "Completed by: <name> Date: <date>": the signer is chosen per run and
        # the date is the day of filling, so check an accepted name plus a date.
        if not _DATE.search(found):
            return WRONG
        names = [_DATE.sub("", text).strip() for text in acceptable]
        return best_match(_DATE.sub("", found).strip(), [name for name in names if name])
    return best_match(found, acceptable)


def _moved_from(answer: dict, acceptable: list[str], extras: dict[str, str]) -> str | None:
    """A slot in the same row that holds this answer instead (for example the label cell)."""
    row = row_of(answer["slot"])
    for slot, text in extras.items():
        if row_of(slot) == row and best_match(text, acceptable) == CORRECT:
            return slot
    return None


def row_of(slot: str) -> str:
    """``t0.r4.c1`` and ``t0.r4.c0`` share row ``t0.r4``; Excel ``s0.r2.c1`` is row ``s0.r2``."""
    return re.sub(r"\.c\d+$", "", slot)


def _choice_result(group: dict, ticked: set, expected: set) -> SlotResult:
    def names(slots):
        return ", ".join(group["options"].get(slot) or slot for slot in sorted(slots)) or "-"

    if not expected:
        outcome = EXTRA if ticked else None
    elif not ticked:
        outcome = MISSED
    elif ticked == expected:
        outcome = CORRECT
    elif ticked < expected:
        outcome = PARTIAL
    else:
        outcome = WRONG
    if outcome is None:  # nothing expected and nothing ticked: nothing to report
        return SlotResult(group["group"], group["question"], "blank_ok")
    return SlotResult(group["group"], group["question"], outcome, names(ticked), names(expected))


def format_report(card: Scorecard, *, max_missed: int = 10) -> str:
    def percent(value):
        return "-" if value is None else f"{value:.0%}"

    lines = [
        f"Scorecard: {card.form}   (key {card.key_status}{', held out' if card.held_out else ''})",
        f"  File: {card.file}",
        f"  Answerable           {card.answerable:4d}",
        f"  Correct              {card.count(CORRECT):4d}",
        f"  Partial              {card.count(PARTIAL):4d}",
        f"  Wrong                {card.count(WRONG):4d}   <- must be 0",
        f"  Moved (check place)  {card.count(MOVED):4d}",
        f"  Missed               {card.count(MISSED):4d}",
        f"  Extra (review)       {card.count(EXTRA):4d}",
        f"  Precision {percent(card.precision)}   Coverage {percent(card.coverage)}",
    ]
    if card.unreviewed_slots:
        lines.append(f"  Not scored: {card.unreviewed_slots} slots still marked todo in the key")
    causes = card.missed_causes()
    if causes:
        lines.append("\nMissed by cause:")
        lines.extend(f"  {cause or '-':<24} {count:4d}" for cause, count in causes.items())
    for outcome, title, limit in ((WRONG, "Wrong", None), (PARTIAL, "Partial", None),
                                  (MOVED, "Moved", None), (EXTRA, "Extra", None), (MISSED, "Missed", max_missed)):
        rows = [result for result in card.results if result.outcome == outcome]
        if not rows:
            continue
        shown = rows if limit is None else rows[:limit]
        lines.append(f"\n{title}:")
        for result in shown:
            lines.append(f"  {result.slot:<20} {result.question[:45]!r}")
            lines.append(f"      got {result.found[:80]!r}   expected {result.expected[:80]!r}")
            if result.cause:
                lines.append(f"      cause {result.cause}: {result.detail[:100]}")
        if len(rows) > len(shown):
            lines.append(f"  ... and {len(rows) - len(shown)} more (see the saved JSON)")
    return "\n".join(lines)


def results_folder() -> Path:
    """Scorecards of the configured company (``knowledge/locations.py``); the real one keeps ``output/scorecards``."""
    return data_root() / "output" / "scorecards"


def save_result(card: Scorecard) -> Path:
    folder = results_folder()
    folder.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = folder / f"{card.form}-{stamp}.json"
    payload = {
        "form": card.form, "file": card.file, "scored_at": stamp,
        "engine_commit": _git_commit(), "key_status": card.key_status, "held_out": card.held_out,
        "file_sha256": sha256(Path(card.file).read_bytes()).hexdigest(),
        "summary": {"answerable": card.answerable, "correct": card.count(CORRECT),
                    "partial": card.count(PARTIAL), "wrong": card.count(WRONG),
                    "moved": card.count(MOVED), "missed": card.count(MISSED), "extra": card.count(EXTRA),
                    "precision": card.precision, "coverage": card.coverage,
                    "missed_causes": card.missed_causes()},
        "results": [asdict(result) for result in card.results if result.outcome != "blank_ok"],
    }
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def run_engine(key: dict, signer: str | None, product: str | None = None) -> Path:
    """Fill the blank form with the live model, using the browser's normal setup.

    A key may name the responding company (``respondent``) when the reference was
    answered by another entity of the company, for example the factory for a factory form,
    and further products (``more_products``) when one form covers several products.
    """
    from questionnaire.model_client import model_api_key
    from questionnaire.service import current_questionnaire_request, run_assisted_questionnaire
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    blank = data_root() / key["blank_file"]
    output = results_folder() / "runs" / f"{key['form']}-{stamp}{blank.suffix}"
    respondent = key.get("respondent")
    more_products = key.get("more_products", [])
    request = current_questionnaire_request(blank, output, signer_id=signer, product_id=product,
                                            respondent_id=respondent, additional_product_ids=more_products)
    products = ", ".join([product or "-", *more_products])
    print(f"Running the engine on {blank.name} for product {products}"
          f"{f', respondent {respondent}' if respondent else ''} ... (this calls the model)")
    # Keep the prepared review so its per-step timing can be printed. The CLI
    # path otherwise discards it after writing the draft.
    import questionnaire.service as service
    captured = {}
    prepare = service.prepare_assisted_with_model

    async def keep_prepared(*args, **kwargs):
        captured["prepared"] = await prepare(*args, **kwargs)
        return captured["prepared"]

    service.prepare_assisted_with_model = keep_prepared
    started = datetime.now()
    try:
        result = asyncio.run(run_assisted_questionnaire(request, api_key=model_api_key()))
    finally:
        service.prepare_assisted_with_model = prepare
    seconds = (datetime.now() - started).total_seconds()
    print(f"Engine finished in {seconds:.0f} s: {result.filled_count} fields filled.")
    if "prepared" in captured:
        print_timing(captured["prepared"].model_request_statistics, seconds)
        miss_causes.save_trace(miss_causes.build_trace(captured["prepared"], result), output)
    # Why answers stayed blank, in the engine's own words (no company values).
    reasons = {}
    for issue in result.diagnostics:
        if issue.severity == "blocking":
            reasons[issue.reason] = reasons.get(issue.reason, 0) + 1
    if reasons:
        print("Engine diagnostics: " + ", ".join(f"{reason} x{count}" for reason, count in sorted(reasons.items())))
    return output


def print_timing(statistics, total_seconds: float) -> None:
    """Where the time went: reading the input versus writing the output, per step.

    "reading" is the wait until the model's first output token, which grows with
    the input size. "writing" is the rest, which grows with the output size
    (about 3.5 characters per token for this JSON).
    """
    longest = {}  # proposal parts and verification batches run at the same time: count the longest
    for item in statistics:
        reading = item.first_content_seconds or 0.0
        writing = item.elapsed_seconds - reading
        if item.stage in ("propose", "verify"):
            longest[item.stage] = max(longest.get(item.stage, 0.0), item.elapsed_seconds)
        else:
            longest[item.stage] = longest.get(item.stage, 0.0) + item.elapsed_seconds
        print(f"  {item.stage:<8} {item.elapsed_seconds:6.0f} s  (reading {reading:4.0f} s, writing {writing:5.0f} s)"
              f"  output ~{item.response_characters / 3.5:6.0f} tokens")
    model_seconds = sum(longest.values())
    print(f"  model total {model_seconds:.0f} s; drafts, pictures and checks {total_seconds - model_seconds:.0f} s")


def print_cause_table(rows: list[dict]) -> None:
    """Missed slots by cause and form, so the biggest cause can be fixed first."""
    rows = [row for row in rows if row["summary"].get("missed_causes")]
    if not rows:
        return
    totals = {}
    for row in rows:
        for cause, count in row["summary"]["missed_causes"].items():
            totals[cause] = totals.get(cause, 0) + count
    print("\nMissed by cause (latest run of each form with a trace):")
    print(f"{'cause':<26}{'total':>6}  " + "".join(f"{row['form'][:10]:>11}" for row in rows))
    for cause, total in sorted(totals.items(), key=lambda item: -item[1]):
        counts = "".join(f"{row['summary']['missed_causes'].get(cause, 0):>11}" for row in rows)
        print(f"{cause or '-':<26}{total:>6}  {counts}")


def latest_summaries() -> list[dict]:
    latest = {}
    for path in sorted(results_folder().glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        latest[data["form"]] = data  # sorted by time stamp, so the last one wins
    return list(latest.values())


def _git_commit() -> str | None:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=ROOT,
                              capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evaluation.scorecard", description=__doc__.split("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("list", help="List the answer keys")
    run = commands.add_parser("run", help="Run the live engine on a form, then score it")
    run.add_argument("form")
    run.add_argument("--signer", default=None, help="Signer ID, or 'none' (default: the key's signer)")
    run.add_argument("--product", default=None, help="Product ID, or 'none' (default: the key's product)")
    score = commands.add_parser("score", help="Score an existing filled file")
    score.add_argument("form")
    score.add_argument("file", type=Path)
    commands.add_parser("summary", help="Show the latest result for every form")
    build = commands.add_parser("build-key", help="Draft an answer key from a blank and a filled reference")
    build.add_argument("form")
    build.add_argument("--blank", type=Path, required=True)
    build.add_argument("--reference", type=Path, help="Filled DOCX/XLSX; leave out for PDF references")
    build.add_argument("--held-out", action="store_true", help="Keep this form out of engine tuning")
    build.add_argument("--force", action="store_true", help="Replace a reviewed key")
    fill = commands.add_parser("fill-key", help="Fill a todo key with answers read from a reference PDF")
    fill.add_argument("form")
    fill.add_argument("answers", type=Path, help="JSON file with answers, choices and manual slots")
    show = commands.add_parser("show-todo", help="List the todo slots and choice rows of a key")
    show.add_argument("form")
    arguments = parser.parse_args(argv)

    if arguments.command == "list":
        for path in sorted(keys_folder().glob("*.json")):
            key = load_key(path.stem)
            print(f"{path.stem:<16} {key['status']:<9} {'held out' if key['held_out'] else '':<9} "
                  f"answers={len(key['answers'])} choices={len(key['choices'])} todo={len(key['todo'])}")
        return 0

    if arguments.command == "build-key":
        key = build_key(arguments.form, arguments.blank, arguments.reference, held_out=arguments.held_out)
        path = save_key(arguments.form, key, overwrite=arguments.force)
        print(f"Saved draft key {path}")
        print(f"  answers={len(key['answers'])} choices={len(key['choices'])} manual={len(key['manual'])} "
              f"blank={len(key['blank'])} todo={len(key['todo'])}")
        notes = review_notes(key)
        if notes:
            print("\nAnswers with no matching Knowledge value (Knowledge gap, outdated value, or extraction noise):")
            print("\n".join("  " + line for line in notes))
        return 0

    if arguments.command == "fill-key":
        key = apply_answers(load_key(arguments.form), json.loads(arguments.answers.read_text(encoding="utf-8")))
        save_key(arguments.form, key)
        print(f"Filled {arguments.form}: answers={len(key['answers'])} manual={len(key['manual'])} "
              f"blank={len(key['blank'])} ticked rows={sum(bool(group['expect']) for group in key['choices'])}")
        return 0

    if arguments.command == "show-todo":
        key = load_key(arguments.form)
        for item in key["todo"]:
            if item["question"]:
                print(f"{item['slot']}\t{item['question'][:90]}")
        for group in key["choices"]:
            options = " / ".join(caption or slot for slot, caption in group["options"].items())
            print(f"CHOICE {group['group']}\t{group['question'][:80]}\t[{options}]")
        return 0

    if arguments.command == "summary":
        rows = latest_summaries()
        if not rows:
            print("No scorecards yet. Run: python -m evaluation.scorecard run <form>")
            return 0
        print(f"{'form':<16}{'commit':<9}{'answerable':>11}{'correct':>9}{'partial':>9}"
              f"{'wrong':>7}{'moved':>7}{'missed':>8}{'extra':>7}{'precision':>11}{'coverage':>10}")
        for row in rows:
            s = row["summary"]
            precision = "-" if s["precision"] is None else f"{s['precision']:.0%}"
            coverage = "-" if s["coverage"] is None else f"{s['coverage']:.0%}"
            print(f"{row['form']:<16}{row.get('engine_commit') or '-':<9}{s['answerable']:>11}{s['correct']:>9}"
                  f"{s['partial']:>9}{s['wrong']:>7}{s.get('moved', 0):>7}{s['missed']:>8}{s['extra']:>7}{precision:>11}{coverage:>10}")
        print_cause_table(rows)
        return 0

    key = load_key(arguments.form)
    if arguments.command == "run":
        signer, product = key_setup(key, signer=arguments.signer, product=arguments.product)
        output = run_engine(key, signer, product)
    else:
        output = arguments.file
    card = score_file(key, output, trace=miss_causes.load_trace(output))
    print(format_report(card))
    print(f"\nSaved details to {save_result(card)}")
    return 0


if __name__ == "__main__":
    from questionnaire.local_settings import load_local_settings
    load_local_settings()          # .env: model server and optional data root
    sys.exit(main())
