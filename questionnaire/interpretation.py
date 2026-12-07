"""Validate grounded discovery before it can enter the shared pipeline.

This stage is local and has no model client. It reconnects supported blank text,
inline slots and choice groups to observed native locations. Value planning and
explicit review remain separate from interpreting a document.
"""

from dataclasses import dataclass
from hashlib import sha256
import re
from typing import Literal

from pydantic import ValidationError

from models.interpretation import (
    AnswerPlan, FieldCondition, ChoiceSelection, MINIMUM_CONFIDENCE,
    DocumentInterpretation, DocumentInventory, FieldInterpretation, RequestedAnswer, NativeTargetKind,
)
from models.questionnaire import AnswerType, DocumentField, FieldApplicability
from questionnaire.response_targets import (
    CHOICE_TYPES, is_response_label, materialize_response, targets_overlap, choice_review_findings,
    adjacent_answer_area_finding, response_grid_label_finding, response_grid_mapping_finding,
)


TEXT_RESPONSE_TYPES = {
    AnswerType.TEXT, AnswerType.MULTILINE_TEXT, AnswerType.DATE,
    AnswerType.NUMBER, AnswerType.TABLE_VALUE,
}
PROTECTED_QUESTION = re.compile(
    r"\b(?:sign(?:ature)?|unterschrift|stamp|stempel|bank(?:ing)?|iban|bic|swift)\b",
    re.IGNORECASE,
)
BANK_CONTEXT = re.compile(r"\b(?:bank(?:ing)?|iban|bic|swift)\b", re.IGNORECASE)


def _grid_cell(source, sources):
    """Return (table, row, first column, last column) of the table/sheet cell holding ``source``."""
    coordinates = dict(source.coordinates)
    if "cell_paragraph_index" in coordinates and source.parent_id in sources:
        return _grid_cell(sources[source.parent_id], sources)
    table = coordinates.get("table_index", coordinates.get("sheet_index"))
    column = coordinates.get("cell_index", coordinates.get("column_index"))
    if table is None or column is None or "row_index" not in coordinates:
        return None
    key = ("table" if "table_index" in coordinates else "sheet", table)
    return key, coordinates["row_index"], column, column + max(source.column_span or 1, 1) - 1


def protected_caption(target, sources) -> str | None:
    """The signature/stamp/bank caption that natively labels this blank, if any.

    A cited question can be wrong by one cell: "Position, Name" cited, but the
    blank under "Signature, stamp" chosen. So this reads the blank's own layout:

    - an inline blank answers to the label right before it
      ("Position: ___  Signature: ___" holds two different blanks);
    - a blank with its own label ("Name: ___") answers to that label only;
    - an empty line inside a cell answers to the nearest line above it;
    - a bare cell answers to the label cell directly to its left, or else to
      the text cell directly above or below it that overlaps its grid columns
      most (captions under signature lines).
    """
    if target.label:
        return target.label if PROTECTED_QUESTION.search(target.label) else None
    source = sources.get(target.source_id)
    if source is None:
        return None
    if source.text.strip():
        return source.text if PROTECTED_QUESTION.search(source.text) else None
    coordinates = dict(source.coordinates)
    if "cell_paragraph_index" in coordinates:
        label = _line_above(source, sources)
        if label:
            return label if PROTECTED_QUESTION.search(label) else None
    cell = _grid_cell(source, sources)
    if cell is None:
        return None
    table, row, first, last = cell
    left = next((other for other in sources.values()
                 if not other.hidden and "cell_paragraph_index" not in dict(other.coordinates)
                 and (other_cell := _grid_cell(other, sources)) is not None
                 and other_cell[:2] == (table, row) and other_cell[3] == first - 1), None)
    if left is not None and left.text.strip():
        return left.text if PROTECTED_QUESTION.search(left.text) else None
    for neighbour_row in (row - 1, row + 1):
        best, best_overlap = None, 0
        for other in sources.values():
            if other.hidden or not other.text.strip() or "cell_paragraph_index" in dict(other.coordinates):
                continue
            other_cell = _grid_cell(other, sources)
            if other_cell is None or other_cell[0] != table or other_cell[1] != neighbour_row:
                continue
            overlap = min(last, other_cell[3]) - max(first, other_cell[2]) + 1
            if overlap > best_overlap:
                best, best_overlap = other, overlap
        if best is not None and PROTECTED_QUESTION.search(best.text):
            return best.text
    return None


