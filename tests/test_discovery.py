"""Offline contextual model access, grounded selection and transport regressions."""

from dataclasses import replace
from datetime import date
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
import tempfile
import unittest
from unittest.mock import patch

from docx import Document
from openpyxl import Workbook

from ingestion.inventory import inventory_document
from knowledge.base import resolve_context
from models.interpretation import NativeRegion, NativeSource, NativeTarget, NativeTargetKind
from models.knowledge import KnowledgeBase
from questionnaire.assistant_knowledge import prepare_assistant_knowledge
from questionnaire.discovery_payload import prepare_discovery_document, mapping_document_view


def demo_knowledge():
    """Fictional company records: a procedure, contact and historical variant."""
    fact = {
        "subject": {"kind": "entity", "id": "demo"},
        "predicate": "recall.frequency",
        "value": {"type": "text", "data": "Every year"},
        "evidence": [{"source_id": "record"}],
        "approval": {"status": "approved", "owner": "quality", "verified_on": "2026-01-01"},
    }
    email = {**fact, "predicate": "quality.email",
             "value": {"type": "text", "data": "qa@example.invalid"}}
    retired = {**fact, "value": {"type": "text", "data": "Previously weekly"},
               "approval": {"status": "retired", "owner": "quality"}}
    return KnowledgeBase.model_validate({
        "$schema": "https://example.invalid/knowledge.schema.json",
        "schema_version": "1.5.0",
        "metadata": {
            "knowledge_base_id": "demo", "title": "Demo knowledge", "updated_on": "2026-10-13",
            "governance": {
                "restricted_data_policy": "Restricted facts are manual answers.",
                "certification_policy": "Use current evidence.",
                "product_context_policy": "Keep the chosen product scope.",
            },
        },
        "catalog": {"entities": {"demo": {"name": "Demo Company", "entity_type": "legal_entity"}},
                    "sites": {}, "products": {},
                    "topics": {"traceability": {"label": "Traceability"}, "contacts": {"label": "Contacts"}}},
        "profiles": {"demo": {
            "label": "Demo",
            "roles": {"manufacturer": {"kind": "entity", "id": "demo"}},
        }},
        "sources": {"record": {
            "title": "Internal procedure and directory", "kind": "company_record",
            "authority": "primary", "locator": "Approved company record",
            "confidentiality": "internal",
        }},
        "facts": {"demo.frequency": fact, "demo.email": email, "demo.previous_frequency": retired},
        "intents": {
            "recall.frequency": {
                "label": "Recall exercise frequency", "category": "traceability",
                "questions": {"en": ["How often are recall exercises performed?"]},
                "selector": {"subject_role": "manufacturer", "predicate": "recall.frequency"},
                "response_type": "text",
                "semantics": {"topic": "traceability", "answer_kind": "frequency"},
            },
            "quality.email": {
                "label": "Quality contact email", "category": "contacts",
                "questions": {"en": ["Quality contact email"]},
                "selector": {"subject_role": "manufacturer", "predicate": "quality.email"},
                "response_type": "text",
                "semantics": {"topic": "contacts", "answer_kind": "text"},
            },
        },
        "resolution_policy": {},
    })


def response(payload, *, finish_reason="stop"):
    content = json.dumps(payload) if isinstance(payload, dict) else payload
    return SimpleNamespace(choices=[SimpleNamespace(
        message=SimpleNamespace(content=content), finish_reason=finish_reason,
    )])


def proposal(question="p3", target="p4.text", *, context=("p1",)):
    return {
        "question_source_ids": [question], "context_source_ids": list(context),
        "target_ids": [target], "answer_type": "text", "confidence": 0.95,
        "knowledge_ids": ["recall.frequency"],
        "request": {"question": "Fictional requested information", "kind": "other"},
    }


def combined_reply(fields, **extra):
    """One explicit model reply containing native mappings and chosen facts."""
    prepared = []
    for item in fields:
        entry = {"request": {"kind": "other"}, "answer_confidence": item.get("confidence", 0.95), **item}
        if isinstance(entry['request'], dict):
            entry['request'] = {'answered_by': 'supplier', 'subject_role': 'unspecified',
                                'topic': None, 'contact_role': None, **entry['request']}
        prepared.append(entry)
    return response({"fields": prepared,
        "target_decisions": [], **extra})


def combined_replies(fields):
    return [combined_reply(fields)]


class FakeClient:
    """The same async boundary as the real SDK, with no socket or credentials."""

    def __init__(self, replies):
        self.replies: list[Any] = list(replies)
        self.calls = []
        self.options = []
        self.chat = SimpleNamespace(completions=self)

    def with_options(self, **options):
        self.options.append(options)
        return self

    async def create(self, **request):
        self.calls.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, BaseException):
            raise reply
        if callable(reply):
            return await cast(Any, reply(request))
        return reply


class DiscoveryFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "questionnaire.docx"
        document = Document()
        for text in ["Traceability " + "Section instructions. " * 12, "Do you test your recall procedure?", "",
                     "How often?", "", "PRIVATE-EXISTING-ANSWER"]:
            document.add_paragraph(text)
        document.save(str(self.path))
        self.original = self.path.read_bytes()
        self.inventory = inventory_document(self.path)
        self.knowledge = demo_knowledge()
        self.context = resolve_context(self.knowledge, "demo", as_of=date(2026, 10, 13))
        self.knowledge_context = prepare_assistant_knowledge(self.knowledge, self.context)

    def tearDown(self):
        self.assertEqual(self.path.read_bytes(), self.original)


class AssistantKnowledgeTests(DiscoveryFixture):
    def test_full_knowledge_values_and_source_context_are_exposed_not_only_labels(self):
        self.assertEqual(self.knowledge_context.canonical, self.knowledge)
        content = self.knowledge_context.request_context()
        self.assertEqual(content["eligible_answers"][0]["value"], "Every year")
        self.assertIn("qa@example.invalid", json.dumps(content))
        self.assertIn("Previously weekly", json.dumps(content))
        self.assertEqual(self.knowledge_context.candidate_ids, {"recall.frequency", "quality.email"})
        self.assertNotIn("Every year", repr(self.knowledge_context))

    def test_full_snapshot_is_detached_from_subsequent_knowledge_edits(self):
        original_revision = self.knowledge_context.knowledge_revision
        self.knowledge.facts["demo.frequency"].value.data = "Every month"
        changed = prepare_assistant_knowledge(self.knowledge, self.context)
        self.assertEqual(self.knowledge_context.canonical.facts["demo.frequency"].value.data, "Every year")
        self.assertNotEqual(changed.knowledge_revision, original_revision)

    def test_answer_context_contains_every_current_value_without_repeating_history(self):
        compact = self.knowledge_context.context
        self.assertEqual({item["id"] for item in compact["eligible_answers"]}, self.knowledge_context.candidate_ids)
        self.assertIn("qa@example.invalid", json.dumps(compact))
        self.assertIn("Every year", json.dumps(compact))
        self.assertNotIn("Previously weekly", json.dumps(compact))
        self.assertEqual(self.knowledge_context.canonical.facts["demo.previous_frequency"].value.data, "Previously weekly")
        self.assertNotIn("full_knowledge_access", self.knowledge_context.request_context())
        self.assertEqual(compact["eligible_answers"][0]["source_ids"], ["record"])
        self.assertEqual(compact["eligible_answers"][0]["meaning"]["answer_kind"], "frequency")

    def test_expired_or_out_of_scope_values_remain_readable_but_not_eligible(self):
        self.knowledge.facts["demo.frequency"].valid_until = date(2026, 1, 2)
        snapshot = prepare_assistant_knowledge(self.knowledge, self.context)
        self.assertEqual(snapshot.canonical.facts["demo.frequency"].value.data, "Every year")
        self.assertNotIn("recall.frequency", snapshot.candidate_ids)
        no_manufacturer = self.context.model_copy(update={"roles": {}})
        snapshot = prepare_assistant_knowledge(self.knowledge, no_manufacturer)
        self.assertEqual(snapshot.canonical.facts["demo.email"].value.data, "qa@example.invalid")
        self.assertFalse(snapshot.candidate_ids)

    def test_context_budget_cannot_silently_cut_off_knowledge(self):
        with patch("questionnaire.assistant_knowledge.MAX_KNOWLEDGE_CONTEXT_CHARS", 1):
            with self.assertRaisesRegex(ValueError, "input budget"):
                prepare_assistant_knowledge(self.knowledge, self.context)


