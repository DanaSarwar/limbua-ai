"""One proposal/correction request with native and grounded-answer validation.

Every inventoried target keeps a visible outcome, including model omissions.
There are no retries, context continuations or hidden grouped-mode fallbacks.
"""

from collections import Counter
from dataclasses import dataclass, field, replace
from hashlib import sha256
import json
import math
from time import monotonic
from typing import Any

from pydantic import ValidationError

from models.interpretation import (
    DocumentInterpretation, DocumentInventory, FieldInterpretation, MINIMUM_CONFIDENCE, NativeTargetKind,
)
from models.processing import ModelRequestStatistics, PreparationProgress, ProgressCallback, TargetCoverage
from ingestion.docx.text_spans import choice_label
from questionnaire.assistant_knowledge import AssistantKnowledge
from questionnaire.document_images import DocumentImages
from questionnaire.discovery_payload import (
    DiscoveryIssue, MAX_DOCUMENT_CHARS, check_inventory_input,
    mapping_document_view, prepare_discovery_document,
)
from questionnaire.interpretation import InterpretationParseError, ValidatedInterpretation, validate_interpretation
from questionnaire.model_request import MAX_REQUEST_SECONDS, request_model
from questionnaire.model_client import create_model_client, model_settings
from questionnaire.response_targets import (
    CONTROL_KINDS, add_native_column_heading, add_native_option_labels, align_header_sources,
    is_response_label, normalize_text_locations, targets_overlap,
)
from questionnaire.combined_interpretation import (
    SHARED_SYSTEM_PROMPT, parse_response, response_format, step_instructions,
)
from questionnaire.model_references import (
    company_request_content, decode_answer, decode_mapping,
)


MAX_RESPONSE_CHARS = 100000
MAX_COMPLETION_TOKENS = 24000
MAX_DISCOVERY_ITEMS = 2000
MAX_REQUEST_CHARS = 1_400_000


@dataclass(frozen=True)
class RejectedMapping:
    """A model-detected candidate retained without permission to write."""

    record_id: str
    proposal: FieldInterpretation = field(repr=False)
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class DiscoveryResult:
    interpretation: DocumentInterpretation = field(repr=False)
    validated: ValidatedInterpretation = field(repr=False)
    issues: tuple[DiscoveryIssue, ...]
    response_complete: bool
    attempted_calls: int
    elapsed_seconds: float
    coverage: tuple[TargetCoverage, ...] = ()
    question_ids: tuple[str, ...] = ()
    request_counts: tuple[tuple[str, int], ...] = ()
    image_pages_submitted: int = 0
    removed_question_ids: tuple[str, ...] = ()
    verification_required: bool = False
    verification_results: tuple[tuple[int, str], ...] = ()
    request_statistics: tuple[ModelRequestStatistics, ...] = ()
    rejected_mappings: tuple[RejectedMapping, ...] = ()
    repaired_question_ids: tuple[str, ...] = ()
    # Native locations in parts the document map says the customer completes.
    customer_target_ids: tuple[str, ...] = ()


@dataclass
class _Question:
    question_id: str
    mapping: FieldInterpretation
    answer: FieldInterpretation | None = None
    reason: str | None = None
    preserved: bool = False

    @property
    def interpreted(self):
        return self.mapping if self.reason or self.answer is None else self.answer


def _restates_direct_answer(plan, knowledge_ids, knowledge):
    """A one-part plan that only repeats a direct text answer adds nothing.

    The model sometimes wraps every answer ("Company name" -> the legal name)
    in such a plan, and the plan check then rejects good answers. Dropping it
    leaves the ordinary direct-answer checks in force. Kept are plans with
    Yes/No facts and plans expecting "false": that expected value is what
    protects a negated question (for example "which allergens are NOT present").
    """
    if plan is None or len(plan.requirements) != 1:
        return False
    requirement = plan.requirements[0]
    candidates = {candidate.id: candidate for candidate in knowledge.candidates}
    selected = [candidates.get(identifier) for identifier in requirement.knowledge_ids]
    return (requirement.expected is not False and bool(selected)
            and set(requirement.knowledge_ids) == set(knowledge_ids)
            and all(candidate is not None and candidate.response_type != "boolean" for candidate in selected))


