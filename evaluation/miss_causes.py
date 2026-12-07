"""Explain *why* the engine left an answer blank.

The scorecard alone says that a slot was missed. To fix the engine we need to
know where in the pipeline the answer got lost. A live ``scorecard run`` keeps
the engine's own record of every position (an *engine trace*) and saves it
next to the filled file. Scoring then looks up each missed slot in that trace:

    not_detected         no question was mapped to this place
    dismissed_as_layout  the model said this place is not an answer field
    question_rejected    the model found a question, but a local check refused the mapping
    no_knowledge_chosen  question found, but the model picked no usable Knowledge
                         (Knowledge has a value); the detail shows if the model said it was unsure
    knowledge_gap        question found, and no current Knowledge value looks like the answer
    knowledge_not_eligible  the model chose a fact that is expired, restricted or out of scope
    held_for_review      an answer was found, but it waits for the reviewer as a suggestion
    verifier_rejected    the verification step refused the proposed answer
    check_rejected       a Python safety check refused the proposed answer
    condition_unknown    the question depends on a condition the engine could not resolve
    unsupported_control  this kind of field cannot be written yet
    marked_not_applicable, preserved, write_failed, written_elsewhere

The trace contains question labels, reason codes, Knowledge IDs and held
suggestions, so it is saved under the Git-ignored ``output/`` folder only.
"""

import json
from pathlib import Path

from evaluation.compare import CORRECT, PARTIAL, as_boolean, best_match
from ingestion.slots import text_slot_id

NOT_IN_INVENTORY = "not_in_inventory"
NOT_DETECTED = "not_detected"
DISMISSED = "dismissed_as_layout"
QUESTION_REJECTED = "question_rejected"
NO_KNOWLEDGE = "no_knowledge_chosen"
KNOWLEDGE_GAP = "knowledge_gap"
NOT_ELIGIBLE = "knowledge_not_eligible"
HELD_FOR_REVIEW = "held_for_review"
VERIFIER_REJECTED = "verifier_rejected"
CHECK_REJECTED = "check_rejected"
CONDITION_UNKNOWN = "condition_unknown"
UNSUPPORTED = "unsupported_control"
NOT_APPLICABLE = "marked_not_applicable"
PRESERVED = "preserved"
WRITE_FAILED = "write_failed"
WRITTEN_ELSEWHERE = "written_elsewhere"
UNKNOWN = "unknown (no engine trace)"

# Reasons produced by the model's own verification step, not by Python checks.
_VERIFIER_REASONS = {"agent_evidence_not_supported", "agent_draft_mismatch"}
# Blocking findings that only say what happened, not that a check refused an answer.
_NOTHING_SELECTED = "no_eligible_knowledge_selected"
_INELIGIBLE_REASONS = {"knowledge_reference_not_eligible", "condition_knowledge_not_eligible"}
_CONDITION_REASONS = {"condition_unresolved"}
_NOT_MET_REASONS = {"condition_not_met"}


def build_trace(prepared, result) -> dict:
    """Record, for every native position, what the engine decided about it.

    ``prepared`` is the engine's PreparedQuestionnaire and ``result`` the
    ProcessingResult of writing it. Both stay inside this process; only plain
    codes and labels are copied out.
    """
    plan = prepared._plan
    inventory = plan.native_inventory
    sources = {source.source_id: source for source in inventory.sources}
    coverage = {item.target_id: item for item in plan.target_coverage}
    field_of_target = {target_id: index for index, target_ids in plan.native_targets.items()
                       for target_id in target_ids}

    targets = {}
    for target in inventory.targets:
        item = coverage.get(target.target_id)
        slot = text_slot_id(target.source_id, sources) if target.source_id in sources else None
        targets[target.target_id] = {
            "slot": slot,
            "state": item.state if item else "not_offered",
            "reason": item.reason if item else None,
            "field": field_of_target.get(target.target_id),
        }

    findings = {}
    for issue in plan.diagnostics:
        if issue.field_index is not None:
            findings.setdefault(issue.field_index, []).append(
                {"reason": issue.reason, "severity": issue.severity})

    written = {item.field_index for item in result.fields if item.status.value == "filled"}
    confidence = {match.field_index: match.confidence for match in plan.matches}
    proposals = _model_proposals(plan)
    fields = {}
    for row in prepared.fields:
        held = row.review_suggestion
        fields[str(row.field_index)] = {
            "label": row.label,
            "status": row.status.value,
            "reason": row.reason,
            "fact_ids": list(row.fact_ids),
            "written": row.field_index in written,
            "confidence": confidence.get(row.field_index),
            "held_value": held.value if held else None,
            "held_fact_ids": list(held.fact_ids) if held else [],
            "findings": findings.get(row.field_index, []),
            "proposal": proposals.get(row.field_index),
        }
    return {"targets": targets, "fields": fields}


