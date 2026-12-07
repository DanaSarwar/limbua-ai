"""Run-scoped editable drafts and approval of the exact saved office file.

Preparation stays read-only. Opening the editor creates a separate temporary
suggestion draft; approving it publishes a saved snapshot without rematching.
Employee document edits never become knowledge or inherit fact provenance.
"""

from dataclasses import dataclass, field
from hashlib import sha256
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import BadZipFile, ZipFile

from filling.review_markup import ReviewMarkup, clean_review_markup, mark_review_draft
from models.knowledge import KnowledgeBase
from models.processing import FieldStatus
from models.review import ProposalStatus
from questionnaire.service import (
    PreparedQuestionnaire, _write_prepared_document, validate_prepared_questionnaire,
)


MAX_EDITOR_FILE_BYTES = 50 * 1024 * 1024


@dataclass
class EditableDraft:
    path: Path = field(repr=False)
    markup: ReviewMarkup = field(repr=False)
    key: str
    file_token: str = field(default_factory=lambda: secrets.token_urlsafe(32), repr=False)
    pending_save: str | None = None
    snapshot_path: Path | None = field(default=None, repr=False)
    saved_revision: str | None = None
    saved_digest: str | None = None
    save_error: str | None = None
    closed: bool = False
    received_save: bool = False

    def seal(self, revision: str) -> None:
        """Keep an immutable approval snapshot separate from later autosaves."""
        snapshot = self.path.with_name("editor-snapshot" + self.path.suffix)
        temporary = snapshot.with_suffix(snapshot.suffix + ".tmp")
        data = self.path.read_bytes()
        temporary.write_bytes(data)
        temporary.replace(snapshot)
        self.snapshot_path = snapshot
        self.saved_digest = sha256(data).hexdigest()
        self.saved_revision = revision
        self.pending_save = None
        self.save_error = None


def write_engine_draft(prepared: PreparedQuestionnaire, path: Path) -> None:
    """Write every engine proposal into a copy of the form, approving nothing.

    The editor starts from this draft, and learning compares the exported file
    with it to find what the employee changed.
    """
    proposed = {row.field_index for row in prepared.fields if row.status == ProposalStatus.PROPOSED}
    result = _write_prepared_document(
        prepared._plan, output_path=path, accepted_fields=proposed, reuse_extraction=False,
    )
    written = {item.field_index for item in result.fields if item.status == FieldStatus.FILLED}
    if written != proposed:
        path.unlink(missing_ok=True)
        raise ValueError("Some suggestions could not be placed in the draft. Prepare the questionnaire again; if it repeats, report this form.")


def create_editable_draft(
        prepared: PreparedQuestionnaire, directory: Path, *,
        knowledge: KnowledgeBase | None = None, notes: dict[int, str] | None = None,
) -> EditableDraft:
    """Reuse native writers for suggestions, without approving/exporting them.

    `notes` are the review explanations (by field index) shown as comments in
    the draft; export removes them again.
    """
    validate_prepared_questionnaire(prepared, knowledge)
    plain = directory / ("editor-suggestions" + prepared._plan.suffix)
    marked = directory / ("editor-working" + prepared._plan.suffix)
    write_engine_draft(prepared, plain)
    try:
        markup = mark_review_draft(plain, marked, prepared, notes)
        validate_prepared_questionnaire(prepared, knowledge)
    except Exception:
        marked.unlink(missing_ok=True)
        raise
    finally:
        plain.unlink(missing_ok=True)
    return EditableDraft(marked, markup, prepared.review_id + "-" + uuid4().hex)


def validate_editor_file(path: Path) -> None:
    """Accept a bounded native DOCX/XLSX package, never a renamed arbitrary file."""
    if not 0 < path.stat().st_size <= MAX_EDITOR_FILE_BYTES:
        raise ValueError("The saved document is empty or exceeds the 50 MB limit.")
    main = "word/document.xml" if path.suffix == ".docx" else "xl/workbook.xml"
    try:
        with ZipFile(path) as package:
            members = package.infolist()
            names = [member.filename for member in members]
            if (len(members) > 10000 or len(set(names)) != len(names)
                    or sum(member.file_size for member in members) > 250 * 1024 * 1024
                    or main not in names or "[Content_Types].xml" not in names
                    or any("vbaproject" in name.casefold() for name in names)):
                raise ValueError("The saved file is not a supported native questionnaire.")
            if package.testzip() is not None:
                raise ValueError("The saved document package is damaged.")
    except BadZipFile:
        raise ValueError("The editor did not return a valid office document.") from None


def export_document_review(
        prepared: PreparedQuestionnaire, draft: EditableDraft, saved_revision: str, *,
        knowledge: KnowledgeBase | None = None,
) -> None:
    """Publish the explicitly approved saved snapshot, clearing review shading."""
    validate_prepared_questionnaire(prepared, knowledge)
    if (draft.pending_save or not draft.snapshot_path or saved_revision != draft.saved_revision
            or sha256(draft.snapshot_path.read_bytes()).hexdigest() != draft.saved_digest):
        raise ValueError("Save the current document successfully before approving it.")
    validate_editor_file(draft.snapshot_path)
    destination = prepared._plan.output_path
    if destination.exists() or destination.is_symlink():
        raise FileExistsError("This review already has an exported file.")
    with TemporaryDirectory(prefix=".limbua-editor-export-", dir=destination.parent) as temporary:
        clean = Path(temporary) / ("reviewed" + destination.suffix)
        clean_review_markup(draft.snapshot_path, clean, draft.markup)
        validate_editor_file(clean)
        validate_prepared_questionnaire(prepared, knowledge)
        if sha256(draft.snapshot_path.read_bytes()).hexdigest() != draft.saved_digest:
            raise ValueError("The saved document changed during approval.")
        os.link(clean, destination)
