"""Open Word packages and normalize renamed templates in memory."""

from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from docx import Document

from ingestion.docx.content_controls import rewrap_structural_controls, unwrap_structural_controls


CONTENT_TYPES_PART = "[Content_Types].xml"
TEMPLATE_MAIN_CONTENT_TYPE = (
    b"application/vnd.openxmlformats-officedocument."
    b"wordprocessingml.template.main+xml"
)
DOCUMENT_MAIN_CONTENT_TYPE = (
    b"application/vnd.openxmlformats-officedocument."
    b"wordprocessingml.document.main+xml"
)


def open_docx_document(input_path: str | Path):
    """Open a DOCX, normalizing a renamed DOTX package only in memory.

    Some questionnaires were created as Word templates and later renamed from
    ``.dotx`` to ``.docx``. The filename then says DOCX while the ZIP package
    still declares a template main document. ``python-docx`` rejects that
    mismatch, so Limbua AI changes the declaration in an in-memory copy. The
    source file on disk is never rewritten.

    Content controls that wrap whole cells or body paragraphs are lifted out of
    the way in memory (see ``content_controls``); save with ``save_docx_document``
    so they are put back.
    """
    document = _open(Path(input_path))
    unwrap_structural_controls(document)
    return document


def save_docx_document(document, destination):
    """Save a document opened with ``open_docx_document``, with its content controls restored."""
    rewrap_structural_controls(document)
    try:
        document.save(destination)
    finally:
        unwrap_structural_controls(document)   # the open document keeps the reader's view


def document_xml_bytes(document, serialize):
    """The document part with its content controls restored (for direct package edits)."""
    rewrap_structural_controls(document)
    try:
        return serialize(document.element)
    finally:
        unwrap_structural_controls(document)


def _open(path):
    """Open a DOCX, normalizing a renamed DOTX package only in memory."""
    with ZipFile(path) as source_package:
        content_types = source_package.read(CONTENT_TYPES_PART)
        if TEMPLATE_MAIN_CONTENT_TYPE not in content_types:
            return Document(path)

        normalized_stream = BytesIO()
        with ZipFile(normalized_stream, mode="w") as normalized_package:
            normalized_package.comment = source_package.comment
            for entry in source_package.infolist():
                entry_content = source_package.read(entry.filename)
                if entry.filename == CONTENT_TYPES_PART:
                    entry_content = entry_content.replace(
                        TEMPLATE_MAIN_CONTENT_TYPE,
                        DOCUMENT_MAIN_CONTENT_TYPE,
                    )
                normalized_package.writestr(entry, entry_content)

    normalized_stream.seek(0)
    return Document(normalized_stream)
