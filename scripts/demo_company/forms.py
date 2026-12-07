"""Write each demo questionnaire twice, blank and filled, plus its answer key.

Both versions come from one function, so every answer position has the same ID
in both files. The filled version takes its answers from the demo Knowledge,
exactly as the application would resolve them for the form's setup. The
scorecard's own key builder then compares the two files (``evaluation/answer_keys.py``).
"""

from datetime import date, datetime
import json
from pathlib import Path
import re
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from docx import Document as new_document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from docx.shared import Pt
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.worksheet.datavalidation import DataValidation

from knowledge.base import compile_knowledge, load_knowledge_base, resolve_context
from knowledge.locations import knowledge_path
from models.knowledge import RoleReference
from questionnaire.service import setup_roles
from scripts.demo_company.form_specs import FORMS, Form

FORM_DATE = date(2026, 12, 3)           # the day the filled versions were "filled in"
FORM_TIME = datetime(2026, 12, 3)
YES_WORDS, NO_WORDS = {"yes", "ja"}, {"no", "nein"}
PLACEHOLDER = "Klicken Sie hier, um Text einzugeben."
FILL_LINE = "_" * 30


def form_answers(knowledge, form: Form) -> dict[str, str]:
    """What the application resolves from Knowledge for this form's setup, by meaning ID."""
    profile_id, roles = setup_roles(knowledge, respondent_id=form.respondent, product_id=form.product)
    overrides = {**roles, "signer": RoleReference(kind="person", id=form.signer), "market": None}
    context = resolve_context(knowledge, profile_id, role_overrides=overrides, language=form.language,
                              as_of=FORM_DATE, completion_date=FORM_DATE)
    return {candidate.id: candidate.value for candidate in compile_knowledge(knowledge, context)}


class Filler:
    """Looks up the answer of one row; ``None`` everywhere when writing the blank version."""

    def __init__(self, answers: dict[str, str] | None):
        self.answers = answers

    def text(self, meaning: str | None) -> str:
        if self.answers is None or meaning is None:
            return ""
        if meaning not in self.answers:
            raise ValueError(f"Knowledge gives no answer for {meaning}; leave the row's meaning empty instead.")
        return self.answers[meaning]

    def yes(self, meaning: str | None) -> bool | None:
        """True or False when Knowledge answers the Yes/No question, None when it stays blank."""
        value = self.text(meaning).casefold()
        return True if value in YES_WORDS else False if value in NO_WORDS else None


def _rows(form: Form):
    """Rows grouped into sections: (heading, [rows])."""
    sections, current = [], None
    for row in form.rows:
        if row[0] == "h":
            current = (row[1], [])
            sections.append(current)
        else:
            current[1].append(row)
    return sections


# ---- Word ---------------------------------------------------------------------------

def _checkbox(paragraph, caption: str, ticked: bool) -> None:
    paragraph._p.append(parse_xml(
        f'<w:sdt {nsdecls("w", "w14")}><w:sdtPr><w14:checkbox><w14:checked w14:val="{int(ticked)}"/>'
        f'</w14:checkbox></w:sdtPr><w:sdtContent><w:r><w:t>{"☒" if ticked else "☐"}</w:t></w:r></w:sdtContent></w:sdt>'))
    paragraph.add_run(f" {caption}   ")


def _text_control(paragraph, value: str) -> None:
    shown, text = ("", value) if value else ("<w:showingPlcHdr/>", PLACEHOLDER)
    paragraph._p.append(parse_xml(
        f'<w:sdt {nsdecls("w")}><w:sdtPr>{shown}<w:text/></w:sdtPr>'
        f'<w:sdtContent><w:r><w:t xml:space="preserve">{text}</w:t></w:r></w:sdtContent></w:sdt>'))


def _yes_no_captions(form: Form) -> tuple[str, str]:
    return {"word_table": ("Ja / Yes", "Nein / No"), "word_controls": ("Ja", "Nein")}.get(form.kind, ("Yes", "No"))


