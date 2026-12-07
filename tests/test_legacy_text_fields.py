"""Old Word FORMTEXT input boxes are read, filled inside the box and read back."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

from ingestion.docx.form_fields import form_text_fields
from ingestion.inventory import inventory_document
from models.interpretation import NativeTargetKind
from models.processing import ProcessingRequest
from models.review import ProposalStatus, ReviewAction, ReviewApproval, ReviewDecision
from questionnaire.service import export_reviewed_questionnaire, prepare_assisted_questionnaire
from tests.agent_fixtures import keep_fixture, verify_fixture
from tests.test_discovery import FakeClient, combined_reply, demo_knowledge

BLANK = " " * 5   # what Word shows in an empty input box


def add_input_box(paragraph, result=BLANK, *, kind=None, max_length=None):
    """Append the runs of one legacy FORMTEXT field, as Word writes them."""
    settings = "".join((f'<w:type w:val="{kind}"/>' if kind else "",
                        f'<w:maxLength w:val="{max_length}"/>' if max_length else ""))
    runs = (
        f'<w:r {nsdecls("w")}><w:fldChar w:fldCharType="begin"><w:ffData><w:name w:val="Text1"/>'
        f'<w:enabled/><w:calcOnExit w:val="0"/><w:textInput>{settings}</w:textInput></w:ffData></w:fldChar></w:r>',
        f'<w:r {nsdecls("w")}><w:instrText xml:space="preserve"> FORMTEXT </w:instrText></w:r>',
        f'<w:r {nsdecls("w")}><w:fldChar w:fldCharType="separate"/></w:r>',
        f'<w:r {nsdecls("w")}><w:t xml:space="preserve">{result}</w:t></w:r>',
        f'<w:r {nsdecls("w")}><w:fldChar w:fldCharType="end"/></w:r>',
    )
    for run in runs:
        paragraph._p.append(parse_xml(run))


class LegacyTextFieldTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "form.docx"
        self.knowledge = demo_knowledge()

    def save(self, build):
        document = Document()
        build(document)
        document.save(self.source)
        return inventory_document(self.source)

    def boxes(self, inventory):
        return [target for target in inventory.targets if target.kind == NativeTargetKind.LEGACY_TEXT_FIELD]

    def test_an_empty_input_box_is_a_writable_answer_location(self):
        def build(document):
            add_input_box(document.add_paragraph("Recall interval: "))
        box, = self.boxes(self.save(build))
        self.assertEqual(box.target_id, "p0.legacy_text_field.0")
        self.assertTrue(box.writable)
        self.assertFalse(box.current_selected)
        self.assertEqual(box.text_span, (16, 16, ""))   # right after "Recall interval:"

    def test_answered_or_special_boxes_are_never_writable_blanks(self):
        def build(document):
            add_input_box(document.add_paragraph("Answered: "), "Existing answer")
            add_input_box(document.add_paragraph("Date: "), kind="date")
            add_input_box(document.add_paragraph("Total: "), kind="calculated")
        answered, dated, calculated = self.boxes(self.save(build))
        self.assertTrue(answered.current_selected)
        self.assertFalse(dated.writable)
        self.assertFalse(calculated.writable)

    def test_two_boxes_in_one_paragraph_stay_separate(self):
        def build(document):
            paragraph = document.add_paragraph("From ")
            add_input_box(paragraph)
            paragraph.add_run(" to ")
            add_input_box(paragraph)
        first, second = self.boxes(self.save(build))
        self.assertEqual((first.control_index, second.control_index), (0, 1))
        self.assertLess(first.text_span[0], second.text_span[0])

    async def prepare(self, box_target):
        request = ProcessingRequest(self.source, self.root / "output.docx", profile_id="demo", as_of=date(2026, 11, 5))
        reply = combined_reply([{"question_source_ids": ["p0"], "target_ids": [box_target], "answer_type": "text",
                                 "confidence": .99, "knowledge_ids": ["recall.frequency"],
                                 "request": {"kind": "other", "subject_role": "manufacturer"}}])
        client = FakeClient([reply, keep_fixture, verify_fixture])
        return request, await prepare_assisted_questionnaire(request, client=client, knowledge=self.knowledge)

    async def test_the_answer_is_written_inside_the_box_and_the_field_survives(self):
        def build(document):
            add_input_box(document.add_paragraph("State the recall exercise interval: "))
            document.add_paragraph("Next question")
        self.save(build)
        original = self.source.read_bytes()
        request, prepared = await self.prepare("p0.legacy_text_field.0")
        self.assertEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        self.assertEqual(prepared.fields[0].proposed_value, "Every year")
        export_reviewed_questionnaire(prepared, ReviewApproval(prepared.review_id, (
            ReviewDecision(prepared.fields[0].field_index, ReviewAction.ACCEPT),)), knowledge=self.knowledge)
        self.assertEqual(self.source.read_bytes(), original)
        paragraph = Document(request.output_path).paragraphs[0]
        box, = form_text_fields(paragraph._p)
        self.assertEqual(box.text, "Every year")
        self.assertTrue(box.complete)   # still a Word input box the customer can edit
        self.assertIn("FORMTEXT", "".join(node.text for node in paragraph._p.iter(qn("w:instrText"))))
        self.assertEqual(paragraph.text, "State the recall exercise interval: Every year")

    async def test_a_value_longer_than_the_box_allows_stays_blank(self):
        def build(document):
            add_input_box(document.add_paragraph("Interval: "), max_length=4)
        self.save(build)
        _, prepared = await self.prepare("p0.legacy_text_field.0")
        # The draft could not hold the value, so it is never offered as a suggestion.
        self.assertNotEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        with self.assertRaisesRegex(ValueError, "supported proposal"):
            export_reviewed_questionnaire(prepared, ReviewApproval(prepared.review_id, (
                ReviewDecision(prepared.fields[0].field_index, ReviewAction.ACCEPT),)), knowledge=self.knowledge)


if __name__ == "__main__":
    unittest.main()
