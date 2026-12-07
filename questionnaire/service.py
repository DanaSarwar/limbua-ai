"""Shared questionnaire application service: no terminal or UI dependencies.

Only extraction and writing depend on format. Eligibility, matching, local
answer lookup and result reporting follow one common path.
"""

import asyncio
from copy import deepcopy
from dataclasses import asdict, dataclass, field as dataclass_field, replace
from datetime import date, datetime
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Callable, Mapping, Sequence
from unicodedata import category
from uuid import uuid4

from questionnaire.attachments import AttachmentRequest, detect_attachment_requests
from filling.docx_filler import fill_docx_fields
from filling.xlsx_filler import fill_xlsx_fields
from ingestion.docx import DocxExtraction
from knowledge.base import compile_knowledge, default_profile_id, load_knowledge_base, resolve_context
from models.answers import FieldMatch
from models.interpretation import DocumentInventory
from models.knowledge import (
    KnowledgeBase, KnowledgeCandidate,
    RoleReference, RuntimeContext,
)
from models.processing import (
    FieldResult, FieldStatus, ModelRequestStatistics, PreparationIssue, PreparationProgress, ProgressCallback,
    ProcessingRequest, ProcessingResult, ReviewReason, TargetCoverage,
)
from models.questionnaire import AnswerType, DocumentField, FieldApplicability, OptionControlKind
from models.review import (
    ExcludedLocation, ProposalStatus, ReviewAction, ReviewApproval, ReviewField, ReviewSource, ReviewSuggestion, UnresolvedQuestion, ReviewRequirement,
)

MATCHABLE_ANSWER_TYPES = {
    AnswerType.TEXT, AnswerType.MULTILINE_TEXT, AnswerType.DATE,
    AnswerType.NUMBER, AnswerType.TABLE_VALUE, AnswerType.SINGLE_CHOICE,
}
DOCUMENT_CONDITION_INTENTS = {
    "gfsi_certified": "certification.gfsi.active",
    "product_is_organic": "product.claim.organic",
}
EDITABLE_ANSWER_TYPES = {
    AnswerType.TEXT, AnswerType.MULTILINE_TEXT, AnswerType.DATE,
    AnswerType.NUMBER, AnswerType.TABLE_VALUE,
}
MAX_EDITED_VALUE_LENGTH = 2000
# A backstop for one preparation, not its planned time: every model request has its
# own ceiling sized to its output and stops when the server goes quiet
# (model_request.request_ceiling), so a long form simply takes longer.
MAX_RUN_SECONDS = 3600
CONTACT_GRID_LABELS = {"position", "name", "telefon / telephone", "e-mail"}


def current_questionnaire_request(
        input_path: Path, output_path: Path, *, product_id: str | None = None,
        respondent_id: str | None = None, signer_id: str | None = None,
        additional_product_ids: Sequence[str] = (),
) -> ProcessingRequest:
    """Build the normal team's request with unified company settings.

    Product and responding company are the only questionnaire setup choices.
    The signer is an optional saved preference. Dates are obtained afresh from
    the backend for each run; browser state cannot backdate current evidence.
    """
    processing_date = date.today()
    profile_id, roles = setup_roles(load_knowledge_base(), respondent_id=respondent_id, product_id=product_id)
    return ProcessingRequest(
        input_path=input_path, output_path=output_path,
        profile_id=profile_id,
        role_overrides={
            **roles,
            "signer": RoleReference(kind="person", id=signer_id) if signer_id else None,
            "market": None,
        },
        as_of=processing_date, completion_date=processing_date,
        additional_products=tuple(dict.fromkeys(item for item in additional_product_ids
                                                if item and item != product_id)) if product_id else (),
    )


def product_contexts(knowledge, request, context):
    """One context per further product: its own maker and site, everything else as the run."""
    respondent = context.roles.get("respondent")
    contexts = []
    for product_id in request.additional_products:
        _, roles = setup_roles(knowledge, respondent_id=respondent.id if respondent else None, product_id=product_id)
        contexts.append(resolve_context(knowledge, request.profile_id,
            role_overrides={**request.role_overrides, **roles}, language=request.language,
            as_of=context.as_of, completion_date=context.completion_date,
            contact_selections=request.contact_selections))
    return tuple(contexts)


def setup_roles(knowledge, *, respondent_id=None, product_id=None):
    """Who answers, who makes the product and where, from the catalog.

    The responding company brings its own setup profile (the US company has no
    German warehouse). A selected product brings its manufacturer: the product's
    default maker, unless the responding company is itself an approved maker of
    it (a factory company answering for its own product). Without a product
    the profile's producer and general location apply, else the default
    setup's (Knowledge names it: ``metadata.default_profile``).
    """
    default_roles = knowledge.profiles[default_profile_id(knowledge)].roles
    respondent = respondent_id or default_roles["respondent"].id
    profile_id = _respondent_profile(knowledge, respondent)
    profile_roles = knowledge.profiles[profile_id].roles
    manufacturer = profile_roles.get("manufacturer") or default_roles.get("manufacturer")
    site = profile_roles.get("production_site") or default_roles.get("production_site")
    product = knowledge.catalog.products.get(product_id) if product_id else None
    if product is not None:
        approved = product.approved_manufacturers or []
        maker = (respondent if respondent in approved
                 else product.default_manufacturer or (manufacturer.id if manufacturer else None))
        manufacturer = RoleReference(kind="entity", id=maker) if maker else None
        if product.default_site:
            site = RoleReference(kind="site", id=product.default_site)
    return profile_id, {
        "respondent": RoleReference(kind="entity", id=respondent),
        "manufacturer": manufacturer,
        "production_site": site,
        "product": RoleReference(kind="product", id=product_id) if product_id else None,
    }


def _respondent_profile(knowledge, respondent):
    """The respondent's own general profile (no product or customer), else the default one."""
    default = default_profile_id(knowledge)
    default_respondent = knowledge.profiles[default].roles["respondent"].id
    for identifier, profile in knowledge.profiles.items():
        roles = profile.roles
        if (roles.get("respondent") is not None and roles["respondent"].id == respondent
                and "product" not in roles and "customer" not in roles):
            # The default company answers with the default setup, not with a customer's variant of it.
            if identifier == default or respondent != default_respondent:
                return identifier
    return default


def load_knowledge(
        profile_id: str | None = None,
        role_overrides: Mapping[str, RoleReference | None] | None = None,
        language: str | None = None, as_of: date | None = None,
        completion_date: date | None = None,
) -> list[KnowledgeCandidate]:
    """Convenience API for callers that only need resolved candidates."""
    knowledge = load_knowledge_base()
    context = resolve_context(
        knowledge, profile_id, role_overrides=role_overrides,
        language=language, as_of=as_of, completion_date=completion_date,
    )
    return compile_knowledge(knowledge, context)


def resolve_document_conditions(
        knowledge: Sequence[KnowledgeCandidate], *, product_selected: bool = True,
) -> dict[str, bool]:
    candidates = {candidate.id: candidate for candidate in knowledge}
    conditions = {}
    for condition_name, intent_id in DOCUMENT_CONDITION_INTENTS.items():
        candidate = candidates.get(intent_id)
        if candidate is None or candidate.response_type != "boolean":
            continue
        value = candidate.value.strip().casefold()
        if value in {"yes", "true", "ja"}:
            conditions[condition_name] = True
        elif value in {"no", "false", "nein"}:
            conditions[condition_name] = False
    # A general supplier form can describe the manufacturer's organic operations.
    # A selected product must establish its own organic status.
    if not product_selected and "product_is_organic" not in conditions:
        operations = candidates.get("organization.organic_products.produced")
        if operations is not None and operations.response_type == "boolean":
            if operations.value.strip().casefold() in {"yes", "true", "ja"}:
                conditions["manufacturer_organic_operations"] = True
    return conditions