def create_discovery_client(api_key: str, settings=None):
    """Credentials stay with the client and never enter model messages."""
    return create_model_client(api_key, settings)


class _Workflow:
    """Shared native reference checks; these steps do not call the model."""

    def __init__(self, inventory, knowledge, prepared, images):
        self.inventory, self.knowledge = inventory, knowledge
        self.native_view, self.images = prepared, images
        self.calls = 0
        self.issues = list(prepared.issues)
        self.questions = {}
        self.rejected_mappings = {}
        self.rejected_bindings = {}
        self.repaired_question_ids = ()
        self.targets = {target.target_id: target for target in inventory.targets}
        self.target_order = {identifier: index for index, identifier in enumerate(dict.fromkeys(
            identifier for region in inventory.regions for identifier in region.target_ids))}
        self.coverage = {identifier: TargetCoverage(identifier) for identifier in self.targets
                         if identifier in prepared.target_ids}
        self.sources = prepared.source_ids
        self.offered_targets = prepared.target_ids
        self.response_complete = False
        self.references = prepared.references
        self.image_pages_submitted = 0
        self.removed_question_ids = ()
        self.request_statistics = ()
        self.new_field_targets = self.offered_targets
        self.issues.extend(DiscoveryIssue(reason) for reason in images.issues)

    def issue(self, reason, *, references=(), stage="discovery"):
        item = DiscoveryIssue(reason=reason, reference_ids=tuple(references), stage=stage)
        if item not in self.issues:
            self.issues.append(item)

    def with_native_captions(self, mapping):
        """Add the column heading and box captions the layout shows, where the reply omitted them."""
        mapping = add_native_column_heading(mapping, self.inventory, self.sources)
        return add_native_option_labels(mapping, self.inventory, self.sources)

    def accept_mappings(self, reply):
        regions = self.native_view.document["regions"]
        context_regions = {region["region_id"]: tuple(source["source_id"] for source in region["sources"])
                           for region in regions if region["sources"]}
        source_aliases = {alias: source["source_id"] for region in regions for source in region["sources"]
                          for alias in source.get("source_aliases", [])}
        decoded = []
        for index, item in enumerate(reply.fields):
            try:
                mapping = decode_mapping(item, self.references, context_regions=context_regions,
                    source_aliases=source_aliases, native_targets=self.targets,
                    inventory=self.inventory, offered_source_ids=self.sources)
                decoded.extend((index, self.with_native_captions(align_header_sources(part, self.inventory)))
                               for part in normalize_text_locations(mapping, self.inventory))
            except ValidationError:
                self.issue("context_reference_limit_exceeded", stage="interpretation")
        checked = validate_interpretation(self.inventory, DocumentInterpretation(fields=tuple(mapping for _, mapping in decoded)),
            minimum_confidence=0, offered_source_ids=self.sources, offered_target_ids=self.offered_targets)
        # Zero is only for structural inspection: uncertain mappings remain
        # visible for manual review and cannot receive automatic answer values.
        for issue in checked.issues:
            if issue.severity != "blocking":
                continue  # Final validation attaches these findings to the retained field.
            proposal = decoded[issue.proposal_index][1] if issue.proposal_index is not None else None
            refs = tuple(identifier for identifier in proposal.question_source_ids + proposal.target_ids
                         if identifier in self.sources or identifier in self.offered_targets) if proposal else ()
            self.issue(issue.reason, references=refs,
                       stage="writing" if issue.reason.startswith("unsupported_") else "interpretation")
            if proposal:
                identity = json.dumps([proposal.question_source_ids, proposal.context_source_ids,
                                       proposal.target_ids], ensure_ascii=False)
                record_id = 'R' + sha256(identity.encode()).hexdigest()[:12]
                previous = self.rejected_mappings.get(record_id)
                self.rejected_mappings[record_id] = RejectedMapping(record_id, proposal,
                    tuple(dict.fromkeys((*previous.reasons, issue.reason))) if previous else (issue.reason,))
                bindings = self.rejected_bindings.setdefault(str(decoded[issue.proposal_index][0]), [])
                if record_id not in bindings:
                    bindings.append(record_id)
                for identifier in proposal.target_ids:
                    if identifier in self.offered_targets and self.coverage[identifier].question_id is None:
                        state = ("unsupported" if issue.reason.startswith("unsupported_")
                                 or issue.reason in {"protected_question", "protected_target_caption"} else "needs_review")
                        self.coverage[identifier] = TargetCoverage(identifier, state, issue.reason)
        accepted = {tuple(origin.target_ids) for origin in checked.origins}
        existing = {tuple(record.mapping.target_ids) for record in self.questions.values()}
        if len(self.questions) + len(accepted - existing) > MAX_DISCOVERY_ITEMS:
            self.issue("interpretation_item_budget_exhausted")
            return
        bindings = {}
        ordered = sorted(((index, mapping) for index, mapping in decoded if tuple(mapping.target_ids) in accepted),
                         key=lambda pair: min(self.target_order[item] for item in pair[1].target_ids))
        for index, mapping in ordered:
            collisions = [record for record in self.questions.values() if any(
                targets_overlap(self.targets[left], self.targets[right])
                for left in record.mapping.target_ids for right in mapping.target_ids)]
            if collisions:
                for record in collisions:
                    if record.mapping.model_dump(exclude={"confidence"}) == mapping.model_dump(exclude={"confidence"}):
                        if mapping.confidence > record.mapping.confidence:
                            record.mapping = mapping
                        continue
                    record.reason = "mapping_conflict"
                    self.issue(record.reason, references=record.mapping.target_ids, stage="interpretation")
                continue
            if len(self.questions) >= MAX_DISCOVERY_ITEMS:
                self.issue("interpretation_item_budget_exhausted")
                continue
            identifier = f"Q{len(self.questions) + 1}"
            record = _Question(identifier, mapping, preserved=any(self.targets[item].current_selected for item in mapping.target_ids))
            self.questions[identifier] = record
            bindings.setdefault(str(index), []).append(record)
            for target_id in mapping.target_ids:
                self.coverage[target_id] = TargetCoverage(target_id, "preserved" if record.preserved else "mapped", question_id=identifier)
        return bindings

    def accept_answers(self, answers):
        offered = self.questions
        counts = Counter(answer.question_id for answer in answers)
        for answer in answers:
            if answer.question_id not in offered or counts[answer.question_id] != 1:
                self.issue("answer_question_not_offered_or_duplicate", stage="knowledge")
                continue
            record = offered[answer.question_id]
            interpreted = decode_answer(answer, record.mapping, self.references)
            interpreted = interpreted.model_copy(update={"knowledge_ids": tuple(dict.fromkeys(interpreted.knowledge_ids))})
            if _restates_direct_answer(interpreted.answer_plan, interpreted.knowledge_ids, self.knowledge):
                interpreted = interpreted.model_copy(update={"answer_plan": None})
            selected = interpreted.knowledge_ids
            reason = None
            if not set(selected) <= self.knowledge.candidate_ids:
                reason = "knowledge_reference_not_eligible"
            elif any(condition.knowledge_id not in self.knowledge.candidate_ids for condition in interpreted.conditions):
                reason = "condition_knowledge_not_eligible"
            elif any(not set(condition.source_ids) <= self.sources for condition in interpreted.conditions):
                reason = "condition_source_not_offered"
            elif any(selection.target_id not in record.mapping.target_ids for selection in interpreted.choice_selections):
                reason = "choice_target_not_offered"
            elif any(not set(selection.knowledge_ids) <= set(selected) for selection in interpreted.choice_selections):
                reason = "choice_knowledge_not_offered"
            if reason:
                self.issue(reason, references=(record.question_id,), stage="knowledge")
                continue
            # A bad condition/selection must not make an already mapped question
            # disappear in final native validation. Reject only this answer.
            mapping_sources = frozenset(record.mapping.question_source_ids + record.mapping.context_source_ids
                                        + tuple(record.mapping.option_label_source_ids.values()))
            checked = validate_interpretation(self.inventory, DocumentInterpretation(fields=(interpreted,)),
                minimum_confidence=0, offered_source_ids=self.sources | mapping_sources,
                offered_target_ids=frozenset(record.mapping.target_ids))
            blocking = [issue for issue in checked.issues if issue.severity == "blocking"]
            if blocking:
                for issue in blocking:
                    self.issue(issue.reason, references=(record.question_id,), stage="knowledge")
                continue
            record.answer = interpreted

    def result(self, start):
        records = list(self.questions.values())
        combined = DocumentInterpretation(fields=tuple(
            record.mapping if record.reason else record.interpreted for record in records))
        checked = validate_interpretation(self.inventory, combined, minimum_confidence=0,
                                         offered_source_ids=self.sources, offered_target_ids=self.offered_targets)
        return DiscoveryResult(
            interpretation=combined, validated=checked, issues=tuple(self.issues),
            response_complete=self.response_complete, attempted_calls=self.calls,
            elapsed_seconds=monotonic() - start, coverage=tuple(self.coverage.values()),
            question_ids=tuple(record.question_id for record in records),
            request_counts=(("combined", self.calls),), image_pages_submitted=self.image_pages_submitted,
            removed_question_ids=self.removed_question_ids,
            request_statistics=self.request_statistics,
            rejected_mappings=tuple(self.rejected_mappings.values()),
            repaired_question_ids=self.repaired_question_ids,
        )


