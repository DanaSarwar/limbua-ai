"""Mechanically index active-sheet cells, merges and adjacent empty positions."""

from pathlib import Path
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell
from openpyxl.utils.cell import column_index_from_string
from openpyxl.worksheet.worksheet import Worksheet

from ingestion.xlsx.completion import is_line_placeholder
from ingestion.xlsx.package import checkbox_coordinates, stored_content_coordinates
from models.interpretation import (
    DocumentInventory, NativeRegion, NativeSource, NativeTarget, NativeTargetKind,
)


def inventory_xlsx(path: Path, digest: str) -> DocumentInventory:
    workbook = load_workbook(path, read_only=False, data_only=False)
    try:
        worksheet = workbook.active
        if worksheet is None:
            raise ValueError("Workbook has no active worksheet.")
        if not isinstance(worksheet, Worksheet):
            raise ValueError("The active sheet is not an ordinary worksheet.")
        sheet_index = workbook.worksheets.index(worksheet)
        stored_content = stored_content_coordinates(path, sheet_index)
        checkboxes = checkbox_coordinates(path, sheet_index)
        merged = {
            (area.min_row, area.min_col): area for area in worksheet.merged_cells.ranges
        }
        # OOXML omits ordinary empty cells. Offer the position immediately
        # after every stored value/merge too, without recognizing labels or
        # Answer headers. Never expand a rectangle to a distant styled cell.
        implicit_blanks = set()
        stored_cells = tuple(worksheet._cells.values())
        stored_positions = {cell.coordinate for cell in stored_cells if not isinstance(cell, MergedCell)}
        rows = {cell.row for cell in stored_cells if not isinstance(cell, MergedCell) and cell.value is not None}
        columns = {cell.column for cell in stored_cells if not isinstance(cell, MergedCell) and cell.value is not None}
        if len(rows) * len(columns) > 10000:
            raise ValueError('Questionnaire structure exceeds the inventory limit.')
        # Align omitted cells with every observed content column too. This
        # retains an Answer column in C even when the entire C response cell is
        # absent from XML, without recognizing the word "Answer".
        for row in sorted(rows):
            for column in sorted(columns):
                cell = worksheet.cell(row, column)
                if not isinstance(cell, MergedCell) and cell.value is None:
                    implicit_blanks.add(cell.coordinate)
        for cell in stored_cells:
            if isinstance(cell, MergedCell) or cell.value is None or cell.data_type == 'f':
                continue
            if cell.coordinate in checkboxes:
                continue    # a checkbox is itself the answer; the cell beside it is not an answer area
            area = merged.get((cell.row, cell.column))
            column = area.max_col + 1 if area is not None else cell.column + 1
            if column > 16384:
                continue
            adjacent = worksheet.cell(cell.row, column)
            if not isinstance(adjacent, MergedCell) and adjacent.value is None:
                implicit_blanks.add(adjacent.coordinate)
        cells = sorted(worksheet._cells.values(), key=lambda item: (item.row, item.column))
        near_rows, last_column = _content_bounds(cells, merged)
        # Only a whole formatting grid is trimmed; a single far answer line stays.
        far_blanks = sum(1 for cell in cells if not isinstance(cell, MergedCell) and cell.value is None
                         and (cell.row not in near_rows or cell.column > last_column))
        trim_grid = far_blanks > FORMATTING_GRID_CELLS
        skipped_cells = 0
        sources = []
        targets = []
        row_sources = {}
        row_targets = {}
        hidden_columns = [
            (dimension.min or column_index_from_string(column),
             dimension.max or dimension.min or column_index_from_string(column))
            for column, dimension in worksheet.column_dimensions.items() if dimension.hidden
        ]
        for cell in cells:
            if isinstance(cell, MergedCell):
                continue
            area = merged.get((cell.row, cell.column))
            empty_hyperlink = (
                cell.hyperlink is not None and cell.coordinate not in stored_content
            )
            has_formula = cell.data_type == "f"
            cell_value = cell.value
            if has_formula:
                # The authorized model may read ordinary formula expressions.
                # Array/data-table objects still have no stable text repr.
                # All formula cells remain existing content, never blank targets.
                text = cell_value if isinstance(cell_value, str) else "[Stored formula]"
            elif cell.coordinate in checkboxes:
                text = "☒" if cell_value else "☐"     # shown as a box, not as the word TRUE/FALSE
            else:
                text = "" if cell_value is None or empty_hyperlink else str(cell_value).strip()
            if not text and not cell.has_style and area is None and cell.coordinate not in implicit_blanks:
                continue
            if trim_grid and not text and (cell.row not in near_rows or cell.column > last_column):
                # A formatted empty cell far from the form's text (a sheet exported
                # with a 1,000-row grid) is layout, not an answer area.
                skipped_cells += 1
                continue
            source_id = f"s{sheet_index}.r{cell.row - 1}.c{cell.column - 1}"
            coordinates = (
                ("sheet_index", sheet_index), ("row_index", cell.row - 1),
                ("column_index", cell.column - 1),
            )
            hidden = bool(
                worksheet.sheet_state != "visible"
                or worksheet.row_dimensions[cell.row].hidden
                or any(first <= cell.column <= last for first, last in hidden_columns)
            )
            sources.append(NativeSource(
                source_id, f"s{sheet_index}.r{cell.row - 1}", text, coordinates,
                column_span=area.max_col - area.min_col + 1 if area is not None else 1,
                row_span=area.max_row - area.min_row + 1 if area is not None else 1,
                hidden=hidden,
                has_formula=has_formula,
            ))
            row_sources.setdefault(cell.row, []).append(source_id)
            if hidden:
                continue
            target = None
            if cell.coordinate in checkboxes:
                target = NativeTarget(
                    f"{source_id}.checkbox.0", source_id, NativeTargetKind.NATIVE_CHECKBOX, coordinates,
                    control_index=0, current_selected=bool(cell_value),
                    label=(_caption_before_box(worksheet, cell, merged, checkboxes)
                           or _caption_after_box(worksheet, cell, merged, checkboxes)),
                )
            elif not text and cell.coordinate not in stored_content:
                target = NativeTarget(
                    f"{source_id}.text", source_id, NativeTargetKind.BLANK_TEXT, coordinates,
                    present_in_file=cell.coordinate in stored_positions,
                )
            elif is_line_placeholder(cell.value):
                target = NativeTarget(
                    f"{source_id}.text_placeholder.0", source_id,
                    NativeTargetKind.TEXT_PLACEHOLDER, coordinates, control_index=0,
                )
            elif not has_formula and isinstance(cell_value, str) and text.endswith(":"):
                # An observed colon is an insertion point, not a discovered
                # question. The model must distinguish a request from a heading.
                target = NativeTarget(
                    f"{source_id}.label_end", source_id, NativeTargetKind.LABEL_END,
                    coordinates, label=cell_value,
                )
            if target is not None:
                targets.append(target)
                row_targets.setdefault(cell.row, []).append(target.target_id)
        retained = {target.target_id for target in targets}
        regions = tuple(NativeRegion(
            f"s{sheet_index}.r{row - 1}", tuple(identifiers),
            tuple(identifier for identifier in row_targets.get(row, ()) if identifier in retained),
        ) for row, identifiers in row_sources.items())
        limitations = ["Only the active worksheet is inventoried."]
        if any(source.hidden for source in sources):
            limitations.append("Hidden cells are local sources, never writable targets.")
        if any(source.has_formula for source in sources):
            limitations.append("Formula cells are preserved existing content, not question text.")
        with ZipFile(path) as package:
            if any(name.startswith(("xl/drawings/", "xl/ctrlProps/"))
                   for name in package.namelist()):
                limitations.append("Excel drawings and native controls are not inventoried.")
        limitations.append("Print headers and footers are outside the cell inventory.")
        if skipped_cells:
            limitations.append(f"{skipped_cells} empty formatted cells far from the form's text are not answer areas.")
        return DocumentInventory(
            path, digest, "XLSX", tuple(sources), tuple(targets), regions, tuple(limitations),
        )
    finally:
        workbook.close()


