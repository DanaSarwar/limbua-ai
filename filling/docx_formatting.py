"""Small formatting helpers for DOCX answers and static markers."""

from copy import deepcopy
from typing import Iterable, Sequence


def _first_visible_run(paragraphs: Iterable[object]):
    """Return the first ordinary run containing visible template text."""
    for paragraph in paragraphs:
        for run in paragraph.runs:
            if run.text.strip():
                return run
    return None


def append_text_with_reference_format(
        paragraph,
        value: str,
        reference_paragraphs: Sequence[object] = (),
):
    """Append text and copy direct formatting from nearby template text."""
    run = paragraph.add_run(value)
    source_run = _first_visible_run(reference_paragraphs)
    if source_run is None or source_run._r.rPr is None:
        return run

    if run._r.rPr is not None:
        run._r.remove(run._r.rPr)
    run._r.insert(0, deepcopy(source_run._r.rPr))
    return run


def nearest_visible_cell_paragraphs(
        row,
        target_cell_index: int,
        prefer_right: bool = False,
) -> tuple[object, ...]:
    """Return paragraphs from the closest cell containing visible runs."""
    cells: list[tuple[int, object]] = []
    seen_cells: set[object] = set()
    for cell_index, cell in enumerate(row.cells):
        if cell._tc in seen_cells:
            continue
        seen_cells.add(cell._tc)
        if cell_index != target_cell_index:
            cells.append((cell_index, cell))

    side_priority = (
        (lambda cell_index: 0 if cell_index > target_cell_index else 1)
        if prefer_right
        else (lambda cell_index: 0 if cell_index < target_cell_index else 1)
    )
    cells.sort(
        key=lambda item: (
            abs(item[0] - target_cell_index),
            side_priority(item[0]),
        )
    )
    for _, cell in cells:
        if _first_visible_run(cell.paragraphs) is not None:
            return tuple(cell.paragraphs)
    return ()
