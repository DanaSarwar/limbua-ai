"""Native Question/Answer table geometry shared by inspection and inventory."""

from openpyxl.cell.cell import Cell
from openpyxl.worksheet.worksheet import Worksheet


def question_answer_headers(worksheet: Worksheet) -> tuple[Cell | None, Cell | None]:
    """Return the first Question header and its same-row Answer header.

    Inspect stored cells rather than expanding a sheet's possibly huge styled
    rectangle. Missing Answer remains distinct from no Question table.
    """
    cells = sorted(worksheet._cells.values(), key=lambda cell: (cell.row, cell.column))
    question = next((cell for cell in cells if isinstance(cell, Cell) and isinstance(cell.value, str)
                     and cell.value.strip().casefold() == "question"), None)
    if question is None:
        return None, None
    answer = next((cell for cell in cells if isinstance(cell, Cell)
                   and cell.row == question.row and isinstance(cell.value, str)
                   and cell.value.strip().casefold() == "answer"), None)
    return question, answer


def table_question_cells(worksheet: Worksheet, header: Cell) -> list[Cell]:
    """Read stored, nonempty question cells without expanding blank sheet rows."""
    return sorted((cell for cell in worksheet._cells.values()
                   if isinstance(cell, Cell) and cell.column == header.column
                   and cell.row > header.row and cell.data_type != "f" and cell.value is not None
                   and str(cell.value).strip()), key=lambda cell: cell.row)
