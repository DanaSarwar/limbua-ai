"""Public DOCX-ingestion API."""

from ingestion.docx.parser import (
    DocxExtraction,
    extract_docx,
    extract_docx_control_fields,
    extract_docx_field_candidates,
    extract_docx_fields,
    extract_table_cells,
    format_table_structure,
    looks_like_question,
)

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
