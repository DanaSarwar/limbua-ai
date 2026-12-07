"""Local native inventory and source-grounded, untrusted interpretation.

Inventory contains company document text authorized for the configured model,
but raw payloads must not become public artifacts. Interpretation responses use
document and knowledge references; invented company answers are not permitted.
"""

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from models.questionnaire import AnswerType


MINIMUM_CONFIDENCE = 0.8


class NativeTargetKind(str, Enum):
    BLANK_TEXT = "blank_text"
    NATIVE_CHECKBOX = "native_checkbox"
    LEGACY_CHECKBOX = "legacy_checkbox"
    STATIC_MARKER = "static_marker"
    PARENTHESIZED_MARKER = "parenthesized_marker"
    TEXT_PLACEHOLDER = "text_placeholder"
    # An old Word FORMTEXT input box; written by replacing its blank result.
    LEGACY_TEXT_FIELD = "legacy_text_field"
    # A Word content control: a text box (also date) or one item of its dropdown list.
    CONTENT_CONTROL = "content_control"
    CONTENT_CONTROL_ITEM = "content_control_item"
    LABEL_END = "label_end"
    INSPECTION = "inspection"


@dataclass(frozen=True)
class NativeSource:
    """One observed text container; coordinates and IDs are supplied locally."""

    source_id: str
    parent_id: str
    text: str = field(repr=False)
    coordinates: tuple[tuple[str, int], ...] = ()
    column_span: int = 1
    row_span: int = 1
    hidden: bool = False
    has_formula: bool = False
    text_span: tuple[int, int] | None = None


@dataclass(frozen=True)
class NativeTarget:
    """A physical candidate location, not proof that an answer belongs there.

    The service materializes supported text/choice kinds separately. A control
    cannot become an ordinary text field merely because a model requests it.
    """

    target_id: str
    source_id: str
    kind: NativeTargetKind
    coordinates: tuple[tuple[str, int], ...]
    control_index: int | None = None
    current_selected: bool = False
    label: str | None = None
    text_span: tuple[int, int, str] | None = field(default=None, repr=False)
    writable: bool = True
    label_source_id: str | None = None
    present_in_file: bool = True


@dataclass(frozen=True)
class NativeRegion:
    """An ordered paragraph or row, retaining cell/merge relationships."""

    region_id: str
    source_ids: tuple[str, ...]
    target_ids: tuple[str, ...]


@dataclass(frozen=True)
class DocumentInventory:
    """Private immutable snapshot. No knowledge loading or model calls."""

    source_path: Path = field(repr=False)
    input_sha256: str
    format_name: str
    sources: tuple[NativeSource, ...] = field(repr=False)
    targets: tuple[NativeTarget, ...]
    regions: tuple[NativeRegion, ...]
    limitations: tuple[str, ...] = ()


class FieldCondition(BaseModel):
    """A document instruction tied to an eligible boolean company answer."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    source_ids: tuple[str, ...] = Field(min_length=1, max_length=8)
    knowledge_id: str
    expected: bool = Field(strict=True)
    subject_role: Literal["respondent", "manufacturer", "production_site", "signer",
                          "customer", "product", "unspecified"] | None = None


class ChoiceSelection(BaseModel):
    """A native option chosen using one or several eligible company answers."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    target_id: str
    knowledge_ids: tuple[str, ...] = Field(min_length=1, max_length=8)


