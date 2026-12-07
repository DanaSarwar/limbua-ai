"""Bounded propose / inspect-and-correct / verify orchestration.

The model selects native locations and eligible IDs. The service supplies actual
temporary drafts; this module cannot edit files, values or canonical Knowledge.
"""

import asyncio
from dataclasses import dataclass, field, replace
import json
import math
import os
from time import monotonic

from models.interpretation import DocumentInterpretation
from models.processing import PreparationProgress, TargetCoverage
from questionnaire.discovery import (
    DiscoveryResult, MAX_REQUEST_CHARS, MIXED_ROW_REJECTIONS, build_discovery_request, discover_questions,
)
from questionnaire.combined_interpretation import SHARED_SYSTEM_PROMPT
from questionnaire.discovery_payload import (
    DiscoveryIssue, check_inventory_input, mapping_document_view, prepare_discovery_document,
)
from questionnaire.document_images import DocumentImages
from questionnaire.document_verification import (
    VERIFICATION_PROMPT, parse_verification, plan_identifier, verification_format,
)
from questionnaire.interpretation import validate_interpretation
from questionnaire.model_client import model_settings
from questionnaire.model_request import request_ceiling, request_model, response_shape
from questionnaire.model_references import company_request_content
from questionnaire.proposal_parts import merge_parts, plan_parts
from questionnaire.response_targets import targets_overlap


# Proposed answers per verification request; batches run at the same time.
VERIFY_BATCH_SIZE = 25
# Every request has its own ceiling, sized to the output it may write
# (model_request.request_ceiling), and stops early only when the server goes quiet.
# So a long form simply takes longer; there is no fixed time per form.
# When a caller sets a short overall limit, verification still gets this share of it:
# an unverified answer is never written, so a batch cut short blanks up to 25
# answers (a customer form, section 19, 2026-11-26). A failed batch is retried once within
# its own bounded window.
VERIFY_MIN_SHARE = 0.43
VERIFY_RETRY_SHARE = 0.35
# The correction gets the same protection: it adds the plans of "and"/"or" questions,
# and when it broke off early the questions after that point stayed held (a customer
# form, section 19 on a slow server, 2026-11-26).
CORRECTION_MIN_SHARE = 0.43
# Reasons worth one more try: the request broke off or ran out of time. A request
# that is too large or refused would fail the same way again.
RETRYABLE_VERIFY_REASONS = frozenset({"discovery_deadline_exhausted", "model_went_quiet", "discovery_request_failed",
                                      "incomplete_model_response", "empty_model_response",
                                      "invalid_model_envelope"})
# Output limit of one proposal request (or of one part of a large form).
PROPOSAL_TOKENS = 12000
VERIFY_TOKENS = 12000
# Rendering the draft pictures takes longer for more pages (LibreOffice, then one
# picture per page): 10 s plus 1.5 s per page, at most one minute.
RENDER_SECONDS = 10
RENDER_SECONDS_PER_PAGE = 1.5
MAX_RENDER_SECONDS = 60


def render_seconds(images):
    pages = len(images.pages) if images is not None else 0
    return min(MAX_RENDER_SECONDS, RENDER_SECONDS + RENDER_SECONDS_PER_PAGE * pages)


@dataclass(frozen=True)
class DraftInspection:
    report: dict = field(repr=False)
    images: DocumentImages = field(default_factory=DocumentImages, repr=False)


# Local findings that mean a written answer still needs the model's attention.
# Advisory notes do not: they never block an answer.
OPEN_FINDING_SEVERITIES = {"blocking", "review"}
WRITTEN_STATUSES = {"proposed", "not_applicable"}


def settled_question_ids(questions):
    """Written answers that passed every local check are locked for correction.

    The correction step used to rewrite many answers that had no reported
    problem, and sometimes made a correct one worse. It may now change only
    held, rejected or flagged questions and add questions at unused locations.
    The final verification still checks every settled answer.
    """
    return tuple(question["id"] for question in questions
                 if question["field_index"] is not None
                 and question["was_written"]
                 and question["status"] in WRITTEN_STATUSES
                 and not any(finding["severity"] in OPEN_FINDING_SEVERITIES
                             for finding in question["local_findings"]))


# Every request must fit the model's context window. A question the request
# does not decide is sent as this short summary: enough to see the whole draft
# (what is mapped where, with which value), without its full evidence.
SUMMARY_FIELDS = ("id", "field_index", "label", "status", "mapping", "proposed_value", "selected_options",
                  "was_written")
