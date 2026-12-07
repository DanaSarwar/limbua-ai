"""Local editor demo with fictional records and explicit simulated suggestions.

No model request is possible in this process. Real uploads are disabled; use
the two sample buttons. The normal Limbua AI server is not stopped or changed.
"""

import argparse
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from docx.shared import RGBColor
from fastapi import HTTPException
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
import uvicorn

from models.knowledge import KnowledgeBase
from models.processing import ProcessingRequest
from questionnaire.service import prepare_assisted_questionnaire
from ingestion.inventory import inventory_document
from tests.agent_fixtures import complete_agent_replies
from tests.test_discovery import demo_knowledge, FakeClient, combined_replies
from tests.test_docx_parser import add_checkbox
from web import onlyoffice
import web.app as web_app


def example_knowledge():
    """Reuse the maintained fictional fixture, adding a fictional company name."""
    document = demo_knowledge().model_dump(mode="json", by_alias=True)
    document["catalog"]["topics"]["organization"] = {"label": "Company"}
    document["facts"]["demo.name"] = {
        **document["facts"]["demo.email"], "predicate": "organization.legal_name",
        "value": {"type": "text", "data": "Example Foods Ltd"},
    }
    for identifier, value in (("demo.policy", True), ("demo.backup", False)):
        document["facts"][identifier] = {
            **document["facts"]["demo.email"], "predicate": identifier + ".approved",
            "value": {"type": "boolean", "data": value},
        }
    document["intents"]["organization.legal_name"] = {
        "label": "Company name", "category": "organization", "questions": {"en": ["Company name"]},
        "selector": {"subject_role": "manufacturer", "predicate": "organization.legal_name"},
        "response_type": "text", "semantics": {"topic": "organization", "answer_kind": "text"},
    }
    return KnowledgeBase.model_validate(document)


def make_example(path: Path):
    rows = [("Company name", ""), ("Quality contact email", ""),
            ("Describe the procedure requested by this customer", ""),
            ("Existing response", "Preserve this existing answer"),
            ("Additional customer requirement", "")]
    if path.suffix == ".docx":
        document = Document()
        document.styles["Normal"].font.name = "Arial"
        document.styles["Normal"].font.size = Pt(11)
        document.sections[0].left_margin = Inches(0.7)
        document.sections[0].right_margin = Inches(0.7)
        title = document.add_heading("Supplier questionnaire", 0)
        document.styles["Title"].font.name = "Arial"
        document.styles["Title"].font.color.rgb = RGBColor(0, 0, 0)
        border = OxmlElement("w:pBdr")
        bottom = OxmlElement("w:bottom")
        bottom.set(qn("w:val"), "nil")
        border.append(bottom)
        title._p.get_or_add_pPr().append(border)
        document.add_paragraph("Complete the responses below. Existing answers should remain intact.")
        table = document.add_table(rows=len(rows), cols=2)
        table.style = "Table Grid"
        for row, values in zip(table.rows, rows):
            for cell, value in zip(row.cells, values):
                cell.text = value
        document.add_paragraph("Is the quality policy approved?")
        for label in ("Yes", "No", "N/A"):
            add_checkbox(document.add_paragraph(), label)
        document.add_paragraph("Is a separate backup policy approved? Yes ( )   No ( )   N/A ( )")
        document.add_paragraph("Extra notes: ___________________________________")
        paragraph = document.add_paragraph()
        paragraph.add_run("Quality email: __").bold = True
        paragraph.add_run("___   Recall rehearsal cadence: ..").italic = True
        paragraph.add_run("...")
        document.save(str(path))
    else:
        workbook = Workbook()
        sheet = workbook.worksheets[0]
        sheet.title = "Questionnaire"
        sheet.append(["Question", "Answer"])
        for row in rows:
            sheet.append(row)
        sheet["A8"] = "Merged response area"
        sheet.merge_cells("B8:D8")
        sheet["A10"] = "Existing formula"
        sheet["B10"] = "=1+2"
        sheet.column_dimensions["A"].width = 55
        sheet.column_dimensions["B"].width = 45
        for number, row in enumerate(sheet.iter_rows(min_row=1, max_row=8, max_col=2), start=1):
            for cell in row:
                cell.alignment = Alignment(vertical="center", wrap_text=True)
                cell.border = Border(bottom=Side(style="thin", color="D5DED8"))
                cell.font = Font(name="Arial", size=11)
            sheet.row_dimensions[number].height = 36
        for cell in sheet[1]:
            cell.fill = PatternFill("solid", fgColor="E8EEEA")
            cell.font = Font(name="Arial", size=11, bold=True)
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth = 1
        sheet.page_setup.fitToHeight = 1
        sheet.print_area = "A1:D10"
        workbook.create_sheet("Additional worksheet")["A1"] = "Manual editing is available here too."
        workbook.save(path)
        workbook.close()