ROWS_AFTER_TEXT = 10      # empty answer rows kept below a line of text (a table to fill)
COLUMNS_AFTER_TEXT = 2    # empty answer columns kept to the right of the last text
FORMATTING_GRID_CELLS = 200   # more far empty formatted cells than this is an exported grid, not answer lines


def _content_bounds(cells, merged):
    """Rows near text and the last useful column; empty cells beyond them are layout."""
    text_rows, last_column = set(), 0
    for cell in cells:
        if isinstance(cell, MergedCell) or cell.value is None or (isinstance(cell.value, str) and not cell.value.strip()):
            continue
        area = merged.get((cell.row, cell.column))
        text_rows.update(range(cell.row, (area.max_row if area is not None else cell.row) + 1))
        last_column = max(last_column, area.max_col if area is not None else cell.column)
    near = {row + offset for row in text_rows for offset in range(ROWS_AFTER_TEXT + 1)}
    return near, last_column + COLUMNS_AFTER_TEXT


CAPTION_AFTER_BOX = 80   # characters; longer text beside a box is a question, not its caption


def _caption_after_box(worksheet, cell, merged, checkboxes):
    """Short text in the cell just right of a checkbox ("☐ Erzeugung", "☐ Import").

    Google Sheets forms put each option's caption after its box. A box followed by
    another box or by long question text gets no caption here.
    """
    column = cell.column + 1
    anchor = worksheet.cell(cell.row, column)
    for (row, first_column), area in merged.items():
        if area.min_row <= cell.row <= area.max_row and area.min_col <= column <= area.max_col:
            anchor = worksheet.cell(row, first_column)
            break
    if anchor.coordinate in checkboxes or not isinstance(anchor.value, str):
        return None
    text = " ".join(anchor.value.split())
    return text if 0 < len(text) <= CAPTION_AFTER_BOX else None


def _caption_before_box(worksheet, cell, merged, checkboxes):
    """A Yes/No/N/A caption in the cell just left of a checkbox ("Yes ☐ No ☐").

    Only an exact caption counts, as for Word boxes; any other text leaves the
    box unnamed so the model cites its column heading instead.
    """
    from ingestion.docx.text_spans import choice_label
    column = cell.column - 1
    if column < 1:
        return None
    anchor = worksheet.cell(cell.row, column)
    for (row, first_column), area in merged.items():
        if area.min_row <= cell.row <= area.max_row and area.min_col <= column <= area.max_col:
            anchor = worksheet.cell(row, first_column)
            break
    if anchor.coordinate in checkboxes or not isinstance(anchor.value, str):
        return None
    return choice_label(anchor.value)