SUMMARY_NOTE = ("Questions with summarised=true are shown briefly: finding_reasons lists their local finding "
                "reasons and selected_answer_ids their chosen eligible answer references; look those up in "
                "company_context. The complete document and Knowledge are still supplied.")
# Findings that need no evidence detail to repair: no answer was chosen, or only
# the placement is wrong. The chosen answer IDs stay visible in the mapping.
NO_DETAIL_FINDINGS = {"no_eligible_knowledge_selected", "uncertain_mapping_or_answer", "overlapping_targets",
                      "question_target_row_mismatch", "response_grid_target_mismatch"}


def summarise(question):
    summary = {key: question[key] for key in SUMMARY_FIELDS if question.get(key) not in (None, [], {}, "")}
    reasons = list(dict.fromkeys(finding["reason"] for finding in question.get("local_findings", ())))
    # The chosen answer IDs (K references) stay visible; their records are in Knowledge.
    answers = [item["reference"] for item in question.get("selected_evidence", ())]
    return {**summary, **({"finding_reasons": reasons} if reasons else {}),
            **({"selected_answer_ids": answers} if answers else {}), "summarised": True}


def needs_detail_for_correction(question, locked):
    """Locked answers, unanswered and misplaced questions need no evidence detail."""
    if question["id"] in locked:
        return False
    reasons = {finding["reason"] for finding in question.get("local_findings", ())}
    return bool(question.get("requirements") or question.get("native_option_columns")
                or not reasons <= NO_DETAIL_FINDINGS)


def report_with_detail(report, detailed_ids):
    """The same inspection report with full detail only for the given question IDs."""
    questions = [question if question["id"] in detailed_ids else summarise(question)
                 for question in report["questions"]]
    return {**report, "questions": questions, "summary_note": SUMMARY_NOTE}


# ---------------------------------------------------------------- section mode
# A form whose correction request would not fit the window is read in sections
# (questionnaire/sections.py). Smaller forms keep the whole-form requests above.
FORCE_SECTIONS_ENV = "LIMBUA_FORCE_SECTIONS"
# The draft report of the correction step is about 1.2-1.3 times the document
# view (measured on a long customer form, 2026-11-21); 1.4 keeps the estimate on the safe side.
INSPECTION_SHARE = 1.4
# The correction instructions are about 6,000 characters longer than the proposal's.
CORRECTION_PROMPT_TOKENS = 2500
CORRECTION_TOKENS = 12000


def _document_view_tokens(built):
    from questionnaire.request_budget import CHARS_PER_TOKEN
    view = mapping_document_view(built.workflow.native_view.document)
    return math.ceil(len(json.dumps(view, ensure_ascii=False, separators=(",", ":"))) / CHARS_PER_TOKEN)


def correction_fits(built, configuration):
    """Would the correction request of this (whole or part) proposal fit the window?

    Sized for the largest step: the proposal content plus the draft report and
    the longer correction instructions. Page pictures are counted when present.
    """
    from questionnaire.request_budget import estimate_tokens, input_budget
    if built.prompt is None:
        return False
    tokens = (estimate_tokens(built.messages) + math.ceil(_document_view_tokens(built) * INSPECTION_SHARE)
              + CORRECTION_PROMPT_TOKENS)
    return tokens <= input_budget(configuration, CORRECTION_TOKENS)


def read_in_sections(inventory, knowledge, configuration, document_images):
    if os.environ.get(FORCE_SECTIONS_ENV, "").strip() == "1":
        return True
    built = build_discovery_request(inventory, knowledge=knowledge, document_images=document_images)
    return not correction_fits(built, configuration)


def first_wire_target(question, order):
    return min(question["mapping"]["t"], key=lambda wire: order.get(wire, len(order)))


def part_of_question(question, parts, wire_owner, order):
    """The part that owns a question: the one holding its first answer location."""
    return wire_owner.get(first_wire_target(question, order)) if question["mapping"]["t"] else None


def part_report(report, part_questions, part_wire_targets):
    """The draft report limited to one part's questions and locations."""
    ids = {question["id"] for question in part_questions}
    return {**report, "questions": part_questions,
            "native_section_findings": [finding for finding in report.get("native_section_findings", ())
                                        if set(finding.get("field_ids", ())) & ids or not finding.get("field_ids")],
            "coverage": [{**group, "target_ids": [t for t in group["target_ids"] if t in part_wire_targets]}
                         for group in report.get("coverage", ())
                         if any(t in part_wire_targets for t in group["target_ids"])],
            "unassessed_target_ids": [t for t in report.get("unassessed_target_ids", ()) if t in part_wire_targets]}


