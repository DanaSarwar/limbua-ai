"""Thin local API for staged questionnaire review.

The browser receives display rows, never the trusted write plan. Sessions are
temporary and held in this process until the later durable-history milestone.
"""

from dataclasses import asdict, dataclass, field
import asyncio
from datetime import date
from hashlib import sha256
from pathlib import Path
import re
from tempfile import TemporaryDirectory, gettempdir
from threading import Lock
from time import monotonic
from unicodedata import normalize
from uuid import uuid4
from zipfile import BadZipFile, ZipFile, ZIP_DEFLATED

from docx.opc.exceptions import PackageNotFoundError
from fastapi import FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from knowledge.base import _unusable_source_ids, default_profile_id, load_knowledge_base
from knowledge.browser import knowledge_snapshot, source_file
from knowledge.locations import PROJECT_ROOT, data_root, knowledge_path
from knowledge.supporting_files import existing_file_matches
from knowledge.changes import knowledge_revision
from knowledge.employees import contact_choices
from web import APP_VERSION
from web.admin import router as admin_router
from web.document_editor import make_editor_router
from web.learning import make_learning_router
from web.onlyoffice import editor_configured
from web.preparation_progress import PreparationProgressStore
from models.answers import QuestionnaireError
from models.review import ProposalStatus, ReviewAction, ReviewApproval, ReviewDecision
from questionnaire.service import (
    PreparedQuestionnaire,
    current_questionnaire_request,
    export_reviewed_questionnaire,
    prepare_assisted_with_model,
    suggest_questionnaire_setup,
)
from questionnaire.document_review import EditableDraft
from questionnaire.model_client import create_model_client, model_api_key, model_settings


DATA_ROOT = data_root()          # the company data (knowledge/locations.py)
RUN_ROOT = Path(gettempdir()) / "limbua-ai" / "reviews"
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024
ATTACHMENT_SUFFIXES = {".pdf", ".docx", ".xlsx", ".png", ".jpg", ".jpeg"}
SESSION_SECONDS = 2 * 60 * 60


class PrepareOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    product_id: str | None = None
    respondent_id: str | None = None
    additional_product_ids: list[str] = Field(default_factory=list, max_length=8)
    signer_id: str | None = None


class ExportInput(BaseModel):
    # Only proposals are selectable in the browser. The server explicitly skips
    # preserved, inapplicable, and manual-only rows in the final approval.
    decisions: dict[int, ReviewAction]
    edited_values: dict[int, str] = Field(default_factory=dict)
    reviewer: str | None = None


class ExistingAttachmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(min_length=1)


@dataclass(frozen=True)
class SupportingFile:
    file_id: str
    filename: str
    path: Path
    digest: str
    source_id: str | None = None


@dataclass
class ReviewSession:
    prepared: PreparedQuestionnaire
    directory: TemporaryDirectory
    filename: str
    created_at: float = field(default_factory=monotonic)
    exported: bool = False
    attachments: dict[str, "AttachmentState"] = field(default_factory=dict)
    lock: Lock = field(default_factory=Lock, repr=False)
    editor: EditableDraft | None = field(default=None, repr=False)
    preparation_seconds: float | None = None
    learning_runs: int = 0      # model readings after export; the readings themselves are kept in data/learning/

    @property
    def output_path(self) -> Path:
        return self.prepared._plan.output_path


@dataclass
class AttachmentState:
    files: list[SupportingFile] = field(default_factory=list)
    unresolved: bool = False
    not_applicable: bool = False

    @property
    def status(self) -> str:
        return ("supplied" if self.files else "not_applicable" if self.not_applicable
                else "unresolved" if self.unresolved else "missing")

    def clear_files(self) -> None:
        for item in self.files:
            item.path.unlink(missing_ok=True)
        self.files.clear()


_sessions: dict[str, ReviewSession] = {}
_sessions_lock = Lock()
_preparation_progress = PreparationProgressStore()


def _cleanup_expired_sessions() -> None:
    """Remove abandoned working copies when the next review starts."""
    now = monotonic()
    with _sessions_lock:
        for review_id, session in list(_sessions.items()):
            if now - session.created_at > SESSION_SECONDS and session.lock.acquire(blocking=False):
                try:
                    session.directory.cleanup()
                    _sessions.pop(review_id)
                finally:
                    session.lock.release()


def _session(review_id: str) -> ReviewSession:
    with _sessions_lock:
        session = _sessions.get(review_id)
        if session is None:
            raise HTTPException(404, "Review not found. Start a new review.")
        if monotonic() - session.created_at > SESSION_SECONDS:
            _sessions.pop(review_id)
            session.directory.cleanup()
            raise HTTPException(410, "Review expired. Start a new review.")
        return session


