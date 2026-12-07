"""UI-neutral requests and answer-free processing reports."""

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from pathlib import Path
from typing import Callable, Literal

from models.knowledge import RoleReference
from models.questionnaire import AnswerType


@dataclass(frozen=True)
class ProcessingRequest:
    input_path: Path
    output_path: Path
    profile_id: str | None = None             # None: the default setup Knowledge names
    role_overrides: dict[str, RoleReference | None] = field(default_factory=dict)
    language: str | None = None
    as_of: date | None = None
    completion_date: date | None = None
    contact_selections: dict[str, str] = field(default_factory=dict)
    # Further products the questionnaire is about (the first one is the product role).
    additional_products: tuple[str, ...] = ()


@dataclass(frozen=True)
class PreparationIssue:
    """Value-free findings, separating faults, interpretation review and advice."""

    stage: Literal["discovery", "interpretation", "knowledge", "applicability", "writing"]
    reason: str
    field_index: int | None = None
    reference_ids: tuple[str, ...] = ()
    severity: Literal["blocking", "review", "advisory"] = "blocking"


@dataclass(frozen=True)
class PreparationProgress:
    """Observed preparation/agent work; no guessed percentage."""

    stage: Literal["preparing", "interpreting", "proposing", "correcting", "verifying", "validating", "review", "complete"]
    activity: Literal["upload", "knowledge", "document", "rendering", "interpretation", "draft_inspection", "verification", "answers", "review"]


ProgressCallback = Callable[[PreparationProgress], None]


@dataclass(frozen=True)
class ModelRequestStatistics:
    """Value-free transport observations; completion is not answer accuracy."""

    stage: Literal["propose", "correct", "verify"]
    elapsed_seconds: float
    first_content_seconds: float | None
    response_characters: int
    complete: bool
    request_characters: int = 0
    request_tokens: int | None = None      # measured before sending (estimate or exact count)
    draft_questions: int | None = None
    draft_proposals: int | None = None
    parsed_fields: int | None = None
    parsed_edits: int | None = None
    accepted_edits: int | None = None
    kept_fields: int | None = None


@dataclass(frozen=True)
class TargetCoverage:
    """One native candidate's disposition, not proof that a question exists."""

    target_id: str
    state: Literal["unprocessed", "failed", "needs_review", "mapped", "preserved", "unsupported", "not_question"] = "unprocessed"
    reason: str | None = None
    question_id: str | None = None


class FieldStatus(str, Enum):
    FILLED = "filled"
    MANUAL_REVIEW = "manual_review"
    PRESERVED = "preserved"
    NOT_APPLICABLE = "not_applicable"


class ReviewReason(str, Enum):
    UNKNOWN_APPLICABILITY = "unknown_applicability"
    UNSUPPORTED_CONTROL = "unsupported_control"
    NO_SAFE_MATCH = "no_safe_match"
    NOT_WRITTEN = "not_written"
    USER_SKIPPED = "user_skipped"


@dataclass(frozen=True)
class FieldResult:
    field_index: int
    label: str
    context_labels: tuple[str, ...]
    answer_type: AnswerType
    location: str
    status: FieldStatus
    eligible_for_matching: bool
    knowledge_id: str | None = None
    confidence: float = 0.0
    fact_ids: tuple[str, ...] = ()
    review_reason: ReviewReason | None = None
    detail: str | None = None


@dataclass(frozen=True)
class ManualReviewItem:
    field_index: int
    label: str
    location: str
    reason: ReviewReason
    detail: str | None = None


@dataclass(frozen=True)
class ProcessingResult:
    input_path: Path
    output_path: Path
    format_name: str
    fields: tuple[FieldResult, ...]
    knowledge_count: int
    profile_id: str | None = None
    signer_id: str | None = None
    review_id: str | None = None
    reviewer: str | None = None
    processing_mode: Literal["assisted"] = "assisted"
    diagnostics: tuple[PreparationIssue, ...] = ()

    @property
    def filled_count(self) -> int:
        return sum(item.status == FieldStatus.FILLED for item in self.fields)

    @property
    def manual_review(self) -> tuple[ManualReviewItem, ...]:
        return tuple(
            ManualReviewItem(item.field_index, item.label, item.location,
                             item.review_reason, item.detail)
            for item in self.fields
            if item.status == FieldStatus.MANUAL_REVIEW
            and item.review_reason is not None
        )
