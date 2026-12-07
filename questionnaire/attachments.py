"""Conservative, value-free detection of explicit supporting-file requests.

An attachment request is a review task, not an answer or evidence that a file
exists. Scan visible document text as well as extracted answer fields: some
questionnaires ask for a certificate in an instruction with no answer cell.
"""

from dataclasses import dataclass, replace
from pathlib import Path
import re

from openpyxl import load_workbook

from ingestion.docx.package import open_docx_document
from knowledge.supporting_files import FLOWCHART_WORDING
from models.questionnaire import DocumentField


_DIRECT_ACTION = re.compile(
    r"\b(?:attach(?:ed)?|enclose|upload|"
    r"beif[uü]g\w*|beileg\w*|anh[aä]ng\w*|hochlad\w*|einreich\w*|"
    r"vorleg\w*|mitsend\w*|schick\w*|[uü]bermittel\w*)\b",
    re.IGNORECASE,
)
_PROVIDE_FILE = re.compile(
    r"\b(?:provide|supply|send|submit|include)\s+(?:us\s+)?"
    r"(?:(?:a|the|your|current|latest|valid|signed)\s+){0,4}"
    r"(?:cop(?:y|ies)|certificat\w*|report\w*|document\w*|specification\w*|"
    r"polic(?:y|ies)|procedure\w*)\b|"
    r"stellen\s+Sie\s+(?:uns\s+)?(?:eine\s+)?Kopie\s+zur\s+Verf[uü]gung",
    re.IGNORECASE,
)
_FILE = re.compile(
    r"\b(?:certificat\w*|report\w*|test.result\w*|analysis.result\w*|"
    r"document\w*|proof|evidence|cop(?:y|ies)|specification\w*|"
    r"polic(?:y|ies)|procedure\w*|protocol\w*|rules|"
    r"zertifikat\w*|bescheinigung\w*|nachweis\w*|pr[uü]fbericht\w*|"
    r"analysebericht\w*|untersuchungsbericht\w*|dokument\w*|kopie\w*|"
    r"spezifikation\w*|richtlinie\w*|verfahren\w*|regel\w*)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AttachmentRequest:
    task_id: str
    instruction: str
    location: str
    field_index: int | None = None
    context: str | None = None
    conditional: bool = False


def _requested(text: str) -> bool:
    flowchart = bool(FLOWCHART_WORDING.search(text))
    if not _FILE.search(text) and not flowchart:
        return False
    if _DIRECT_ACTION.search(text):
        return True
    return "?" not in text and bool(_PROVIDE_FILE.search(text) or (
        flowchart and re.search(r"\b(?:provide|supply|send|submit|include)\b", text, re.I)
    ))


def _visible_text(path: Path):
    if path.suffix.lower() == ".docx":
        document = open_docx_document(path)
        for index, paragraph in enumerate(document.paragraphs):
            if paragraph.text.strip():
                yield paragraph.text.strip(), f"DOCX paragraph {index}", None
        for table_index, table in enumerate(document.tables):
            seen_cells = set()
            for row_index, row in enumerate(table.rows):
                row_context = next((
                    " ".join(cell.text.split())[:240] for cell in row.cells
                    if len(cell.text.strip()) > 12 and not _requested(cell.text)
                ), None)
                for cell_index, cell in enumerate(row.cells):
                    cell_identity = cell._tc
                    if cell_identity in seen_cells:
                        continue
                    seen_cells.add(cell_identity)
                    for paragraph in cell.paragraphs:
                        if paragraph.text.strip():
                            yield paragraph.text.strip(), (
                                f"DOCX table cell (table={table_index}, row={row_index}, "
                                f"cell={cell_index})"
                            ), row_context
    else:
        workbook = load_workbook(path, read_only=True, data_only=False)
        try:
            sheet = workbook.active
            for row in sheet.iter_rows():
                for cell in row:
                    if isinstance(cell.value, str) and cell.value.strip():
                        yield cell.value.strip(), (
                            f"XLSX cell (sheet={workbook.index(sheet)}, "
                            f"row={cell.row - 1}, column={cell.column - 1})"
                        ), None
        finally:
            workbook.close()


def detect_attachment_requests(
        path: Path, fields: list[DocumentField],
) -> tuple[AttachmentRequest, ...]:
    """Report explicit file requests only; never infer one from a Yes answer."""
    by_location: dict[str, int] = {}
    by_row: dict[tuple[str, int, int], set[int]] = {}
    for field in fields:
        if field.paragraph_index is not None:
            location = f"DOCX paragraph {field.paragraph_index}"
        elif field.table_index is not None:
            location = (
                f"DOCX table cell (table={field.table_index}, row={field.row_index}, "
                f"cell={field.cell_index})"
            )
        elif field.sheet_index is not None:
            location = (
                f"XLSX cell (sheet={field.sheet_index}, row={field.row_index}, "
                f"column={field.column_index})"
            )
        else:
            location = None
        if location is not None:
            by_location.setdefault(location, field.field_index)
        if field.table_index is not None and field.row_index is not None:
            by_row.setdefault(("docx", field.table_index, field.row_index), set()).add(field.field_index)
        if field.sheet_index is not None and field.row_index is not None:
            by_row.setdefault(("xlsx", field.sheet_index, field.row_index), set()).add(field.field_index)
        for option in field.options:
            if option.table_index is not None and option.row_index is not None:
                by_row.setdefault(("docx", option.table_index, option.row_index), set()).add(field.field_index)

    tasks = []
    seen: set[tuple[str, str]] = set()
    for text, location, context in _visible_text(path):
        for line in text.splitlines():
            instruction = " ".join(line.split())
            if not _requested(instruction):
                continue
            key = (location, instruction.casefold())
            if key in seen:
                continue
            seen.add(key)
            # A bilingual cell often repeats the same generic "provide a copy"
            # instruction in German and English. It is one requested file.
            earlier_copy = next((index for index, task in enumerate(tasks)
                                 if task.location == location
                                 and re.search(r"\b(?:copy|kopie)\b", task.instruction, re.I)), None)
            if earlier_copy is not None and re.search(r"\b(?:copy|kopie)\b", instruction, re.I):
                tasks[earlier_copy] = replace(
                    tasks[earlier_copy],
                    instruction=f"{tasks[earlier_copy].instruction.rstrip(' /')} / {instruction}",
                )
                continue
            related = by_location.get(location)
            if related is None:
                coordinates = re.search(r"(?:table|sheet)=(\d+), row=(\d+)", location)
                if coordinates:
                    kind = "docx" if location.startswith("DOCX") else "xlsx"
                    indexes = by_row.get((kind, int(coordinates[1]), int(coordinates[2])), set())
                    if len(indexes) == 1:
                        related = next(iter(indexes))
            tasks.append(AttachmentRequest(
                task_id=f"attachment-{len(tasks) + 1}", instruction=instruction, location=location,
                field_index=related, context=context if context != instruction else None,
                conditional=bool(re.search(r"\b(?:if\s+yes|wenn\s+ja)\b", instruction, re.I)),
            ))
    return tuple(tasks)