def _line_above(paragraph, sources) -> str:
    """Text of the nearest non-empty paragraph above ``paragraph`` in the same cell."""
    index = dict(paragraph.coordinates)["cell_paragraph_index"]
    above = [other for other in sources.values()
             if other.parent_id == paragraph.parent_id and other.text.strip()
             and dict(other.coordinates).get("cell_paragraph_index", index) < index]
    if not above:
        return ""
    return max(above, key=lambda other: dict(other.coordinates)["cell_paragraph_index"]).text


@dataclass(frozen=True)
class InterpretationIssue:
    proposal_index: int | None
    reason: str
    severity: Literal["blocking", "review", "advisory"] = "blocking"


@dataclass(frozen=True)
class FieldOrigin:
    field_index: int
    question_source_ids: tuple[str, ...]
    context_source_ids: tuple[str, ...]
    target_ids: tuple[str, ...]
    confidence: float
    knowledge_ids: tuple[str, ...] = ()
    requires_condition: bool = False
    conditions: tuple[FieldCondition, ...] = ()
    condition_mode: str = "all"
    choice_selections: tuple[ChoiceSelection, ...] = ()
    request: RequestedAnswer | None = None
    proposal_index: int | None = None
    answer_plan: AnswerPlan | None = None
    affirming_quote: str | None = None


@dataclass(frozen=True)
class ValidatedInterpretation:
    fields: tuple[DocumentField, ...]
    origins: tuple[FieldOrigin, ...]
    issues: tuple[InterpretationIssue, ...]
    unresolved_source_ids: tuple[str, ...]
    unclaimed_target_ids: tuple[str, ...]
    limitations: tuple[str, ...]


class InterpretationParseError(ValueError):
    """Schema paths/types for model correction, without values or raw messages."""

    def __init__(self, errors):
        super().__init__("Invalid source-grounded interpretation response.")
        allowed = {"fields", "unresolved_source_ids", "question_source_ids",
                   "context_source_ids", "target_ids", "knowledge_ids", "answer_type", "confidence",
                   "requires_condition", "conditions", "condition_mode", "choice_selections",
                   "option_label_source_ids", "source_ids", "knowledge_id", "expected", "target_id",
                   "kind", "ids"}
        allowed.update({"answers", "question_id", "target_decisions", "disposition"})
        allowed.update({"request", "question", "subject_role", "topic", "contact_role", "answered_by"})
        self.details = tuple({"type": error["type"], "path": [
            part if isinstance(part, int) or part in allowed else "unknown_property"
            for part in error["loc"]]} for error in errors[:20])


def parse_interpretation(response_text: str) -> DocumentInterpretation:
    """Reject extra model fields, including invented text, values or edits.

    Never echo the response or Pydantic's value-containing diagnostics into
    ordinary logs. The discovery adapter handles remote requests separately.
    """
    try:
        return DocumentInterpretation.model_validate_json(response_text)
    except ValidationError as error:
        raise InterpretationParseError(error.errors(include_input=False, include_context=False, include_url=False)) from None
    except (ValueError, TypeError):
        raise InterpretationParseError([]) from None