def cited_answer_ids(questions, references):
    """Native eligible IDs the questions already use, so their parts can still see them."""
    native = {wire: identifier for identifier, wire in references.answers.items()}
    return {native[item["reference"]] for question in questions for item in question.get("selected_evidence", ())
            if item.get("reference") in native}


def merge_corrections(original, correction, *, inventory, knowledge, questions, locked_question_ids=()):
    """Apply explicit model edits to a plan; never guess a replacement mapping."""
    packed = prepare_discovery_document(inventory, knowledge=knowledge)
    native_targets = {target.target_id: target for target in inventory.targets}
    by_id = {question["id"]: question for question in questions}
    reverse = {wire: native for native, wire in packed.references.targets.items()}
    removed = set()
    issues = []
    locked = set(locked_question_ids)
    for identifier in correction.removed_question_ids:
        question = by_id.get(identifier)
        if question is None:
            issues.append(DiscoveryIssue("agent_correction_unknown_question"))
            continue
        if identifier in locked:
            issues.append(DiscoveryIssue("agent_correction_locked_question"))
            continue
        removed.update(reverse[wire] for wire in question["mapping"]["t"] if wire in reverse)
    # A corrected mapping must not take over the boxes of a settled answer.
    locked_targets = [native_targets[reverse[wire]] for identifier in locked
                      for wire in by_id[identifier]["mapping"]["t"] if wire in reverse]

    def touches_locked(proposal):
        return any(targets_overlap(native_targets[identifier], target)
                   for identifier in proposal.target_ids for target in locked_targets)

    accepted = [proposal for proposal in correction.interpretation.fields if not touches_locked(proposal)]
    if len(accepted) < len(correction.interpretation.fields):
        issues.append(DiscoveryIssue("agent_correction_locked_question"))
        correction = replace(correction, interpretation=DocumentInterpretation(fields=tuple(accepted)))
    replacement_targets = {identifier for proposal in correction.interpretation.fields
                           for identifier in proposal.target_ids}

    def replaced(proposal):
        return bool(set(proposal.target_ids) & removed) or any(
            targets_overlap(native_targets[left], native_targets[right])
            for left in proposal.target_ids for right in replacement_targets)

    retained = [proposal for proposal in original.interpretation.fields if not replaced(proposal)]
    retired = {identifier for proposal in original.interpretation.fields if replaced(proposal)
               for identifier in proposal.target_ids}
    order = {target.target_id: index for index, target in enumerate(inventory.targets)}
    fields = sorted([*retained, *correction.interpretation.fields],
                    key=lambda proposal: min(order[identifier] for identifier in proposal.target_ids))
    interpretation = DocumentInterpretation(fields=tuple(fields))
    validated = validate_interpretation(inventory, interpretation, minimum_confidence=0,
        offered_source_ids=packed.source_ids, offered_target_ids=packed.target_ids)
    coverage = {item.target_id: item for item in original.coverage}
    for identifier in retired:
        coverage[identifier] = TargetCoverage(identifier, "needs_review", "agent_mapping_replaced")
    for item in correction.coverage:
        if item.state != "unprocessed":
            coverage[item.target_id] = item
    for index, proposal in enumerate(fields):
        for identifier in proposal.target_ids:
            preserved = native_targets[identifier].current_selected
            coverage[identifier] = TargetCoverage(identifier, "preserved" if preserved else "mapped",
                                                   question_id=f"Q{index + 1}")
    changed_targets = retired | replacement_targets
    for result in (original, correction):
        for issue in result.issues:
            if result is original and changed_targets.intersection(issue.reference_ids):
                continue  # The corrected mapping is checked again, independently.
            if issue.reason == "no_questions_interpreted" and fields:
                continue
            issues.append(issue)
    rejected = {}
    remapped = {identifier for proposal in correction.interpretation.fields for identifier in proposal.target_ids}
    for record in (*original.rejected_mappings, *correction.rejected_mappings):
        repaired = (record.record_id in correction.repaired_question_ids
                    or record.record_id in correction.removed_question_ids
                    # A mixed row split into several new questions that together take all its boxes.
                    or set(record.reasons) & MIXED_ROW_REJECTIONS and set(record.proposal.target_ids) <= remapped
                    or any(set(record.proposal.target_ids) <= set(proposal.target_ids)
                           and set(record.proposal.question_source_ids) <= set(proposal.question_source_ids)
                           for proposal in correction.interpretation.fields))
        if not repaired:
            rejected[record.record_id] = record
            for target in record.proposal.target_ids:
                if target in coverage:
                    coverage[target] = TargetCoverage(target, 'needs_review', record.reasons[0])
    return DiscoveryResult(interpretation, validated, tuple(dict.fromkeys(issues)),
        original.response_complete and correction.response_complete,
        original.attempted_calls + correction.attempted_calls,
        original.elapsed_seconds + correction.elapsed_seconds,
        coverage=tuple(coverage.values()), question_ids=tuple(f"Q{index + 1}" for index in range(len(fields))),
        image_pages_submitted=original.image_pages_submitted + correction.image_pages_submitted,
        rejected_mappings=tuple(rejected.values()))


