"""The preview uses fictional records and the actual preparation boundary."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, IsolatedAsyncioTestCase
from unittest.mock import patch

from models.processing import ProcessingRequest
from questionnaire.document_review import create_editable_draft, export_document_review
from questionnaire.service import prepare_assisted_questionnaire
from scripts.preview_document_editor import example_knowledge, make_example, simulated_client
from docx import Document


class EditorDemoTests(TestCase):
    def test_fictional_knowledge_does_not_depend_on_the_real_company_store(self):
        with patch("knowledge.base.load_knowledge_base", side_effect=AssertionError("No company data")):
            knowledge = example_knowledge()
        self.assertEqual(set(knowledge.catalog.entities), {"demo"})
        self.assertFalse(knowledge.catalog.people)


class AssistedEditorDemoTests(IsolatedAsyncioTestCase):
    async def test_both_assisted_examples_use_the_real_service_without_a_model_request(self):
        knowledge = example_knowledge()
        with TemporaryDirectory() as temporary:
            for suffix in ("docx", "xlsx"):
                directory = Path(temporary) / suffix
                directory.mkdir()
                source = directory / ("input." + suffix)
                make_example(source)
                original = source.read_bytes()
                with (
                    patch("questionnaire.discovery.create_discovery_client", side_effect=AssertionError("No model")),
                    patch("questionnaire.service.load_knowledge_base", side_effect=lambda: knowledge.model_copy(deep=True)),
                ):
                    client = simulated_client(source)
                    prepared = await prepare_assisted_questionnaire(
                        ProcessingRequest(source, directory / ("reviewed." + suffix), profile_id="demo", as_of=date(2026, 10, 14)),
                        client=client)
                    self.assertEqual(len(client.calls), 3)
                    draft = create_editable_draft(prepared, directory)
                    draft.seal("a" * 32)
                    export_document_review(prepared, draft, "a" * 32)
                self.assertEqual(prepared.processing_mode, "assisted")
                if suffix == "docx":
                    self.assertIn(("Yes",), [row.selected_options for row in prepared.fields])
                    self.assertIn(("No",), [row.selected_options for row in prepared.fields])
                    self.assertEqual(Document(draft.path).paragraphs[-1].text,
                                     "Quality email: qa@example.invalid   Recall rehearsal cadence: Every year")
                self.assertEqual(source.read_bytes(), original)