def _reference_issue(proposal: FieldInterpretation, sources, targets,
                     offered_source_ids, offered_target_ids) -> str | None:
    source_ids = proposal.question_source_ids + proposal.context_source_ids
    if len(set(source_ids)) != len(source_ids):
        return "duplicate_source_reference"
    if any(identifier not in sources for identifier in source_ids):
        return "unknown_source_reference"
    if any(identifier not in offered_source_ids for identifier in source_ids):
        return "source_reference_not_offered"
    label_sources = set(proposal.option_label_source_ids.values())
    if not label_sources <= offered_source_ids or not label_sources <= sources.keys():
        return "option_label_source_not_offered"
    if any(not sources[identifier].text.strip() or sources[identifier].hidden
           or sources[identifier].has_formula for identifier in label_sources):
        return "invalid_option_label_source"
    condition_sources = {identifier for condition in proposal.conditions for identifier in condition.source_ids}
    if not condition_sources <= sources.keys() or not condition_sources <= offered_source_ids:
        return "condition_source_not_offered"
    if any(not sources[identifier].text.strip() or sources[identifier].hidden
           or sources[identifier].has_formula for identifier in condition_sources):
        return "invalid_condition_source"
    if not any(sources[identifier].text.strip() for identifier in proposal.question_source_ids):
        return "empty_source_reference"
    if any(sources[identifier].hidden for identifier in source_ids):
        return "hidden_source_reference"
    if any(sources[identifier].has_formula for identifier in source_ids):
        return "formula_source_reference"
    if len(set(proposal.target_ids)) != len(proposal.target_ids):
        return "duplicate_target_reference"
    if any(identifier not in targets for identifier in proposal.target_ids):
        return "unknown_target_reference"
    if any(identifier not in offered_target_ids for identifier in proposal.target_ids):
        return "target_reference_not_offered"
    return None


def _coordinates_are_valid(target, source, format_name) -> bool:
    coordinates = dict(target.coordinates)
    if (len(coordinates) != len(target.coordinates)
            or target.coordinates != source.coordinates
            or any(not isinstance(value, int) or isinstance(value, bool) or value < 0
                   for value in coordinates.values())):
        return False
    names = set(coordinates)
    if format_name == "XLSX":
        return names == {"sheet_index", "row_index", "column_index"}
    if format_name == "DOCX":
        return names in (
            {"paragraph_index"},
            {"table_index", "row_index", "cell_index"},
            {"table_index", "row_index", "cell_index", "cell_paragraph_index"},
        )
    return False


def _xlsx_question_alignment(proposal, sources, targets):
    """A labelled answer row must cite that row's actual label.

    This checks physical association, never the meaning of the question. The
    row label may be the question or its context (a contact grid cites the
    column header as question and the row's responsibility as context). Rows
    without their own label may still use a question above, including a merged
    label spanning the answer row. A cell holding only a box is not a label.
    """
    cited = set(proposal.question_source_ids) | set(proposal.context_source_ids)
    for identifier in proposal.target_ids:
        location = dict(targets[identifier].coordinates)
        local = set()
        for source in sources.values():
            coordinate = dict(source.coordinates)
            if not {"sheet_index", "row_index", "column_index"} <= coordinate.keys():
                continue
            if (source.text.strip("☐☒☑□■ \t\n") and not source.hidden and not source.has_formula
                    and coordinate.get("sheet_index") == location["sheet_index"]
                    and coordinate["row_index"] <= location["row_index"] < coordinate["row_index"] + source.row_span
                    and coordinate["column_index"] <= location["column_index"]):
                local.add(source.source_id)
        if local and not local.intersection(cited):
            return "question_target_row_mismatch"
    return None