async def propose(inventory, *, knowledge, client, deadline_seconds, document_images, model_configuration):
    """Step 1. A large form is proposed in parts that run at the same time."""
    parts = plan_parts(prepare_discovery_document(inventory, knowledge=knowledge))
    # Parts write at the same time and share the server's speed.
    deadline_seconds = min(deadline_seconds, request_ceiling(PROPOSAL_TOKENS, len(parts)))
    if not parts:
        return await discover_questions(inventory, knowledge=knowledge, client=client,
            deadline_seconds=deadline_seconds, max_completion_tokens=PROPOSAL_TOKENS,
            document_images=document_images, model_configuration=model_configuration)
    results = await asyncio.gather(*(discover_questions(inventory, knowledge=knowledge, client=client,
        deadline_seconds=deadline_seconds, max_completion_tokens=PROPOSAL_TOKENS,
        document_images=document_images, model_configuration=model_configuration, part=part)
        for part in parts))
    check_inventory_input(inventory)
    return merge_parts(parts, results, inventory=inventory,
                       packed=prepare_discovery_document(inventory, knowledge=knowledge))


def plan_form_parts(inventory, knowledge, configuration, document_map):
    """Section parts for which every step's request fits (see sections.plan_section_parts)."""
    from questionnaire.sections import SectionPart, form_outline, knowledge_for_topics, plan_section_parts, region_target_ids
    packed = prepare_discovery_document(inventory, knowledge=knowledge)
    regions = packed.document["regions"]
    outline = form_outline(document_map, packed)
    views = {}

    def fits(window, topics):
        key = frozenset(topics) if topics is not None else None
        if key not in views:
            views[key] = knowledge_for_topics(knowledge, topics)
        wire = tuple(regions[index]["region_id"] for index in window)
        targets = region_target_ids(packed, window)
        trial = SectionPart(1, 1, wire, wire, targets, targets, topics, outline)
        built = build_discovery_request(inventory, knowledge=knowledge, knowledge_view=views[key],
                                        section=trial, packed=packed)
        return correction_fits(built, configuration)

    return packed, plan_section_parts(packed, document_map, fits)


def smallest_part_fits(inventory, knowledge, configuration):
    """Can any part be read at all? One region with only the always-sent Knowledge."""
    from questionnaire.sections import SectionPart, knowledge_for_topics, region_target_ids
    packed = prepare_discovery_document(inventory, knowledge=knowledge)
    regions = packed.document["regions"]
    index = next((number for number, region in enumerate(regions) if region["targets"]), None)
    if index is None:
        return False
    wire = (regions[index]["region_id"],)
    targets = region_target_ids(packed, [index])
    trial = SectionPart(1, 1, wire, wire, targets, targets, frozenset(), ())
    built = build_discovery_request(inventory, knowledge=knowledge, section=trial, packed=packed,
                                    knowledge_view=knowledge_for_topics(knowledge, frozenset()))
    return correction_fits(built, configuration)


def _empty_result(inventory, packed, issue):
    interpretation = DocumentInterpretation(fields=())
    validated = validate_interpretation(inventory, interpretation, minimum_confidence=0,
        offered_source_ids=packed.source_ids, offered_target_ids=packed.target_ids)
    return DiscoveryResult(interpretation, validated, (DiscoveryIssue(issue),), False, 0, 0.0)


