"""A one-part plan that only repeats a direct text answer does not block it."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from docx import Document

from models.knowledge import KnowledgeBase
from models.processing import ProcessingRequest
from models.review import ProposalStatus
from questionnaire.service import prepare_assisted_questionnaire
from tests.agent_fixtures import keep_fixture, verify_fixture
from tests.test_discovery import FakeClient, combined_reply, demo_knowledge


def with_boolean(knowledge, identifier, value):
    """Add one fictional Yes/No fact (same shape as the document agent tests)."""
    data = knowledge.model_dump(mode="json", by_alias=True)
    data["facts"][identifier] = {**data["facts"]["demo.frequency"], "predicate": identifier,
                                 "value": {"type": "boolean", "data": value}}
    data["intents"][identifier] = {"label": identifier, "category": "traceability",
        "questions": {"en": [identifier]}, "selector": {"subject_role": "manufacturer", "predicate": identifier},
        "response_type": "boolean", "semantics": {"topic": "traceability", "answer_kind": "status"}}
    return KnowledgeBase.model_validate(data)


def wrapped(knowledge_id, quote, kind="other", answer_type="text"):
    """What the model sometimes returns: one fact inside a one-part 'all' plan."""
    return {"question_source_ids": ["p0"], "target_ids": ["p1.text"], "answer_type": answer_type,
            "confidence": .99, "knowledge_ids": [knowledge_id],
            "request": {"kind": kind, "subject_role": "manufacturer"},
            "answer_plan": {"operation": "all", "requirements": [{
                "source_ids": ["p0"], "quote": quote, "knowledge_ids": [knowledge_id],
                "expected": None, "confidence": .99}]}}


class DirectAnswerPlanTests(unittest.IsolatedAsyncioTestCase):
    async def prepare(self, question, field, knowledge):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "form.docx"
            document = Document()
            for text in (question, ""):
                document.add_paragraph(text)
            document.save(source)
            request = ProcessingRequest(source, Path(temporary) / "output.docx", profile_id="demo",
                                        as_of=date(2026, 11, 5))
            client = FakeClient([combined_reply([field]), keep_fixture, verify_fixture])
            return await prepare_assisted_questionnaire(request, client=client, knowledge=knowledge)

    async def test_a_wrapped_text_answer_is_still_proposed(self):
        prepared = await self.prepare("Recall exercise interval", wrapped("recall.frequency", "Recall exercise interval"),
                                      demo_knowledge())
        self.assertEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        self.assertEqual(prepared.fields[0].proposed_value, "Every year")

    async def test_expected_true_on_a_text_fact_is_also_just_the_direct_answer(self):
        field = wrapped("recall.frequency", "Recall exercise interval")
        field["answer_plan"]["requirements"][0]["expected"] = True
        prepared = await self.prepare("Recall exercise interval", field, demo_knowledge())
        self.assertEqual(prepared.fields[0].proposed_value, "Every year")

    async def test_expected_false_is_kept_so_a_negated_question_stays_protected(self):
        field = wrapped("recall.frequency", "Recall exercise interval")
        field["answer_plan"]["requirements"][0]["expected"] = False
        prepared = await self.prepare("Recall exercise interval", field, demo_knowledge())
        self.assertNotEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)

    async def test_a_yes_no_plan_keeps_its_strict_check(self):
        knowledge = with_boolean(demo_knowledge(), "quality.recall.tested", True)
        prepared = await self.prepare("Is the recall tested?",
                                      wrapped("quality.recall.tested", "Is the recall tested?", kind="status"),
                                      knowledge)
        self.assertNotEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        self.assertIn("answer_requirement_requires_boolean", {item.reason for item in prepared.diagnostics})


if __name__ == "__main__":
    unittest.main()
