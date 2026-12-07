"""ONLYOFFICE review routes, using the existing questionnaire session lifetime."""

import hmac
from pathlib import Path
from typing import Callable, Literal, TYPE_CHECKING
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from questionnaire.document_review import (
    create_editable_draft, export_document_review, validate_editor_file,
)
from web import onlyoffice

if TYPE_CHECKING:
    from web.app import ReviewSession


class SaveInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expect_changes: bool


class EditorOpening(BaseModel):
    """The review explanations the browser shows as comments in the draft (by field index).

    They are written only into the temporary draft and removed on export; they are
    never answers, so the browser cannot change what is filled in through them.
    """
    model_config = ConfigDict(extra="forbid")
    notes: dict[int, str] = Field(default_factory=dict, max_length=5000)


class DocumentApproval(BaseModel):
    model_config = ConfigDict(extra="forbid")
    saved_revision: str = Field(pattern=r"^[a-f0-9]{32}$")
    approved: Literal[True]


def _settings():
    try:
        settings = onlyoffice.load_editor_settings()
        if settings is None:
            raise ValueError("The document editor has not been set up yet.")
        return settings
    except (OSError, ValueError, KeyError, TypeError):
        raise HTTPException(503, "The document editor is unavailable. Start it and retry.") from None


def _editable(session):
    if session.exported:
        raise HTTPException(409, "This review has already been exported.")
    if session.editor is None:
        raise HTTPException(409, "Open the document editor first.")
    return session.editor


