"""Read active-sheet Question/Answer tables and supported adjacent form rows."""

from contextlib import closing
from pathlib import Path
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.worksheet.worksheet import Worksheet

from ingestion.xlsx.applicability import apply_xlsx_applicability
from ingestion.xlsx.completion import extract_completion_fields
from ingestion.xlsx.form_rows import extract_adjacent_form_fields
from ingestion.xlsx.package import stored_content_coordinates
from ingestion.xlsx.tables import question_answer_headers, table_question_cells
from models.questionnaire import DocumentField


class UnsupportedXlsxLayoutError(ValueError):
    """The workbook is readable but does not match a supported XLSX layout."""


def extract_xlsx_fields(
        input_path: str | Path,
        condition_values: dict[str, bool] | None = None,
) -> list[DocumentField]:
    """Read native fields without saving, using zero-based output coordinates."""
    path = Path(input_path)
    if path.suffix.lower() != ".xlsx":
        raise ValueError(f"Expected a .xlsx file, received: {path}")
    if not path.is_file():
        raise FileNotFoundError(f"XLSX file not found: {path}")

    # In-memory reading exposes merged cells. closing() also closes the workbook
    # on unsupported layouts and errors; this reader never saves it.
    try:
        workbook = load_workbook(path, read_only=False, data_only=True)
    except BadZipFile as error:
        raise ValueError(f"Could not open XLSX file: {path}") from error
    with closing(workbook):
        worksheet = workbook.active
        if not isinstance(worksheet, Worksheet):
            raise UnsupportedXlsxLayoutError("The active sheet is not an ordinary worksheet.")
        sheet_index = workbook.worksheets.index(worksheet)
        question_header, answer_header = question_answer_headers(worksheet)

        if question_header is None:
            stored_content_cells = stored_content_coordinates(path, sheet_index)
            fields = extract_adjacent_form_fields(worksheet, sheet_index, stored_content_cells)
            fields.extend(extract_completion_fields(worksheet, sheet_index, start_index=len(fields)))
            fields = apply_xlsx_applicability(worksheet, fields, condition_values)
            if fields:
                return fields
            raise UnsupportedXlsxLayoutError(
                "Could not find a 'Question' column or adjacent form rows."
            )
        if answer_header is None:
            raise UnsupportedXlsxLayoutError("Could not find an 'Answer' column.")

        fields = []
        for question in table_question_cells(worksheet, question_header):
            answer = worksheet.cell(question.row, answer_header.column).value
            fields.append(DocumentField(
                field_index=len(fields), label=str(question.value).strip(),
                current_value=str(answer).strip() if answer is not None else None,
                sheet_index=sheet_index, row_index=question.row - 1,
                column_index=answer_header.column - 1,
            ))
        return fields