def _validate_paths(input_path: Path, output_path: Path) -> str:
    if input_path.resolve() == output_path.resolve() or (
            input_path.exists() and output_path.exists()
            and input_path.samefile(output_path)
    ):
        raise ValueError("Output path must be different from the input path.")
    suffix = input_path.suffix.lower()
    if suffix not in {".docx", ".xlsx"}:
        raise ValueError("Input file must be a .docx or .xlsx file.")
    if output_path.suffix.lower() != suffix:
        raise ValueError(f"{suffix[1:].upper()} output path must end with {suffix}.")
    if not input_path.is_file():
        raise FileNotFoundError(f"Input file not found: {input_path}")
    return suffix


def field_location(field: DocumentField) -> str:
    """A value-free location shared by processing reports and CLI inspection."""
    if field.options and field.answer_type in {
            AnswerType.SINGLE_CHOICE, AnswerType.MULTIPLE_CHOICE,
            AnswerType.BOOLEAN_CHECKBOX,
    }:
        option = field.options[0]
        if option.table_index is not None:
            paragraph = (f", paragraph={option.cell_paragraph_index}"
                         if option.cell_paragraph_index is not None else "")
            return (
                "DOCX table cell "
                f"(table={option.table_index}, row={option.row_index}, "
                f"cell={option.cell_index}{paragraph})"
            )
        if option.paragraph_index is not None:
            return f"DOCX paragraph {option.paragraph_index}"
        if option.sheet_index is not None:
            return ("XLSX checkbox "
                    f"(sheet={option.sheet_index}, row={option.row_index}, "
                    f"column={option.column_index})")
    if field.paragraph_index is not None:
        return f"DOCX paragraph {field.paragraph_index}"
    if field.table_index is not None:
        paragraph = ""
        if field.cell_paragraph_index is not None:
            paragraph = f", paragraph={field.cell_paragraph_index}"
        return (
            "DOCX table cell "
            f"(table={field.table_index}, row={field.row_index}, "
            f"cell={field.cell_index}{paragraph})"
        )
    if field.sheet_index is not None:
        return ("XLSX cell "
                f"(sheet={field.sheet_index}, row={field.row_index}, "
                f"column={field.column_index})")
    return "unknown target"


def _excel_checkbox_choice(field: DocumentField | None) -> bool:
    """A choice whose every option is an Excel in-cell checkbox (the one writable Excel choice)."""
    return bool(field is not None and field.options and all(
        option.control_kind == OptionControlKind.NATIVE_CHECKBOX and option.sheet_index is not None
        for option in field.options))


def _field_results(
        fields: Sequence[DocumentField], eligible: Sequence[DocumentField],
        matches: Sequence[FieldMatch], filled: set[int],
        selections: Mapping[int, Sequence[str]], suffix: str,
        candidates: Mapping[str, KnowledgeCandidate],
) -> tuple[FieldResult, ...]:
    """Report observed outcomes, never guess why knowledge was unavailable."""
    matches_by_index = {match.field_index: match for match in matches}
    eligible_indexes = {field.field_index for field in eligible}
    results = []
    for field in fields:
        index = field.field_index
        match = matches_by_index.get(index)
        candidate = candidates.get(match.knowledge_id or "") if match else None
        fact_ids = ()
        if candidate is not None:
            fact_ids = tuple(candidate.component_fact_ids or [candidate.fact_id])
        reason = None
        detail = field.applicability_reason
        if index in filled:
            status = FieldStatus.FILLED
        elif (field.current_value and field.current_value.strip()) or any(
                option.current_selected for option in field.options
        ):
            status = FieldStatus.PRESERVED
        elif field.applicability == FieldApplicability.NOT_APPLICABLE:
            status = FieldStatus.NOT_APPLICABLE
        else:
            status = FieldStatus.MANUAL_REVIEW
            if field.applicability == FieldApplicability.UNKNOWN:
                reason = ReviewReason.UNKNOWN_APPLICABILITY
            elif field.answer_type not in MATCHABLE_ANSWER_TYPES and not (
                    (suffix == ".docx" or _excel_checkbox_choice(field))
                    and (field.answer_type == AnswerType.MULTIPLE_CHOICE
                    or (field.answer_type == AnswerType.BOOLEAN_CHECKBOX and index in eligible_indexes))
            ):
                reason = ReviewReason.UNSUPPORTED_CONTROL
            elif (match and match.knowledge_id) or index in selections:
                reason = ReviewReason.NOT_WRITTEN
            else:
                reason = ReviewReason.NO_SAFE_MATCH
        results.append(FieldResult(
            field_index=index, label=field.label,
            context_labels=tuple(field.context_labels), answer_type=field.answer_type,
            location=field_location(field), status=status,
            eligible_for_matching=index in eligible_indexes,
            knowledge_id=match.knowledge_id if match else None,
            confidence=match.confidence if match else 0.0,
            fact_ids=fact_ids,
            review_reason=reason, detail=detail,
        ))
    return tuple(results)


@dataclass
class _PreparedDocument:
    """Trusted in-process write plan; never deserialize this from a UI client."""

    input_path: Path
    output_path: Path
    suffix: str
    fields: list[DocumentField]
    eligible: list[DocumentField]
    matches: list[FieldMatch]
    candidates: dict[str, KnowledgeCandidate]
    selections: dict[int, list[str]]
    knowledge_count: int
    extraction: DocxExtraction | None = None
    diagnostics: tuple[PreparationIssue, ...] = ()
    interpretation_json: str | None = dataclass_field(default=None, repr=False)
    target_coverage: tuple[TargetCoverage, ...] = ()
    excluded_locations: tuple[ExcludedLocation, ...] = dataclass_field(default=(), repr=False)
    review_candidates: dict[int, str] = dataclass_field(default_factory=dict, repr=False)
    unresolved_questions: tuple[UnresolvedQuestion, ...] = dataclass_field(default=(), repr=False)
    requirements: dict[int, tuple[dict, ...]] = dataclass_field(default_factory=dict, repr=False)
    native_inventory: DocumentInventory | None = dataclass_field(default=None, repr=False)
    native_targets: dict[int, tuple[str, ...]] = dataclass_field(default_factory=dict, repr=False)


def _write_draft_isolating_failures(plan, *, output_path, proposed, native_observer=None):
    """Write a private draft; if read-back fails, drop only the fields that cause it.

    The native read-back check refuses a whole file when any write differs from
    the plan. For a private draft that would discard every good answer because
    of one bad field. Here we split the proposed fields in halves until the
    failing field(s) are found, leave those blank (they go to manual review) and
    write the rest. This is local only: no model call, and the final customer
    export still refuses any mismatch. Returns (result, rejected field indexes).
    """
    def fits(fields):
        try:
            _write_prepared_document(plan, output_path=output_path, accepted_fields=set(fields),
                                     reuse_extraction=False)
            return True
        except ValueError:
            return False

    def isolate(fields):
        if fits(fields):
            return [], fields
        if len(fields) == 1:
            return fields, []
        middle = len(fields) // 2
        bad_left, good_left = isolate(fields[:middle])
        bad_right, good_right = isolate(fields[middle:])
        return bad_left + bad_right, good_left + good_right

    def keep_compatible(fields):
        """Fields that pass alone can still clash together. Keep them in document
        order and leave out each field that would break the ones already kept."""
        kept = []
        for field in fields:
            if fits(kept + [field]):
                kept.append(field)
        return kept

    try:
        return _write_prepared_document(plan, output_path=output_path, accepted_fields=set(proposed),
                                        reuse_extraction=False, native_observer=native_observer), set()
    except ValueError:
        rejected, kept = isolate(sorted(proposed))
    if not fits(kept):
        compatible = keep_compatible(kept)
        rejected, kept = rejected + [field for field in kept if field not in compatible], compatible
    result = _write_prepared_document(plan, output_path=output_path, accepted_fields=set(kept),
                                      reuse_extraction=False, native_observer=native_observer)
    return result, set(rejected)