def _docx_question_alignment(proposal, sources, targets, regions):
    """Require nearby question text or an aligned header in the same table.

    Distant context remains allowed. A source ID from an unrelated part of the
    file cannot relabel an arbitrary blank merely because both IDs exist.
    """
    question_regions = {index for index, region in enumerate(regions)
                        if set(proposal.question_source_ids).intersection(region.source_ids)}

    def option_or_blank(region):
        # A model-declared vertical checklist may extend beyond the ordinary
        # proximity window. Only an uninterrupted run of observed controls or
        # blank paragraphs extends it; another question/instruction stops it.
        if not region.region_id.startswith('p'):
            return False
        text = ' '.join(sources[identifier].text for identifier in region.source_ids
                        if sources[identifier].text_span is None).strip()
        if not text:
            return True
        controls = [targets[identifier] for identifier in region.target_ids
                    if targets[identifier].kind in {NativeTargetKind.NATIVE_CHECKBOX, NativeTargetKind.LEGACY_CHECKBOX,
                                                   NativeTargetKind.STATIC_MARKER, NativeTargetKind.PARENTHESIZED_MARKER}]
        for control in sorted(controls, key=lambda item: len(item.label or ''), reverse=True):
            if control.label:
                text = re.sub(re.escape(control.label), '', text, flags=re.IGNORECASE)
        return bool(controls) and not text.strip(' \t\n()[]:.,;☐☒☑□○◯OoXx✓✔')
    for identifier in proposal.target_ids:
        target = targets[identifier]
        location = dict(target.coordinates)
        if "table_index" in location:
            own_row = {source.source_id for source in sources.values()
                       if (position := dict(source.coordinates)).get("table_index") == location["table_index"]
                       and position["row_index"] == location["row_index"]
                       and position["cell_index"] <= location["cell_index"]
                       and source.text.strip() and not source.text.strip().isdecimal()
                       and not source.hidden and not is_response_label(source.text)}
            aligned_header = any(
                (position := dict(sources[source_id].coordinates)).get("table_index") == location["table_index"]
                and position["row_index"] < location["row_index"]
                and position["cell_index"] <= location["cell_index"]
                    < position["cell_index"] + sources[source_id].column_span
                for source_id in proposal.question_source_ids)
            if own_row and not own_row.intersection(proposal.question_source_ids) and not aligned_header:
                return "question_target_row_mismatch"
        local = {index for index, region in enumerate(regions) if identifier in region.target_ids}
        if any(-2 <= target - question <= 4 for target in local for question in question_regions):
            continue
        if (proposal.answer_type in CHOICE_TYPES and any(
                question < target and all(option_or_blank(region) for region in regions[question + 1:target + 1])
                for target in local for question in question_regions)):
            continue
        if "table_index" in location and any(
                (position := dict(sources[source_id].coordinates)).get("table_index") == location["table_index"]
                and position["row_index"] < location["row_index"]
                and position["cell_index"] <= location["cell_index"]
                    < position["cell_index"] + sources[source_id].column_span
                for source_id in proposal.question_source_ids):
            continue
        return "question_target_location_mismatch"
    return None


def _proposal_issue(proposal, sources, targets, format_name,
                    offered_source_ids, offered_target_ids) -> str | None:
    reason = _reference_issue(proposal, sources, targets,
                              offered_source_ids, offered_target_ids)
    if reason is not None:
        return reason
    if proposal.answer_type not in TEXT_RESPONSE_TYPES | CHOICE_TYPES | {AnswerType.MANUAL_ONLY}:
        return "unsupported_response_type"
    if proposal.answer_type == AnswerType.MANUAL_ONLY and len(proposal.target_ids) != 1:
        return "unsupported_response_type"
    for identifier in proposal.target_ids:
        target = targets[identifier]
        source = sources[target.source_id]
        if source.hidden:
            return "hidden_target_reference"
        if source.has_formula:
            return "target_is_not_blank"
        if not _coordinates_are_valid(target, source, format_name):
            return "invalid_native_coordinates"
        if (target.label_source_id and target.text_span is not None
                and target.label_source_id not in proposal.question_source_ids):
            return "question_target_slot_mismatch"
    response, reason = materialize_response(proposal, sources, targets, format_name)
    if reason:
        return reason
    label = " ".join(sources[identifier].text for identifier in proposal.question_source_ids)
    context = " ".join(sources[identifier].text for identifier in proposal.context_source_ids)
    if response.get("answer_type") == AnswerType.MANUAL_ONLY:
        return None
    if proposal.answer_type == AnswerType.MANUAL_ONLY:
        return "unsupported_target_kind"
    if PROTECTED_QUESTION.search(label) or BANK_CONTEXT.search(context):
        return "protected_question"
    if any(protected_caption(targets[identifier], sources) for identifier in proposal.target_ids):
        return "protected_target_caption"
    return None