def _source_json(source) -> dict:
    """Return reviewed provenance without publishing local filesystem paths."""
    return {
        "fact_id": source.fact_id,
        "source_id": source.source_id,
        "title": source.title,
        "evidence_locator": source.evidence_locator,
        "purpose": source.purpose,
        "valid_until": source.valid_until.isoformat() if source.valid_until else None,
        "review_due": source.review_due.isoformat() if source.review_due else None,
        "origin": source.origin,
    }


def _review_json(session: ReviewSession) -> dict:
    prepared = session.prepared
    return {
        "review_id": prepared.review_id,
        "filename": session.filename,
        "processing_mode": prepared.processing_mode,
        "preparation_seconds": session.preparation_seconds,
        "coverage_summary": prepared.coverage_summary,
        "excluded_locations": [asdict(location) for location in prepared.excluded_locations],
        "unresolved_questions": [asdict(question) for question in prepared.unresolved_questions],
        "model_request_counts": {**dict(prepared.model_request_counts),
                                 "total": sum(count for _, count in prepared.model_request_counts)}
                                if prepared.model_request_counts else None,
        "image_pages_submitted": prepared.image_pages_submitted,
        "model_request_statistics": [asdict(item) for item in prepared.model_request_statistics],
        "diagnostics": [asdict(issue) for issue in prepared.diagnostics],
        "profile_id": prepared.profile_id,
        "signer_id": prepared.signer_id,
        "as_of": prepared.as_of.isoformat(),
        "completion_date": prepared.completion_date.isoformat(),
        "context_roles": [
            {"role": role, "kind": kind, "id": identifier}
            for role, kind, identifier in prepared.context_roles
        ],
        "contact_selections": dict(prepared.contact_selections),
        "contacts": [{"role": role, "name": name, "email": email, "phone": phone}
                     for role, name, email, phone in prepared.contacts],
        "fields": [
            {
                "field_index": row.field_index,
                "label": row.label,
                "context_labels": list(row.context_labels),
                "answer_type": row.answer_type.value,
                "location": row.location,
                "status": row.status.value,
                "proposed_value": row.proposed_value,
                "selected_options": list(row.selected_options),
                'requirements':[asdict(item) for item in row.requirements],
                "sources": [_source_json(source) for source in row.sources],
                "reason": row.reason,
                "editable": row.editable,
                "review_suggestion": {
                    "label": row.review_suggestion.label,
                    "value": row.review_suggestion.value,
                    "fact_ids": list(row.review_suggestion.fact_ids),
                    "sources": [_source_json(source) for source in row.review_suggestion.sources],
                } if row.review_suggestion else None,
            }
            for row in prepared.fields
        ],
        "attachments": [
            {
                "task_id": task.task_id,
                "instruction": task.instruction,
                "location": task.location,
                "field_index": task.field_index,
                "context": task.context,
                "conditional": task.conditional,
                "status": session.attachments[task.task_id].status,
                "filename": next((item.filename for item in session.attachments[task.task_id].files), None),
                "files": [{"file_id": item.file_id, "filename": item.filename,
                           "source_id": item.source_id}
                          for item in session.attachments[task.task_id].files],
            }
            for task in prepared.attachments
        ],
        "exported": session.exported,
    }


app = FastAPI(title="Limbua AI local review API", version=APP_VERSION)
app.include_router(admin_router)
app.include_router(make_editor_router(_session))
# The model connection helper is defined further below; look it up when a request arrives.
app.include_router(make_learning_router(_session, lambda request: _request_model_connection(request)))
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:5173", "http://localhost:5173"],
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "X-Limbua-Editor", "X-Limbua-Preparation-ID"],
    expose_headers=["X-Limbua-Preparation-Error"],
)


@app.get("/api/health")
def health() -> dict:
    try:
        configuration = model_settings()
        connection = {"model_name": configuration.model, "model_endpoint": configuration.base_url,
                      "model_request_style": configuration.request_style,
                      "model_key_required": configuration.requires_api_key,
                      "model_key_configured": bool(model_api_key(configuration)), "model_configuration_error": None}
    except ValueError as error:
        connection = {"model_key_configured": False, "model_configuration_error": str(error)}
    return {
        "status": "ready",
        "version": APP_VERSION,
        "review_editing": True,
        "reviewer_name_optional": True,
        "knowledge_browser": True,
        "knowledge_saving": True,
        "knowledge_history": True,
        **connection,
        "document_editor": editor_configured(),
        "assisted_processing": True,
        "assisted_workflow": "three_step_document_agent",
        "assisted_max_model_requests": 3,
        "assisted_streaming": True,
        "assisted_compact_responses": True,
        "assisted_meaning_stage": "propose_correct_verify",
        "preparation_progress": True,
    }