def _write_prepared_document(
        plan: _PreparedDocument, *, output_path: Path | None = None,
        accepted_fields: set[int] | None = None,
        edited_values: Mapping[int, str] | None = None,
        reuse_extraction: bool = True,
        native_observer: Callable[[DocumentInventory], None] | None = None,
) -> ProcessingResult:
    """Write a previously prepared plan with no matching or model calls."""
    output_path = output_path if output_path is not None else plan.output_path
    edited_values = edited_values or {}
    matches = [match for match in plan.matches
               if (accepted_fields is None or match.field_index in accepted_fields)
               and match.field_index not in edited_values]
    matches.extend(FieldMatch(
        field_index=index, knowledge_id=f"review.human_edit.{index}", confidence=0,
    ) for index in edited_values)
    selections = {index: labels for index, labels in plan.selections.items()
                  if (accepted_fields is None or index in accepted_fields)
                  and index not in edited_values}
    values = {identifier: candidate.value for identifier, candidate in plan.candidates.items()}
    values.update({f"review.human_edit.{index}": value
                   for index, value in edited_values.items()})
    if plan.suffix == ".docx":
        filled = fill_docx_fields(
            input_path=plan.input_path, output_path=output_path, fields=plan.fields,
            matches=matches, knowledge_values=values,
            multiple_choice_selections=selections,
            extraction=plan.extraction if reuse_extraction else None,
        )
    else:
        filled = fill_xlsx_fields(
            input_path=plan.input_path, output_path=output_path, fields=plan.fields,
            matches=matches, knowledge_values=values,
            multiple_choice_selections=selections,
        )
    if plan.native_inventory is not None:
        from questionnaire.native_verification import verify_native_writes
        written_values = {match.field_index:values[match.knowledge_id] for match in matches
                          if match.knowledge_id in values and match.field_index in filled}
        observed = verify_native_writes(plan.native_inventory, output_path, plan.fields, plan.native_targets,
                                        written_values, selections, set(filled))
        if native_observer is not None:
            native_observer(observed)
    return ProcessingResult(
        input_path=plan.input_path, output_path=output_path, format_name=plan.suffix[1:].upper(),
        fields=tuple(
            replace(item, knowledge_id=None, confidence=0.0, fact_ids=())
            if item.field_index in edited_values else item
            for item in _field_results(
                plan.fields, plan.eligible, matches, set(filled), selections,
                plan.suffix, plan.candidates,
            )
        ),
        knowledge_count=plan.knowledge_count,
        diagnostics=plan.diagnostics,
    )


@dataclass(frozen=True)
class PreparedQuestionnaire:
    """A local review session. Keep the plan server-side; expose only fields.

    The future UI submits a ReviewApproval referencing review_id. It must never
    submit a replacement plan, candidate value, or source record for export.
    This object is ephemeral; durable history is a later milestone.
    """

    review_id: str
    fields: tuple[ReviewField, ...]
    as_of: date
    completion_date: date
    context_roles: tuple[tuple[str, str, str], ...]
    language: str
    input_sha256: str
    knowledge_sha256: str
    profile_id: str
    signer_id: str | None
    attachments: tuple[AttachmentRequest, ...]
    _plan: _PreparedDocument = dataclass_field(repr=False)
    _default_knowledge: bool = dataclass_field(repr=False)
    _plan_sha256: str = dataclass_field(repr=False)
    contact_selections: tuple[tuple[str, str], ...] = ()
    contacts: tuple[tuple[str, str, str | None, str | None], ...] = ()
    model_request_counts: tuple[tuple[str, int], ...] = ()
    image_pages_submitted: int = 0
    model_request_statistics: tuple[ModelRequestStatistics, ...] = ()

    @property
    def processing_mode(self) -> str:
        return "assisted"

    @property
    def diagnostics(self) -> tuple[PreparationIssue, ...]:
        return self._plan.diagnostics

    @property
    def excluded_locations(self) -> tuple[ExcludedLocation, ...]:
        return self._plan.excluded_locations

    @property
    def unresolved_questions(self) -> tuple[UnresolvedQuestion, ...]:
        return self._plan.unresolved_questions

    @property
    def coverage_summary(self) -> dict | None:
        states = [item.state for item in self._plan.target_coverage]
        return {
            "candidate_locations": len(states), "mapped_questions": len(self.fields),
            "identified_questions": len(self.fields) + len(self.unresolved_questions),
            "unresolved_questions": len(self.unresolved_questions),
            "proposed_questions": sum(item.status == ProposalStatus.PROPOSED for item in self.fields),
            "manual_questions": sum(item.status == ProposalStatus.MANUAL_REVIEW for item in self.fields) + len(self.unresolved_questions),
            "preserved_questions": sum(item.status == ProposalStatus.PRESERVED for item in self.fields),
            "not_applicable_questions": sum(item.status == ProposalStatus.NOT_APPLICABLE for item in self.fields),
            "layout_locations": states.count("not_question"),
            "unsupported_locations": states.count("unsupported"),
            "pending_locations": sum(state in {"unprocessed", "needs_review", "failed"} for state in states),
            "failed_locations": states.count("failed"),
        }


def _knowledge_digest(knowledge: KnowledgeBase) -> str:
    serialized = json.dumps(knowledge.model_dump(mode="json"), sort_keys=True)
    return sha256(serialized.encode("utf-8")).hexdigest()


def _plan_digest(plan: _PreparedDocument) -> str:
    """Detect accidental edits to the mutable native-model objects in a plan."""
    payload = {
        "input": str(plan.input_path), "output": str(plan.output_path),
        "suffix": plan.suffix,
        "fields": [item.model_dump(mode="json") for item in plan.fields],
        "eligible": [item.model_dump(mode="json") for item in plan.eligible],
        "matches": [item.model_dump(mode="json") for item in plan.matches],
        "candidates": {key: item.model_dump(mode="json") for key, item in plan.candidates.items()},
        "selections": plan.selections, "count": plan.knowledge_count,
        "diagnostics": [asdict(issue) for issue in plan.diagnostics],
        "review_candidates": plan.review_candidates,
        "interpretation": plan.interpretation_json,
        "target_coverage": [asdict(item) for item in plan.target_coverage],
        "excluded_locations": [asdict(item) for item in plan.excluded_locations],
        "unresolved_questions": [asdict(item) for item in plan.unresolved_questions],
        'requirements':plan.requirements,
        'native_targets':plan.native_targets,
        'native_input_sha256':plan.native_inventory.input_sha256 if plan.native_inventory else None,
    }
    return sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _review_sort_key(field: DocumentField, plan: _PreparedDocument) -> tuple[int, ...]:
    """Show fields in native document order without changing their stable IDs."""
    if plan.suffix == ".xlsx":
        location = field.options[0] if field.options else field     # a checkbox group sits at its first box
        return (location.sheet_index or 0, location.row_index or 0,
                location.column_index or 0, field.field_index)
    extraction = plan.extraction
    assert isinstance(extraction, DocxExtraction)
    body_positions = {element: index for index, element in enumerate(
        extraction.document.element.body.iterchildren()
    )}
    location = field.options[0] if field.options and field.table_index is None else field
    if location.table_index is not None:
        table = extraction.document.tables[location.table_index]
        return (body_positions[table._tbl], location.row_index or 0,
                location.cell_index or 0, location.cell_paragraph_index or 0,
                field.field_index)
    if location.paragraph_index is not None:
        paragraph = extraction.document.paragraphs[location.paragraph_index]
        return (body_positions[paragraph._p], 0, 0, 0, field.field_index)
    return (len(body_positions), 0, 0, 0, field.field_index)


