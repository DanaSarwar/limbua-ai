"""A Yes from an exact quote of a text fact: checked by Python, never a No."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from docx import Document

from knowledge.base import resolve_context
from models.interpretation import RequestedAnswer
from models.knowledge import KnowledgeBase
from models.processing import ProcessingRequest
from models.review import ProposalStatus
from questionnaire.affirmation import affirmation_issue, affirmed_candidate
from questionnaire.assistant_knowledge import prepare_assistant_knowledge
from questionnaire.service import prepare_assisted_questionnaire
from tests.agent_fixtures import keep_fixture, request_payload, verify_fixture
from tests.test_discovery import FakeClient, combined_reply, demo_knowledge

RECEIVING = ("Incoming goods are checked against documented specifications on arrival. "
             "Samples are tested only on customer request.")


def receiving_knowledge():
    """Demo Knowledge plus one text fact that describes a practice."""
    data = demo_knowledge().model_dump(mode="json", by_alias=True)
    data["facts"]["demo.receiving"] = {**data["facts"]["demo.frequency"], "predicate": "receiving.checks",
                                       "value": {"type": "text", "data": RECEIVING}}
    data["intents"]["receiving.checks"] = {
        "label": "Incoming goods checks", "category": "traceability",
        "questions": {"en": ["How are incoming goods checked?"]},
        "selector": {"subject_role": "manufacturer", "predicate": "receiving.checks"},
        "response_type": "text", "semantics": {"topic": "traceability", "answer_kind": "description"}}
    return KnowledgeBase.model_validate(data)


def status_origin(quote, *identifiers, kind="status"):
    return SimpleNamespace(field_index=0, affirming_quote=quote, knowledge_ids=identifiers,
                           request=RequestedAnswer(kind=kind, subject_role="manufacturer"))


class AffirmationCheckTests(unittest.TestCase):
    def setUp(self):
        knowledge = receiving_knowledge()
        context = resolve_context(knowledge, "demo", as_of=date(2026, 11, 27))
        self.candidates = {item.id: item for item in prepare_assistant_knowledge(knowledge, context).candidates}

    def test_exact_words_of_the_fact_confirm_a_yes(self):
        origin = status_origin("Incoming goods are checked against documented specifications", "receiving.checks")
        self.assertIsNone(affirmation_issue(origin, self.candidates))
        derived = affirmed_candidate(origin, self.candidates)
        self.assertEqual((derived.value, derived.response_type), ("Yes", "boolean"))
        self.assertEqual(derived.component_fact_ids, ["demo.receiving"])     # still the real fact

    def test_words_that_are_not_in_the_fact_are_refused(self):
        origin = status_origin("Incoming goods are tested in an accredited laboratory", "receiving.checks")
        self.assertEqual(affirmation_issue(origin, self.candidates), "affirming_quote_not_in_fact")

    def test_a_limited_sentence_cannot_confirm_a_plain_yes(self):
        # "only on customer request" limits the practice, even if the quote leaves "only" out.
        origin = status_origin("Samples are tested", "receiving.checks")
        self.assertEqual(affirmation_issue(origin, self.candidates), "affirming_quote_limited")

    def test_a_quote_needs_a_few_words(self):
        origin = status_origin("Incoming goods", "receiving.checks")
        self.assertEqual(affirmation_issue(origin, self.candidates), "affirming_quote_too_short")

    def test_only_a_status_question_and_one_text_fact_qualify(self):
        quote = "Incoming goods are checked"
        self.assertEqual(affirmation_issue(status_origin(quote, "receiving.checks", kind="description"),
                                           self.candidates), "affirming_quote_requires_status_question")
        self.assertEqual(affirmation_issue(status_origin(quote, "receiving.checks", "recall.frequency"),
                                           self.candidates), "affirming_quote_requires_one_text_fact")


class AffirmationPreparationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.source = Path(self.temporary.name) / "source.docx"
        document = Document()
        for text in ("Are incoming goods checked on arrival?", ""):
            document.add_paragraph(text)
        document.save(self.source)
        self.knowledge = receiving_knowledge()

    async def prepare(self, quote):
        field = {"question_source_ids": ["p0"], "target_ids": ["p1.text"], "answer_type": "text",
                 "confidence": .99, "knowledge_ids": ["receiving.checks"],
                 "request": {"kind": "status", "subject_role": "manufacturer"}, "yes_quote": quote}
        request = ProcessingRequest(self.source, self.source.with_name("output.docx"),
                                    profile_id="demo", as_of=date(2026, 11, 27))
        self.client = FakeClient([combined_reply([field]), keep_fixture, verify_fixture])
        return await prepare_assisted_questionnaire(request, client=self.client, knowledge=self.knowledge)

    async def test_a_valid_quote_answers_yes_from_the_text_fact(self):
        prepared = await self.prepare("Incoming goods are checked against documented specifications on arrival")
        row = prepared.fields[0]
        self.assertEqual((row.status, row.proposed_value), (ProposalStatus.PROPOSED, "Yes"))
        # The final check sees the quote beside the text fact it comes from.
        verification = request_payload(self.client.calls[-1])
        mapping = verification["inspection"]["questions"][0]["mapping"]
        self.assertEqual(mapping["yes_quote"],
                         "Incoming goods are checked against documented specifications on arrival")

    async def test_without_a_valid_quote_the_text_fact_never_answers_the_yes_no_question(self):
        prepared = await self.prepare("Incoming goods are always inspected by a laboratory")
        self.assertNotEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        self.assertNotIn(RECEIVING, str(prepared.fields[0].proposed_value))


if __name__ == "__main__":
    unittest.main()