def _request_content(workflow, review_context=None, outline=None):
    """The eligible Knowledge (of a part's topics, in section mode) and the document view."""
    document = workflow.native_view.document
    # Shared parts first (the server reuses their reading across steps), step parts last.
    return company_request_content({
        "company_context": workflow.references.company_context(workflow.knowledge),
        "document": mapping_document_view(document),
        **({"outline": list(outline)} if outline else {}),
        "stage": "correct" if review_context is not None else "combined",
        **({"inspection": review_context} if review_context is not None else {})})


# The model chose a group of tickable boxes but named no box (or no captions).
BOX_MISSING_FINDINGS = {"choice_selection_missing", "missing_option_label_reference"}


def _questions_missing_a_box(review_context, selection_targets, already_repaired):
    """Question IDs whose correction must name a box and its captions, or return null."""
    tickable = set(selection_targets)
    return tuple(question['id'] for question in (review_context or {}).get('questions', ())
                 if question['id'] not in already_repaired
                 and question['mapping'].get('t') and set(question['mapping']['t']) <= tickable
                 and any(finding['reason'] in BOX_MISSING_FINDINGS for finding in question.get('local_findings', ())))


@dataclass
class _BuiltRequest:
    """One discovery request, built but not sent (``prompt`` is None when it cannot be sent)."""
    workflow: _Workflow
    prompt: str | None
    format: dict | None
    user_content: list | None
    editable: set | None = None

    @property
    def messages(self):
        return [{"role": "system", "content": self.prompt}, {"role": "user", "content": self.user_content}]


