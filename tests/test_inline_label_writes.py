"""Two labels on one tab-separated line can both receive their answers.

Example: "Completed by:<tab>Date:". The reader also keeps each label as its own
text segment; writing changes those segments together with the paragraph, and
the read-back must accept that while still comparing the paragraph exactly.
"""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from docx import Document

from models.processing import ProcessingRequest
from models.review import ProposalStatus, ReviewAction, ReviewApproval, ReviewDecision
from questionnaire.service import export_reviewed_questionnaire, prepare_assisted_questionnaire
from tests.agent_fixtures import keep_fixture, verify_fixture
from tests.test_discovery import FakeClient, combined_reply, demo_knowledge


def answer(target, knowledge_id):
    return {"question_source_ids": [target.split(".label_end")[0]], "target_ids": [target], "answer_type": "text",
            "confidence": .99, "knowledge_ids": [knowledge_id],
            "request": {"kind": "other", "subject_role": "manufacturer"}}


class TabSeparatedLabelTests(unittest.IsolatedAsyncioTestCase):
    async def test_both_labels_on_one_line_are_written_and_read_back(self):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "form.docx"
            document = Document()
            paragraph = document.add_paragraph()
            paragraph.add_run("Recall interval:")
            paragraph.add_run().add_tab()
            paragraph.add_run("Quality email:")
            document.save(source)
            knowledge = demo_knowledge()
            request = ProcessingRequest(source, Path(temporary) / "output.docx", profile_id="demo",
                                        as_of=date(2026, 11, 5))
            reply = combined_reply([answer("p0.seg0.label_end", "recall.frequency"),
                                    answer("p0.seg1.label_end", "quality.email")])
            prepared = await prepare_assisted_questionnaire(
                request, client=FakeClient([reply, keep_fixture, verify_fixture]), knowledge=knowledge)
            self.assertEqual([row.status for row in prepared.fields], [ProposalStatus.PROPOSED] * 2)
            export_reviewed_questionnaire(prepared, ReviewApproval(prepared.review_id, tuple(
                ReviewDecision(row.field_index, ReviewAction.ACCEPT) for row in prepared.fields)), knowledge=knowledge)
            written = Document(request.output_path).paragraphs[0].text
            self.assertEqual(written, "Recall interval: Every year\tQuality email: qa@example.invalid")


if __name__ == "__main__":
    unittest.main()