@app.get("/api/models")
async def available_models(response: Response, http_request: Request) -> dict:
    """Read the selected endpoint's catalogue; send no document or Knowledge."""
    response.headers["Cache-Control"] = "no-store"
    configuration, key = _request_model_connection(http_request)
    try:
        from openai import APIError
    except ImportError:
        raise HTTPException(503, "The AI client is not installed. Install requirements.txt.") from None
    try:
        async with create_model_client(key, configuration) as client:
            catalogue = await client.with_options(timeout=15, max_retries=0).models.list(extra_headers=configuration.request_headers())
    except APIError as error:
        status = getattr(error, "status_code", None)
        detail = f" (status {status})" if isinstance(status, int) else ""
        raise HTTPException(503, f"The configured AI endpoint could not supply its model catalogue{detail}.") from None
    identifiers = sorted({item.id for item in catalogue.data if isinstance(item.id, str)
                          and 0 < len(item.id) <= 200 and all(ord(character) >= 32 for character in item.id)})
    return {"selected_model": configuration.model, "models": identifiers}


def _browser_knowledge():
    try:
        return load_knowledge_base(knowledge_path(DATA_ROOT))
    except (ValueError, OSError):
        raise HTTPException(503, "Knowledge could not be loaded. Check the local knowledge file and retry.") from None


@app.get("/api/knowledge")
def browse_knowledge(response: Response) -> dict:
    response.headers["Cache-Control"] = "no-store"
    knowledge = _browser_knowledge()
    return {**knowledge_snapshot(knowledge, root=DATA_ROOT), "revision": knowledge_revision(knowledge)}


@app.get("/api/knowledge/sources/{source_id}/file")
def view_knowledge_source(source_id: str) -> FileResponse:
    knowledge = _browser_knowledge()
    path = source_file(knowledge, source_id, DATA_ROOT)
    if path is None:
        raise HTTPException(404, "This evidence file is not available in the local workspace.")
    return FileResponse(path, filename=path.name,
                        content_disposition_type="inline" if path.suffix.lower() == ".pdf" else "attachment",
                        headers={"Cache-Control": "no-store"})


@app.get("/api/catalog")
def catalog() -> dict:
    knowledge = _browser_knowledge()

    def choices(items) -> list[dict]:
        return [{"id": identifier, "label": item.name} for identifier, item in items.items()]

    default = knowledge.profiles[default_profile_id(knowledge)]
    return {
        # The setup used when the employee chooses nothing; Knowledge names it (contract 2.2).
        "default_profile": default_profile_id(knowledge),
        "default_respondent": default.roles["respondent"].id if "respondent" in default.roles else None,
        "profiles": [
            {
                "id": identifier,
                "label": profile.label,
                "description": profile.description,
                "roles": {role: reference.id for role, reference in profile.roles.items()},
            }
            for identifier, profile in knowledge.profiles.items()
        ],
        "entities": choices(knowledge.catalog.entities),
        "sites": choices(knowledge.catalog.sites),
        "products": choices(knowledge.catalog.products),
        "customers": choices(knowledge.catalog.customers),
        "markets": choices(knowledge.catalog.markets),
        "signers": choices({
            identifier: person for identifier, person in knowledge.catalog.people.items()
            if person.active
        }),
        "employee_roles": choices(knowledge.catalog.employee_roles),
    }


@app.get("/api/contacts")
def contacts(as_of: date | None = None) -> JSONResponse:
    knowledge = _browser_knowledge()
    return JSONResponse({"as_of": (as_of or date.today()).isoformat(), "revision": knowledge_revision(knowledge),
                         "responsibilities": contact_choices(knowledge, as_of or date.today())},
                        headers={"Cache-Control": "no-store"})


def _request_model_connection(http_request):
    """The one model connection of this server (``.env``) and its key; never persist or echo keys.

    The browser cannot choose another endpoint or send a key: the key comes only
    from the server's environment (set in the terminal or asked for at start).
    """
    try:
        configuration = model_settings()
    except ValueError as error:
        raise HTTPException(503, str(error), headers={"X-Limbua-Preparation-Error": "aiKeyMissing"}) from None
    key = model_api_key(configuration)
    if configuration.requires_api_key and not key:
        raise HTTPException(503, "An API key is required for the configured model. Set it in the terminal "
                                 "and start Limbua AI again.",
                            headers={"X-Limbua-Preparation-Error": "aiKeyMissing"})
    return configuration, key