def make_editor_router(get_session: Callable[[str], "ReviewSession"]) -> APIRouter:
    router = APIRouter()

    @router.post("/api/reviews/{review_id}/editor")
    def open_editor(review_id: str, opening: EditorOpening | None = None):
        settings = _settings()
        try:
            onlyoffice.check_editor_ready(settings)
        except ValueError as error:
            raise HTTPException(503, str(error)) from None
        session = get_session(review_id)
        with session.lock:
            if session.exported:
                raise HTTPException(409, "This review has already been exported.")
            try:
                if session.editor is None:
                    known = {row.field_index for row in session.prepared.fields}
                    notes = {index: text for index, text in (opening.notes if opening else {}).items() if index in known}
                    session.editor = create_editable_draft(session.prepared, Path(session.directory.name), notes=notes)
            except ValueError as error:
                raise HTTPException(409, str(error)) from None
            draft = session.editor
            if draft.closed:
                draft.key = review_id + "-" + uuid4().hex
                draft.closed = False
            customization = {"autosave": True, "forcesave": True, "compactHeader": True,
                             "compactToolbar": True,
                             "features": {"featuresTips": False}}
            if draft.path.suffix == ".docx":
                customization["zoom"] = -2  # Fit page width in the document pane.
            config = {
                "documentType": "word" if draft.path.suffix == ".docx" else "cell",
                "height": "100%", "width": "100%", "type": "desktop",
                "document": {"fileType": draft.path.suffix[1:], "key": draft.key,
                    "title": session.filename,
                    "url": f"{settings.app_url}/api/reviews/{review_id}/editor/file?token={draft.file_token}",
                    "permissions": {"edit": True, "download": False, "print": False}},
                "editorConfig": {"mode": "edit", "lang": session.prepared.language,
                    "callbackUrl": f"{settings.app_url}/api/reviews/{review_id}/editor/callback",
                    "user": {"id": "local-reviewer", "name": "Limbua team"},
                    "customization": customization},
            }
            return {"script_url": settings.server_url + "/web-apps/apps/api/documents/api.js",
                    "config": {**config, "token": onlyoffice.sign_token(config, settings.secret)}}

    @router.get("/api/reviews/{review_id}/editor/file")
    def editor_file(review_id: str, token: str):
        session = get_session(review_id)
        draft = session.editor
        if draft is None or not hmac.compare_digest(token, draft.file_token):
            raise HTTPException(404, "Document not available.")
        return FileResponse(draft.path, headers={"Cache-Control": "no-store"})

    @router.post("/api/reviews/{review_id}/editor/callback")
    async def editor_callback(review_id: str, request: Request):
        settings = _settings()
        if int(request.headers.get("content-length", "0")) > 1024 * 1024:
            raise HTTPException(413, "Editor callback exceeds the limit.")
        try:
            body = await request.json()
            token = body.get("token") or request.headers.get("authorization", "").removeprefix("Bearer ")
            signed = onlyoffice.verify_token(token, settings.secret)
            payload = signed.get("payload", signed)
            if not isinstance(payload, dict):
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            raise HTTPException(403, "Invalid document-editor callback.") from None
        session = get_session(review_id)
        with session.lock:
            draft = session.editor
            if draft is None or payload.get("key") != draft.key:
                raise HTTPException(409, "The callback belongs to a different editor version.")
            if session.exported:
                return {"error": 0}
            status = payload.get("status")
            if status in {3, 7}:
                draft.save_error = "The editor could not save the document. Retry saving."
                draft.pending_save = None
            if status == 4:
                draft.closed = True
            if status not in {2, 6}:
                return {"error": 0}
            incoming = draft.path.with_name("editor-incoming-" + uuid4().hex + draft.path.suffix)
            try:
                onlyoffice.download_saved_file(settings, payload.get("url", ""), incoming)
                validate_editor_file(incoming)
                incoming.replace(draft.path)
                draft.received_save = True
                if status == 6 and draft.pending_save and payload.get("userdata") == draft.pending_save:
                    draft.seal(draft.pending_save)
                if status == 2:
                    draft.closed = True
            except (ValueError, OSError):
                draft.save_error = "The saved file could not be verified. Retry saving."
                draft.pending_save = None
                return {"error": 1}
            finally:
                incoming.unlink(missing_ok=True)
            return {"error": 0}

    @router.post("/api/reviews/{review_id}/editor/save")
    def save_editor(review_id: str, submitted: SaveInput):
        session = get_session(review_id)
        settings = _settings()
        with session.lock:
            draft = _editable(session)
            if draft.pending_save:
                raise HTTPException(409, "Saving is already in progress.")
            revision = uuid4().hex
            draft.pending_save = revision
            draft.save_error = None
            key = draft.key
        # Call without the session lock: the service can immediately call back.
        try:
            error = onlyoffice.force_save(settings, key, revision)
            with session.lock:
                if error == 4 and (not submitted.expect_changes or draft.received_save):
                    draft.seal(revision)  # No edits: the initial/current draft is exact.
                elif error != 0:
                    raise ValueError("The latest changes are not ready to save. Wait a moment and retry.")
        except ValueError as error:
            with session.lock:
                draft.pending_save = None
                draft.save_error = str(error)
            raise HTTPException(503, str(error)) from None
        return {"requested_revision": revision}

    @router.get("/api/reviews/{review_id}/editor/save-status")
    def save_status(review_id: str):
        session = get_session(review_id)
        with session.lock:
            draft = _editable(session)
            return {"pending": draft.pending_save is not None, "saved_revision": draft.saved_revision,
                    "error": draft.save_error}

    @router.post("/api/reviews/{review_id}/export-document")
    def approve_document(review_id: str, submitted: DocumentApproval):
        session = get_session(review_id)
        with session.lock:
            draft = _editable(session)
            if any(state.status == "missing" for state in session.attachments.values()):
                raise HTTPException(422, "Choose supporting files or skip the remaining requests.")
            if any(state.not_applicable for state in session.attachments.values()):
                raise HTTPException(422, "Use Skip for document-review attachment requests; their edited condition is not inferred.")
            from hashlib import sha256
            if any(not item.path.is_file() or sha256(item.path.read_bytes()).hexdigest() != item.digest
                   for state in session.attachments.values() for item in state.files):
                raise HTTPException(409, "A supporting file changed. Select it again.")
            try:
                export_document_review(session.prepared, draft, submitted.saved_revision)
            except (ValueError, FileExistsError) as error:
                raise HTTPException(409, str(error)) from None
            session.exported = True
        return {"review_id": review_id, "document_reviewed": True,
                "filled_count": None, "edited_count": None, "manual_review_count": None,
                "download_url": f"/api/reviews/{review_id}/download",
                "bundle_url": f"/api/reviews/{review_id}/bundle" if session.attachments else None,
                "attachments_supplied": sum(state.status == "supplied" for state in session.attachments.values()),
                "attachments_unresolved": sum(state.status == "unresolved" for state in session.attachments.values()),
                "attachments_not_applicable": 0}

    return router
