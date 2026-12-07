"""Word content controls: seen through, filled in place and kept in the customer's file."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import zipfile

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn
from lxml import etree

from ingestion.docx.package import open_docx_document, save_docx_document
from ingestion.docx.text_spans import choice_label
from ingestion.inventory import inventory_document
from models.knowledge import KnowledgeBase
from models.processing import ProcessingRequest
from questionnaire.document_review import create_editable_draft
from questionnaire.service import prepare_assisted_questionnaire
from tests.agent_fixtures import keep_fixture, verify_fixture
from tests.test_discovery import FakeClient, combined_reply, demo_knowledge

PLACEHOLDER = "Click or tap here to enter text."


def text_control(text=PLACEHOLDER, *, placeholder=True, block=False):
    shown = "<w:showingPlcHdr/>" if placeholder else ""
    run = f'<w:r><w:rPr><w:rStyle w:val="PlaceholderText"/></w:rPr><w:t>{text}</w:t></w:r>'
    content = f"<w:p>{run}</w:p>" if block else run
    return parse_xml(f'<w:sdt {nsdecls("w")}><w:sdtPr>{shown}<w:text/></w:sdtPr>'
                     f'<w:sdtContent>{content}</w:sdtContent></w:sdt>')


def dropdown(items=("Oui / Yes", "Non / No")):
    entries = '<w:listItem w:value="Choose an item."/>' + "".join(
        f'<w:listItem w:displayText="{item}" w:value="{item}"/>' for item in items)
    return parse_xml(f'<w:sdt {nsdecls("w")}><w:sdtPr><w:showingPlcHdr/><w:dropDownList>{entries}'
                     f'</w:dropDownList></w:sdtPr><w:sdtContent><w:r><w:t>Choose an item.</w:t></w:r>'
                     f'</w:sdtContent></w:sdt>')


def build(path):
    """p0 question, p1 inline text control, a table whose answer cell is wrapped in a control,
    a body-level block control, a Yes/No dropdown and a control the customer already filled."""
    document = Document()
    document.add_paragraph("State the exercise interval")
    document.add_paragraph()._p.append(text_control())
    table = document.add_table(rows=1, cols=2)
    table.cell(0, 0).text = "Quality email"
    tc = table.rows[0]._tr.findall(qn("w:tc"))[1]
    wrapper = parse_xml(f'<w:sdt {nsdecls("w")}><w:sdtPr><w:showingPlcHdr/><w:text/></w:sdtPr>'
                        f'<w:sdtContent/></w:sdt>')
    tc.addprevious(wrapper)
    for paragraph in tc.findall(qn("w:p")):
        paragraph.append(parse_xml(f'<w:r {nsdecls("w")}><w:t>{PLACEHOLDER}</w:t></w:r>'))
    wrapper.find(qn("w:sdtContent")).append(tc)
    document.add_paragraph("Is there a recall procedure?")
    document.add_paragraph()._p.append(dropdown())
    document.add_paragraph("Customer reference")
    document.add_paragraph()._p.append(text_control("AZ-0008", placeholder=False))
    document.element.body.append(text_control(block=True))      # a body-level block control
    document.save(path)


def controls_in(path):
    root = etree.fromstring(zipfile.ZipFile(path).read("word/document.xml"))
    return root.findall(".//" + qn("w:sdt"))


class ContentControlReadingTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "form.docx"
        build(self.path)

    def test_a_cell_wrapped_in_a_control_is_seen_and_the_file_round_trips(self):
        document = open_docx_document(self.path)
        self.assertEqual(len(document.tables[0].rows[0].cells), 2)
        copy = Path(self.temporary.name) / "copy.docx"
        save_docx_document(document, copy)
        before = etree.tostring(etree.fromstring(zipfile.ZipFile(self.path).read("word/document.xml")), method="c14n")
        after = etree.tostring(etree.fromstring(zipfile.ZipFile(copy).read("word/document.xml")), method="c14n")
        self.assertEqual(before, after)

    def test_controls_become_answer_locations_and_a_filled_one_is_not_empty(self):
        targets = {target.target_id: target for target in inventory_document(self.path).targets}
        self.assertFalse(targets["p1.content_control.0"].current_selected)
        self.assertFalse(targets["t0.r0.c1.p0.content_control.0"].current_selected)
        self.assertTrue(targets["p5.content_control.0"].current_selected)            # "AZ-0008" stays
        items = [target.label for identifier, target in targets.items() if identifier.startswith("p3.content_control")]
        self.assertEqual(items, ["Oui / Yes", "Non / No"])                         # no placeholder entry
        self.assertIn("p6.content_control.0", targets)                               # body-level block control

    def test_bilingual_yes_no_items_are_read_as_yes_and_no(self):
        self.assertEqual([choice_label(label) for label in ("Oui / Yes", "Non/ No", "Yes / No")], ["Yes", "No", None])


class ControlPromptIsNotTheQuestionTests(unittest.TestCase):
    def test_answer_cells_with_prompts_take_the_row_label(self):
        """The scorecard names each answer slot by its label, never by "Click here to enter text."."""
        from ingestion.slots import read_layout
        with TemporaryDirectory() as folder:
            path = Path(folder) / "grid.docx"
            document = Document()
            table = document.add_table(rows=1, cols=3)
            table.cell(0, 0).text = "Milk"
            for column in (1, 2):
                table.cell(0, column).paragraphs[0]._p.append(text_control())
            document.save(path)
            questions = {slot.slot_id: slot.question for slot in read_layout(path).text_slots}
        self.assertEqual(questions, {"t0.r0.c1": "Milk", "t0.r0.c2": "Milk"})


class ContentControlFillingTests(unittest.IsolatedAsyncioTestCase):
    async def test_values_and_a_list_item_are_written_inside_the_controls(self):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "form.docx"
            build(source)
            data = demo_knowledge().model_dump(mode="json", by_alias=True)
            data["facts"]["recall.procedure"] = {**data["facts"]["demo.frequency"], "predicate": "recall.procedure",
                                                 "value": {"type": "boolean", "data": True}}
            data["intents"]["recall.procedure"] = {"label": "Recall procedure exists", "category": "traceability",
                "questions": {"en": ["Is there a recall procedure?"]},
                "selector": {"subject_role": "manufacturer", "predicate": "recall.procedure"},
                "response_type": "boolean", "semantics": {"topic": "traceability", "answer_kind": "status"}}
            knowledge = KnowledgeBase.model_validate(data)
            request = ProcessingRequest(source, source.with_name("out.docx"), profile_id="demo", as_of=date(2026, 11, 5))
            proposals = [
                {"question_source_ids": ["p0"], "target_ids": ["p1.content_control.0"], "answer_type": "text",
                 "confidence": .99, "knowledge_ids": ["recall.frequency"], "request": {"kind": "other", "subject_role": "manufacturer"}},
                {"question_source_ids": ["t0.r0.c0"], "target_ids": ["t0.r0.c1.p0.content_control.0"], "answer_type": "text",
                 "confidence": .99, "knowledge_ids": ["quality.email"], "request": {"kind": "other", "subject_role": "manufacturer"}},
                {"question_source_ids": ["p2"], "target_ids": ["p3.content_control.0.item.1", "p3.content_control.0.item.2"],
                 "answer_type": "single_choice", "confidence": .99, "knowledge_ids": ["recall.procedure"],
                 "request": {"kind": "status", "subject_role": "manufacturer"}},
            ]
            client = FakeClient([combined_reply(proposals), keep_fixture, verify_fixture])
            prepared = await prepare_assisted_questionnaire(request, client=client, knowledge=knowledge)
            self.assertEqual([row.proposed_value for row in prepared.fields], ["Every year", "qa@example.invalid", "Yes"])
            folder = Path(temporary) / ("review-" + prepared.review_id)
            folder.mkdir()
            written = create_editable_draft(prepared, folder, knowledge=knowledge).path
            controls = controls_in(written)
            self.assertEqual(len(controls), len(controls_in(source)))        # every control is still there
            text = {"".join(node.text or "" for node in control.iter(qn("w:t"))): control for control in controls}
            for value in ("Every year", "qa@example.invalid", "Oui / Yes"):
                self.assertIn(value, text)
                self.assertIsNone(text[value].find(f"{qn('w:sdtPr')}/{qn('w:showingPlcHdr')}"))
            self.assertIn("AZ-0008", text)                                    # the customer's own value stays


if __name__ == "__main__":
    unittest.main()