def _editable_blank_contact(field: DocumentField, status: ProposalStatus,
                            reason: str | None, suffix: str) -> bool:
    """Allow a reviewer to complete only a recognized empty contact-grid cell."""
    return (
        suffix == ".docx" and status == ProposalStatus.MANUAL_REVIEW
        and reason == ReviewReason.NO_SAFE_MATCH.value
        and field.answer_type == AnswerType.TEXT and not field.current_value
        and field.table_index is not None
        and field.label.strip().casefold() in CONTACT_GRID_LABELS
        and len(field.context_labels) >= 2
        and any(token in field.context_labels[-2].casefold()
                for token in ("contact", "kontakt", "ansprechpartner"))
    )


def _candidate_sources(candidate, knowledge):
    """One provenance projection for writable and separately withheld values."""
    fact_ids = tuple(candidate.component_fact_ids or [candidate.fact_id]) if candidate else ()
    sources = []
    for fact_id in fact_ids:
        if fact_id == "runtime.completion_date":
            sources.append(ReviewSource(fact_id=fact_id, source_id=fact_id,
                title="Completion date selected for this run", document_locator="run:completion_date", origin="run_context"))
            continue
        fact = knowledge.facts.get(fact_id)
        if fact is None:
            continue
        for evidence in fact.evidence:
            source = knowledge.sources[evidence.source_id]
            sources.append(ReviewSource(fact_id=fact_id, source_id=evidence.source_id, title=source.title,
                document_locator=source.locator, evidence_locator=evidence.locator, purpose=evidence.purpose,
                valid_until=source.valid_until, review_due=fact.update_due()))
    return fact_ids, tuple(sources)


def _review_fields(plan: _PreparedDocument, knowledge: KnowledgeBase) -> tuple[ReviewField, ...]:
    outcomes = _field_results(
        plan.fields, plan.eligible, plan.matches, set(), plan.selections,
        plan.suffix, plan.candidates,
    )
    matches = {match.field_index: match for match in plan.matches}
    fields_by_index = {field.field_index: field for field in plan.fields}
    rows = []
    for outcome in outcomes:
        index = outcome.field_index
        match = matches.get(index)
        candidate = plan.candidates.get(match.knowledge_id or "") if match else None
        fact_ids, sources = _candidate_sources(candidate, knowledge)
        status = ProposalStatus(outcome.status.value)
        reason = outcome.review_reason.value if outcome.review_reason else None
        value = None
        selected = ()
        field = fields_by_index.get(index)
        if (plan.suffix == ".xlsx" and outcome.answer_type == AnswerType.SINGLE_CHOICE
                and not _excel_checkbox_choice(field)):
            reason = ReviewReason.UNSUPPORTED_CONTROL.value
        # Only a blank, applicable, supported proposal can be accepted. A
        # matcher ID alone must never unlock existing or unsupported targets.
        if reason == ReviewReason.NOT_WRITTEN.value:
            supported_facts = {source.fact_id for source in sources if source.purpose == "supporting"}
            if fact_ids and set(fact_ids) <= supported_facts:
                status = ProposalStatus.PROPOSED
                reason = None
                value = candidate.value if candidate else None
                selected = tuple(plan.selections.get(index, ()))
            else:
                reason = "missing_provenance"
        editable_choice = (
            (plan.suffix == ".docx" or _excel_checkbox_choice(field)) and field is not None
            and field.answer_type == AnswerType.SINGLE_CHOICE
            and len(field.options) == 2
            and {option.label.casefold() for option in field.options} == {"yes", "no"}
            and {option.control_kind for option in field.options} in (
                {OptionControlKind.NATIVE_CHECKBOX},
                {OptionControlKind.LEGACY_FORM_CHECKBOX},
                {OptionControlKind.STATIC_TEXT_MARKER},
            )
            and not any(option.current_selected for option in field.options)
            and (status == ProposalStatus.PROPOSED or (
                status == ProposalStatus.MANUAL_REVIEW
                and reason == ReviewReason.NO_SAFE_MATCH.value
            ))
        )
        review_suggestion = None
        held = plan.candidates.get(plan.review_candidates.get(index, ""))
        if status == ProposalStatus.MANUAL_REVIEW and held is not None:
            held_facts, held_sources = _candidate_sources(held, knowledge)
            supported = {source.fact_id for source in held_sources if source.purpose == "supporting"}
            if held_facts and set(held_facts) <= supported:
                review_suggestion = ReviewSuggestion(label=held.label, value=held.value,
                    fact_ids=held_facts, sources=held_sources)
        requirements = []
        for item in plan.requirements.get(index, ()):
            if item['issue'] in {'answer_requirement_evidence_missing', 'knowledge_reference_not_eligible'}:
                requirement_status = 'unknown'
            elif item['issue'] is not None or status!=ProposalStatus.PROPOSED:
                requirement_status = 'needs_review'
            else:
                requirement_status = 'contradicted' if item['satisfied'] is False else 'supported'
            requirements.append(ReviewRequirement(item['quote'], requirement_status))
        rows.append(ReviewField(
            field_index=index, label=outcome.label, context_labels=outcome.context_labels,
            answer_type=outcome.answer_type, location=outcome.location, status=status,
            proposed_value=value, selected_options=selected, fact_ids=fact_ids, sources=tuple(sources),
            confidence=outcome.confidence, reason=reason,
            editable=(status == ProposalStatus.PROPOSED and outcome.answer_type in EDITABLE_ANSWER_TYPES)
            or editable_choice
            or (field is not None and _editable_blank_contact(field, status, reason, plan.suffix)),
            review_suggestion=review_suggestion,
            requirements=tuple(requirements),
        ))
    return tuple(sorted(rows, key=lambda row: _review_sort_key(fields_by_index[row.field_index], plan)))


def _validated_document_edit(row: ReviewField, value: str | None) -> str:
    """Validate a human answer without treating it as approved knowledge."""
    if not row.editable:
        raise ValueError("Only a supported blank answer can be edited.")
    if row.answer_type == AnswerType.SINGLE_CHOICE:
        if value not in {"Yes", "No"}:
            raise ValueError("Choose Yes or No for this checkbox answer.")
        return value
    if row.status != ProposalStatus.PROPOSED and not (
            row.status == ProposalStatus.MANUAL_REVIEW
            and row.reason == ReviewReason.NO_SAFE_MATCH.value
            and row.answer_type == AnswerType.TEXT
            and row.location.startswith("DOCX table cell")
    ):
        raise ValueError("Only a supported blank text answer can be edited.")
    if not isinstance(value, str) or not value.strip() or len(value) > MAX_EDITED_VALUE_LENGTH:
        raise ValueError("An edited answer must contain 1–2000 characters.")
    value = value.strip()
    if any(category(character).startswith("C") and not (
            character == "\n" and row.answer_type == AnswerType.MULTILINE_TEXT
    ) for character in value):
        raise ValueError("Edited answer contains unsupported control characters.")
    if row.answer_type != AnswerType.MULTILINE_TEXT and "\n" in value:
        raise ValueError("This answer must fit on one line.")
    if row.location.startswith("XLSX") and value.startswith("="):
        raise ValueError("An Excel answer cannot start with a formula.")
    if row.answer_type == AnswerType.DATE:
        if not re.fullmatch(r"\d{2}\.\d{2}\.\d{4}", value):
            raise ValueError("Enter an edited date as DD.MM.YYYY.")
        try:
            datetime.strptime(value, "%d.%m.%Y")
        except ValueError as error:
            raise ValueError("Enter a real calendar date as DD.MM.YYYY.") from error
    if row.answer_type == AnswerType.NUMBER and not re.fullmatch(r"[+-]?\d+(?:[.,]\d+)?", value):
        raise ValueError("Enter a plain number without units or thousands separators.")
    return value