def _model_proposals(plan) -> dict[int, dict]:
    """What the model proposed for each field, so a refused answer can be judged later.

    The model's interpretation is matched to engine fields by their native
    locations. Values are copied from the run's eligible answers when known.
    """
    if not plan.interpretation_json:
        return {}
    by_targets = {tuple(sorted(target_ids)): index for index, target_ids in plan.native_targets.items()}

    def answers(identifiers):
        return [{"id": identifier, "value": _candidate_value(plan.candidates.get(identifier))}
                for identifier in identifiers]

    proposals = {}
    for item in json.loads(plan.interpretation_json).get("fields", []):
        index = by_targets.get(tuple(sorted(item["target_ids"])))
        if index is None:
            continue
        request = item.get("request") or {}
        answer_plan = item.get("answer_plan") or {}
        proposals[index] = {
            "request": {key: request.get(key) for key in ("kind", "subject_role", "topic") if request.get(key)},
            "answers": answers(item.get("knowledge_ids", [])),
            "choices": [{"target": choice["target_id"], "answers": answers(choice["knowledge_ids"])}
                        for choice in item.get("choice_selections", [])],
            "requirements": [{"quote": requirement["quote"][:200], "expected": requirement.get("expected"),
                              "answers": answers(requirement.get("knowledge_ids", []))}
                             for requirement in answer_plan.get("requirements", [])],
        }
    return proposals


def _candidate_value(candidate) -> str | None:
    return None if candidate is None else str(candidate.value)[:200]


def trace_path(output_path: Path) -> Path:
    return output_path.with_name(output_path.stem + ".trace.json")


