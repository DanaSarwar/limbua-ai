"""Format-neutral data models shared by ingestion, matching, and filling.

All stored coordinates are zero-based. Library-specific one-based coordinates,
such as Excel row numbers, are converted at the parser and filler boundaries.
"""

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class AnswerType(str, Enum):
    """How one questionnaire answer is represented in the source document."""

    TEXT = "text"
    MULTILINE_TEXT = "multiline_text"
    BOOLEAN_CHECKBOX = "boolean_checkbox"
    SINGLE_CHOICE = "single_choice"
    MULTIPLE_CHOICE = "multiple_choice"
    RADIO_GROUP = "radio_group"
    DROPDOWN = "dropdown"
    DATE = "date"
    NUMBER = "number"
    TABLE_VALUE = "table_value"
    SIGNATURE = "signature"
    MANUAL_ONLY = "manual_only"


class FieldApplicability(str, Enum):
    """Whether a questionnaire field should be answered in the current run."""

    APPLICABLE = "applicable"
    NOT_APPLICABLE = "not_applicable"
    UNKNOWN = "unknown"


class OptionControlKind(str, Enum):
    """How a selectable option is represented in its native document."""

    NATIVE_CHECKBOX = "native_checkbox"
    LEGACY_FORM_CHECKBOX = "legacy_form_checkbox"
    STATIC_TEXT_MARKER = "static_text_marker"
    BLANK_CELL_MARKER = "blank_cell_marker"
    PARENTHESIZED_MARKER = "parenthesized_marker"
    # One item of a Word dropdown or combo box: selecting it writes the item's text.
    CONTENT_CONTROL_ITEM = "content_control_item"


class TextSpan(BaseModel):
    """A locally observed range in normalized visible Word text."""

    start: int = Field(ge=0)
    end: int = Field(ge=0)
    expected: str


class DocumentCell(BaseModel):
    """Text and zero-based coordinates for one extracted DOCX table cell."""

    table_index: int = Field(ge=0)
    row_index: int = Field(ge=0)
    cell_index: int = Field(ge=0)
    text: str


class DocumentOption(BaseModel):
    """One selectable option and its exact native document location.

    ``control_kind`` distinguishes real Word checkbox controls from visible
    text markers and blank marker cells. ``control_index`` distinguishes
    multiple controls or markers in the same paragraph or table cell. The
    remaining optional coordinates follow the same zero-based convention as
    ``DocumentField``.
    """

    label: str
    current_selected: bool = False
    control_kind: OptionControlKind = OptionControlKind.NATIVE_CHECKBOX
    control_index: int = Field(ge=0)
    text_span: Optional[TextSpan] = None
    cell_paragraph_index: Optional[int] = Field(default=None, ge=0)

    table_index: Optional[int] = Field(default=None, ge=0)
    paragraph_index: Optional[int] = Field(default=None, ge=0)
    sheet_index: Optional[int] = Field(default=None, ge=0)
    row_index: Optional[int] = Field(default=None, ge=0)
    cell_index: Optional[int] = Field(default=None, ge=0)
    column_index: Optional[int] = Field(default=None, ge=0)


class DocumentField(BaseModel):
    """One normalized question plus the location where its answer belongs.

    ``field_index`` is the stable identifier sent to the matcher. A DOCX field
    uses either ``paragraph_index`` or the table/row/cell coordinate group. An
    XLSX field uses the sheet/row/column coordinate group. Optional coordinates
    let every format converge on this single model; fillers validate the group
    they require before writing.
    """

    field_index: int = Field(ge=0)
    label: str
    current_value: Optional[str] = None
    context_labels: list[str] = Field(default_factory=list)
    # Some forms put a short label and its answer in the same native text
    # container (for example ``Name: Jane Doe``). The parser records the exact
    # prefix that write-back must preserve instead of treating the label itself
    # as an existing answer.
    write_prefix: Optional[str] = None
    text_span: Optional[TextSpan] = None

    # Old parsers do not need to specify these fields. Their output remains a
    # normal text field with no context or options, preserving existing behavior.
    answer_type: AnswerType = AnswerType.TEXT
    options: list[DocumentOption] = Field(default_factory=list)
    applicability: FieldApplicability = FieldApplicability.APPLICABLE
    applicability_reason: Optional[str] = None

    # DOCX locations. A field is either a paragraph or a table cell, never both.
    table_index: Optional[int] = Field(default=None, ge=0)
    paragraph_index: Optional[int] = Field(default=None, ge=0)
    # Some forms place several prompts and controls inside one table cell. This
    # optional coordinate identifies the exact paragraph within that cell.
    cell_paragraph_index: Optional[int] = Field(default=None, ge=0)
    # The n-th old Word FORMTEXT input box in that paragraph, when the answer
    # belongs inside the box rather than after the paragraph text.
    form_field_index: Optional[int] = Field(default=None, ge=0)
    # A Word content control in this paragraph (see ingestion/docx/content_controls).
    content_control_index: Optional[int] = Field(default=None, ge=0)

    # XLSX locations. row_index is shared with DOCX table coordinates.
    sheet_index: Optional[int] = Field(default=None, ge=0)
    row_index: Optional[int] = Field(default=None, ge=0)
    cell_index: Optional[int] = Field(default=None, ge=0)
    column_index: Optional[int] = Field(default=None, ge=0)
