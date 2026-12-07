"""Safe XLSX write-back using normalized worksheet coordinates.

Openpyxl checks cells in memory; write-back changes the original worksheet XML
and any required writing-line style. Unrelated workbook parts are preserved in
a separate output file, including when a dotted answer line needs formatting.
"""

from pathlib import Path
import shutil
from typing import Mapping, Sequence
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.utils.cell import get_column_letter

from ingestion.xlsx.completion import is_line_placeholder
from ingestion.xlsx.package import checkbox_coordinates, worksheet_part_path
from filling.choices import CHOICE_ANSWER_TYPES, labels_to_mark
from models.answers import FieldMatch
from models.questionnaire import AnswerType, DocumentField, FieldApplicability
from filling.xlsx_package import write_text_values_preserving_package

WRITABLE_TEXT_TYPES = {
    AnswerType.TEXT,
    AnswerType.MULTILINE_TEXT,
    AnswerType.DATE,
    AnswerType.NUMBER,
    AnswerType.TABLE_VALUE,
}


def fill_xlsx_fields(
        input_path: str | Path,
        output_path: str | Path,
        fields: Sequence[DocumentField],
        matches: Sequence[FieldMatch],
        knowledge_values: Mapping[str, str],
        multiple_choice_selections: Mapping[int, Sequence[str]] | None = None,
) -> list[int]:
    """Fill blank XLSX answers and return approved-value field indexes.

    Exact values come from ``knowledge_values``. A field without a safe value,
    or one that is conditional or unsupported, remains blank. A non-empty
    target is always left unchanged. Planned choices tick Excel in-cell
    checkboxes only when none of the group's boxes is ticked yet.
    """
    source_path = Path(input_path)
    destination_path = Path(output_path)

    if source_path.resolve() == destination_path.resolve():
        raise ValueError("Output path must be different from the input path.")

    if destination_path.suffix.lower() != ".xlsx":
        raise ValueError("XLSX output path must end with .xlsx.")

    # Use a working cell model to recheck blank targets, but never resave the
    # workbook with openpyxl: the package writer preserves its unrelated parts.
    workbook = load_workbook(source_path)
    matches_by_index = {match.field_index: match for match in matches}
    filled_indexes: list[int] = []
    values_by_sheet: dict[int, dict[str, str | bool]] = {}
    line_cells_by_sheet: dict[int, set[str]] = {}
    multiple_choice_selections = multiple_choice_selections or {}
    checkboxes_by_sheet: dict[int, set[str]] = {}

    for field in fields:
        if field.applicability != FieldApplicability.APPLICABLE:
            continue
        if field.answer_type in CHOICE_ANSWER_TYPES:
            match = matches_by_index.get(field.field_index)
            value = knowledge_values.get(match.knowledge_id) if match and match.knowledge_id else None
            ticks = _checkbox_ticks(source_path, workbook, field, value,
                                    multiple_choice_selections.get(field.field_index, ()), checkboxes_by_sheet)
            if ticks:
                values_by_sheet.setdefault(field.options[0].sheet_index, {}).update(ticks)
                filled_indexes.append(field.field_index)
            continue
        if field.answer_type not in WRITABLE_TEXT_TYPES:
            continue

        if (
                field.sheet_index is None
                or field.row_index is None
                or field.column_index is None
        ):
            raise ValueError(
                f"XLSX field {field.field_index} has incomplete coordinates."
            )

        try:
            worksheet = workbook.worksheets[field.sheet_index]
        except IndexError as error:
            raise ValueError(
                f"XLSX field {field.field_index} points outside the workbook."
            ) from error

        # Convert internal zero-based coordinates back to openpyxl's one-based API.
        target_cell = worksheet.cell(
            row=field.row_index + 1,
            column=field.column_index + 1,
        )

        # An XLSX may attach a hyperlink to an otherwise empty template cell.
        # In that case openpyxl exposes the link target as a value. Ingestion
        # records the true stored state, so that placeholder remains writable.
        is_empty_hyperlink_placeholder = (
            field.current_value is None
            and target_cell.hyperlink is not None
            and target_cell.value == target_cell.hyperlink.target
        )
        is_empty_line_placeholder = (
            field.current_value is None
            and is_line_placeholder(target_cell.value)
        )
        is_inline_label_target = (
            field.write_prefix is not None
            and target_cell.value is not None
            and str(target_cell.value).strip() == field.write_prefix.strip()
        )

        # Recheck the workbook so real existing or newly added answers remain.
        if (
                target_cell.value is not None
                and str(target_cell.value).strip()
                and not is_empty_hyperlink_placeholder
                and not is_empty_line_placeholder
                and not is_inline_label_target
        ):
            continue

        match = matches_by_index.get(field.field_index)
        value = None

        # Resolve model-selected IDs against local approved values only.
        if match is not None and match.knowledge_id is not None:
            value = knowledge_values.get(match.knowledge_id)

        # Keep unresolved targets blank; MANUAL_REVIEW belongs in the CLI report.
        if value is None:
            continue
        written_value = (
            f"{field.write_prefix}{value}"
            if field.write_prefix is not None
            else value
        )
        target_cell.value = written_value
        if is_empty_line_placeholder:
            # Keep a visible writing line without adding decorative punctuation
            # to the exact approved answer stored in the cell.
            line_cells_by_sheet.setdefault(field.sheet_index, set()).add(target_cell.coordinate)

        filled_indexes.append(field.field_index)
        values_by_sheet.setdefault(field.sheet_index, {})[
            target_cell.coordinate
        ] = written_value

    destination_path.parent.mkdir(parents=True, exist_ok=True)
    if not filled_indexes:
        workbook.close()
        shutil.copyfile(source_path, destination_path)
        return filled_indexes

    workbook.close()
    with ZipFile(source_path) as source_package:
        values_by_part = {
            worksheet_part_path(source_package, sheet_index): values
            for sheet_index, values in values_by_sheet.items()
        }
        line_cells_by_part = {
            worksheet_part_path(source_package, sheet_index): coordinates
            for sheet_index, coordinates in line_cells_by_sheet.items()
        }
    write_text_values_preserving_package(
            source_path,
            destination_path,
            values_by_part,
            line_cells_by_part=line_cells_by_part,
    )
    return filled_indexes


def _checkbox_ticks(source_path, workbook, field, value, selected_labels, checkboxes_by_sheet) -> dict[str, bool]:
    """Cells to tick for one planned choice, or nothing when it cannot be written safely.

    Every option must be an in-cell checkbox on one sheet. A group with any
    box already ticked holds an existing answer and is never changed.
    """
    wanted = labels_to_mark(field, value, selected_labels)
    sheets = {option.sheet_index for option in field.options}
    if wanted is None or len(sheets) != 1 or None in sheets:
        return {}
    sheet_index = sheets.pop()
    if sheet_index not in checkboxes_by_sheet:
        checkboxes_by_sheet[sheet_index] = checkbox_coordinates(source_path, sheet_index)
    worksheet = workbook.worksheets[sheet_index]
    ticks = {}
    for option in field.options:
        if option.row_index is None or option.column_index is None:
            return {}
        coordinate = f"{get_column_letter(option.column_index + 1)}{option.row_index + 1}"
        if coordinate not in checkboxes_by_sheet[sheet_index] or worksheet[coordinate].value:
            return {}                                 # not a checkbox, or already answered
        if option.label.strip().casefold() in wanted:
            ticks[coordinate] = True
    return ticks