async def _prepare_connected_assisted(request, http_request, *, on_progress=None):
    """Stop model preparation when its browser request is canceled/disconnected."""
    _configuration, key = _request_model_connection(http_request)   # the service reads the same settings
    options = {"on_progress": on_progress} if on_progress is not None else {}
    stopping = asyncio.Event()
    async def disconnected():
        while not stopping.is_set():
            if await http_request.is_disconnected():
                return True
            try:
                await asyncio.wait_for(stopping.wait(), timeout=0.25)
            except TimeoutError:
                pass
    preparation = asyncio.create_task(prepare_assisted_with_model(
        request, api_key=key, **options))
    connection = asyncio.create_task(disconnected())
    try:
        done, _ = await asyncio.wait({preparation, connection}, return_when=asyncio.FIRST_COMPLETED)
        if connection in done:
            raise HTTPException(499, "Preparation was canceled; no review or output was created.")
        return await preparation
    finally:
        stopping.set()
        for task in (preparation, connection):
            if not task.done():
                task.cancel()
        await asyncio.gather(preparation, connection, return_exceptions=True)


@app.post("/api/setup-suggestion")
async def setup_suggestion(http_request: Request, file: UploadFile = File(...)) -> JSONResponse:
    """Suggest the responding company and products from the uploaded form; the employee confirms."""
    filename = (file.filename or "").replace("\\", "/").split("/")[-1]
    suffix = Path(filename).suffix.lower()
    if suffix not in {".docx", ".xlsx"}:
        raise HTTPException(415, "Choose a DOCX or XLSX questionnaire.")
    configuration, key = _request_model_connection(http_request)
    RUN_ROOT.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="setup-", dir=RUN_ROOT) as directory:
        path = Path(directory) / f"input{suffix}"
        size = 0
        with path.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "File exceeds the 50 MB upload limit.")
                target.write(chunk)
        try:
            with ZipFile(path) as package:
                required = "word/document.xml" if suffix == ".docx" else "xl/workbook.xml"
                if required not in package.namelist():
                    raise ValueError("The file is not a supported Office document.")
            suggestion = await suggest_questionnaire_setup(path, api_key=key, model_configuration=configuration)
        except (ValueError, BadZipFile):
            raise HTTPException(422, "The file could not be read as a questionnaire.") from None
        except (QuestionnaireError, TimeoutError, OSError):
            # No suggestion is not an error for the employee: the setup stays as chosen.
            raise HTTPException(503, "The AI service could not suggest a setup.") from None
    knowledge = _browser_knowledge()
    respondent = (knowledge.catalog.entities.get(suggestion.respondent_id)
                  if suggestion.respondent_id else None)
    return JSONResponse({
        "respondent": ({"id": suggestion.respondent_id, "label": respondent.name, "quote": suggestion.respondent_quote}
                       if respondent else None),
        "products": [{"id": identifier, "label": knowledge.catalog.products[identifier].name, "quote": quote}
                     for identifier, quote in suggestion.products if identifier in knowledge.catalog.products],
        "issues": list(suggestion.issues),
    }, headers={"Cache-Control": "no-store"})


@app.get("/api/preparations/{preparation_id}")
def get_preparation_progress(preparation_id: str) -> JSONResponse:
    progress = _preparation_progress.snapshot(preparation_id)
    if progress is None:
        raise HTTPException(404, "Preparation status is unavailable or expired.")
    return JSONResponse(progress, headers={"Cache-Control": "no-store"})


@app.post("/api/reviews", status_code=201)
async def create_review(http_request: Request, file: UploadFile = File(...), options: str = Form(...)) -> dict:
    started_at = monotonic()
    try:
        selected = PrepareOptions.model_validate_json(options)
    except ValidationError as error:
        raise HTTPException(422, "Invalid questionnaire options. Reload the page and choose a responding company, an optional product and an optional signer.") from error
    filename = (file.filename or "").replace("\\", "/").split("/")[-1]
    suffix = Path(filename).suffix.lower()
    if suffix not in {".docx", ".xlsx"}:
        raise HTTPException(415, "Choose a DOCX or XLSX questionnaire.")
    progress_id = http_request.headers.get("X-Limbua-Preparation-ID")
    on_progress = None
    if progress_id is not None:
        try:
            on_progress = _preparation_progress.start(progress_id)
        except FileExistsError as error:
            raise HTTPException(409, str(error)) from error
        except ValueError as error:
            raise HTTPException(422, "Invalid preparation ID.") from error
        except RuntimeError as error:
            raise HTTPException(503, str(error)) from error
    state = "failed"
    try:
        review = await _create_review(http_request, file, selected, filename, suffix, on_progress, started_at)
        state = "complete"
        return review
    except asyncio.CancelledError:
        state = "canceled"
        raise
    except HTTPException as error:
        if error.status_code == 499:
            state = "canceled"
        raise
    finally:
        if progress_id is not None:
            _preparation_progress.finish(progress_id, state)