class _Sections:
    """The parts of a form read in sections, and which part owns each location."""

    def __init__(self, packed, parts, knowledge):
        self.packed, self.parts, self.knowledge = packed, parts, knowledge
        wires = [target["target_id"] for region in packed.document["regions"] for target in region["targets"]]
        self.order = {wire: index for index, wire in enumerate(wires)}
        self.owner = {packed.references.targets[identifier]: part for part in parts
                      for identifier in part.own_target_ids}

    def own_wire_targets(self, part):
        return {self.packed.references.targets[identifier] for identifier in part.own_target_ids}

    def questions_of(self, part, questions):
        return [question for question in questions if question["mapping"]["t"]
                and self.owner.get(first_wire_target(question, self.order)) is part]

    def knowledge_view(self, part, questions=()):
        from questionnaire.sections import knowledge_for_topics
        return knowledge_for_topics(self.knowledge, part.topics,
                                    extra_answer_ids=cited_answer_ids(questions, self.packed.references))

    def document_view(self, part):
        from questionnaire.sections import window_view
        return mapping_document_view(window_view(self.packed, part.window_region_ids).document)


def _picture_content(pages):
    """Draft page pictures for a request, each labelled with its page."""
    content = []
    for page in pages:
        content.extend([{"type": "text", "text": "Unapproved provisional draft page " + page.page_id},
                        {"type": "image_url", "image_url": {"url": page.data_url}}])
    return content