@dataclass(frozen=True)
class _ReviewPreparation:
    request: ProcessingRequest
    knowledge: KnowledgeBase
    context: RuntimeContext
    default_knowledge: bool
    input_path: Path
    output_path: Path
    input_digest: str


def _review_preparation(request, knowledge):
    """Resolve the source snapshot and company setup before interpretation."""
    input_path = Path(request.input_path).resolve()
    # Keep the final path component unresolved so a symlink is not overwritten.
    output_path = Path(request.output_path).absolute()
    _validate_paths(input_path, output_path)
    request = deepcopy(request)
    default_knowledge = knowledge is None
    knowledge = load_knowledge_base() if default_knowledge else knowledge.model_copy(deep=True)
    # From here on the run names its setup, also when Knowledge's default was used.
    request = replace(request, profile_id=request.profile_id or default_profile_id(knowledge))
    context = resolve_context(
        knowledge, request.profile_id, role_overrides=request.role_overrides,
        language=request.language, as_of=request.as_of,
        completion_date=request.completion_date,
        contact_selections=request.contact_selections,
    )
    input_digest = sha256(input_path.read_bytes()).hexdigest()
    return _ReviewPreparation(request=request, knowledge=knowledge, context=context,
                              default_knowledge=default_knowledge, input_path=input_path,
                              output_path=output_path, input_digest=input_digest)


def _complete_preparation(preparation, plan):
    request, knowledge, context = preparation.request, preparation.knowledge, preparation.context
    input_path, input_digest = preparation.input_path, preparation.input_digest
    if sha256(input_path.read_bytes()).hexdigest() != input_digest:
        raise ValueError("Input changed during preparation; prepare a new review.")
    signer = context.roles.get("signer")
    from knowledge.employees import selected_assignments
    contacts = selected_assignments(knowledge, context) if knowledge.catalog.employee_roles else {}
    return PreparedQuestionnaire(
        review_id=uuid4().hex, fields=_review_fields(plan, knowledge), as_of=context.as_of,
        completion_date=context.completion_date,
        context_roles=tuple(sorted([*((role, ref.kind, ref.id) for role, ref in context.roles.items()),
                                    *(("additional_product", "product", item) for item in request.additional_products)])),
        language=context.language, input_sha256=input_digest, knowledge_sha256=_knowledge_digest(knowledge),
        profile_id=request.profile_id, signer_id=signer.id if signer else None,
        attachments=detect_attachment_requests(input_path, plan.fields),
        _plan=plan, _default_knowledge=preparation.default_knowledge, _plan_sha256=_plan_digest(plan),
        contact_selections=tuple(sorted((role, choice["id"]) for role, choice in contacts.items())),
        contacts=tuple(sorted((role, choice["name"], choice["email"], choice["phone"]) for role, choice in contacts.items())),
    )


def _explicit_assisted_applicability(inventory, fields, conditions):
    """Apply native section constraints independently of model interpretation."""
    baseline = [item.model_copy(update={"applicability": FieldApplicability.APPLICABLE,
                                       "applicability_reason": None}) for item in fields]
    document = None
    if inventory.format_name == "DOCX":
        from ingestion.docx.package import open_docx_document
        from ingestion.docx.applicability import apply_applicability
        document = open_docx_document(inventory.source_path)
        checked = apply_applicability(document, baseline, conditions)
    else:
        from openpyxl import load_workbook
        from ingestion.xlsx.applicability import apply_xlsx_applicability
        workbook = load_workbook(inventory.source_path, data_only=False)
        try:
            checked = apply_xlsx_applicability(workbook.active, baseline, conditions)
        finally:
            workbook.close()
    overrides = {item.field_index: (item.applicability, item.applicability_reason)
                 for item in checked if item.applicability != FieldApplicability.APPLICABLE}
    return overrides, document


def _excluded_location_review(inventory, coverage) -> tuple[ExcludedLocation, ...]:
    """Show dismissed blanks using native positions/text, without remapping."""
    excluded = {item.target_id for item in coverage if item.state == "not_question"}
    if not excluded:
        return ()
    sources = {source.source_id: source for source in inventory.sources}
    regions = {identifier: index for index, region in enumerate(inventory.regions)
               for identifier in region.target_ids}

    def region_text(region):
        return list(dict.fromkeys(sources[identifier].text for identifier in region.source_ids
            if sources[identifier].text.strip() and not sources[identifier].hidden
            and not sources[identifier].has_formula))

    locations = []
    for target in inventory.targets:
        if target.target_id not in excluded:
            continue
        index = regions[target.target_id]

        nearby = region_text(inventory.regions[index])
        if not nearby and index > 0:
            nearby = region_text(inventory.regions[index - 1])
        location = field_location(DocumentField(field_index=0, label="", **dict(target.coordinates)))
        locations.append(ExcludedLocation(target_id=target.target_id, location=location,
                                          nearby_text="\n".join(nearby)))
    return tuple(locations)


def _unresolved_question_review(inventory, discovery):
    sources = {source.source_id: source for source in inventory.sources if not source.hidden}
    return tuple(UnresolvedQuestion(record.record_id,
        ' '.join(sources[identifier].text for identifier in record.proposal.question_source_ids
                 if identifier in sources).strip() or 'Unresolved question mapping', record.reasons)
        for record in discovery.rejected_mappings)


def _assisted_document_plan(preparation, inventory, snapshot, conditions, discovery):
    """One local validator/planner for provisional and final agent results."""
    from questionnaire.answer_planning import plan_assisted_answers
    explicit_applicability, document = _explicit_assisted_applicability(
        inventory, discovery.validated.fields, conditions)
    answers = plan_assisted_answers(discovery, snapshot, explicit_applicability=explicit_applicability,
                                    inventory=inventory)
    extraction = None
    if inventory.format_name == "DOCX":
        stat = preparation.input_path.stat()
        extraction = DocxExtraction(source_path=preparation.input_path, source_size=stat.st_size,
                                    source_modified_ns=stat.st_mtime_ns, document=document,
                                    cells=(), candidate_fields=(), text_fields=tuple(answers.fields), choice_fields=())
    return _PreparedDocument(
        input_path=preparation.input_path, output_path=preparation.output_path,
        suffix=preparation.input_path.suffix.lower(), fields=answers.fields,
        eligible=[item for item in answers.fields if item.applicability == FieldApplicability.APPLICABLE],
        matches=answers.matches, candidates=answers.candidates, selections=answers.selections,
        knowledge_count=len(snapshot.candidates), extraction=extraction, diagnostics=answers.issues,
        interpretation_json=discovery.interpretation.model_dump_json(), target_coverage=discovery.coverage,
        excluded_locations=_excluded_location_review(inventory, discovery.coverage),
        review_candidates=answers.review_candidates,
        unresolved_questions=_unresolved_question_review(inventory, discovery),
        requirements=answers.requirements,
        native_inventory=inventory,
        native_targets={origin.field_index:origin.target_ids for origin in discovery.validated.origins},
    )


def _native_section_findings(inventory, fields, conditions, references):
    """Expose the exact native guard evidence without deciding model questions."""
    overrides, _ = _explicit_assisted_applicability(inventory, fields, conditions)
    findings = {}
    for index, (state, instruction) in overrides.items():
        key = (state, instruction)
        if key not in findings:
            normalized = " ".join((instruction or "").split())
            findings[key] = {
                "state": state.value, "instruction": instruction,
                "source_ids": [references.sources[source.source_id] for source in inventory.sources
                    if normalized and " ".join(source.text.split()) == normalized
                    and not source.hidden and not source.has_formula
                    and source.source_id in references.sources],
                "field_ids": [],
            }
        findings[key]["field_ids"].append(f"F{index}")
    return list(findings.values())


