"""Unfamiliar fictional layouts distinguish advice, review and unsafe writes."""

from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Border, Side

from ingestion.inventory import inventory_document
from knowledge.base import resolve_context
from models.knowledge import KnowledgeBase
from models.processing import ProcessingRequest
from models.questionnaire import FieldApplicability
from models.review import ProposalStatus, ReviewAction, ReviewApproval, ReviewDecision
from questionnaire.answer_planning import plan_assisted_answers
from questionnaire.assistant_knowledge import prepare_assistant_knowledge
from questionnaire.discovery import discover_questions
from questionnaire.document_review import create_editable_draft
from questionnaire.service import (
    prepare_assisted_questionnaire, export_reviewed_questionnaire, validate_prepared_questionnaire,
)
from tests.agent_fixtures import complete_agent_replies, request_payload, supported_verification
from tests.test_discovery import FakeClient, demo_knowledge, combined_replies, combined_reply, response


class GuardReviewTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.knowledge = demo_knowledge()

    def entry(self, question, target, identifier="recall.frequency", **extra):
        return {"question_source_ids": [question], "target_ids": [target],
                "confidence": .99, "knowledge_ids": [identifier],
                "request": {"kind": "other", "subject_role": "manufacturer"}, **extra}

    async def prepare(self, document, entries):
        source = self.root / ("fresh.xlsx" if isinstance(document, Workbook) else "fresh.docx")
        document.save(source)
        self.original = source.read_bytes()
        self.request = ProcessingRequest(source, self.root / ("reviewed" + source.suffix),
                                         profile_id="demo", as_of=date(2026, 11, 5))
        client = FakeClient(complete_agent_replies(combined_replies(entries)))
        prepared = await prepare_assisted_questionnaire(self.request, client=client, knowledge=self.knowledge)
        self.assertEqual(source.read_bytes(), self.original)
        self.assertEqual(len(client.calls), 3)
        self.assertFalse(self.request.output_path.exists())
        return prepared

    def export(self, prepared):
        approval = ReviewApproval(prepared.review_id, tuple(ReviewDecision(row.field_index,
            ReviewAction.ACCEPT if row.status == ProposalStatus.PROPOSED else ReviewAction.SKIP)
            for row in prepared.fields))
        result = export_reviewed_questionnaire(prepared, approval, knowledge=self.knowledge)
        self.assertEqual(self.request.input_path.read_bytes(), self.original)
        return result.output_path

    async def test_distant_model_binding_is_advice_and_can_use_the_native_writer(self):
        document = Document()
        document.add_paragraph("State the exercise interval")
        for number in range(9):
            document.add_paragraph(f"Instruction or explanatory text {number}")
        document.add_paragraph()
        prepared = await self.prepare(document, [self.entry("p0", "p10.text")])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        self.assertEqual(prepared.fields[0].proposed_value, "Every year")
        self.assertTrue(any(issue.reason == "question_target_location_mismatch" and issue.severity == "advisory"
                            and issue.field_index == 0 for issue in prepared.diagnostics))
        self.assertEqual(Document(self.export(prepared)).paragraphs[10].text, "Every year")

    async def test_a_neighbouring_answer_caption_is_advice_not_a_question_binding(self):
        document = Document()
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Exercise interval:"
        table.cell(0, 1).text = "Answer:"
        prepared = await self.prepare(document, [self.entry("t0.r0.c0", "t0.r0.c0.p0.label_end")])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        self.assertTrue(any(issue.reason == "adjacent_answer_area_observed" and issue.severity == "advisory"
                            for issue in prepared.diagnostics))
        output = Document(self.export(prepared)).tables[0]
        self.assertEqual(output.cell(0, 0).text, "Exercise interval: Every year")
        self.assertEqual(output.cell(0, 1).text, "Answer:")

    async def test_independent_yes_no_facts_stay_out_of_draft_while_a_valid_sibling_fills(self):
        data = self.knowledge.model_dump(mode="json", by_alias=True)
        for identifier, value in (("policy.one", True), ("policy.two", False)):
            data["facts"][identifier] = {**data["facts"]["demo.frequency"],
                "predicate": identifier, "value": {"type": "boolean", "data": value}}
            data["intents"][identifier] = {
                "label": identifier, "category": "traceability", "questions": {"en": [identifier]},
                "selector": {"subject_role": "manufacturer", "predicate": identifier},
                "response_type": "boolean", "semantics": {"topic": "traceability", "answer_kind": "status"}}
        self.knowledge = KnowledgeBase.model_validate(data)
        document = Workbook()
        document.active.append(["Is the policy in force?", None])
        document.active.append(["State the exercise interval", None])
        document.active.column_dimensions["A"].width = 34
        document.active.column_dimensions["B"].width = 24
        prepared = await self.prepare(document, [
            self.entry("s0.r0.c0", "s0.r0.c1.text", knowledge_ids=["policy.one", "policy.two"],
                       request={"kind": "status", "subject_role": "manufacturer"}),
            self.entry("s0.r1.c0", "s0.r1.c1.text"),
        ])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertIsNone(prepared.fields[0].proposed_value)
        self.assertIsNone(prepared.fields[0].review_suggestion)
        self.assertEqual(prepared.fields[1].status, ProposalStatus.PROPOSED)
        self.assertTrue(any(issue.reason == "ambiguous_status_components" and issue.field_index == 0
                            for issue in prepared.diagnostics))
        draft = create_editable_draft(prepared, self.root, knowledge=self.knowledge)
        for path in (draft.path, self.export(prepared)):
            sheet = load_workbook(path).active
            self.assertIsNone(sheet["B1"].value)
            self.assertEqual(sheet["B2"].value, "Every year")

    async def test_repeated_response_grids_hold_label_edits_in_both_native_formats(self):
        for word in (False, True):
            with self.subTest(word=word):
                labels = ['Owner:', 'Exercise interval:', 'Procedure:']
                if word:
                    document = Document()
                    table = document.add_table(rows=3, cols=2)
                    for row, label in zip(table.rows, labels):
                        row.cells[0].text = label
                    table.cell(1, 1).text = '☐ Annually ☐ Quarterly'
                    question, target = 't0.r1.c0', 't0.r1.c0.p0.label_end'
                else:
                    document = Workbook()
                    for index, label in enumerate(labels, 1):
                        document.active.cell(index, 1, label)
                        document.active.cell(index, 2).border = Border(bottom=Side(style='thin'))
                    question, target = 's0.r1.c0', 's0.r1.c0.label_end'
                prepared = await self.prepare(document, [self.entry(question, target)])
                self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
                self.assertEqual(prepared.fields[0].review_suggestion.value, 'Every year')
                self.assertTrue(any(issue.reason == 'label_inside_response_grid' and issue.severity == 'review'
                                    for issue in prepared.diagnostics))
                draft = create_editable_draft(prepared, self.root, knowledge=self.knowledge)
                if word:
                    written = Document(draft.path).tables[0]
                    self.assertEqual(written.cell(1, 0).text, labels[1])
                    self.assertEqual(written.cell(1, 1).text, '☐ Annually ☐ Quarterly')
                else:
                    written = load_workbook(draft.path).active
                    self.assertEqual(written['A2'].value, labels[1])
                    self.assertIsNone(written['B2'].value)

    async def test_unstored_excel_positions_do_not_turn_inline_labels_into_a_response_grid(self):
        document = Workbook()
        for label in ('Owner:', 'Exercise interval:', 'Procedure:'):
            document.active.append([label])
        prepared = await self.prepare(document, [self.entry('s0.r1.c0', 's0.r1.c0.label_end')])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        self.assertFalse(any(issue.reason == 'label_inside_response_grid' for issue in prepared.diagnostics))

    async def test_response_grid_keeps_its_response_areas_when_label_merge_widths_vary(self):
        document = Document()
        table = document.add_table(rows=3, cols=4)
        for index in (0, 1):
            table.cell(index, 0).text = 'Contact detail:'
            table.cell(index, 1).merge(table.cell(index, 3))
        table.cell(2, 0).merge(table.cell(2, 1)).text = 'Exercise interval:'
        table.cell(2, 2).merge(table.cell(2, 3))
        prepared = await self.prepare(document, [self.entry('t0.r2.c0', 't0.r2.c0.p0.label_end')])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertTrue(any(issue.reason == 'label_inside_response_grid' for issue in prepared.diagnostics))

    async def test_parallel_labelled_word_cells_keep_their_own_completion_lines(self):
        document = Document()
        table = document.add_table(rows=3, cols=2)
        for row in table.rows:
            row.cells[0].text = 'Exercise interval:'
            row.cells[1].text = 'Other detail:'
            row.cells[1].add_paragraph('')
        prepared = await self.prepare(document, [self.entry('t0.r1.c0', 't0.r1.c0.p0.label_end')])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        self.assertFalse(any(issue.reason == 'label_inside_response_grid' for issue in prepared.diagnostics))

    async def test_response_grid_cannot_write_into_an_unrelated_body_paragraph(self):
        document = Document()
        table = document.add_table(rows=3, cols=2)
        for row, label in zip(table.rows, ('Owner:', 'Exercise interval:', 'Procedure:')):
            row.cells[0].text = label
        document.add_paragraph('Unrelated notes')
        document.add_paragraph()
        prepared = await self.prepare(document, [self.entry('t0.r1.c0', 'p1.text')])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertTrue(any(issue.reason == 'response_grid_target_mismatch' and issue.severity == 'review'
                            for issue in prepared.diagnostics))
        written = Document(self.export(prepared))
        self.assertEqual(written.paragraphs[1].text, '')
        self.assertEqual(written.tables[0].cell(1, 0).text, 'Exercise interval:')

    async def test_website_requires_a_url_even_if_model_meaning_is_other(self):
        for index, value in enumerate(('Germany', '82211', 'qa@example.invalid',
                                       'https://example.invalid/path', 'www.example.invalid')):
            with self.subTest(value=value):
                data = demo_knowledge().model_dump(mode='json', by_alias=True)
                data['facts']['demo.website'] = {**data['facts']['demo.frequency'],
                    'predicate': 'company.website', 'value': {'type': 'text', 'data': value}}
                data['intents']['website.address'] = {'label': 'Company website', 'category': 'contacts',
                    'questions': {'en': ['Website']},
                    'selector': {'subject_role': 'manufacturer', 'predicate': 'company.website'},
                    'response_type': 'text', 'semantics': {'topic': 'contacts', 'answer_kind': 'text'}}
                self.knowledge = KnowledgeBase.model_validate(data)
                document = Document()
                document.add_paragraph('Website:')
                document.add_paragraph()
                prepared = await self.prepare(document, [self.entry('p0', 'p1.text', 'website.address')])
                expected = ProposalStatus.PROPOSED if index >= 3 else ProposalStatus.MANUAL_REVIEW
                self.assertEqual(prepared.fields[0].status, expected)
                folder = self.root / f'website-{index}'
                folder.mkdir()
                draft = create_editable_draft(prepared, folder, knowledge=self.knowledge)
                self.assertEqual(Document(draft.path).paragraphs[1].text, value if index >= 3 else '')

    async def test_conflicting_row_keeps_an_unapplied_source_value_and_cannot_be_accepted(self):
        document = Workbook()
        document.active.append(["State the exercise interval", None])
        document.active.append(["Another labelled request", None])
        document.active["B2"].border = Border(bottom=Side(style="thin"))
        prepared = await self.prepare(document, [self.entry("s0.r0.c0", "s0.r1.c1.text")])
        row = prepared.fields[0]
        self.assertEqual(row.status, ProposalStatus.MANUAL_REVIEW)
        self.assertIsNone(row.proposed_value)
        self.assertEqual(row.review_suggestion.value, "Every year")
        self.assertEqual(row.review_suggestion.fact_ids, ("demo.frequency",))
        self.assertTrue(row.review_suggestion.sources)
        self.assertTrue(any(issue.reason == "question_target_row_mismatch" and issue.severity == "review"
                            for issue in prepared.diagnostics))
        approval = ReviewApproval(prepared.review_id, (ReviewDecision(0, ReviewAction.ACCEPT),))
        with self.assertRaises(ValueError):
            export_reviewed_questionnaire(prepared, approval, knowledge=self.knowledge)
        self.assertIsNone(load_workbook(self.export(prepared)).active["B2"].value)

    async def test_mapping_and_dismissing_one_blank_never_puts_its_value_in_the_draft(self):
        document = Workbook()
        document.active.append(["State the exercise interval", None])
        document.active.append(["Quality email", None])
        document.active.column_dimensions["A"].width = 34
        document.active.column_dimensions["B"].width = 24
        source = self.root / "conflict.xlsx"
        document.save(source)
        self.original = source.read_bytes()
        self.request = ProcessingRequest(source, self.root / "reviewed.xlsx", profile_id="demo",
                                         as_of=date(2026, 11, 5))
        entries = [self.entry("s0.r0.c0", "s0.r0.c1.text"),
                   self.entry("s0.r1.c0", "s0.r1.c1.text", "quality.email")]
        async def verify(request):
            result = supported_verification(request_payload(request))
            # Deliberately violate the final schema: local validation must still
            # withhold the contradicted field and retain its valid sibling.
            result["target_decisions"] = [{"target_ids": ["T1.B1"], "disposition": "not_question"}]
            return response(result)

        client = FakeClient([combined_reply(entries),
            response({"field_edits": {}, "fields": [], "target_decisions": [], "remove_question_ids": []}), verify])
        prepared = await prepare_assisted_questionnaire(self.request, client=client, knowledge=self.knowledge)
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertIsNone(prepared.fields[0].proposed_value)
        self.assertEqual(prepared.fields[0].review_suggestion.value, "Every year")
        self.assertEqual(prepared.fields[1].status, ProposalStatus.PROPOSED)
        draft = create_editable_draft(prepared, self.root, knowledge=self.knowledge)
        for path in (draft.path, self.export(prepared)):
            sheet = load_workbook(path).active
            self.assertIsNone(sheet["B1"].value)
            self.assertEqual(sheet["B2"].value, "qa@example.invalid")
        self.assertEqual(source.read_bytes(), self.original)
        self.assertEqual(len(client.calls), 3)

    async def test_unsupported_neighbour_keeps_the_mapping_visible_without_inserting_a_value(self):
        for content in ("drawing", "legacy_text_field"):
            with self.subTest(content=content):
                document = Document()
                table = document.add_table(rows=1, cols=2)
                table.cell(0, 0).text = "Exercise interval:"
                run = table.cell(0, 1).paragraphs[0].add_run()._r
                if content == "drawing":
                    run.append(OxmlElement("w:drawing"))
                else:
                    for kind in ("begin", "end"):
                        marker = OxmlElement("w:fldChar")
                        marker.set(qn("w:fldCharType"), kind)
                        run.append(marker)
                        if kind == "begin":
                            instruction = OxmlElement("w:instrText")
                            instruction.text = " FORMTEXT "
                            run.append(instruction)
                original_xml = document.element.xml
                prepared = await self.prepare(document, [self.entry("t0.r0.c0", "t0.r0.c0.p0.label_end")])
                self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
                self.assertEqual(prepared.fields[0].review_suggestion.value, "Every year")
                self.assertTrue(any(issue.reason == "adjacent_unsupported_area_observed"
                                    and issue.severity == "review" for issue in prepared.diagnostics))
                self.assertEqual(Document(self.export(prepared)).element.xml, original_xml)
                self.request.output_path.unlink()

    async def test_category_difference_does_not_override_a_supported_email(self):
        document = Document()
        document.add_paragraph("Contact email:")
        document.add_paragraph()
        prepared = await self.prepare(document, [self.entry("p0", "p1.text", "quality.email",
            request={"kind": "email", "subject_role": "manufacturer", "topic": "traceability"})])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        self.assertTrue(any(issue.reason == "requested_topic_answer_conflict" and issue.severity == "advisory"
                            for issue in prepared.diagnostics))
        self.assertEqual(Document(self.export(prepared)).paragraphs[1].text, "qa@example.invalid")

    async def test_customer_review_and_unavailable_signer_remain_hard_blocks(self):
        for protected in (False, True):
            document = Document()
            document.add_paragraph("State the interval")
            for number in range(6):
                document.add_paragraph(f"Context {number}")
            document.add_paragraph("For the customer's review" if protected else "Additional details")
            document.add_table(rows=1, cols=1)
            prepared = await self.prepare(document, [self.entry("p0", "t0.r0.c0.text",
                request={"kind": "other", "subject_role": "manufacturer" if protected else "signer"})])
            self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
            self.assertIsNone(prepared.fields[0].review_suggestion)
            expected = "customer_review_is_manual" if protected else "requested_subject_role_unavailable"
            self.assertTrue(any(issue.reason == expected and issue.severity == "blocking"
                                for issue in prepared.diagnostics))
            self.assertEqual(Document(self.export(prepared)).tables[0].cell(0, 0).text, "")
            self.request.output_path.unlink()

    async def test_customer_use_headings_in_other_wordings_block_the_following_table(self):
        headings = {"FOR ACME INTERNAL USE ONLY – Approval": True, "For office use only": True,
                    "Laufzettel wird von Acme Mitarbeitern bearbeitet:": True,
                    "For supplier use only": False, "Use only food grade lubricants": False}
        for heading, protected in headings.items():
            with self.subTest(heading=heading):
                document = Document()
                document.add_paragraph("State the interval")
                document.add_paragraph(heading)
                document.add_table(rows=1, cols=1)
                prepared = await self.prepare(document, [self.entry("p0", "t0.r0.c0.text")])
                blocked = any(issue.reason == "customer_review_is_manual" for issue in prepared.diagnostics)
                self.assertEqual(blocked, protected)
                self.request.output_path.unlink(missing_ok=True)

    async def test_low_mapping_confidence_stays_visible_with_a_withheld_value(self):
        document = Document()
        document.add_paragraph("State the interval")
        document.add_paragraph()
        prepared = await self.prepare(document, [self.entry("p0", "p1.text", confidence=.7)])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertEqual(prepared.fields[0].review_suggestion.value, "Every year")
        self.assertEqual(Document(self.export(prepared)).paragraphs[1].text, "")

    async def test_review_candidate_mutation_invalidates_the_prepared_snapshot(self):
        document = Document()
        document.add_paragraph("State the interval")
        document.add_paragraph()
        prepared = await self.prepare(document, [self.entry("p0", "p1.text", confidence=.7)])
        prepared._plan.review_candidates[0] = "quality.email"
        with self.assertRaisesRegex(ValueError, "changed"):
            validate_prepared_questionnaire(prepared, self.knowledge)

    async def test_low_answer_confidence_cannot_inherit_high_mapping_confidence(self):
        document = Document()
        document.add_paragraph("State the interval")
        document.add_paragraph()
        prepared = await self.prepare(document, [self.entry("p0", "p1.text", answer_confidence=.7)])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertEqual(prepared.fields[0].review_suggestion.value, "Every year")
        self.assertIsNone(prepared._plan.matches[0].knowledge_id)

    async def test_withheld_value_is_visible_in_the_api_but_absent_from_the_editor_draft(self):
        from web.app import _review_json

        document = Document()
        document.add_paragraph("State the interval")
        document.add_paragraph()
        prepared = await self.prepare(document, [self.entry("p0", "p1.text", confidence=.7)])
        session = SimpleNamespace(prepared=prepared, filename="Example.docx", preparation_seconds=.1,
                                  attachments={}, exported=False)
        payload = _review_json(session)
        row = payload["fields"][0]
        self.assertIsNone(row["proposed_value"])
        self.assertEqual(row["review_suggestion"]["value"], "Every year")
        self.assertTrue(row["review_suggestion"]["sources"])
        self.assertNotIn("document_locator", json.dumps(payload))
        self.assertNotIn("Approved company record", json.dumps(payload))
        self.assertTrue(any(issue["severity"] == "review" for issue in payload["diagnostics"]))
        draft = create_editable_draft(prepared, self.root, knowledge=self.knowledge)
        self.assertEqual(Document(draft.path).paragraphs[1].text, "")
        self.assertEqual(self.request.input_path.read_bytes(), self.original)

    async def test_condition_identity_and_exact_instruction_can_outweigh_a_generic_rule(self):
        data = self.knowledge.model_dump(mode="json", by_alias=True)
        data["catalog"]["entities"]["other"] = {"name": "Another company", "entity_type": "legal_entity"}
        data["profiles"]["demo"]["roles"]["respondent"] = {"kind": "entity", "id": "other"}
        data["facts"]["demo.gate"] = {**data["facts"]["demo.frequency"], "predicate": "gate.satisfied",
                                      "value": {"type": "boolean", "data": True}}
        data["intents"]["gate"] = {**data["intents"]["recall.frequency"], "label": "Gate satisfied",
            "response_type": "boolean", "selector": {"subject_role": "manufacturer", "predicate": "gate.satisfied"},
            "semantics": {"topic": "traceability", "answer_kind": "status"}}
        self.knowledge = KnowledgeBase.model_validate(data)
        instruction = "Use this section when the company meets the approved gate."
        document = Document()
        for text in (instruction, "State the interval", ""):
            document.add_paragraph(text)
        source = self.root / "gate.docx"
        document.save(source)
        inventory = inventory_document(source)
        snapshot = prepare_assistant_knowledge(self.knowledge, resolve_context(self.knowledge, "demo", as_of=date(2026, 11, 5)))
        for role, severity, writable in ((None, "review", False), ("manufacturer", "advisory", True),
                                          ("respondent", "blocking", False)):
            with self.subTest(role=role):
                condition = {"source_ids": ["p0"], "knowledge_id": "gate", "expected": True, "subject_role": role}
                entry = self.entry("p1", "p2.text", conditions=[condition])
                discovery = await discover_questions(inventory, knowledge=snapshot,
                    client=FakeClient(complete_agent_replies(combined_replies([entry]))))
                planned = plan_assisted_answers(discovery, snapshot, inventory=inventory,
                    explicit_applicability={0: (FieldApplicability.UNKNOWN, instruction)})
                self.assertEqual(planned.matches[0].knowledge_id is not None, writable)
                self.assertTrue(any(issue.severity == severity for issue in planned.issues))
                if role is None:
                    self.assertIn(0, planned.review_candidates)
                if role == "respondent":
                    self.assertNotIn(0, planned.review_candidates)
