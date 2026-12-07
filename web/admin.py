"""Validated knowledge editing for the company's trusted local team."""

from pathlib import Path
from datetime import date
from typing import Annotated, Callable

from fastapi import APIRouter, Depends, Header, HTTPException, Response
from pydantic import BaseModel, ConfigDict, ValidationError

from web.access import local_editor, Principal
from knowledge.base import load_knowledge_base
from knowledge.changes import employee_archive_edits, knowledge_revision, prepare_change, RevisionConflictError
from knowledge.maintenance import KnowledgeMaintenance, HistoryRecoveryError, HistoryEventNotFoundError, MaintenancePermissionError
from models.maintenance import KnowledgeChangeRequest, RestorationRequest
from knowledge.locations import data_root, knowledge_path
from knowledge.employees import EmployeeInput, employee_change, deletion_edits, validate_contact_holders


router = APIRouter(prefix="/api")
DATA_ROOT = data_root()          # the company data (knowledge/locations.py)
EditorHeader = Annotated[str | None, Header(alias="X-Limbua-Editor")]


def editing_principal(name: EditorHeader = None) -> Principal:
    """Supply the local team's maintenance permissions and optional name."""
    try:
        return local_editor(name)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None


def validate_preview(request: KnowledgeChangeRequest) -> dict:
    try:
        knowledge = load_knowledge_base(knowledge_path(DATA_ROOT))
    except (ValueError, OSError):
        raise HTTPException(503, "Knowledge could not be loaded. Check the local knowledge and history files.") from None
    try:
        after, changes = prepare_change(knowledge, request, root=DATA_ROOT)
        validate_contact_holders(after, date.today())
    except RevisionConflictError as error:
        raise HTTPException(409, str(error)) from None
    except ValidationError:
        raise HTTPException(422, "The proposed records have invalid types or references. Check their fields and linked identifiers.") from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    return {"revision": knowledge_revision(knowledge), "changes": changes}


def maintenance() -> KnowledgeMaintenance:
    return KnowledgeMaintenance(knowledge_path(DATA_ROOT), root=DATA_ROOT)


def maintenance_call(operation: Callable[[], dict]) -> dict:
    """Map safe service errors without exposing local paths or saved values."""
    try:
        return operation()
    except HistoryRecoveryError as error:
        raise HTTPException(503, str(error)) from None
    except HistoryEventNotFoundError as error:
        raise HTTPException(404, str(error)) from None
    except RevisionConflictError as error:
        raise HTTPException(409, str(error)) from None
    except MaintenancePermissionError as error:
        raise HTTPException(403, str(error)) from None
    except ValidationError:
        raise HTTPException(422, "The proposed records have invalid types or references. Check their fields and linked identifiers.") from None
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    except OSError:
        raise HTTPException(503, "Saving or reading history failed. Refresh before retrying; any interrupted save will be checked during recovery.") from None


@router.post("/knowledge/changes/preview")
def preview_change(request: KnowledgeChangeRequest, principal: Principal = Depends(editing_principal)) -> dict:
    return validate_preview(request)


@router.post("/knowledge/changes")
def save_change(request: KnowledgeChangeRequest, principal: Principal = Depends(editing_principal)) -> dict:
    return maintenance_call(lambda: maintenance().save(request, principal))


@router.get("/history/knowledge")
def knowledge_history(response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    return maintenance_call(lambda: maintenance().history_snapshot())


@router.post("/history/knowledge/{event_id}/restore/preview")
def preview_restore(event_id: str, request: RestorationRequest,
                    principal: Principal = Depends(editing_principal)) -> dict:
    return maintenance_call(lambda: maintenance().preview_restore(event_id, principal=principal,
                                                                   **request.model_dump()))


@router.post("/history/knowledge/{event_id}/restore")
def restore_change(event_id: str, request: RestorationRequest,
                   principal: Principal = Depends(editing_principal)) -> dict:
    return maintenance_call(lambda: maintenance().restore(event_id, principal=principal,
                                                           **request.model_dump()))


@router.post("/knowledge/employees/preview")
def preview_employee(request: EmployeeInput, principal: Principal = Depends(editing_principal)) -> dict:
    def operation():
        knowledge = maintenance().load()
        change = employee_change(knowledge, request, principal)
        return {**validate_preview(change), "request": change.model_dump(mode="json")}
    return maintenance_call(operation)


class DeletionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    collection: str
    identifier: str
    expected_revision: str
    reason: str


@router.post("/knowledge/records/delete/preview")
def preview_deletion(request: DeletionInput, principal: Principal = Depends(editing_principal)) -> dict:
    def operation():
        if not principal.permits("knowledge.delete"):
            raise MaintenancePermissionError("Record delete permission is required.")
        knowledge = maintenance().load()
        if request.collection not in {"people", "facts", "sources", "products", "employee_roles", "employee_assignments", "certifications"}:
            raise ValueError("Choose a supported record to delete.")
        change = KnowledgeChangeRequest(expected_revision=request.expected_revision, reason=request.reason,
            edits=deletion_edits(knowledge, request.collection, request.identifier), approved_for_reuse=True)
        return {**validate_preview(change), "request": change.model_dump(mode="json")}
    return maintenance_call(operation)


class HistoryDeletionInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_history_revision: str
    confirmed: bool = False


@router.post("/history/knowledge/{event_id}/delete")
def delete_history(event_id: str, request: HistoryDeletionInput, principal: Principal = Depends(editing_principal)) -> dict:
    return maintenance_call(lambda: maintenance().delete_history(event_id, request.expected_history_revision,
                                                                 request.confirmed, principal))


class ArchiveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entry_key: str
    expected_revision: str
    reason: str


@router.post("/knowledge/employees/archive/preview")
def preview_archive(request: ArchiveInput, principal: Principal = Depends(editing_principal)) -> dict:
    def preview():
        change = KnowledgeChangeRequest(expected_revision=request.expected_revision, reason=request.reason,
            edits=employee_archive_edits(load_knowledge_base(knowledge_path(DATA_ROOT)), request.entry_key, root=DATA_ROOT))
        response = validate_preview(change)
        return {**response, "request": change.model_dump(mode="json")}
    return maintenance_call(preview)