class DiscoveryPayloadTests(DiscoveryFixture):
    def pack(self, inventory=None, **limits):
        return prepare_discovery_document(inventory or self.inventory, knowledge=self.knowledge_context, **limits)

    def test_visible_text_and_existing_answers_are_available_without_manual_whitelist(self):
        packed = self.pack()
        self.assertFalse(packed.issues)
        self.assertEqual(packed.source_ids, {source.source_id for source in self.inventory.sources if source.text.strip()})
        self.assertEqual(packed.target_ids, {target.target_id for target in self.inventory.targets})
        content = json.dumps(packed.document)
        for value in ["How often?", "recall procedure", "PRIVATE-EXISTING-ANSWER"]:
            self.assertIn(value, content)
        self.assertNotIn(str(self.path), content)
        self.assertNotIn("How often?", repr(packed))
        self.assertEqual(set(packed.document), {"format", "context_regions", "regions", "limitations"})
        self.assertFalse(packed.document["context_regions"])

    def test_blank_targets_have_coordinates_and_question_sources_only_contain_text(self):
        packed = self.pack()
        document = packed.document
        self.assertTrue(all(source["text"].strip() for region in document["regions"] for source in region["sources"]))
        target = next(target for region in document["regions"] for target in region["targets"]
                      if target["target_id"] == packed.references.targets["p4.text"])
        self.assertEqual(target["coordinates"], {"paragraph_index": 4})
        self.assertEqual(target["source_id"], packed.references.sources["p4"])
        layout = mapping_document_view(document)["layout"]
        self.assertTrue(any(packed.references.targets["p4.text"] in row.get("t", []) for row in layout))

    def test_word_duplicate_cell_text_is_shown_once_with_both_exact_references(self):
        path = Path(self.temporary.name) / "table.docx"
        document = Document()
        table = document.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Is the policy approved?"
        table.cell(0, 1).text = "Yes ( ) No ( ) N/A ( )"
        table.cell(1, 0).text = "Is the policy approved?"
        table.cell(1, 1).text = "First detail"
        table.cell(1, 1).add_paragraph("Second detail")
        document.save(path)
        original = path.read_bytes()
        inventory = inventory_document(path)
        packed = self.pack(inventory)
        sources = [source for region in packed.document["regions"] for source in region["sources"]]
        reference = packed.references.sources
        question = next(source for source in sources if source["source_id"] == reference["t0.r0.c0"])
        self.assertEqual(question["source_aliases"], [reference["t0.r0.c0.p0"]])
        self.assertEqual(question["role"], "document_text")
        self.assertNotIn(reference["t0.r0.c0.p0"], {source["source_id"] for source in sources})
        other = next(source for source in sources if source["source_id"] == reference["t0.r1.c0"])
        self.assertEqual(other["source_aliases"], [reference["t0.r1.c0.p0"]])
        control = next(source for source in sources if source["source_id"] == reference["t0.r0.c1"])
        self.assertEqual(control["role"], "response_label")
        self.assertEqual([target["label"] for target in mapping_document_view(packed.document)["locations"]
                          if target["kind"] == "parenthesized_marker"], ["Yes", "No", "N/A"])
        identifiers = {source["source_id"] for source in sources}
        self.assertTrue({reference["t0.r1.c1"], reference["t0.r1.c1.p0"], reference["t0.r1.c1.p1"]} <= identifiers)
        offered = {identifier for source in sources for identifier in (source["source_id"], *source["source_aliases"])}
        self.assertEqual(offered, {reference[identifier] for identifier in packed.source_ids})
        self.assertEqual(len(inventory.sources), 9)
        self.assertEqual(path.read_bytes(), original)

    def test_existing_selection_is_visible_to_the_model(self):
        coordinates = (("table_index", 0), ("row_index", 0), ("cell_index", 0))
        source = NativeSource("cell", "row", "Yes PRIVATE-SELECTED", coordinates)
        target = NativeTarget("selected", "cell", NativeTargetKind.NATIVE_CHECKBOX, coordinates, current_selected=True)
        inventory = replace(self.inventory, sources=self.inventory.sources + (source,),
            targets=self.inventory.targets + (target,), regions=self.inventory.regions + (NativeRegion("row", ("cell",), ("selected",)),))
        packed = self.pack(inventory)
        self.assertIn("PRIVATE-SELECTED", json.dumps(packed.document))
        targets = [target for row in packed.document["regions"] for target in row["targets"]]
        self.assertTrue(next(target for target in targets if target["target_id"] == packed.references.targets["selected"])["current_selected"])

    def test_hidden_native_text_remains_read_only_without_offered_question_ids(self):
        inventory = replace(self.inventory, sources=tuple(
            replace(source, hidden=True) if source.source_id == "p5" else source for source in self.inventory.sources))
        packed = self.pack(inventory)
        # Hidden Word text is invisible on the page; since v0.9.9 it is not sent
        # (only the old XML view carried it) and it can never become a target.
        self.assertNotIn("PRIVATE-EXISTING-ANSWER", json.dumps(mapping_document_view(packed.document)))
        self.assertNotIn("p5", packed.source_ids)

    def test_excel_answers_and_formula_content_are_readable_but_no_formula_target_exists(self):
        path = Path(self.temporary.name) / "form.xlsx"
        workbook = Workbook()
        sheet = workbook.worksheets[0]
        sheet["A1"] = "Describe recall testing"
        sheet["B1"] = "PRIVATE-CELL-ANSWER"
        sheet["C1"] = '=IF(B1="PRIVATE-FORMULA-VALUE",1,0)'
        workbook.save(path)
        original = path.read_bytes()
        inventory = inventory_document(path)
        content = json.dumps(self.pack(inventory).document)
        for value in ("Describe recall testing", "PRIVATE-CELL-ANSWER", "PRIVATE-FORMULA-VALUE"):
            self.assertIn(value, content)
        self.assertFalse(any(target.source_id == "s0.r0.c2" for target in inventory.targets))
        self.assertEqual(path.read_bytes(), original)

    def test_oversized_document_keeps_full_local_inventory_but_is_not_sendable(self):
        packed = self.pack(max_content_chars=256)
        self.assertEqual([issue.reason for issue in packed.issues], ["single_request_document_exceeds_limit"])
        self.assertEqual(packed.target_ids, {target.target_id for target in self.inventory.targets})
        self.assertIn("PRIVATE-EXISTING-ANSWER", json.dumps(packed.document))

    def test_target_budget_rejects_the_whole_form_instead_of_making_sections(self):
        packed = self.pack(max_targets=1)
        self.assertEqual([issue.reason for issue in packed.issues], ["single_request_document_exceeds_limit"])
        self.assertEqual(len(packed.target_ids), len(self.inventory.targets))

    def test_missing_duplicated_or_unknown_region_references_are_rejected(self):
        inventories = [replace(self.inventory, regions=()),
            replace(self.inventory, regions=self.inventory.regions + (self.inventory.regions[0],)),
            replace(self.inventory, regions=(NativeRegion("bad", ("unknown",), ()),)),
            replace(self.inventory, sources=self.inventory.sources + (self.inventory.sources[0],))]
        for inventory in inventories:
            with self.subTest(inventory=inventory.regions), self.assertRaises(ValueError):
                self.pack(inventory)

    def test_merged_physical_target_is_offered_once_across_repeated_regions(self):
        inventory = replace(self.inventory, regions=self.inventory.regions + (NativeRegion("merge-repeat", (), ("p2.text",)),))
        packed = self.pack(inventory)
        occurrences = sum(target["target_id"] == packed.references.targets["p2.text"]
            for row in packed.document["regions"] for target in row["targets"])
        self.assertEqual(occurrences, 1)

    def test_invalid_payload_limits_fail_before_projection(self):
        for limits in [{"max_content_chars": 255}, {"max_content_chars": 800001}, {"max_content_chars": True},
                       {"max_targets": 0}, {"max_targets": True}, {"max_targets": 2001}]:
            with self.subTest(limits=limits), self.assertRaises(ValueError):
                self.pack(**limits)

    def test_whole_form_keeps_seventy_questions_and_their_full_context_together(self):
        document = Document()
        for number in range(70):
            document.add_paragraph(f"Question {number}: state the requested information")
            document.add_paragraph("")
        document.save(self.path)
        self.original = self.path.read_bytes()
        inventory = inventory_document(self.path)
        packed = self.pack(inventory)
        self.assertFalse(packed.issues)
        self.assertEqual(len(packed.target_ids), 140)
        self.assertEqual(packed.target_ids, {target.target_id for target in inventory.targets})
        view = mapping_document_view(packed.document)
        self.assertIn("Question 0: state the requested information", view["text_sources"].values())
        self.assertIn("Question 69: state the requested information", view["text_sources"].values())

    def test_standalone_label_appends_are_presented_as_answer_locations(self):
        document = Document()
        table = document.add_table(rows=2, cols=1)
        table.cell(0, 0).text = "Name:"
        table.cell(1, 0).text = "Position:"
        document.save(self.path)
        self.original = self.path.read_bytes()
        packed = self.pack(inventory_document(self.path))
        view = mapping_document_view(packed.document)
        self.assertEqual(len(view["locations"]), 2)
        self.assertEqual([target["kind"] for target in view["locations"]], ["label_end"] * 2)
        self.assertNotIn("response_items", view)

    def test_long_contact_grid_offers_all_response_locations_once(self):
        document = Document()
        table = document.add_table(rows=151, cols=3)
        for index, row in enumerate(table.rows):
            row.cells[0].text = f"Contact responsibility {index}"
        document.save(self.path)
        self.original = self.path.read_bytes()
        inventory = inventory_document(self.path)
        packed = self.pack(inventory)
        self.assertFalse(packed.issues)
        offered = [target["target_id"] for row in packed.document["regions"] for target in row["targets"]]
        self.assertEqual(len(offered), len(set(offered)))
        self.assertEqual(packed.target_ids, {target.target_id for target in inventory.targets})
