"""Public DOCX extraction API and one-pass orchestration.

Detailed structural, checkbox, text-field, and applicability rules live in
focused sibling modules. This facade validates and opens each source package,
then combines their read-only results for inspection and filling.
"""

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from zipfile import BadZipFile

from docx.document import Document as DocxDocument
from docx.opc.exceptions import PackageNotFoundError

from ingestion.docx.package import open_docx_document
from ingestion.docx.controls import (
    extract_docx_control_fields as _extract_docx_control_fields,
    invoice_recipient_text_fields as _invoice_recipient_text_fields,
)
from ingestion.docx.structure import (
    extract_table_cells as _extract_table_cells,
    format_table_structure,
    looks_like_question,
)
from ingestion.docx.static_choices import (
    extract_static_choice_fields as _extract_static_choice_fields,
    static_choice_reserved_cells,
)
from ingestion.docx.text_fields import (
    extract_docx_field_candidates as _extract_docx_field_candidates,
    extract_docx_fields as _extract_docx_fields,
    extract_supplier_completion_fields as _extract_supplier_completion_fields,
)
from models.questionnaire import DocumentCell, DocumentField

__all__ = [
    "DocxExtraction",
    "extract_docx",
    "extract_docx_control_fields",
    "extract_docx_field_candidates",
    "extract_docx_fields",
    "extract_table_cells",
    "format_table_structure",
    "looks_like_question",
]


@dataclass(frozen=True)
class DocxExtraction:
    """One parsed DOCX plus every reusable deterministic extraction result."""

    source_path: Path
    source_size: int
    source_modified_ns: int
    document: DocxDocument
    cells: tuple[DocumentCell, ...]
    candidate_fields: tuple[DocumentField, ...]
    text_fields: tuple[DocumentField, ...]
    choice_fields: tuple[DocumentField, ...]

    @property
    def fields(self) -> tuple[DocumentField, ...]:
        """Return production text and choice fields in matching order."""
        return tuple(sorted(
            self.text_fields + self.choice_fields,
            key=lambda field: field.field_index,
        ))

    def require_unchanged_source(self) -> None:
        """Reject a source file changed or removed after it was parsed."""
        try:
            current = self.source_path.stat()
        except FileNotFoundError as error:
            raise ValueError(
                "Input DOCX was removed after extraction; rerun the questionnaire."
            ) from error

        if (
                current.st_size != self.source_size
                or current.st_mtime_ns != self.source_modified_ns
        ):
            raise ValueError(
                "Input DOCX changed after extraction; rerun the questionnaire."
            )


def _require_docx_file(input_path: str | Path) -> Path:
    """Validate a DOCX path before opening its ZIP package."""
    path = Path(input_path)
    if path.suffix.lower() != ".docx":
        raise ValueError(f"Expected a .docx file, received: {path}")
    if not path.is_file():
        raise FileNotFoundError(f"DOCX file not found: {path}")
    return path


def _open_validated_docx(input_path: str | Path) -> tuple[Path, DocxDocument]:
    """Open one validated DOCX and translate package errors for the CLI."""
    path = _require_docx_file(input_path)
    try:
        return path, open_docx_document(path)
    except (BadZipFile, PackageNotFoundError) as error:
        raise ValueError(f"Could not open DOCX file: {path}") from error


def extract_docx(
        input_path: str | Path,
        condition_values: Mapping[str, bool] | None = None,
) -> DocxExtraction:
    """Parse one DOCX once and return all reusable extraction results."""
    path = _require_docx_file(input_path).resolve()
    source_state = path.stat()
    _, document = _open_validated_docx(path)
    cells = _extract_table_cells(document)
    reserved_choice_cells = static_choice_reserved_cells(document)
    candidates = _extract_docx_field_candidates(
        document,
        cells,
        condition_values,
        excluded_table_cells=reserved_choice_cells,
    )
    text_fields = _extract_docx_fields(document, candidates)
    native_choice_fields = _extract_docx_control_fields(
        document,
        start_index=len(candidates),
        condition_values=condition_values,
    )
    static_choice_fields = _extract_static_choice_fields(
        document,
        start_index=len(candidates) + len(native_choice_fields),
        condition_values=condition_values,
    )
    choice_fields = native_choice_fields + static_choice_fields
    completion_fields = _extract_supplier_completion_fields(
        document,
        cells,
        start_index=len(candidates) + len(choice_fields),
    )
    text_fields.extend(completion_fields)
    text_fields.extend(_invoice_recipient_text_fields(
        document,
        start_index=len(candidates) + len(choice_fields) + len(completion_fields),
    ))
    extraction = DocxExtraction(
        source_path=path,
        source_size=source_state.st_size,
        source_modified_ns=source_state.st_mtime_ns,
        document=document,
        cells=tuple(cells),
        candidate_fields=tuple(candidates),
        text_fields=tuple(text_fields),
        choice_fields=tuple(choice_fields),
    )
    extraction.require_unchanged_source()
    return extraction


def extract_docx_control_fields(
        input_path: str | Path,
        start_index: int = 0,
        condition_values: Mapping[str, bool] | None = None,
) -> list[DocumentField]:
    """Detect supported native and static choice groups."""
    _, document = _open_validated_docx(input_path)
    native_fields = _extract_docx_control_fields(
        document,
        start_index=start_index,
        condition_values=condition_values,
    )
    return native_fields + _extract_static_choice_fields(
        document,
        start_index=start_index + len(native_fields),
        condition_values=condition_values,
    )


def extract_table_cells(input_path: str | Path) -> list[DocumentCell]:
    """Return text and coordinates for every top-level DOCX table cell."""
    _, document = _open_validated_docx(input_path)
    return _extract_table_cells(document)


def extract_docx_field_candidates(
        input_path: str | Path,
        condition_values: Mapping[str, bool] | None = None,
) -> list[DocumentField]:
    """Return broad legacy candidates for inspection and evaluation."""
    _, document = _open_validated_docx(input_path)
    cells = _extract_table_cells(document)
    return _extract_docx_field_candidates(
        document,
        cells,
        condition_values,
        excluded_table_cells=static_choice_reserved_cells(document),
    )


def extract_docx_fields(
        input_path: str | Path,
        condition_values: Mapping[str, bool] | None = None,
) -> list[DocumentField]:
    """Return only structurally safe DOCX text fields for production."""
    _, document = _open_validated_docx(input_path)
    cells = _extract_table_cells(document)
    candidates = _extract_docx_field_candidates(
        document,
        cells,
        condition_values,
        excluded_table_cells=static_choice_reserved_cells(document),
    )
    text_fields = _extract_docx_fields(document, candidates)
    native_choice_fields = _extract_docx_control_fields(
        document,
        start_index=len(candidates),
        condition_values=condition_values,
    )
    static_choice_fields = _extract_static_choice_fields(
        document,
        start_index=len(candidates) + len(native_choice_fields),
        condition_values=condition_values,
    )
    completion_fields = _extract_supplier_completion_fields(
        document,
        cells,
        start_index=(
            len(candidates)
            + len(native_choice_fields)
            + len(static_choice_fields)
        ),
    )
    text_fields.extend(completion_fields)
    text_fields.extend(_invoice_recipient_text_fields(
        document,
        start_index=(
            len(candidates) + len(native_choice_fields)
            + len(static_choice_fields) + len(completion_fields)
        ),
    ))
    return text_fields
