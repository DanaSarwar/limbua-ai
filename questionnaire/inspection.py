"""Read-only structural inspection for questionnaire documents.

Inspection deliberately stops before knowledge loading, semantic matching, and
write-back. It shows what the deterministic parsers can currently see so real
questionnaires can guide later ingestion improvements.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from zipfile import BadZipFile

from openpyxl import load_workbook

from ingestion.docx import extract_docx
from ingestion.xlsx import (
    UnsupportedXlsxLayoutError,
    extract_xlsx_fields,
)
from models.questionnaire import DocumentField


@dataclass(frozen=True)
class DocumentInspection:
    """One reusable inspection result with no matching or filling decisions."""

    format_name: str
    structure_lines: tuple[str, ...]
    fields: tuple[DocumentField, ...]
    candidate_fields: tuple[DocumentField, ...] = ()
    choice_fields: tuple[DocumentField, ...] = ()
    parser_error: str | None = None


def _require_file(path: Path, expected_suffix: str, format_name: str) -> None:
    """Validate an inspection path before a document library opens it."""
    if path.suffix.lower() != expected_suffix:
        raise ValueError(f"Expected a {expected_suffix} file, received: {path}")
    if not path.is_file():
        raise FileNotFoundError(f"{format_name} file not found: {path}")


def _inspect_docx(path: Path) -> DocumentInspection:
    """Summarize top-level Word structure and currently supported fields."""
    _require_file(path, ".docx", "DOCX")
    extraction = extract_docx(path)
    document = extraction.document

    table_rows = sum(len(table.rows) for table in document.tables)
    table_cells = sum(
        len(row.cells)
        for table in document.tables
        for row in table.rows
    )
    return DocumentInspection(
        format_name="DOCX",
        structure_lines=(
            f"top-level paragraphs: {len(document.paragraphs)}",
            f"top-level tables: {len(document.tables)}",
            f"top-level table rows: {table_rows}",
            f"top-level table cells: {table_cells}",
        ),
        fields=extraction.text_fields,
        candidate_fields=extraction.candidate_fields,
        choice_fields=extraction.choice_fields,
    )


def _inspect_xlsx(path: Path) -> DocumentInspection:
    """Summarize workbook sheets even when the field layout is unsupported."""
    _require_file(path, ".xlsx", "XLSX")

    try:
        # Normal in-memory mode calculates dimensions reliably for workbooks
        # whose XML omits cached sheet bounds. Inspection never saves changes.
        workbook = load_workbook(path, read_only=False, data_only=True)
    except BadZipFile as error:
        raise ValueError(f"Could not open XLSX file: {path}") from error

    structure_lines = [
        f"worksheets: {len(workbook.worksheets)}",
        f"active worksheet: {workbook.active.title}",
    ]
    for sheet_index, worksheet in enumerate(workbook.worksheets):
        structure_lines.append(
            f"sheet {sheet_index}: {worksheet.title!r}, "
            f"state={worksheet.sheet_state}, "
            f"rows={worksheet.max_row}, columns={worksheet.max_column}"
        )
    workbook.close()

    parser_error = None
    try:
        fields = extract_xlsx_fields(path)
    except UnsupportedXlsxLayoutError as error:
        fields = []
        parser_error = str(error)

    return DocumentInspection(
        format_name="XLSX",
        structure_lines=tuple(structure_lines),
        fields=tuple(fields),
        candidate_fields=tuple(fields),
        parser_error=parser_error,
    )


def inspect_document(input_path: str | Path) -> DocumentInspection:
    """Inspect one supported file type without calling matching or filling."""
    path = Path(input_path)
    suffix = path.suffix.lower()

    if suffix == ".docx":
        return _inspect_docx(path)
    if suffix == ".xlsx":
        return _inspect_xlsx(path)
    raise ValueError("Inspection input must be a .docx or .xlsx file.")