def simulated_interpretation(path: Path):
    """Declared fictional proposals to exercise the real Assisted service, offline."""
    inventory = inventory_document(path)
    proposals = []
    source_by_id = {source.source_id: source for source in inventory.sources}
    choices = {"Company name": ["organization.legal_name"], "Quality contact email": ["quality.email"]}
    for target in inventory.targets:
        coordinates = dict(target.coordinates)
        column = coordinates.get("cell_index", coordinates.get("column_index"))
        if target.kind.value != "blank_text" or column != 1 or "cell_paragraph_index" in coordinates:
            continue
        question = next((source for source in inventory.sources
                         if dict(source.coordinates).get("row_index") == coordinates.get("row_index")
                         and dict(source.coordinates).get("cell_index", dict(source.coordinates).get("column_index")) == 0
                         and "cell_paragraph_index" not in dict(source.coordinates)), None)
        if question and question.text != "Existing response":
            proposals.append({"question_source_ids": [question.source_id], "target_ids": [target.target_id],
                              "knowledge_ids": choices.get(question.text, []), "answer_type": "text", "confidence": 1.0})
    # The fictional sample above explicitly declares one native group and one
    # parenthesized group. This is a simulated reply, not production discovery.
    groups = [[target for target in inventory.targets if target.kind.value == kind]
              for kind in ('native_checkbox', 'parenthesized_marker')]
    for group in groups:
        if not group:
            continue
        question = (f"p{dict(source_by_id[group[0].source_id].coordinates)['paragraph_index'] - 1}"
                    if group[0].kind.value == "native_checkbox" else group[0].source_id)
        if question not in source_by_id:
            continue
        proposals.append({"question_source_ids": [question], "target_ids": [target.target_id for target in group],
                          "knowledge_ids": ["facts.demo.policy" if group[0].kind.value == "native_checkbox" else "facts.demo.backup"],
                          "answer_type": "single_choice", "confidence": 1.0})
    slots = [target for target in inventory.targets if target.kind.value == "text_placeholder"
             and source_by_id[target.source_id].text.startswith("Quality email:")]
    for target, identifier in zip(slots, ("quality.email", "recall.frequency")):
        proposals.append({"question_source_ids": [target.source_id], "target_ids": [target.target_id],
                          "knowledge_ids": [identifier], "answer_type": "text", "confidence": 1.0})
    return proposals


def simulated_client(path: Path):
    """Declare all three fictional steps; never contact a real model."""
    return FakeClient(complete_agent_replies(combined_replies(simulated_interpretation(path))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8011)
    args = parser.parse_args()
    settings = onlyoffice.load_editor_settings()
    if settings is None:
        raise SystemExit("Start the local ONLYOFFICE service first.")
    onlyoffice.check_editor_ready(settings)
    demo_settings = onlyoffice.EditorSettings(settings.server_url,
        settings.app_url.rsplit(":", 1)[0] + f":{args.port}", settings.secret)
    onlyoffice.load_editor_settings = lambda: demo_settings
    knowledge = example_knowledge()
    # The preview is a separate process with an injected fictional knowledge source.
    web_app._browser_knowledge = lambda: knowledge
    from questionnaire import service
    service.load_knowledge_base = lambda: knowledge.model_copy(deep=True)
    original_health = web_app.health
    for route in web_app.app.routes:
        if isinstance(route, APIRoute) and route.path == "/api/health":
            route.dependant.call = lambda: {**original_health(), "model_key_configured": True,
                "document_editor": True, "prototype_demo": True,
                "knowledge_saving": False, "knowledge_history": False}
    @web_app.app.middleware("http")
    async def protect_company_records(request, call_next):
        if request.method == "POST" and request.url.path == "/api/reviews":
            return JSONResponse({"detail": "This fictional demo accepts only its sample buttons; real uploads are disabled."}, status_code=403)
        if (request.url.path.startswith("/api/history/") or
                request.method != "GET" and request.url.path.startswith("/api/knowledge/")):
            return JSONResponse({"detail": "Company maintenance is disabled in this fictional editor demo."}, status_code=403)
        return await call_next(request)
    async def no_real_uploads(_request, **_kwargs):
        raise ValueError("This editor demo accepts only its two fictional examples. Use the normal app for real questionnaires.")
    web_app.prepare_assisted_with_model = no_real_uploads

    @web_app.app.post("/api/editor-demo/reviews/{suffix}")
    async def open_example(suffix: str):
        if suffix not in {"docx", "xlsx"}:
            raise HTTPException(404, "Example not found.")
        directory = TemporaryDirectory(prefix="limbua-office-demo-")
        source = Path(directory.name) / ("example." + suffix)
        make_example(source)
        request = ProcessingRequest(source, Path(directory.name) / ("reviewed." + suffix),
                                    profile_id="demo", as_of=date.today())
        prepared = await prepare_assisted_questionnaire(request,
            client=simulated_client(source))
        session = web_app.ReviewSession(prepared, directory, "Supplier questionnaire example." + suffix)
        session.attachments = {task.task_id: web_app.AttachmentState() for task in prepared.attachments}
        with web_app._sessions_lock:
            web_app._sessions[prepared.review_id] = session
        return web_app._review_json(session)

    # The demo-only route must precede the compiled frontend's catch-all mount.
    web_app.app.router.routes.insert(0, web_app.app.router.routes.pop())
    print(f"Fictional editor demo: http://127.0.0.1:{args.port} (no AI requests)")
    uvicorn.run(web_app.app, host="127.0.0.1", port=args.port, log_level="warning", access_log=False)


if __name__ == "__main__":
    main()