def build_discovery_request(inventory, *, knowledge, knowledge_view=None, section=None, part=None,
                            review_context=None, removable_question_ids=None,
                            max_content_chars=MAX_DOCUMENT_CHARS, document_images=None, packed=None):
    """Build the exact request ``discover_questions`` would send, without sending it.

    The section planner measures parts with it, so a size estimate is always
    the size of the real request.
    """
    editable = set(removable_question_ids) if removable_question_ids is not None else None
    # A planner measuring many parts passes the packed document once.
    prepared = packed or prepare_discovery_document(inventory, knowledge=knowledge, max_content_chars=max_content_chars)
    if section is not None:
        from questionnaire.sections import window_view
        prepared = window_view(prepared, section.window_region_ids)
    # The model sees, and may cite, only the Knowledge of this request.
    workflow = _Workflow(inventory, knowledge_view or knowledge, prepared, document_images or DocumentImages())
    if review_context is not None:
        # A rejected question that mixed several questions in one row keeps no
        # locations: the correction may map each of its parts as a new question.
        assigned = {identifier for question in review_context.get("questions", ())
                    if not mixes_several_questions(question)
                    for identifier in question["mapping"]["t"]}
        workflow.new_field_targets = frozenset(identifier for identifier in workflow.offered_targets
            if workflow.references.targets[identifier] not in assigned)
    if prepared.issues or not prepared.document["regions"]:
        return _BuiltRequest(workflow, None, None, None, editable=editable)
    content = _request_content(workflow, review_context, section.outline if section is not None else None)
    bounded = part if part is not None else section
    if bounded is None:
        def in_part(identifier):
            return True
    else:
        part_wire_ids = {workflow.references.targets[identifier] for identifier in bounded.field_target_ids}

        def in_part(identifier):
            return identifier in part_wire_ids
    content_characters = sum(len(part["text"]) for part in content)
    if content_characters > MAX_REQUEST_CHARS:
        workflow.issue("single_request_context_exceeds_limit")
        return _BuiltRequest(workflow, None, None, None, editable=editable)
    # Word controls and Excel in-cell checkboxes can be ticked; other Excel markers cannot.
    selection_targets = [workflow.references.targets[target.target_id] for target in inventory.targets
                         if (inventory.format_name == "DOCX" or target.kind == NativeTargetKind.NATIVE_CHECKBOX)
                         and target.target_id in workflow.offered_targets
                         and target.kind in CONTROL_KINDS and choice_label(target.label or "") is None
                         and in_part(workflow.references.targets[target.target_id])]
    repair_columns = {question['id']: {
        target: caption['source_id'] for target, caption in question['native_option_columns'].items()}
        for question in (review_context or {}).get('questions', ())
        if question['id'].startswith('R') and question.get('native_option_columns')
        and set(question['native_option_columns']) == set(question['mapping']['t'])
        and any(finding['reason'] == 'missing_option_label_reference'
                for finding in question.get('local_findings', ()))}
    format = response_format(
        source_ids=[workflow.references.sources[item] for item in workflow.sources],
        question_source_ids=[workflow.references.sources[source.source_id] for source in inventory.sources
                             if source.source_id in workflow.sources and not is_response_label(source.text)],
        target_ids=[workflow.references.targets[item] for item in workflow.offered_targets],
        field_target_ids=[target['target_id'] for region in workflow.native_view.document['regions']
                          for target in region['targets']
                          if not target.get('placement_review') and in_part(target['target_id'])],
        selection_target_ids=selection_targets,
        region_ids=[region["region_id"] for region in workflow.native_view.document["regions"]],
        answer_ids=[workflow.references.answers[candidate.id] for candidate in workflow.knowledge.candidates],
        condition_answer_ids=[workflow.references.answers[candidate.id] for candidate in workflow.knowledge.candidates
                              if candidate.response_type == "boolean"],
        topics=workflow.knowledge.context.get("topic_vocabulary", {}),
        contact_roles=workflow.knowledge.context.get("current_contacts", {}),
        removable_question_ids=removable_question_ids,
        required_answer_plans=tuple(question['id'] for question in (review_context or {}).get('questions', ())
            if any(finding['reason'] == 'answer_requirement_plan_missing'
                   for finding in question.get('local_findings', ()))),
        repair_option_columns=repair_columns,
        required_choice_selections=_questions_missing_a_box(review_context, selection_targets, repair_columns),
        new_field_target_ids=([workflow.references.targets[identifier] for identifier in workflow.new_field_targets
                               if in_part(workflow.references.targets[identifier])]
                             if review_context is not None else None))
    instructions = step_instructions(format, correcting=review_context is not None)
    prompt = SHARED_SYSTEM_PROMPT
    if (len(prompt) + len(instructions) + content_characters
            + len(json.dumps(format, separators=(",", ":"))) > MAX_REQUEST_CHARS):
        workflow.issue("single_request_context_exceeds_limit")
        return _BuiltRequest(workflow, None, None, None, editable=editable)
    user_content = [*content, {"type": "text", "text": instructions}]
    if workflow.images.pages:
        for page in workflow.images.pages:
            label = "Original questionnaire page " if review_context is None else "Unapproved provisional draft page "
            user_content.extend([{"type": "text", "text": label + page.page_id},
                {"type": "image_url", "image_url": {"url": page.data_url}}])
    if bounded is not None:
        # Last, so every part request shares the same long prefix.
        user_content.append({"type": "text", "text": bounded.instruction()})
    return _BuiltRequest(workflow, prompt, format, user_content, editable=editable)