async def _inspect_agent_draft(preparation, inventory, snapshot, conditions, discovery,
                               path, image_provider, image_budget):
    """Write only a private provisional copy and observe its actual native state."""
    from ingestion.inventory import inventory_document
    from questionnaire.discovery_payload import check_inventory_input
    from questionnaire.document_agent import DraftInspection
    from questionnaire.document_images import DocumentImages
    from questionnaire.combined_interpretation import inspection_mapping
    from questionnaire.model_references import ModelReferences
    from questionnaire.answer_scope import native_after_hours_role
    from questionnaire.answer_checks import native_contact_column
    from questionnaire.claim_coverage import missing_claim_evidence, native_declaration_sources, selected_answer_ids
    from questionnaire.answer_requirements import evaluate_answer_plan
    from questionnaire.response_targets import CONTROL_KINDS, native_option_column
    from types import SimpleNamespace
    check_inventory_input(inventory)
    plan = _assisted_document_plan(preparation, inventory, snapshot, conditions, discovery)
    rows = _review_fields(plan, preparation.knowledge)
    proposed = {row.field_index for row in rows if row.status == ProposalStatus.PROPOSED}
    written, observations, controls, issues = set(), [], [], []
    images = DocumentImages()
    draft_inventory = None
    def observe_native(value):
        nonlocal draft_inventory
        draft_inventory = value
    try:
        result, rejected = _write_draft_isolating_failures(plan, output_path=path, proposed=proposed,
                                                           native_observer=observe_native)
        if rejected:
            issues.append("draft_readback_field_rejected")
        written = {item.field_index for item in result.fields if item.status == FieldStatus.FILLED}
        if draft_inventory is None:
            draft_inventory = inventory_document(path)
        original_sources = {source.coordinates: source for source in inventory.sources if not source.hidden}
        for source in draft_inventory.sources:
            if source.hidden:
                continue
            original = original_sources.get(source.coordinates)
            observed = {"coordinates": dict(source.coordinates)}
            for name in ("text", "column_span", "row_span"):
                value = getattr(source, name)
                if original is None or value != getattr(original, name):
                    observed[name] = value
            if len(observed) > 1:
                observations.append(observed)
        original_controls = {(target.coordinates, target.kind, target.control_index): target
                             for target in inventory.targets if target.control_index is not None
                             and target.kind in CONTROL_KINDS}
        for target in draft_inventory.targets:
            if target.control_index is None or target.kind not in CONTROL_KINDS:
                continue
            original = original_controls.get((target.coordinates, target.kind, target.control_index))
            if (original is not None and target.current_selected == original.current_selected
                    and target.label == original.label):
                continue
            controls.append({"coordinates": dict(target.coordinates), "kind": target.kind.value,
                             "label": target.label, "selected": target.current_selected,
                             "control_index": target.control_index, "text_span": target.text_span})
    except (OSError, ValueError):
        issues.append("agent_draft_unavailable")
        written.clear()
    else:
        if image_provider is not None:
            try:
                images = await asyncio.wait_for(
                    image_provider(draft_inventory, timeout_seconds=image_budget), timeout=image_budget)
            except TimeoutError:
                images = DocumentImages(issues=("document_images_timeout",))
            issues.extend(images.issues)
    check_inventory_input(inventory)
    references = ModelReferences.for_document(inventory, snapshot)
    mapped = references.interpretation(discovery.interpretation, decode=False)
    origins = {origin.field_index: origin for origin in discovery.validated.origins}
    evidence = {answer["id"]: answer for answer in snapshot.context["eligible_answers"]}
    facts = snapshot.context.get("fact_context", {})
    source_candidates = {candidate.id: candidate for candidate in snapshot.candidates}
    native_targets = {target.target_id: target for target in inventory.targets}

    def native_hints(origin, answer_type):
        column_source, column_kind = native_contact_column(origin, inventory, answer_type=answer_type)
        option_columns = {}
        for identifier in origin.target_ids:
            target = native_targets.get(identifier)
            caption = native_option_column(target, inventory) if target is not None else None
            if caption is not None:
                option_columns[references.targets[identifier]] = {
                    'source_id': references.sources[caption.source_id], 'text': caption.text}
        return {
            'native_option_columns': option_columns,
            'native_contact_column': {
                'source_id': references.sources[column_source.source_id],
                'text': column_source.text, 'kind': column_kind,
                'target_ids': [references.targets[target] for target in origin.target_ids
                               if target in references.targets],
            } if column_source else None,
        }

    def selected_evidence(origin):
        selected = []
        identifiers = dict.fromkeys((*selected_answer_ids(origin),
            *(condition.knowledge_id for condition in origin.conditions)))
        for identifier in identifiers:
            answer = evidence.get(identifier)
            if answer is not None:
                selected.append({"reference": references.answers[identifier],
                    "label": answer["label"], "value": answer["value"],
                    "response_type": answer["response_type"], "meaning": answer.get("meaning"),
                    "claims": [{"fact_id": fact_id, **facts[fact_id]}
                               for fact_id in answer["fact_ids"] if fact_id in facts]})
        return selected
    questions = []
    for row in rows:
        origin = origins[row.field_index]
        contact_role = native_after_hours_role(origin, inventory)
        requirement_result = evaluate_answer_plan(plan.fields[row.field_index], origin, source_candidates, inventory)
        requirements = []
        for item in requirement_result.requirements:
            selected = SimpleNamespace(knowledge_ids=tuple(item['knowledge_ids']), conditions=())
            requirements.append({**item, 'id':f'F{row.field_index}.C{item["number"]}',
                'source_ids':[references.sources.get(identifier, identifier) for identifier in item['source_ids']],
                'knowledge_ids':[references.answers.get(identifier, identifier) for identifier in item['knowledge_ids']],
                'selected_evidence':selected_evidence(selected)})
        # N/A can be grounded solely in a proven condition. The verifier must
        # inspect that actual evidence as well as ordinary answer records.
        questions.append({"id": f"F{row.field_index}", "field_index": row.field_index,
            'requirements':requirements, 'requirement_issue':requirement_result.issue,
            'answer_operation':origin.answer_plan.operation if origin.answer_plan else None,
            "missing_claim_evidence": list(missing_claim_evidence(
                plan.fields[row.field_index], origin, source_candidates, snapshot.context, inventory)),
            "native_declaration_source_ids": [references.sources[source.source_id]
                                               for source in native_declaration_sources(origin, inventory)],
            **native_hints(origin, plan.fields[row.field_index].answer_type),
            "label": row.label, "context_labels": list(row.context_labels), "status": row.status.value,
            "mapping": inspection_mapping(mapped.fields[origin.proposal_index]),
            "proposed_value": row.proposed_value, "selected_options": list(row.selected_options),
            "selected_evidence": selected_evidence(origin),
            "native_requirements": {"contact_role": contact_role} if contact_role else {},
            "was_written": row.field_index in written,
            "local_findings": [{"reason": issue.reason, "severity": issue.severity}
                               for issue in plan.diagnostics if issue.field_index == row.field_index]})
    unresolved = {question.question_id: question for question in plan.unresolved_questions}
    from models.interpretation import DocumentInterpretation
    for record in discovery.rejected_mappings:
        wire = references.interpretation(DocumentInterpretation(fields=(record.proposal,)), decode=False).fields[0]
        questions.append({'id':record.record_id, 'field_index':None,
            'label':unresolved[record.record_id].label, 'context_labels':[],
            'status':ProposalStatus.MANUAL_REVIEW.value, 'mapping':inspection_mapping(wire),
            'proposed_value':None, 'selected_options':[], 'selected_evidence':selected_evidence(record.proposal),
            'was_written':False, 'missing_claim_evidence':[], 'native_declaration_source_ids':[],
            'requirements':[], 'requirement_issue':None, 'answer_operation':None,
            **native_hints(record.proposal, record.proposal.answer_type),
            'native_requirements':{},
            'local_findings':[{'reason':reason, 'severity':'blocking'} for reason in record.reasons]})
    observed_positions = ({source.coordinates for source in draft_inventory.sources if not source.hidden}
                          if draft_inventory is not None else None)
    coverage = {}
    for item in discovery.coverage:
        coverage.setdefault((item.state, item.reason), []).append(references.targets[item.target_id])
    report = {"questions": questions,
        "native_section_findings": _native_section_findings(
            inventory, discovery.validated.fields, conditions, references),
        "observation_contract": (
            "observed_sources/controls contain every native text/control change from the complete original document; "
            "unchanged positions retain their original content/state; "
            "omitted source properties inherit their original content/layout values. Mapping uses the same q/x/t/a/m/k/mc "
            "wire names as your response; omitted mapping properties retain their declared typed defaults. "
            "coverage groups only target states/reasons, never questions or options. Draft observations are read-only, never new reference IDs. "
            "Questions with field_index=null are rejected model-detected candidates, not writable fields. "
            "They retain their R ID and original mapping/evidence. Repair that R slot with field_edits; null keeps it unresolved. "
            "Do not remove one because its answer is unknown. native_option_columns supplies each selected location's observed "
            "caption citation, including footnote markers; copy the confirmed source IDs into option_label_source_ids to repair "
            "missing_option_label_reference. This neither chooses an answer nor groups options for you. "
            "If agent_draft_unavailable is reported, the draft is not inspectable and no write is confirmed."),
        "condition_contract": (
            "native_section_findings records the local guard's exact observed instruction, source citations and affected F IDs; "
            "it does not identify questions or establish company qualifications. Repeated field_ids share only this guard finding. "
            "Compare its subject, scope and instruction with complete original context. To challenge it, supply the observed "
            "condition citations, qualification subject_role and an eligible boolean fact that actually establishes that condition. "
            "Missing certification or farm-status evidence is unknown, never No; unrelated positive/negative facts cannot resolve it. "
            "An unknown condition retains manual review even when the answer itself has eligible evidence."),
        "evidence_contract": (
            "selected_evidence is resolved locally from the model-selected eligible IDs, not authored by the model. "
            "It includes condition evidence, including the qualification that grounds an N/A selection. "
            "Compare each actual label/value/predicate/subject/scope/qualification with its requested question. "
            "reference links to the complete eligible_answers record, including its original knowledge_id and meaning. "
            "A general or different activity is not proof of the exact requested claim. Complete original Knowledge "
            "remains available. Manual/withheld evidence is not an executable proposal or permission to promote it."),
        "coverage": [{"state": state, "reason": reason, "target_ids": targets}
                     for (state, reason), targets in coverage.items()],
        "unassessed_target_ids": [references.targets[item.target_id] for item in discovery.coverage
                                  if item.state in {"unprocessed", "needs_review", "failed"}],
        "observed_sources": observations, "observed_controls": controls,
        "removed_source_positions": [dict(source.coordinates) for source in inventory.sources
                                     if not source.hidden and observed_positions is not None
                                     and source.coordinates not in observed_positions],
        "draft_sha256": sha256(path.read_bytes()).hexdigest() if path.is_file() else None,
        "issues": issues}
    return DraftInspection(report, images)