def _mapping_findings(proposal, sources, targets, inventory, minimum_confidence):
    """Layout plausibility is not proof that an observed native mapping is invalid."""
    if proposal.confidence < minimum_confidence:
        yield "low_interpretation_confidence", "review"
    if all(is_response_label(sources[identifier].text) for identifier in proposal.question_source_ids
           if sources[identifier].text.strip()):
        yield "question_uses_response_labels", "review"
    if inventory.format_name == "XLSX":
        reason = _xlsx_question_alignment(proposal, sources, targets)
    else:
        reason = _docx_question_alignment(proposal, sources, targets, inventory.regions)
    if reason:
        # A different observed row label needs confirmation. Distance alone
        # cannot establish that the model's cross-block association is wrong.
        yield reason, "review" if reason == "question_target_row_mismatch" else "advisory"
    if proposal.answer_type != AnswerType.MANUAL_ONLY:
        grid = response_grid_mapping_finding(proposal, sources, targets)
        if grid:
            yield grid
    if proposal.answer_type not in CHOICE_TYPES:
        for identifier in proposal.target_ids:
            target = targets[identifier]
            if target.kind == NativeTargetKind.LABEL_END:
                finding = adjacent_answer_area_finding(target, sources, targets)
                if finding:
                    yield finding
                grid = response_grid_label_finding(target, sources, targets)
                if grid:
                    yield grid
    else:
        yield from ((reason, "review") for reason in dict.fromkeys(choice_review_findings(proposal, sources, targets)))