def _check_preparation_result(prepared: PreparedQuestionnaire) -> None:
    """Keep a failed AI attempt out of the successful, empty-review route.

    Valid partial results remain reviewable. Error messages contain only fixed
    public wording, never provider exceptions, response bodies or company data.
    """
    if prepared.fields:
        return
    reasons = {issue.reason for issue in prepared.diagnostics}
    if reasons & {"single_request_document_exceeds_limit", "single_request_context_exceeds_limit",
                   "request_exceeds_budget"}:
        status, key = 422, "aiCapacityExceeded"
        message = "The questionnaire exceeds the AI connection's processing capacity. No usable analysis is available. Your original file is unchanged."
    elif reasons & {"discovery_deadline_exhausted", "model_went_quiet"}:
        status, key = 503, "aiTimedOut"
        message = "AI analysis timed out. No question-recognition result is available. Your original file is unchanged. You can prepare it again later."
    elif "discovery_request_failed" in reasons or any(re.fullmatch(r"model_http_[1-5]\d\d", reason) for reason in reasons):
        status, key = 503, "aiUnavailable"
        message = "The AI service could not complete the request. Questionnaire analysis failed; no question-recognition result is available. Your original file is unchanged. Try preparing again when the AI service is available."
    elif reasons & {"model_refused_discovery", "incomplete_model_response", "invalid_interpretation_response",
                    "empty_model_response", "invalid_model_envelope", "model_response_exceeds_limit"}:
        status, key = 503, "aiInvalidResponse"
        message = "The AI service returned no usable analysis. No question-recognition result is available. Your original file is unchanged. You can prepare it again later."
    else:
        return
    raise HTTPException(status, message, headers={"X-Limbua-Preparation-Error": key})


async def _create_review(http_request, file, selected, filename, suffix, on_progress, started_at) -> dict:
    """The upload request owns the working directory and its preparation."""
    _cleanup_expired_sessions()
    RUN_ROOT.mkdir(parents=True, exist_ok=True)
    directory = TemporaryDirectory(prefix="review-", dir=RUN_ROOT)
    input_path = Path(directory.name) / f"input{suffix}"
    output_path = Path(directory.name) / f"reviewed{suffix}"
    try:
        size = 0
        with input_path.open("wb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_UPLOAD_BYTES:
                    raise HTTPException(413, "File exceeds the 50 MB upload limit.")
                target.write(chunk)
        # Both supported Office formats are ZIP packages. Reject a wrong file
        # before starting the model client, including when no API key is set.
        with ZipFile(input_path) as package:
            required_part = "word/document.xml" if suffix == ".docx" else "xl/workbook.xml"
            if required_part not in package.namelist():
                raise ValueError("The file is not a supported Office document.")
        request = current_questionnaire_request(input_path, output_path,
            product_id=selected.product_id, respondent_id=selected.respondent_id,
            signer_id=selected.signer_id, additional_product_ids=selected.additional_product_ids)
        prepared = await _prepare_connected_assisted(request, http_request, on_progress=on_progress)
        _check_preparation_result(prepared)
    except asyncio.CancelledError:
        directory.cleanup()
        raise
    except HTTPException:
        directory.cleanup()
        raise
    except QuestionnaireError as error:
        directory.cleanup()
        raise HTTPException(503, str(error)) from error
    except (ValueError, BadZipFile, PackageNotFoundError) as error:
        directory.cleanup()
        raise HTTPException(422, f"Could not read the questionnaire: {error}") from error
    except Exception:
        directory.cleanup()
        raise
    session = ReviewSession(prepared, directory, filename, preparation_seconds=monotonic() - started_at)
    session.attachments = {task.task_id: AttachmentState() for task in prepared.attachments}
    with _sessions_lock:
        _sessions[prepared.review_id] = session
    return _review_json(session)


@app.get("/api/reviews/{review_id}")
def get_review(review_id: str) -> dict:
    return _review_json(_session(review_id))


def _attachment_state(session: ReviewSession, task_id: str) -> AttachmentState:
    state = session.attachments.get(task_id)
    if state is None:
        raise HTTPException(404, "Attachment request not found in this review.")
    return state


def _check_attachment_editable(session: ReviewSession) -> None:
    if session.exported:
        raise HTTPException(409, "This review is exported. Start a new review to change attachments.")


def _existing_file_options(session: ReviewSession, task_id: str) -> list[dict]:
    """Offer files for explicit human selection, never infer applicable coverage."""
    _attachment_state(session, task_id)
    task = next(task for task in session.prepared.attachments if task.task_id == task_id)
    row = next((row for row in session.prepared.fields if row.field_index == task.field_index), None)
    text = " ".join([task.instruction, task.context or "", row.label if row else ""])
    knowledge = _browser_knowledge()
    product_id = next((identifier for role, kind, identifier in session.prepared.context_roles
                       if role == "product" and kind == "product"), None)
    matches = existing_file_matches(knowledge, text, product_id)
    unavailable = _unusable_source_ids(knowledge, session.prepared.as_of)
    options = []
    for source_id, matches_request in matches.items():
        source = knowledge.sources[source_id]
        path = source_file(knowledge, source_id, DATA_ROOT)
        if path is None or path.suffix.lower() != ".pdf":
            continue
        problem = None
        if source.issued_on and source.issued_on > session.prepared.as_of:
            problem = "future"
        elif source.valid_until and source.valid_until < session.prepared.as_of:
            problem = "expired"
        elif source_id in unavailable:
            problem = "superseded"
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_ATTACHMENT_BYTES + 1)
            if len(data) > MAX_ATTACHMENT_BYTES or not data.startswith(b"%PDF-"):
                problem = "file_unavailable"
            elif source.file_hash_sha256 and sha256(data).hexdigest() != source.file_hash_sha256.lower():
                problem = "file_changed"
        except OSError:
            problem = "file_unavailable"
        options.append({
            "source_id": source_id, "title": source.title, "filename": path.name,
            "valid_until": source.valid_until.isoformat() if source.valid_until else None,
            "notes": source.notes, "source_url": f"/api/knowledge/sources/{source_id}/file",
            "matches_request": matches_request, "available": problem is None,
            "problem": problem,
        })
    return sorted(options, key=lambda item: (not item["matches_request"], not item["available"], item["title"]))


