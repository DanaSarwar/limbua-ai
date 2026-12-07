"""Create a compact, read-only structural report for an XLSX workbook.

This development helper is intentionally separate from production ingestion. It
opens a workbook without saving it and records stable layout evidence that can
be reused while developing parser rules, avoiding repeated ad-hoc workbook
dumps.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any
from zipfile import ZipFile

from openpyxl import load_workbook
from openpyxl.cell.cell import MergedCell


def _display_value(value: object, limit: int) -> str:
    """Return one compact line of cell text without changing its meaning."""
    text = " ".join(str(value).split())
    if len(text) <= limit:
        return text
    return f"{text[:limit - 1]}…"


def _merged_anchor_map(worksheet: Any) -> dict[tuple[int, int], str]:
    """Map merged-range anchors to their A1 range notation."""
    return {
        (cell_range.min_row, cell_range.min_col): str(cell_range)
        for cell_range in worksheet.merged_cells.ranges
    }


def _row_report(worksheet: Any, text_limit: int) -> list[dict[str, Any]]:
    """Return non-empty cells and nearby styled blanks for meaningful rows."""
    merged_anchors = _merged_anchor_map(worksheet)
    rows: list[dict[str, Any]] = []

    for row_index in range(1, worksheet.max_row + 1):
        populated: list[dict[str, Any]] = []
        styled_blanks: list[dict[str, Any]] = []

        for cell in worksheet[row_index]:
            if isinstance(cell, MergedCell):
                continue
            merged_range = merged_anchors.get((cell.row, cell.column))
            if cell.value is not None and str(cell.value).strip():
                populated.append(
                    {
                        "coordinate": cell.coordinate,
                        "value": _display_value(cell.value, text_limit),
                        "style": cell.style_id,
                        "merged_range": merged_range,
                        "formula": (
                            isinstance(cell.value, str)
                            and cell.value.startswith("=")
                        ),
                    }
                )
            elif cell.has_style:
                styled_blanks.append(
                    {
                        "coordinate": cell.coordinate,
                        "style": cell.style_id,
                        "merged_range": merged_range,
                    }
                )

        if populated:
            rows.append(
                {
                    "row": row_index,
                    "populated": populated,
                    "styled_blanks": styled_blanks,
                }
            )

    return rows


def inspect_xlsx_layout(path: Path, text_limit: int = 160) -> dict[str, Any]:
    """Inspect workbook and package structure without modifying the source."""
    if path.suffix.lower() != ".xlsx":
        raise ValueError(f"Expected a .xlsx file, received: {path}")
    if not path.is_file():
        raise FileNotFoundError(f"XLSX file not found: {path}")

    with ZipFile(path) as package:
        package_names = package.namelist()
        package_summary = {
            "parts": len(package_names),
            "worksheets": len(
                [name for name in package_names if name.startswith("xl/worksheets/sheet")]
            ),
            "drawings": len(
                [name for name in package_names if name.startswith("xl/drawings/")]
            ),
            "control_properties": len(
                [name for name in package_names if name.startswith("xl/ctrlProps/")]
            ),
            "images": len(
                [name for name in package_names if name.startswith("xl/media/")]
            ),
        }

    workbook = load_workbook(path, read_only=False, data_only=False)
    try:
        sheets = []
        for sheet_index, worksheet in enumerate(workbook.worksheets):
            validations = [
                {
                    "type": validation.type,
                    "ranges": str(validation.sqref),
                    "formula1": validation.formula1,
                    "formula2": validation.formula2,
                    "allow_blank": validation.allow_blank,
                }
                for validation in worksheet.data_validations.dataValidation
            ]
            sheets.append(
                {
                    "index": sheet_index,
                    "title": worksheet.title,
                    "active": sheet_index == workbook.index(workbook.active),
                    "state": worksheet.sheet_state,
                    "max_row": worksheet.max_row,
                    "max_column": worksheet.max_column,
                    "merged_ranges": sorted(
                        str(cell_range)
                        for cell_range in worksheet.merged_cells.ranges
                    ),
                    "data_validations": validations,
                    "print_area": str(worksheet.print_area),
                    "freeze_panes": (
                        str(worksheet.freeze_panes)
                        if worksheet.freeze_panes is not None
                        else None
                    ),
                    "rows": _row_report(worksheet, text_limit),
                }
            )
    finally:
        workbook.close()

    return {
        "path": str(path),
        "package": package_summary,
        "sheets": sheets,
    }


def _argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Create a compact read-only XLSX layout report."
    )
    parser.add_argument("input", type=Path, help="Workbook to inspect")
    parser.add_argument(
        "--output",
        type=Path,
        help="Write JSON here instead of printing it",
    )
    parser.add_argument(
        "--text-limit",
        type=int,
        default=160,
        help="Maximum stored characters for each cell value",
    )
    return parser


def main() -> None:
    args = _argument_parser().parse_args()
    report = inspect_xlsx_layout(args.input, text_limit=args.text_limit)
    rendered = json.dumps(report, indent=2, ensure_ascii=False)
    if args.output is None:
        print(rendered)
        return
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(f"{rendered}\n", encoding="utf-8")
    print(
        f"Wrote XLSX layout report for {args.input} to {args.output} "
        f"({len(report['sheets'])} sheet(s))."
    )


if __name__ == "__main__":
    main()
