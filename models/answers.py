"""Shared local answer bindings used by planning, review and native writers."""

from pydantic import BaseModel, Field


class QuestionnaireError(Exception):
    """Expected processing failure reported without provider bodies or secrets."""


class FieldMatch(BaseModel):
    """One proposed mapping from a field index to an approved knowledge ID.

    ``knowledge_id=None`` means the question requires manual review. Pydantic
    constrains indexes and confidence before local answer validation.
    """

    field_index: int = Field(ge=0)
    knowledge_id: str | None
    confidence: float = Field(ge=0.0, le=1.0)
