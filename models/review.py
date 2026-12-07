"""Trusted local review records, separate from executable model/browser plans.

These records may contain company answers and source locations. They belong in
the trusted review screen. Authorized company contents may enter the explicit
Assisted context projection; these objects are not executable model payloads.
Do not include answer values or source paths in ordinary diagnostic logs.
"""

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Literal

from models.questionnaire import AnswerType


class ProposalStatus(str, Enum):
    PROPOSED = "proposed"
    MANUAL_REVIEW = "manual_review"
    PRESERVED = "preserved"
    NOT_APPLICABLE = "not_applicable"


@dataclass(frozen=True)
class ReviewSource:
    fact_id: str
    source_id: str
    title: str
    document_locator: str = field(repr=False)
    evidence_locator: str | None = None
    purpose: str = "supporting"
    valid_until: date | None = None
    review_due: date | None = None
    origin: str = "evidence"


@dataclass(frozen=True)
class ReviewSuggestion:
    """Eligible-source value held for interpretation review, never a write plan."""

    label: str
    value: str = field(repr=False)
    fact_ids: tuple[str, ...] = ()
    sources: tuple[ReviewSource, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class ReviewRequirement:
    quote: str = field(repr=False)
    status: Literal['supported', 'contradicted', 'unknown', 'needs_review']


@dataclass(frozen=True)
class ReviewField:
    field_index: int
    label: str
    context_labels: tuple[str, ...]
    answer_type: AnswerType
    location: str
    status: ProposalStatus
    proposed_value: str | None = field(default=None, repr=False)
    selected_options: tuple[str, ...] = field(default=(), repr=False)
    fact_ids: tuple[str, ...] = ()
    sources: tuple[ReviewSource, ...] = field(default=(), repr=False)
    confidence: float = 0.0
    reason: str | None = None
    editable: bool = False
    review_suggestion: ReviewSuggestion | None = field(default=None, repr=False)
    requirements: tuple[ReviewRequirement, ...] = field(default=(), repr=False)


@dataclass(frozen=True)
class UnresolvedQuestion:
    """A rejected question candidate, never an executable or acceptable answer."""

    question_id: str
    label: str = field(repr=False)
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class ExcludedLocation:
    """A model-dismissed native candidate, displayed for inspection only."""

    target_id: str
    location: str
    nearby_text: str = field(repr=False)


class ReviewAction(str, Enum):
    ACCEPT = "accept"
    SKIP = "skip"
    EDIT = "edit"


@dataclass(frozen=True)
class ReviewDecision:
    field_index: int
    action: ReviewAction
    edited_value: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class ReviewApproval:
    """An explicit decision for every displayed field, bound to one review.

    Accept uses the approved proposal. Edit uses a separately validated human
    value for this document only; it never updates company knowledge.
"""

    review_id: str
    decisions: tuple[ReviewDecision, ...]
    reviewer: str | None = None
