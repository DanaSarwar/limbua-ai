"""Cache questionnaire fields and reference-PDF text in one read-only report.

The report is a development aid, not a knowledge source. It lets a reviewer
extract a reference once, search it locally, and avoid repeatedly opening or
rendering unchanged documents while implementing a capability pass.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

try:
    from ingestion.xlsx import extract_xlsx_fields
except ModuleNotFoundError:  # Support direct execution from the scripts folder.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from ingestion.xlsx import extract_xlsx_fields


SECTION_PATTERN = re.compile(r"^\d+(?:\.\d+)*\.?\s+")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def parse_page_range(value: str | None) -> tuple[int | None, int | None]:
    """Parse PAGE or START-END using one-based PDF page numbers."""
    if value is None:
        return None, None
    match = re.fullmatch(r"(\d+)(?:-(\d+))?", value.strip())
    if match is None:
        raise ValueError("--pages must be PAGE or START-END, for example 4-8.")
    start = int(match.group(1))
    end = int(match.group(2) or start)
    if start < 1 or end < start:
        raise ValueError("--pages must be a positive, increasing page range.")
    return start, end


def _pdf_pages(path: Path, pages: str | None) -> list[dict[str, Any]]:
    executable = shutil.which("pdftotext")
    if executable is None:
        raise RuntimeError("pdftotext is required to inspect a reference PDF.")
    start, end = parse_page_range(pages)
    command = [executable, "-layout"]
    if start is not None:
        command.extend(["-f", str(start), "-l", str(end)])
    command.extend([str(path), "-"])
    completed = subprocess.run(
        command, check=True, capture_output=True, text=True,
    )
    first_page = start or 1
    result = []
    for offset, text in enumerate(completed.stdout.split("\f")):
        normalized = text.rstrip()
        if not normalized.strip():
            continue
        result.append({"page": first_page + offset, "text": normalized})
    return result


def inspect_reference_pair(
        questionnaire_path: Path, reference_path: Path, *,
        pages: str | None = None,
) -> dict[str, Any]:
    """Return stable XLSX fields and page-preserving reference text."""
    questionnaire_path = questionnaire_path.resolve()
    reference_path = reference_path.resolve()
    if not questionnaire_path.is_file():
        raise FileNotFoundError(f"Questionnaire not found: {questionnaire_path}")
    if not reference_path.is_file():
        raise FileNotFoundError(f"Reference PDF not found: {reference_path}")
    if questionnaire_path.suffix.lower() != ".xlsx":
        raise ValueError("The questionnaire must be an .xlsx file.")
    if reference_path.suffix.lower() != ".pdf":
        raise ValueError("The reference must be a .pdf file.")

    fields = extract_xlsx_fields(questionnaire_path)
    field_rows = []
    for field in fields:
        section = next(
            (label for label in field.context_labels if SECTION_PATTERN.match(label)),
            None,
        )
        field_rows.append(
            {
                "field_index": field.field_index,
                "worksheet_row": (field.row_index or 0) + 1,
                "answer_column": (field.column_index or 0) + 1,
                "section": section,
                "question": field.label,
                "answer_type": field.answer_type.value,
            }
        )

    return {
        "questionnaire": {
            "path": str(questionnaire_path),
            "sha256": _sha256(questionnaire_path),
            "fields": field_rows,
        },
        "reference": {
            "path": str(reference_path),
            "sha256": _sha256(reference_path),
            "pages": _pdf_pages(reference_path, pages),
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Cache XLSX fields and reference-PDF text in one JSON report."
    )
    parser.add_argument("questionnaire", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--pages", help="Optional PDF PAGE or START-END range")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    report = inspect_reference_pair(
        args.questionnaire, args.reference, pages=args.pages,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    print(
        f"Wrote paired reference report to {args.output} "
        f"({len(report['questionnaire']['fields'])} fields, "
        f"{len(report['reference']['pages'])} PDF pages)."
    )


if __name__ == "__main__":
    main()