async def prepare_assisted_questionnaire(
        request: ProcessingRequest, *, client, knowledge: KnowledgeBase | None = None,
        deadline_seconds: float = MAX_RUN_SECONDS,
        on_progress: ProgressCallback | None = None,
        image_provider=None,
        model_configuration=None,
) -> PreparedQuestionnaire:
    """Prepare grounded model proposals through the same review/export boundary.

    The caller supplies/owns the async client. No implicit key, fallback,
    customer output or review approval is created here.
    """
    from ingestion.inventory import inventory_document
    from questionnaire.assistant_knowledge import prepare_assistant_knowledge
    from questionnaire.document_agent import run_document_agent
    if (isinstance(deadline_seconds, bool) or not isinstance(deadline_seconds, (int, float))
            or not math.isfinite(deadline_seconds) or not 0 < deadline_seconds <= MAX_RUN_SECONDS):
        raise ValueError(f"Assisted deadline must be above zero and at most {MAX_RUN_SECONDS} seconds.")
    start = monotonic()
    if on_progress:
        on_progress(PreparationProgress("preparing", "knowledge"))
    preparation = _review_preparation(request, knowledge)
    if on_progress:
        on_progress(PreparationProgress("preparing", "document"))
    inventory = inventory_document(preparation.input_path)
    # Explicit service/CLI choices (including a deliberate None) win. The
    # ordinary browser request has no customer selector; use actual native names.
    if "customer" not in preparation.context.roles and "customer" not in request.role_overrides:
        from questionnaire.document_context import document_customer
        customer = document_customer(inventory, preparation.knowledge.catalog.customers)
        if customer is not None:
            overrides = {**preparation.request.role_overrides,
                         "customer": RoleReference(kind="customer", id=customer.identifier)}
            context = resolve_context(preparation.knowledge, request.profile_id,
                role_overrides=overrides, language=preparation.context.language,
                as_of=preparation.context.as_of, completion_date=preparation.context.completion_date,
                contact_selections=request.contact_selections)
            preparation = replace(preparation, context=context,
                request=replace(preparation.request, role_overrides=overrides))
    from questionnaire.document_images import DocumentImages
    images = DocumentImages()
    if image_provider is not None:
        if on_progress:
            on_progress(PreparationProgress("preparing", "rendering"))
        # The page count is not known before rendering: allow a long form's time.
        image_budget = min(60, max(0.01, deadline_seconds - (monotonic() - start)))
        images = await image_provider(inventory, timeout_seconds=image_budget)
    if on_progress:
        on_progress(PreparationProgress("preparing", "knowledge"))
    snapshot = prepare_assistant_knowledge(preparation.knowledge, preparation.context,
        include_unused_facts=True, context_tokens=getattr(model_configuration, "context_tokens", None),
        product_contexts=product_contexts(preparation.knowledge, preparation.request, preparation.context))
    conditions = resolve_document_conditions(snapshot.candidates,
        product_selected=preparation.context.roles.get("product") is not None)
    snapshot = snapshot.with_document_conditions(conditions)
    remaining = deadline_seconds - (monotonic() - start)
    if remaining <= 0:
        raise ValueError("Assisted preparation deadline exhausted before model interpretation.")

    with TemporaryDirectory(prefix="limbua-agent-drafts-") as temporary:
        draft_number = 0

        async def inspect_draft(discovery, image_budget):
            nonlocal draft_number
            draft_number += 1
            path = Path(temporary) / (f"provisional-{draft_number}" + preparation.input_path.suffix)
            return await _inspect_agent_draft(preparation, inventory, snapshot, conditions, discovery,
                                              path, image_provider, image_budget)

        discovery = await run_document_agent(
            inventory, knowledge=snapshot, client=client, deadline_seconds=remaining,
            on_progress=on_progress, document_images=images,
            model_configuration=model_configuration, inspect_draft=inspect_draft)
    if snapshot.omitted_name_parts:
        # Visible in the review notes: split name fields wait for review this run.
        from questionnaire.discovery import DiscoveryIssue
        discovery = replace(discovery, issues=(*discovery.issues,
                                               DiscoveryIssue("name_parts_omitted_for_knowledge_budget")))
    if on_progress:
        on_progress(PreparationProgress("validating", "answers"))
    plan = _assisted_document_plan(preparation, inventory, snapshot, conditions, discovery)
    if on_progress:
        on_progress(PreparationProgress("review", "review"))
    prepared = replace(_complete_preparation(preparation, plan),
                       model_request_counts=discovery.request_counts,
                       model_request_statistics=discovery.request_statistics,
                       image_pages_submitted=discovery.image_pages_submitted)
    if on_progress:
        on_progress(PreparationProgress("complete", "review"))
    return prepared