async def run_document_agent(inventory, *, knowledge, client, inspect_draft,
                             deadline_seconds, document_images=None, model_configuration=None,
                             on_progress=None):
    """Propose, correct and verify within one deadline; no unverified write is allowed.

    A form whose requests fit the model's window is read whole (three steps). A
    longer form is read in sections: one map request, then the same three steps
    for each part, in parallel, each with its own window of the form and the
    Knowledge of its topics (questionnaire/sections.py).
    """
    start = monotonic()
    deadline = start + deadline_seconds
    configuration = model_configuration or model_settings()
    counts = {"map": 0, "propose": 0, "correct": 0, "verify": 0}
    extra_issues = []
    statistics = []

    def progress(stage, activity):
        if on_progress:
            on_progress(PreparationProgress(stage, activity))

    protected_targets = frozenset()     # set from the document map in section mode

    def finish(result, **updates):
        return replace(result, verification_required=True,
            customer_target_ids=tuple(sorted(protected_targets)),
            issues=tuple(dict.fromkeys((*result.issues, *extra_issues))),
            attempted_calls=sum(counts.values()),
            request_counts=tuple((stage, count) for stage, count in counts.items() if stage != "map" or count),
            request_statistics=tuple(statistics),
            elapsed_seconds=monotonic() - start, **updates)

    sections = None
    if read_in_sections(inventory, knowledge, configuration, document_images):
        from questionnaire.sections import read_document_map
        if not smallest_part_fits(inventory, knowledge, configuration):
            # Not even one region with the minimum Knowledge fits: fail before any request.
            packed = prepare_discovery_document(inventory, knowledge=knowledge)
            return finish(_empty_result(inventory, packed, "request_exceeds_budget"))
        progress("reading", "interpretation")
        from questionnaire.sections import MAP_REPLY_TOKENS
        document_map = await read_document_map(inventory, knowledge=knowledge, client=client,
            configuration=configuration,
            timeout=max(.001, min(request_ceiling(MAP_REPLY_TOKENS), (deadline - monotonic()) * .25)))
        counts["map"] = document_map.requests
        from questionnaire.sections import customer_target_ids
        protected_targets = customer_target_ids(document_map, inventory)
        extra_issues.extend(DiscoveryIssue(reason) for reason in document_map.issues)
        try:
            packed, parts = plan_form_parts(inventory, knowledge, configuration, document_map)
        except ValueError as error:
            packed = prepare_discovery_document(inventory, knowledge=knowledge)
            return finish(_empty_result(inventory, packed, str(error)))
        sections = _Sections(packed, parts, knowledge)
        extra_issues.append(DiscoveryIssue("document_read_in_sections"))
        # Parts start only when a request slot is free, so waiting does not use up their time.
        slots = asyncio.Semaphore(configuration.max_parallel_requests)

        async def in_slot(make_call):
            async with slots:
                return await make_call()

    progress("proposing", "interpretation")
    propose_budget = max(.001, (deadline - monotonic()) * .50)     # propose() applies its ceiling
    # Requests of one step that write at the same time share the server's speed.
    sharing = 1 if sections is None else min(configuration.max_parallel_requests, len(sections.parts))

    def budget(share):
        return max(.001, min(request_ceiling(PROPOSAL_TOKENS, sharing), (deadline - monotonic()) * share))
    if sections is None:
        proposed = await propose(inventory, knowledge=knowledge, client=client, deadline_seconds=propose_budget,
            document_images=document_images, model_configuration=configuration)
    else:
        def proposal(part):
            return lambda: discover_questions(inventory, knowledge=knowledge, client=client,
                deadline_seconds=budget(.5), max_completion_tokens=PROPOSAL_TOKENS,
                model_configuration=configuration, section=part, knowledge_view=sections.knowledge_view(part))
        results = await asyncio.gather(*(in_slot(proposal(part)) for part in sections.parts))
        check_inventory_input(inventory)
        proposed = merge_parts(sections.parts, results, inventory=inventory, packed=sections.packed)
    counts["propose"] = proposed.attempted_calls
    statistics.extend(proposed.request_statistics)
    if proposed.attempted_calls and not proposed.response_complete:
        extra_issues.append(DiscoveryIssue("agent_proposal_incomplete"))
    # Stop only when nothing usable came back. With parts, one failed part
    # must not discard the valid questions of the other parts.
    fatal = {"single_request_context_exceeds_limit", "request_exceeds_budget", "model_refused_discovery",
             "discovery_request_failed"}
    failed = any(issue.reason in fatal or issue.reason.startswith("model_http_") for issue in proposed.issues)
    if not proposed.attempted_calls or (failed and not proposed.interpretation.fields):
        return finish(proposed)

    # From here on, correction and verification each have their own minimum time:
    # stopping now would leave every proposed answer unchecked and blank.
    progress("correcting", "draft_inspection")
    first_draft = await inspect_draft(proposed, min(render_seconds(document_images),
                                                    max(5, (deadline - monotonic()) * .12)))
    if statistics:
        statistics[-1] = replace(statistics[-1], draft_questions=len(first_draft.report["questions"]),
            draft_proposals=sum(question["was_written"] for question in first_draft.report["questions"]))
    extra_issues.extend(DiscoveryIssue(reason) for reason in first_draft.report.get("issues", ()))
    check_inventory_input(inventory)
    # Leave room for verification inside the deadline when there is time, but never
    # cut the correction below its minimum (verification has its own window).
    verification_reserve = min(120, deadline_seconds * .35)

    def correction_budget():
        return min(request_ceiling(CORRECTION_TOKENS, sharing),
                   max(deadline_seconds * CORRECTION_MIN_SHARE, deadline - monotonic() - verification_reserve))
    questions = first_draft.report["questions"]
    locked = settled_question_ids(questions)
    detailed = {question["id"] for question in questions if needs_detail_for_correction(question, set(locked))}
    if sections is None:
        review = {**report_with_detail(first_draft.report, detailed), "locked_question_ids": list(locked)}
        corrections = [await discover_questions(inventory, knowledge=knowledge, client=client,
            deadline_seconds=correction_budget(),
            document_images=first_draft.images, model_configuration=configuration,
            review_context=review,
            max_completion_tokens=CORRECTION_TOKENS,
            removable_question_ids=tuple(question["id"] for question in questions if question["id"] not in locked))]
    else:
        async def correct(part):
            own = sections.questions_of(part, questions)
            own_ids = {question["id"] for question in own}
            part_locked = [identifier for identifier in locked if identifier in own_ids]
            review = {**report_with_detail(part_report(first_draft.report, own, sections.own_wire_targets(part)),
                                           detailed & own_ids), "locked_question_ids": part_locked}
            return await in_slot(lambda: discover_questions(inventory, knowledge=knowledge, client=client,
                deadline_seconds=correction_budget(),
                model_configuration=configuration, review_context=review,
                max_completion_tokens=CORRECTION_TOKENS, section=part,
                knowledge_view=sections.knowledge_view(part, own),
                removable_question_ids=tuple(identifier for identifier in own_ids if identifier not in part_locked)))
        corrections = await asyncio.gather(*(correct(part) for part in sections.parts))
        # A part also reads its neighbours' overlap regions: keep its states only for its own locations.
        corrections = [replace(correction, coverage=tuple(item for item in correction.coverage
                                                         if item.target_id in part.own_target_ids))
                       for part, correction in zip(sections.parts, corrections, strict=True)]
    current = proposed
    for correction in corrections:
        counts["correct"] += correction.attempted_calls
        statistics.extend(correction.request_statistics)
        if not correction.response_complete:
            extra_issues.append(DiscoveryIssue("agent_correction_incomplete"))
        # Parts touch disjoint locations, so their corrections apply one after another.
        current = merge_corrections(current, correction, inventory=inventory, knowledge=knowledge,
                                    questions=questions, locked_question_ids=locked)

    # Without verification nothing is written, so it always runs, in its own window.
    progress("verifying", "verification")
    verify_until = max(deadline, monotonic() + deadline_seconds * VERIFY_MIN_SHARE)
    # A long form has many pages to render, and every part's check uses them.
    final_draft = await inspect_draft(current, min(render_seconds(document_images),
                                                   (verify_until - monotonic()) * .2))
    if statistics:
        statistics[-1] = replace(statistics[-1], draft_questions=len(final_draft.report["questions"]),
            draft_proposals=sum(question["was_written"] for question in final_draft.report["questions"]))
    extra_issues.extend(DiscoveryIssue(reason) for reason in final_draft.report.get("issues", ()))
    check_inventory_input(inventory)
    packed = prepare_discovery_document(inventory, knowledge=knowledge)
    identifier = plan_identifier(inventory, knowledge, final_draft.report)
    assigned = {target for question in final_draft.report["questions"] for target in question["mapping"]["t"]}
    unassigned = [packed.references.targets[item] for item in packed.target_ids
                  if packed.references.targets[item] not in assigned]
    final_questions = final_draft.report["questions"]
    proposed_questions = [question for question in final_questions if question["status"] == "proposed"]

    # Each job: (group, (questions to verify, document view, company context, report, locations to
    # classify, pictures, outline)). Jobs of one group share the beginning of their request.
    jobs = []
    if sections is None:
        pictures = _picture_content(final_draft.images.pages)
        view = mapping_document_view(packed.document)
        company_context = packed.references.company_context(knowledge)
        batches = [proposed_questions[first:first + VERIFY_BATCH_SIZE]
                   for first in range(0, len(proposed_questions), VERIFY_BATCH_SIZE)] or [[]]
        for number, batch in enumerate(batches):
            jobs.append((0, (batch, view, company_context, final_draft.report,
                             unassigned if number == 0 else [], pictures, None)))
    else:
        from questionnaire.sections import part_pages
        for part_number, part in enumerate(sections.parts):
            # Each part is checked against the pictures of its own pages, as a short form is.
            pages = part_pages(sections.packed, part, final_draft.images.pages)
            if final_draft.images.pages and not pages:
                extra_issues.append(DiscoveryIssue("part_pages_not_found"))
            part_pictures = _picture_content(pages)
            own = sections.questions_of(part, final_questions)
            own_targets = sections.own_wire_targets(part)
            report = part_report(final_draft.report, own, own_targets)
            view = sections.document_view(part)
            part_proposed = [question for question in own if question["status"] == "proposed"]
            batches = [part_proposed[first:first + VERIFY_BATCH_SIZE]
                       for first in range(0, len(part_proposed), VERIFY_BATCH_SIZE)] or [[]]
            # One Knowledge view per part (as in its correction), so its batches share their start.
            company_context = packed.references.company_context(sections.knowledge_view(part, own))
            for number, batch in enumerate(batches):
                part_unassigned = [wire for wire in unassigned if wire in own_targets] if number == 0 else []
                jobs.append((part_number, (batch, view, company_context, report, part_unassigned,
                                           part_pictures, part.outline)))

    # Batches run at the same time, as many as there are request slots.
    verify_ceiling = request_ceiling(VERIFY_TOKENS, min(configuration.max_parallel_requests, len(jobs)))

    async def verify_batch(batch, view, company_context, report, to_classify, pictures, outline, *,
                           until, on_first_content=None):
        schema = verification_format(plan_id=identifier, questions=batch, target_ids=to_classify)
        instructions = VERIFICATION_PROMPT + (
            "\\nThe API response_format supplies the exact schema and required F slots. "
            "Verify only the F IDs required by the schema; the other questions are context. "
            "Readable type guide:\\n") + response_shape(schema, keyed_properties=("verdicts",))
        prompt = SHARED_SYSTEM_PROMPT
        # The same shared start as propose and correct (Knowledge, document), so the
        # server reuses its reading; full detail only for this batch, at the end.
        content = [*company_request_content({"company_context": company_context, "document": view,
            **({"outline": list(outline)} if outline else {}),
            "stage": "verify", "plan_id": identifier,
            "inspection": report_with_detail(report, {question["id"] for question in batch})}),
            {"type": "text", "text": instructions}]
        if len(prompt) + sum(len(part["text"]) for part in content) + len(
                json.dumps(schema, separators=(",", ":"))) > MAX_REQUEST_CHARS:
            return None, ((), (), ("single_request_context_exceeds_limit",))
        def send(pictures):
            return request_model(client=client, configuration=configuration,
                messages=[{"role": "system", "content": prompt}, {"role": "user", "content": [*content, *pictures]}],
                response_format=schema, timeout=max(.001, min(until - monotonic(), verify_ceiling)),
                # Complete verdicts and native-location accounting must fit together.
                max_tokens=VERIFY_TOKENS, allow_partial=False, has_images=bool(pictures),
                on_first_content=on_first_content)
        reply = await send(pictures)
        if pictures and reply.reason == "request_exceeds_budget":
            # A check without pictures is better than no check: the answers stay reviewable.
            extra_issues.append(DiscoveryIssue("verification_pictures_omitted_for_budget"))
            reply = await send([])
        if reply.text is None:
            return reply, ((), (), ("agent_verification_failed",))
        return reply, parse_verification(reply.text, plan_id=identifier, questions=batch)

    def call(job, until, on_first_content=None):
        """One verification request; in section mode it waits for a free request slot."""
        make = lambda: verify_batch(*job, until=until, on_first_content=on_first_content)
        return make() if sections is None else in_slot(make)

    async def verify_all(selected, until):
        """Run batches so that batches sharing a beginning do not read it at the same time."""
        outcomes = {}

        async def group(numbers):
            leader, *followers = numbers
            read = asyncio.Event()
            first = asyncio.create_task(call(jobs[leader][1], until, read.set))
            first.add_done_callback(lambda _: read.set())    # finished or failed without text
            await read.wait()
            replies = await asyncio.gather(first, *(call(jobs[number][1], until) for number in followers))
            outcomes.update(zip(numbers, replies))

        groups = {}
        for number in selected:
            groups.setdefault(jobs[number][0], []).append(number)
        await asyncio.gather(*(group(numbers) for numbers in groups.values()))
        return outcomes

    outcomes = await verify_all(range(len(jobs)), verify_until)
    counts["verify"] = len(jobs)
    retry = [number for number, (reply, _) in outcomes.items()
             if reply is not None and reply.text is None and reply.reason in RETRYABLE_VERIFY_REASONS]
    if retry:
        extra_issues.append(DiscoveryIssue("verification_batch_retried"))
        for reply, _ in (outcomes[number] for number in retry):
            statistics.append(reply.statistics("verify", complete=False))
        outcomes.update(await verify_all(retry, monotonic() + deadline_seconds * VERIFY_RETRY_SHARE))
        counts["verify"] += len(retry)
    check_inventory_input(inventory)
    results, decisions, complete = {}, [], True
    for number in range(len(jobs)):
        reply, (batch_results, batch_decisions, batch_issues) = outcomes[number]
        if reply is None or reply.text is None:
            # Never checked (broke off, ran out of time, too large): say so, rather than
            # "not confirmed", so the reviewer knows these answers were never judged.
            for question in jobs[number][1][0]:
                results[question["field_index"]] = "agent_verification_not_run"
        if reply is not None:
            for reason in (*reply.issues, *((reply.reason,) if reply.reason else ())):
                extra_issues.append(DiscoveryIssue(reason))
        extra_issues.extend(DiscoveryIssue(reason) for reason in batch_issues)
        results.update(dict(batch_results))
        decisions.extend(batch_decisions)
        batch_complete = reply is not None and reply.text is not None and not batch_issues
        complete = complete and batch_complete
        if reply is not None:
            statistics.append(reply.statistics("verify", complete=batch_complete))
    # A proposal whose batch failed has no verdict, so it is never approved.
    for question in proposed_questions:
        results.setdefault(question["field_index"], "agent_verification_missing")
    coverage = {item.target_id: item for item in current.coverage}
    reverse = {wire: native for native, wire in packed.references.targets.items()}
    seen = set()
    for decision in decisions:
        for wire in decision.target_ids:
            native = reverse.get(wire)
            if native not in coverage or native in seen:
                extra_issues.append(DiscoveryIssue("agent_verification_invalid_decision"))
                continue
            seen.add(native)
            matched = [question for question in final_questions if wire in question["mapping"]["t"]]
            if matched:
                for question in matched:
                    if question["field_index"] is not None:
                        results[question["field_index"]] = "agent_location_not_verified"
                    else:
                        extra_issues.append(DiscoveryIssue('agent_verification_invalid_decision'))
            else:
                coverage[native] = TargetCoverage(native, decision.disposition)
    return finish(current, verification_results=tuple(results.items()), coverage=tuple(coverage.values()),
        response_complete=complete,
        image_pages_submitted=current.image_pages_submitted + len(final_draft.images.pages))
