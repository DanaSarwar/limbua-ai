"""Maintenance requests are separate from the canonical knowledge contract."""

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


@dataclass(frozen=True)
class Principal:
    identifier: str
    display_name: str
    capabilities: frozenset[str]
    identity_kind: str = "local_declared"

    def permits(self, capability: str) -> bool:
        return capability in self.capabilities


class RecordEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    collection: Literal["facts", "people", "sources", "products", "employee_roles", "employee_assignments", "intents",
                        "certificates", "certifications", "entities", "sites", "profiles"]
    identifier: str = Field(pattern=r"^[a-z0-9]+(?:[._-][a-z0-9]+)*$")
    record: dict[str, Any] | None
    create: bool = False


class MaintenanceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: str = Field(pattern=r"^[a-f0-9]{64}$")
    reason: str = Field(min_length=1, max_length=2000)
    approved_for_reuse: bool = False
    confirmed_deletion: bool = False

    @field_validator("reason")
    @classmethod
    def meaningful_reason(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Explain why this permanent change is needed.")
        return value.strip()


class KnowledgeChangeRequest(MaintenanceRequest):
    edits: list[RecordEdit] = Field(min_length=1, max_length=300)


class RestorationRequest(MaintenanceRequest):
    pass