def save_trace(trace: dict, output_path: Path) -> Path:
    path = trace_path(output_path)
    path.write_text(json.dumps(trace, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


def load_trace(output_path: Path) -> dict | None:
    """The trace of a ``scorecard run`` output, or None for files from elsewhere."""
    path = trace_path(Path(output_path))
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else None


def targets_of_text_slot(trace: dict, slot: str) -> list[str]:
    return [target_id for target_id, info in trace["targets"].items() if info["slot"] == slot]


def explain(trace: dict | None, target_ids) -> tuple[str, str, dict | None]:
    """Return (cause, detail, engine field) for a slot made of ``target_ids``.

    The engine field is returned so the caller can compare a held suggestion
    with the expected answer.
    """
    if trace is None:
        return UNKNOWN, "", None
    infos = [trace["targets"][target_id] for target_id in target_ids if target_id in trace["targets"]]
    if not infos:
        return NOT_IN_INVENTORY, "", None

    field_indexes = list(dict.fromkeys(info["field"] for info in infos if info["field"] is not None))
    if not field_indexes:
        return _undetected(infos)

    # A slot can belong to more than one question (for example a shared cell).
    # The first one that got furthest through the pipeline explains it best.
    explained = [(*_explain_field(trace["fields"][str(index)]), trace["fields"][str(index)])
                 for index in field_indexes if str(index) in trace["fields"]]
    if not explained:
        return NOT_DETECTED, "field missing from review", None
    explained.sort(key=lambda item: _PIPELINE_ORDER.index(item[0]))
    cause, detail, field = explained[-1]
    return cause, f"{field['label'][:50]!r} {detail}".strip(), field


def _undetected(infos) -> tuple[str, str, None]:
    states = {(info["state"], info["reason"]) for info in infos}
    if any(state == "not_question" for state, _ in states):
        return DISMISSED, "", None
    rejected = sorted(reason for state, reason in states if state == "needs_review" and reason)
    if rejected:
        return QUESTION_REJECTED, ", ".join(rejected), None
    return NOT_DETECTED, ", ".join(sorted(state for state, _ in states)), None


def _explain_field(field: dict) -> tuple[str, str]:
    blocking = [item["reason"] for item in field["findings"] if item["severity"] == "blocking"]
    review = [item["reason"] for item in field["findings"] if item["severity"] == "review"]
    if field["written"]:
        return WRITTEN_ELSEWHERE, ""
    if field["status"] == "proposed":
        return WRITE_FAILED, ""
    if field["status"] == "preserved":
        return PRESERVED, ""
    if field["status"] == "not_applicable":
        return NOT_APPLICABLE, ""
    if any(reason in _VERIFIER_REASONS for reason in blocking):
        return VERIFIER_REJECTED, ", ".join(blocking)
    if any(reason in _INELIGIBLE_REASONS for reason in blocking):
        return NOT_ELIGIBLE, ", ".join(blocking)
    if any(reason in _CONDITION_REASONS for reason in blocking):
        return CONDITION_UNKNOWN, ""
    if any(reason in _NOT_MET_REASONS for reason in blocking):
        return NOT_APPLICABLE, "condition not met"
    checks = [reason for reason in blocking if reason != _NOTHING_SELECTED]
    if checks:
        return CHECK_REJECTED, ", ".join(checks)
    if field["held_value"] is not None:
        return HELD_FOR_REVIEW, ", ".join(review)
    if field["reason"] == "unknown_applicability" or "condition_unresolved" in review:
        # With no answer chosen, the missing Knowledge is the real blocker;
        # resolving the condition alone would still leave the field blank.
        if not field["fact_ids"] and _NOTHING_SELECTED in blocking:
            return NO_KNOWLEDGE, "condition also unresolved"
        return CONDITION_UNKNOWN, ""
    if field["reason"] == "unsupported_control":
        return UNSUPPORTED, ""
    # Review findings without a held answer: the model was unsure and the
    # engine kept nothing to suggest. Show the findings and the confidence.
    detail = review + ([f"confidence {field['confidence']:.2f}"] if field.get("confidence") is not None else [])
    return NO_KNOWLEDGE, ", ".join(detail)


# From "never reached" to "almost written"; used to pick the most telling field.
_PIPELINE_ORDER = [
    NO_KNOWLEDGE, UNSUPPORTED, CONDITION_UNKNOWN, NOT_ELIGIBLE, CHECK_REJECTED, VERIFIER_REJECTED,
    HELD_FOR_REVIEW, NOT_APPLICABLE, PRESERVED, WRITE_FAILED, WRITTEN_ELSEWHERE,
]


def knowledge_has_value(expected: str, knowledge_values: dict[str, list[str]]) -> bool:
    """Does any current Knowledge value look like the expected answer?

    Yes/No values are skipped: "Yes" looks like every other "Yes". This is a
    hint for sorting misses, not proof that the right fact exists.
    """
    for values in knowledge_values.values():
        for value in values:
            if as_boolean(value) is not None:
                continue
            if best_match(value, [expected]) in (CORRECT, PARTIAL):
                return True
    return False


def held_answer_quality(field: dict | None, acceptable: list[str]) -> str:
    """Would the suggestion that waits for review have been right?"""
    if not field or field["held_value"] is None:
        return ""
    return f"held answer {best_match(field['held_value'], acceptable)}"