@app.get("/api/reviews/{review_id}/attachments/{task_id}/existing")
def existing_attachments(review_id: str, task_id: str, response: Response) -> list[dict]:
    response.headers["Cache-Control"] = "no-store"
    return _existing_file_options(_session(review_id), task_id)


@app.post("/api/reviews/{review_id}/attachments/{task_id}/existing")
def add_existing_attachment(review_id: str, task_id: str, submitted: ExistingAttachmentInput) -> dict:
    session = _session(review_id)
    with session.lock:
        state = _attachment_state(session, task_id)
        _check_attachment_editable(session)
        option = next((item for item in _existing_file_options(session, task_id)
                       if item["source_id"] == submitted.source_id), None)
        if option is None or not option["available"]:
            raise HTTPException(409, "This saved file is unavailable or not current. Upload a replacement or skip the request.")
        if any(item.source_id == submitted.source_id for item in state.files):
            return _review_json(session)
        # Copy checked bytes into this review. Later edits to the library cannot
        # silently change the file that the reviewer selected for their ZIP.
        knowledge = _browser_knowledge()
        source = knowledge.sources.get(submitted.source_id)
        path = source_file(knowledge, submitted.source_id, DATA_ROOT)
        if source is None or path is None:
            raise HTTPException(409, "This saved file changed. Refresh the saved-file list.")
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_ATTACHMENT_BYTES + 1)
        except OSError:
            raise HTTPException(409, "This saved file changed. Refresh the saved-file list.") from None
        digest = sha256(data).hexdigest()
        if (len(data) > MAX_ATTACHMENT_BYTES or not data.startswith(b"%PDF-")
                or (source.file_hash_sha256 and digest != source.file_hash_sha256.lower())):
            raise HTTPException(409, "This saved file changed. Refresh the saved-file list.")
        identifier = uuid4().hex
        target = Path(session.directory.name) / f"{identifier}.pdf"
        target.write_bytes(data)
        state.files.append(SupportingFile(identifier, path.name, target, digest, submitted.source_id))
        state.unresolved = state.not_applicable = False
    return _review_json(session)


@app.post("/api/reviews/{review_id}/attachments/{task_id}/files/{file_id}/remove")
def remove_attachment_file(review_id: str, task_id: str, file_id: str) -> dict:
    session = _session(review_id)
    with session.lock:
        state = _attachment_state(session, task_id)
        _check_attachment_editable(session)
        item = next((item for item in state.files if item.file_id == file_id), None)
        if item is None:
            raise HTTPException(404, "Supporting file not found in this request.")
        item.path.unlink(missing_ok=True)
        state.files.remove(item)
        state.unresolved = state.not_applicable = False
    return _review_json(session)