def validate_interpretation(
        inventory: DocumentInventory, interpretation: DocumentInterpretation, *,
        minimum_confidence: float = MINIMUM_CONFIDENCE,
        offered_source_ids: frozenset[str] | None = None,
        offered_target_ids: frozenset[str] | None = None,
) -> ValidatedInterpretation:
    """Reconnect untrusted references to native locations, never write answers."""
    if not 0 <= minimum_confidence <= 1:
        raise ValueError("Interpretation confidence threshold must be between zero and one.")
    if sha256(inventory.source_path.read_bytes()).hexdigest() != inventory.input_sha256:
        raise ValueError("Input changed after inventory; read it again.")
    sources = {source.source_id: source for source in inventory.sources}
    targets = {target.target_id: target for target in inventory.targets}
    if len(sources) != len(inventory.sources) or len(targets) != len(inventory.targets):
        raise ValueError("Native inventory IDs must be unique.")
    if any(target.source_id not in sources for target in inventory.targets):
        raise ValueError("Native targets must refer to existing inventory sources.")
    # Future model calls must pass the exact IDs in their safe projection. The
    # default is for local, synthetic interpretation checks only; this function
    # does not prepare or transmit a payload.
    offered_source_ids = frozenset(sources) if offered_source_ids is None else offered_source_ids
    offered_target_ids = frozenset(targets) if offered_target_ids is None else offered_target_ids
    if not offered_source_ids <= sources.keys() or not offered_target_ids <= targets.keys():
        raise ValueError("Offered references must belong to the native inventory.")
    fields = []
    origins = []
    issues = []
    valid_proposals = []
    for proposal_index, proposal in enumerate(interpretation.fields):
        reason = _proposal_issue(
            proposal, sources, targets, inventory.format_name, offered_source_ids, offered_target_ids,
        )
        if reason is not None:
            issues.append(InterpretationIssue(proposal_index, reason))
        else:
            target = targets[proposal.target_ids[0]]
            label = " ".join(sources[identifier].text for identifier in proposal.question_source_ids
                             if sources[identifier].text.strip())
            valid_proposals.append((proposal_index, proposal, target, label))

    # Reject both sides of a collision rather than choosing the first proposal.
    collisions = set()
    for position, (proposal_index, _, target, _) in enumerate(valid_proposals):
        for other_index, _, other_target, _ in valid_proposals[position + 1:]:
            first_proposal = interpretation.fields[proposal_index]
            other_proposal = interpretation.fields[other_index]
            if any(targets_overlap(targets[left], targets[right])
                   for left in first_proposal.target_ids for right in other_proposal.target_ids):
                collisions.update((proposal_index, other_index))
    for proposal_index, proposal, target, label in valid_proposals:
        if proposal_index in collisions:
            issues.append(InterpretationIssue(proposal_index, "overlapping_targets"))
            continue
        field_index = len(fields)
        try:
            response, _ = materialize_response(proposal, sources, targets, inventory.format_name)
            document_field = DocumentField(
                field_index=field_index, label=label,
                context_labels=[sources[identifier].text for identifier in dict.fromkeys(
                    proposal.context_source_ids + tuple(identifier for condition in proposal.conditions
                                                        for identifier in condition.source_ids)
                ) if sources[identifier].text.strip()],
                **({"answer_type": proposal.answer_type} if "answer_type" not in response else {}),
                applicability=FieldApplicability.UNKNOWN,
                applicability_reason="Assisted applicability has not been resolved by the service.",
                **response,
            )
        except (ValidationError, TypeError):
            issues.append(InterpretationIssue(proposal_index, "invalid_native_coordinates"))
            continue
        fields.append(document_field)
        issues.extend(InterpretationIssue(proposal_index, reason, severity)
                      for reason, severity in _mapping_findings(proposal, sources, targets, inventory, minimum_confidence))
        knowledge_ids = list(proposal.knowledge_ids)
        if proposal.answer_plan is not None:
            for requirement in proposal.answer_plan.requirements:
                knowledge_ids.extend(requirement.knowledge_ids)
        origins.append(FieldOrigin(
            field_index=field_index, question_source_ids=proposal.question_source_ids,
            context_source_ids=proposal.context_source_ids, target_ids=proposal.target_ids,
            confidence=proposal.confidence, knowledge_ids=tuple(dict.fromkeys(knowledge_ids)),
            requires_condition=proposal.requires_condition, conditions=proposal.conditions,
            condition_mode=proposal.condition_mode, choice_selections=proposal.choice_selections,
            answer_plan=proposal.answer_plan,
            affirming_quote=proposal.affirming_quote,
            request=proposal.request,
            proposal_index=proposal_index,
        ))
    unresolved = []
    for source_id in interpretation.unresolved_source_ids:
        if (source_id not in offered_source_ids or not sources[source_id].text.strip()
                or sources[source_id].hidden or sources[source_id].has_formula):
            issues.append(InterpretationIssue(None, "invalid_unresolved_source_reference"))
        elif source_id in unresolved:
            issues.append(InterpretationIssue(None, "duplicate_unresolved_source_reference"))
        else:
            unresolved.append(source_id)
    claimed = {identifier for origin in origins for identifier in origin.target_ids}
    return ValidatedInterpretation(
        fields=tuple(fields), origins=tuple(origins), issues=tuple(sorted(
            issues, key=lambda issue: (issue.proposal_index is None, issue.proposal_index or 0, issue.reason),
        )), unresolved_source_ids=tuple(unresolved),
        unclaimed_target_ids=tuple(target.target_id for target in inventory.targets if target.target_id not in claimed),
        limitations=inventory.limitations,
    )