def validate_prepared_questionnaire(
        prepared: PreparedQuestionnaire, knowledge: KnowledgeBase | None = None,
) -> KnowledgeBase:
    """Check a staged review before drafting, saving approval or exporting."""
    if knowledge is None:
        if not prepared._default_knowledge:
            raise ValueError("Supply the current custom knowledge for this review.")
        knowledge = load_knowledge_base()
    if _knowledge_digest(knowledge) != prepared.knowledge_sha256:
        raise ValueError("Knowledge changed after preparation; prepare a new review.")
    plan = prepared._plan
    if _plan_digest(plan) != prepared._plan_sha256 or _review_fields(plan, knowledge) != prepared.fields:
        raise ValueError("Prepared proposals changed; prepare a new review.")
    _validate_paths(plan.input_path, plan.output_path)
    if sha256(plan.input_path.read_bytes()).hexdigest() != prepared.input_sha256:
        raise ValueError("Input changed after preparation; prepare a new review.")
    return knowledge


async def suggest_questionnaire_setup(input_path: Path, *, api_key: str | None, model_configuration=None,
                                      knowledge: KnowledgeBase | None = None, client=None):
    """Suggest the responding company and products from the form (see setup_suggestion)."""
    from ingestion.inventory import inventory_document
    from questionnaire.discovery import create_discovery_client
    from questionnaire.model_client import model_settings
    from questionnaire.setup_suggestion import suggest_setup
    inventory = inventory_document(input_path)
    knowledge = knowledge or load_knowledge_base()
    configuration = model_configuration or model_settings()
    if client is not None:
        return await suggest_setup(inventory, knowledge=knowledge, client=client, configuration=configuration)
    async with create_discovery_client(api_key, configuration) as connected:
        return await suggest_setup(inventory, knowledge=knowledge, client=connected, configuration=configuration)


async def prepare_assisted_with_model(request: ProcessingRequest, *, api_key: str,
                                      knowledge: KnowledgeBase | None = None,
                                      on_progress: ProgressCallback | None = None,
                                      model_configuration=None) -> PreparedQuestionnaire:
    """Own the configured client for exactly one preparation."""
    from questionnaire.discovery import create_discovery_client
    from questionnaire.document_images import render_document_images
    from questionnaire.model_client import model_settings
    configuration = model_configuration or model_settings()
    if configuration.requires_api_key and (not isinstance(api_key, str) or not api_key.strip()):
        from models.answers import QuestionnaireError
        raise QuestionnaireError(f"Assisted processing needs an API key in {configuration.api_key_env}. Restart Limbua AI and enter it in the terminal.")
    async with create_discovery_client(api_key, configuration) as client:
        return await prepare_assisted_questionnaire(request, client=client, knowledge=knowledge,
                                                    on_progress=on_progress,
                                                    image_provider=render_document_images,
                                                    model_configuration=configuration)


async def run_assisted_questionnaire(request: ProcessingRequest, *, api_key: str,
                                     knowledge: KnowledgeBase | None = None) -> ProcessingResult:
    """Developer CLI draft, using shared preparation/writing; no review approval."""
    _validate_paths(Path(request.input_path), Path(request.output_path))
    if Path(request.output_path).exists() or Path(request.output_path).is_symlink():
        raise FileExistsError("Output already exists; keep the initial result and choose a new output path.")
    prepared = await prepare_assisted_with_model(request, api_key=api_key, knowledge=knowledge)
    validate_prepared_questionnaire(prepared, knowledge)
    plan = prepared._plan
    if plan.output_path.exists() or plan.output_path.is_symlink():
        raise FileExistsError("Output already exists; keep the initial result and choose a new output path.")
    plan.output_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".limbua-assisted-", dir=plan.output_path.parent) as directory:
        temporary = Path(directory) / ("draft" + plan.suffix)
        result = _write_prepared_document(plan, output_path=temporary, reuse_extraction=False)
        validate_prepared_questionnaire(prepared, knowledge)
        os.link(temporary, plan.output_path)
    return replace(result, output_path=plan.output_path, profile_id=prepared.profile_id, signer_id=prepared.signer_id)


def export_reviewed_questionnaire(
        prepared: PreparedQuestionnaire, approval: ReviewApproval, *,
        knowledge: KnowledgeBase | None = None,
) -> ProcessingResult:
    """Export explicit accept/skip/edit decisions; never rematch.

    Current knowledge must match the reviewed revision. A custom knowledge base
    used during preparation must also be supplied here. New destinations only:
    the reviewed workflow never replaces an earlier result.
    """
    if approval.review_id != prepared.review_id:
        raise ValueError("Approval belongs to another review.")
    rows = {row.field_index: row for row in prepared.fields}
    decisions = {decision.field_index: decision for decision in approval.decisions}
    if len(decisions) != len(approval.decisions) or set(decisions) != set(rows):
        raise ValueError("Record exactly one decision for every review field.")
    accepted = set()
    edited_values = {}
    for index, decision in decisions.items():
        action = decision.action
        if action not in (ReviewAction.ACCEPT, ReviewAction.SKIP, ReviewAction.EDIT):
            raise ValueError("Unknown review action.")
        if action == ReviewAction.EDIT:
            edited_values[index] = _validated_document_edit(rows[index], decision.edited_value)
            accepted.add(index)
        else:
            if decision.edited_value is not None:
                raise ValueError("Edited text is allowed only with an edit decision.")
        if action == ReviewAction.ACCEPT:
            if rows[index].status != ProposalStatus.PROPOSED:
                raise ValueError("Only a supported proposal can be accepted.")
            accepted.add(index)
    knowledge = validate_prepared_questionnaire(prepared, knowledge)
    plan = prepared._plan
    if plan.output_path.exists() or plan.output_path.is_symlink():
        raise FileExistsError("Output already exists; prepare a review with a new output path.")
    plan.output_path.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".limbua-export-", dir=plan.output_path.parent) as directory:
        temporary_output = Path(directory) / f"reviewed{plan.suffix}"
        # Reopen DOCX so export cannot mutate the prepared document in memory.
        result = _write_prepared_document(
            plan, output_path=temporary_output, accepted_fields=accepted,
            edited_values=edited_values,
            reuse_extraction=False,
        )
        written = {item.field_index for item in result.fields if item.status == FieldStatus.FILLED}
        if written != accepted:
            raise ValueError("Not all approved fields were written; output was not published.")
        if sha256(plan.input_path.read_bytes()).hexdigest() != prepared.input_sha256:
            raise ValueError("Input changed during export; output was not published.")
        current_knowledge = load_knowledge_base() if prepared._default_knowledge else knowledge
        if _knowledge_digest(current_knowledge) != prepared.knowledge_sha256:
            raise ValueError("Knowledge changed during export; output was not published.")
        # Both files are on the same filesystem. Linking publishes the completed
        # file atomically and fails if another run already created the target.
        os.link(temporary_output, plan.output_path)
    outcomes = tuple(
        replace(item, review_reason=ReviewReason.USER_SKIPPED)
        if item.field_index not in accepted
        and rows[item.field_index].status == ProposalStatus.PROPOSED else item
        for item in result.fields
    )
    return replace(
        result, output_path=plan.output_path, fields=outcomes,
        profile_id=prepared.profile_id, signer_id=prepared.signer_id,
        review_id=prepared.review_id, reviewer=(approval.reviewer or "").strip() or None,
    )