def _word_answer_cell(cell, form: Form, kind: str, meaning, fill: Filler) -> None:
    paragraph = cell.paragraphs[0]
    if kind == "c":
        yes_caption, no_caption = _yes_no_captions(form)
        answer = fill.yes(meaning)
        _checkbox(paragraph, yes_caption, answer is True)
        _checkbox(paragraph, no_caption, answer is False)
    elif form.kind == "word_controls" and kind == "t":
        _text_control(paragraph, fill.text(meaning))
    elif kind == "t":
        paragraph.add_run(fill.text(meaning))


def _word_tables(document, form: Form, fill: Filler) -> None:
    for heading, rows in _rows(form):
        document.add_heading(heading, level=2)
        if rows and rows[0][0] == "grid":
            _, headings, grid_rows = rows[0]
            table = document.add_table(rows=1, cols=len(headings), style="Table Grid")
            for cell, text in zip(table.rows[0].cells, headings):
                cell.text = text
            for label, meanings in grid_rows:
                cells = table.add_row().cells
                cells[0].text = label
                for cell, meaning in zip(cells[1:], meanings):
                    _word_answer_cell(cell, form, "t", meaning, fill)
            continue
        table = document.add_table(rows=0, cols=2, style="Table Grid")
        for row in rows:
            cells = table.add_row().cells
            cells[0].text = row[1]
            if row[0] != "sign":
                _word_answer_cell(cells[1], form, row[0], row[2], fill)


def _word_lines(document, form: Form, fill: Filler) -> None:
    """Writing lines ("Name: ____") and "Yes ( ) No ( )" markers; the emergency contacts as a table."""
    for heading, rows in _rows(form):
        document.add_heading(heading, level=2)
        for row in rows:
            if row[0] == "grid":
                _, headings, grid_rows = row
                table = document.add_table(rows=1, cols=len(headings), style="Table Grid")
                for cell, text in zip(table.rows[0].cells, headings):
                    cell.text = text
                for label, meanings in grid_rows:
                    cells = table.add_row().cells
                    cells[0].text = label
                    for cell, meaning in zip(cells[1:], meanings):
                        cell.text = fill.text(meaning)
            elif row[0] == "c":
                answer = fill.yes(row[2])
                # The caption comes before its marker: "Yes ( )   No ( )".
                document.add_paragraph(f"{row[1]}   Yes ({'X' if answer is True else ' '})   "
                                       f"No ({'X' if answer is False else ' '})")
            else:
                value = fill.text(row[2]) if row[0] == "t" else ""
                colon = "" if row[1].endswith("?") else ":"
                document.add_paragraph(f"{row[1]}{colon} {value or FILL_LINE}")


def write_word(form: Form, path: Path, fill: Filler) -> None:
    document = new_document()
    document.styles["Normal"].font.size = Pt(10)
    properties = document.core_properties
    properties.author, properties.title = "Fictional demo", form.title
    properties.created = properties.modified = FORM_TIME
    document.add_heading(form.title, level=1)
    document.add_paragraph("Fictional demo questionnaire. Please answer every question.")
    (_word_lines if form.kind == "word_lines" else _word_tables)(document, form, fill)
    document.save(path)


# ---- Excel --------------------------------------------------------------------------

def _excel_sheet(sheet, form: Form, fill: Filler) -> None:
    bold = Font(bold=True)
    sheet.append([form.title])
    sheet["A1"].font = Font(bold=True, size=14)
    sheet.column_dimensions["A"].width = 48
    sheet.column_dimensions["B"].width = 50
    sheet.sheet_properties.pageSetUpPr.fitToPage = True       # print one page wide
    sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
    yes_no = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
    sheet.add_data_validation(yes_no)
    for heading, rows in _rows(form):
        sheet.append([])
        sheet.append([heading])
        sheet.cell(sheet.max_row, 1).font = bold
        for row in rows:
            kind, label = row[0], row[1]
            if kind == "box":
                for number, (caption, meaning) in enumerate(row[2]):
                    sheet.append([label if number == 0 else None, fill.yes(meaning) is True, caption])
            elif kind == "c" and form.kind == "excel_boxes":
                answer = fill.yes(row[2])
                sheet.append([label, "Ja", answer is True, "Nein", answer is False])
            elif kind == "c":
                answer = fill.yes(row[2])
                sheet.append([label, None if answer is None else ("Yes" if answer else "No")])
                yes_no.add(sheet.cell(sheet.max_row, 2))
            else:
                sheet.append([label, fill.text(row[2]) if kind == "t" else None])