# Rejections of one mapping that holds several questions of a row: two boxes with
# the same caption (Yes/No pairs under different column headings), or tick boxes
# together with a text cell ("%" beside each allergen). Two customer forms, 2026-11-28.
MIXED_ROW_REJECTIONS = frozenset({"duplicate_choice_label", "unsupported_mixed_controls"})


def mixes_several_questions(question):
    """Is this a rejected draft question whose single mapping mixed several questions?"""
    return question.get("field_index") is None and any(
        finding["reason"] in MIXED_ROW_REJECTIONS for finding in question.get("local_findings", ()))


async def discover_questions(
        inventory: DocumentInventory, *, knowledge: AssistantKnowledge, client: Any,
        deadline_seconds: float = 175, max_content_chars: int = MAX_DOCUMENT_CHARS,
        on_progress: ProgressCallback | None = None,
        document_images: DocumentImages | None = None,
        model_configuration=None,
        review_context=None,
        removable_question_ids=None,
        max_completion_tokens=None,
        part=None,
        section=None,
        knowledge_view=None,
) -> DiscoveryResult:
    """Interpret the whole form and choose grounded answers in at most one call.

    With a ``part`` (see proposal_parts), the request still reads the whole form
    but may only map questions at that part's answer locations. With a
    ``section`` (see sections), it reads only that part's window of the form,
    the outline of the whole form and ``knowledge_view`` (the Knowledge of the
    part's topics); answer references stay those of the complete ``knowledge``.
    """
    if part is not None and review_context is not None:
        raise ValueError("Only the first proposal is split into parts.")
    if (isinstance(deadline_seconds, bool) or not isinstance(deadline_seconds, (int, float))
            or not math.isfinite(deadline_seconds) or not 0 < deadline_seconds <= MAX_REQUEST_SECONDS):
        raise ValueError(f"Discovery deadline must be above zero and at most {MAX_REQUEST_SECONDS} seconds.")
    configuration = model_configuration or model_settings()
    start = monotonic()
    built = build_discovery_request(inventory, knowledge=knowledge, knowledge_view=knowledge_view, section=section,
        part=part, review_context=review_context, removable_question_ids=removable_question_ids,
        max_content_chars=max_content_chars, document_images=document_images)
    workflow, editable = built.workflow, built.editable
    if built.prompt is None:
        return workflow.result(start)
    prompt, format, user_content = built.prompt, built.format, built.user_content
    remaining = deadline_seconds - (monotonic() - start)
    if remaining <= 0:
        workflow.issue("discovery_deadline_exhausted")
        return workflow.result(start)
    check_inventory_input(inventory)
    workflow.calls = 1
    workflow.image_pages_submitted = len(workflow.images.pages)
    if on_progress:
        on_progress(PreparationProgress("interpreting", "interpretation"))

    reply = await request_model(client=client, configuration=configuration,
        messages=[{"role": "system", "content": prompt}, {"role": "user", "content": user_content}],
        response_format=format, timeout=remaining,
        max_tokens=MAX_COMPLETION_TOKENS if max_completion_tokens is None else max_completion_tokens,
        max_response_chars=MAX_RESPONSE_CHARS, has_images=bool(workflow.images.pages))
    check_inventory_input(inventory)
    for reason in (*reply.issues, *((reply.reason,) if reply.reason else ())):
        workflow.issue(reason)
    response_counts = {}
    if reply.text is not None:
        try:
            parsed = parse_response(reply.text, allow_removals=removable_question_ids is not None,
                prior_questions={question["id"]: question["mapping"]
                                 for question in (review_context or {}).get("questions", ())
                                 if editable is None or question["id"] in editable})
        except InterpretationParseError:
            workflow.issue("invalid_interpretation_response")
        else:
            # Locked (settled) questions can be neither edited nor removed.
            workflow.removed_question_ids = tuple(identifier for identifier in parsed.removed_question_ids
                                                  if editable is None or identifier in editable)
            if len(workflow.removed_question_ids) < len(parsed.removed_question_ids):
                workflow.issue("agent_correction_locked_question")
            bindings = workflow.accept_mappings(parsed.mapping) or {}
            accepted_edits = tuple(identifier for index, identifier in parsed.field_edit_ids
                if len(bindings.get(index, ())) == 1 and not bindings[index][0].reason)
            workflow.removed_question_ids += accepted_edits
            workflow.repaired_question_ids = accepted_edits
            response_counts = {"parsed_fields": len(parsed.mapping.fields) - len(parsed.field_edit_ids),
                "parsed_edits": len(parsed.field_edit_ids), "accepted_edits": len(accepted_edits),
                "kept_fields": len(parsed.kept_question_ids)}
            answers = []
            for answer in parsed.answers:
                records = bindings.get(answer.question_id, [])
                for rejected_id in workflow.rejected_bindings.get(answer.question_id, ()):
                    rejected = workflow.rejected_mappings[rejected_id]
                    workflow.rejected_mappings[rejected_id] = replace(rejected,
                        proposal=decode_answer(answer, rejected.proposal, workflow.references))
                if len(records) != 1:
                    if records:
                        workflow.issue("compound_answer_requires_single_location",
                            references=tuple(target for record in records for target in record.mapping.target_ids), stage="knowledge")
                    continue
                answers.append(answer.model_copy(update={"question_id": records[0].question_id}))
            workflow.accept_answers(answers)
            for error in parsed.errors:
                workflow.issue("model_schema." + error["type"], stage=error["stage"])
            if not reply.partial:
                workflow.response_complete = True
    if inventory.targets and workflow.response_complete and not workflow.questions and not workflow.rejected_mappings:
        workflow.issue("no_questions_interpreted")
    workflow.request_statistics = (replace(reply.statistics("correct" if review_context is not None else "propose",
        complete=workflow.response_complete), **response_counts),)
    for record in workflow.questions.values():
        if record.mapping.confidence < MINIMUM_CONFIDENCE:
            workflow.issue("uncertain_mapping", references=record.mapping.question_source_ids + record.mapping.target_ids,
                           stage="interpretation")
        if record.answer is None and not record.preserved:
            workflow.issue("answer_not_processed", references=(record.question_id,), stage="knowledge")
    return workflow.result(start)