@app.post("/api/reviews/{review_id}/attachments/{task_id}/file")
def supply_attachment(review_id: str, task_id: str, file: UploadFile = File(...)) -> dict:
    session = _session(review_id)
    filename = (file.filename or "").replace("\\", "/").split("/")[-1]
    suffix = Path(filename).suffix.lower()
    if any(ord(character) < 32 for character in filename):
        raise HTTPException(422, "Supporting filename contains invalid characters.")
    if not filename or suffix not in ATTACHMENT_SUFFIXES:
        raise HTTPException(415, "Choose a PDF, DOCX, XLSX, PNG, or JPEG supporting file.")
    with session.lock:
        state = _attachment_state(session, task_id)
        _check_attachment_editable(session)
        identifier = uuid4().hex
        target = Path(session.directory.name) / f"{identifier}{suffix}"
        staged = Path(session.directory.name) / f"{task_id}.upload"
        try:
            size = 0
            with staged.open("wb") as output:
                while chunk := file.file.read(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_ATTACHMENT_BYTES:
                        raise HTTPException(413, "Supporting file exceeds the 20 MB limit.")
                    output.write(chunk)
            if not size:
                raise HTTPException(422, "Supporting file is empty.")
            with staged.open("rb") as uploaded:
                header = uploaded.read(8)
            valid = (
                header.startswith(b"%PDF-") if suffix == ".pdf" else
                header.startswith(b"PK\x03\x04") if suffix in {".docx", ".xlsx"} else
                header.startswith(b"\x89PNG\r\n\x1a\n") if suffix == ".png" else
                header.startswith(b"\xff\xd8\xff")
            )
            if valid and suffix in {".docx", ".xlsx"}:
                try:
                    with ZipFile(staged) as package:
                        required = "word/document.xml" if suffix == ".docx" else "xl/workbook.xml"
                        valid = "[Content_Types].xml" in package.namelist() and required in package.namelist()
                except BadZipFile:
                    valid = False
            if not valid:
                raise HTTPException(422, "Supporting file does not match its file type.")
            staged.replace(target)
            for old in list(state.files):
                if old.filename == filename:
                    old.path.unlink(missing_ok=True)
                    state.files.remove(old)
            state.files.append(SupportingFile(identifier, filename, target, sha256(target.read_bytes()).hexdigest()))
            state.unresolved = False
            state.not_applicable = False
        finally:
            staged.unlink(missing_ok=True)
    return _review_json(session)


@app.post("/api/reviews/{review_id}/attachments/{task_id}/unresolved")
def leave_attachment_unresolved(review_id: str, task_id: str) -> dict:
    session = _session(review_id)
    with session.lock:
        state = _attachment_state(session, task_id)
        _check_attachment_editable(session)
        state.clear_files()
        state.unresolved = True
        state.not_applicable = False
    return _review_json(session)


@app.post("/api/reviews/{review_id}/attachments/skip-remaining")
def skip_remaining_attachments(review_id: str) -> dict:
    """Explicitly skip only missing requests; keep supplied files untouched."""
    session = _session(review_id)
    with session.lock:
        _check_attachment_editable(session)
        for state in session.attachments.values():
            if state.status == "missing":
                state.unresolved = True
    return _review_json(session)


@app.post("/api/reviews/{review_id}/attachments/{task_id}/not-applicable")
def mark_attachment_not_applicable(review_id: str, task_id: str) -> dict:
    session = _session(review_id)
    with session.lock:
        state = _attachment_state(session, task_id)
        task = next(task for task in session.prepared.attachments if task.task_id == task_id)
        if not task.conditional or task.field_index is None:
            raise HTTPException(422, "Only a linked if-yes file request can be marked not applicable.")
        _check_attachment_editable(session)
        state.clear_files()
        state.unresolved = False
        state.not_applicable = True
    return _review_json(session)


@app.post("/api/reviews/{review_id}/export")
def export_review(review_id: str, submitted: ExportInput) -> dict:
    session = _session(review_id)
    with session.lock:
        if session.exported:
            raise HTTPException(409, "Already exported. Download the existing result.")
        if any(state.status == "missing" for state in session.attachments.values()):
            raise HTTPException(422, "Resolve every attachment request: supply a file or mark it unresolved.")
        for state in session.attachments.values():
            for item in state.files:
                if not item.path.is_file() or sha256(item.path.read_bytes()).hexdigest() != item.digest:
                    raise HTTPException(409, "A selected supporting file changed. Select it again before export.")
        rows_by_index = {row.field_index: row for row in session.prepared.fields}
        for task in session.prepared.attachments:
            if session.attachments[task.task_id].status != "not_applicable":
                continue
            row = rows_by_index[task.field_index]
            action = submitted.decisions.get(task.field_index)
            answer = (submitted.edited_values.get(task.field_index, "") if action == ReviewAction.EDIT
                      else (row.selected_options[0] if row.selected_options else row.proposed_value or "")
                      if action == ReviewAction.ACCEPT else "")
            if answer.strip().casefold() not in {"no", "nein"}:
                raise HTTPException(422, "An if-yes attachment is not applicable only when its linked answer is No.")
        proposed = {
            row.field_index for row in session.prepared.fields
            if row.status == ProposalStatus.PROPOSED
        }
        optional_manual_edits = {
            row.field_index for row in session.prepared.fields
            if row.status == ProposalStatus.MANUAL_REVIEW and row.editable
        }
        decision_indexes = set(submitted.decisions)
        if not proposed <= decision_indexes or not decision_indexes <= proposed | optional_manual_edits:
            raise HTTPException(422, "Decide every proposed answer before export.")
        if any(submitted.decisions[index] != ReviewAction.EDIT
               for index in decision_indexes - proposed):
            raise HTTPException(422, "Manual-only choices can only be edited or left blank.")
        if set(submitted.edited_values) != {
            index for index, action in submitted.decisions.items() if action == ReviewAction.EDIT
        }:
            raise HTTPException(422, "Provide text for every edited answer, and only edited answers.")
        approval = ReviewApproval(
            review_id=review_id,
            reviewer=submitted.reviewer,
            decisions=tuple(ReviewDecision(
                row.field_index,
                submitted.decisions.get(row.field_index, ReviewAction.SKIP),
                submitted.edited_values.get(row.field_index),
            ) for row in session.prepared.fields),
        )
        try:
            result = export_reviewed_questionnaire(session.prepared, approval)
        except (ValueError, FileExistsError) as error:
            raise HTTPException(409, str(error)) from error
        session.exported = True
    return {
        "review_id": review_id,
        "reviewer": result.reviewer,
        "filled_count": result.filled_count,
        "edited_count": len(submitted.edited_values),
        "manual_review_count": len(result.manual_review),
        "download_url": f"/api/reviews/{review_id}/download",
        "bundle_url": f"/api/reviews/{review_id}/bundle" if session.attachments else None,
        "attachments_supplied": sum(state.status == "supplied" for state in session.attachments.values()),
        "attachments_unresolved": sum(state.status == "unresolved" for state in session.attachments.values()),
        "attachments_not_applicable": sum(state.status == "not_applicable" for state in session.attachments.values()),
    }


@app.get("/api/reviews/{review_id}/download")
def download_review(review_id: str) -> FileResponse:
    session = _session(review_id)
    if not session.exported or not session.output_path.is_file():
        raise HTTPException(404, "Export this review before downloading.")
    name = f"{Path(session.filename).stem}_reviewed{session.output_path.suffix}"
    return FileResponse(session.output_path, filename=name)


@app.get("/api/reviews/{review_id}/bundle")
def download_bundle(review_id: str) -> FileResponse:
    session = _session(review_id)
    if not session.exported or not session.output_path.is_file() or not session.attachments:
        raise HTTPException(404, "Export this review before downloading supporting files.")
    bundle = Path(session.directory.name) / "review_bundle.zip"
    with session.lock:
        if not bundle.exists():
            with ZipFile(bundle, "w", ZIP_DEFLATED) as archive:
                document_name = f"{Path(session.filename).stem}_reviewed{session.output_path.suffix}"
                archive.write(session.output_path, document_name)
                used_names = {normalize("NFC", document_name).casefold()}
                included = set()
                for state in session.attachments.values():
                    for item in state.files:
                        # A certificate requested twice needs only one ZIP copy.
                        filename = Path(item.filename.replace("\\", "/")).name
                        key = (item.digest, filename)
                        if key in included:
                            continue
                        name = filename
                        number = 2
                        # Keep original names when possible. Avoid overwrites on
                        # case-insensitive filesystems and the questionnaire itself.
                        while normalize("NFC", name).casefold() in used_names:
                            name = f"{Path(filename).stem} ({number}){Path(filename).suffix}"
                            number += 1
                        archive.write(item.path, name)
                        used_names.add(normalize("NFC", name).casefold())
                        included.add(key)
    return FileResponse(bundle, filename=f"{Path(session.filename).stem}_review_bundle.zip")


# After `npm run build`, the same local server can serve the compiled interface.
DIST = PROJECT_ROOT / "frontend" / "dist"


@app.get("/", include_in_schema=False)
@app.get("/index.html", include_in_schema=False)
def frontend_index() -> FileResponse:
    """Always load the current build rather than a cached setup screen."""
    index = DIST / "index.html"
    if not index.is_file():
        raise HTTPException(503, "The interface is not built. Run npm run build inside frontend, then restart the app.",
                            headers={"Cache-Control": "no-store"})
    return FileResponse(index, media_type="text/html", headers={"Cache-Control": "no-store"})


if DIST.is_dir():
    app.mount("/", StaticFiles(directory=DIST, html=True), name="frontend")