def write_excel(form: Form, path: Path, fill: Filler) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "Fragebogen" if form.language == "de" else "Questionnaire"
    _excel_sheet(sheet, form, fill)
    notes = book.create_sheet("Hinweise" if form.language == "de" else "Instructions")
    notes.append(["Fictional demo questionnaire. Answer on the first sheet."])
    book.properties.creator = "Fictional demo"
    book.properties.created = book.properties.modified = FORM_TIME
    book.active = 0
    book.save(path)


# ---- Both versions and the key ------------------------------------------------------

def _same_bytes_every_build(path: Path) -> None:
    """Give every part of the saved file the same zip date, so a rebuild changes nothing in Git."""
    with ZipFile(path) as saved:
        parts = [(item.filename, saved.read(item)) for item in saved.infolist()]
    stamp = FORM_TIME.strftime("%Y-%m-%dT%H:%M:%SZ").encode()
    parts = [(name, re.sub(rb"(<dcterms:modified[^>]*>)[^<]*", rb"\g<1>" + stamp, data)
              if name == "docProps/core.xml" else data) for name, data in parts]  # openpyxl writes "now"
    with ZipFile(path, "w") as rewritten:
        for name, data in parts:
            rewritten.writestr(ZipInfo(name, date_time=FORM_TIME.timetuple()[:6]), data, ZIP_DEFLATED)


def form_paths(folder: Path, form: Form) -> tuple[Path, Path]:
    suffix = ".xlsx" if form.kind.startswith("excel") else ".docx"
    return folder / f"{form.file}_Blank{suffix}", folder / f"{form.file}_Filled{suffix}"


def write_forms(knowledge, folder: Path) -> list[Path]:
    """Write the blank and the filled version of every form into ``folder``."""
    folder.mkdir(parents=True, exist_ok=True)
    written = []
    for form in FORMS:
        writer = write_excel if form.kind.startswith("excel") else write_word
        blank, filled = form_paths(folder, form)
        writer(form, blank, Filler(None))
        writer(form, filled, Filler(form_answers(knowledge, form)))
        for path in (blank, filled):
            _same_bytes_every_build(path)
        written += [blank, filled]
    return written


def form_key(form: Form, folder: Path, knowledge_values) -> dict:
    """The scorecard's own key builder compares the two versions; the form's setup is added."""
    from evaluation.answer_keys import build_key
    blank, filled = form_paths(folder, form)
    key = build_key(form.name, blank, filled, held_out=form.held_out, knowledge_values=knowledge_values)
    key.update({
        "blank_file": f"examples/{blank.name}", "reference_file": f"examples/{filled.name}",
        "status": "generated", "reference_date": FORM_DATE.isoformat(), "signer": form.signer,
        "product": form.product or "none",
        "notes": ("Generated from the demo Knowledge by scripts/demo_company/forms.py: the filled version "
                  "holds what the application should answer. Blank rows in it are deliberate: Knowledge "
                  "supports no answer there (see form_specs.py)."),
        **({"respondent": form.respondent} if form.respondent else {})})
    return key


def key_json(key: dict) -> str:
    """The same layout as ``evaluation.answer_keys.save_key``."""
    return json.dumps(key, ensure_ascii=False, indent=1) + "\n"


def write_all(demo_root: Path) -> None:
    """Questionnaires into ``examples/``, their keys into ``evaluation/keys/``."""
    from evaluation.answer_keys import current_fact_values
    knowledge = load_knowledge_base(knowledge_path(demo_root))
    folder = demo_root / "examples"
    written = write_forms(knowledge, folder)
    keys = demo_root / "evaluation" / "keys"
    keys.mkdir(parents=True, exist_ok=True)
    values = current_fact_values(knowledge)
    for form in FORMS:
        (keys / f"{form.name}.json").write_text(key_json(form_key(form, folder, values)), encoding="utf-8")
    print(f"Wrote {len(written)} questionnaires and {len(FORMS)} answer keys.")


def main() -> None:
    """Rewrite only the questionnaires and keys (``build.py`` also rewrites the PDFs)."""
    from scripts.demo_company.build import DEMO_ROOT
    write_all(DEMO_ROOT)


if __name__ == "__main__":
    main()