class RequestedAnswer(BaseModel):
    """The model's interpretation, never a company fact or permission to write.

    Keep the requested meaning separate from the native control type: a text
    cell may request a telephone, an explanation, or a Yes/No status.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    question: str | None = Field(default=None, min_length=1, max_length=500)
    kind: Literal["status", "name", "phone", "email", "position", "address", "description",
                  "frequency", "number", "date", "list", "other"]
    answered_by: Literal["supplier", "customer"] = "supplier"
    subject_role: Literal["respondent", "manufacturer", "production_site", "signer",
                          "customer", "product", "unspecified"] = "unspecified"
    topic: str | None = Field(default=None, max_length=100)
    contact_role: str | None = Field(default=None, max_length=100)
    # The model's reading: does the wording join separate requests that each need
    # their own evidence ("a policy and training")? "Glass and hard plastic items"
    # is one request. None when the model did not say (older replies).
    separate_requests: bool | None = Field(default=None, strict=True)


class QuestionMapping(BaseModel):
    """Observed question/context and native locations, validated independently."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    question_source_ids: tuple[str, ...] = Field(min_length=1, max_length=8)
    context_source_ids: tuple[str, ...] = Field(default=(), max_length=12)
    target_ids: tuple[str, ...] = Field(min_length=1, max_length=12)
    answer_type: AnswerType = AnswerType.TEXT
    confidence: float = Field(ge=0, le=1, strict=True)
    requires_condition: bool = Field(default=False, strict=True)
    option_label_source_ids: dict[str, str] = Field(default_factory=dict, max_length=12)
    request: RequestedAnswer | None = None


class AnswerRequirement(BaseModel):
    """A literal part of the question linked to eligible evidence, never a fact."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    source_ids: tuple[str, ...] = Field(min_length=1, max_length=8)
    quote: str = Field(min_length=1, max_length=4000)
    knowledge_ids: tuple[str, ...] = Field(default=(), max_length=8)
    expected: bool | None = Field(default=None, strict=True)
    confidence: float = Field(ge=0, le=1, strict=True)


class AnswerPlan(BaseModel):
    """Bounded composition or boolean interpretation; no executable expressions."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    operation: Literal['compose', 'all', 'any']
    requirements: tuple[AnswerRequirement, ...] = Field(min_length=1, max_length=12)


class FieldInterpretation(QuestionMapping):
    """Locally assembled mapping plus grounded answer/condition references."""

    knowledge_ids: tuple[str, ...] = Field(default=(), max_length=12)
    conditions: tuple[FieldCondition, ...] = Field(default=(), max_length=8)
    condition_mode: Literal["all", "any"] = "all"
    choice_selections: tuple[ChoiceSelection, ...] = Field(default=(), max_length=12)
    answer_plan: AnswerPlan | None = None
    # Exact words of the one selected text fact that confirm the whole Yes/No
    # question; Python then derives Yes, never No (questionnaire/affirmation.py).
    affirming_quote: str | None = Field(default=None, min_length=1, max_length=500)


class TargetDecision(BaseModel):
    """Account for candidate blanks without inventing questions for decoration."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    target_ids: tuple[str, ...] = Field(min_length=1, max_length=128)
    disposition: Literal["not_question", "needs_review"]


class MappingResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    fields: tuple[QuestionMapping, ...] = Field(default=(), max_length=2000)
    target_decisions: tuple[TargetDecision, ...] = Field(default=(), max_length=2000)


class AnswerSelection(BaseModel):
    """Grounded answer component; cannot change a bound native location/value."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    question_id: str
    knowledge_ids: tuple[str, ...] = Field(default=(), max_length=12)
    confidence: float = Field(ge=0, le=1, strict=True)
    request: RequestedAnswer | None = None
    requires_condition: bool = Field(default=False, strict=True)
    conditions: tuple[FieldCondition, ...] = Field(default=(), max_length=8)
    condition_mode: Literal["all", "any"] = "all"
    choice_selections: tuple[ChoiceSelection, ...] = Field(default=(), max_length=12)
    answer_plan: AnswerPlan | None = None
    # Exact words of the one selected text fact that confirm the whole Yes/No
    # question; Python then derives Yes, never No (questionnaire/affirmation.py).
    affirming_quote: str | None = Field(default=None, min_length=1, max_length=500)


class DocumentInterpretation(BaseModel):
    """Bounded response with explicit unresolved source references."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    fields: tuple[FieldInterpretation, ...] = Field(default=(), max_length=2000)
    unresolved_source_ids: tuple[str, ...] = Field(default=(), max_length=2000)
