"""Synthetic Word control regressions, independent of customer benchmarks."""

from dataclasses import replace
from datetime import date
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest

from docx import Document
from docx.oxml.ns import qn
from docx.oxml import OxmlElement

from filling.docx_filler import fill_docx_fields
from ingestion.inventory import inventory_document
from ingestion.docx.text_spans import visible_text_map
from models.knowledge import FactDefinition
from models.knowledge import IntentDefinition
from models.processing import ProcessingRequest
from models.review import ProposalStatus, ReviewAction, ReviewApproval, ReviewDecision
from questionnaire.document_review import create_editable_draft
from questionnaire.service import prepare_assisted_questionnaire, export_reviewed_questionnaire
from models.answers import FieldMatch
from tests.agent_fixtures import complete_agent_replies
from tests.test_discovery import demo_knowledge, FakeClient, response, combined_replies
from tests.test_docx_parser import add_checkbox, add_legacy_checkbox
from tests.review_fixtures import prepare_review_fixture

class AssistedControlTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.knowledge = demo_knowledge()
        for identifier, value in (("demo.policy", True), ("demo.backup", False)):
            fact = self.knowledge.facts["demo.frequency"].model_dump()
            fact.update(predicate=identifier.removeprefix("demo.") + ".status",
                        value={"type": "boolean", "data": value})
            self.knowledge.facts[identifier] = FactDefinition.model_validate(fact)

    async def prepare(self, document, make_fields):
        source = self.root / "input.docx"
        document.save(source)
        self.original_digest = sha256(source.read_bytes()).hexdigest()
        inventory = inventory_document(source)
        # These writer tests declare their own model grouping of actual writable
        # controls. Read-only discovery anchors are tested independently.
        fields = make_fields(replace(inventory, targets=tuple(target for target in inventory.targets
                                                              if target.kind.value != 'inspection')))
        prepared = await prepare_assisted_questionnaire(
            ProcessingRequest(source, self.root / "final.docx", profile_id="demo", as_of=date(2026, 10, 14)),
            knowledge=self.knowledge, client=FakeClient(complete_agent_replies(combined_replies(fields))))
        self.assertFalse(prepared._plan.output_path.exists())
        return prepared

    def proposal(self, inventory, *, question="p0", targets=None, knowledge=("facts.demo.policy",),
                 answer_type="single_choice", **extra):
        return {"question_source_ids": [question], "target_ids": targets or [target.target_id for target in inventory.targets
                                                                          if target.kind.value != 'inspection'],
                "knowledge_ids": list(knowledge), "answer_type": answer_type, "confidence": 0.95, **extra}

    def export(self, prepared):
        approval = ReviewApproval(prepared.review_id, tuple(ReviewDecision(row.field_index,
            ReviewAction.ACCEPT if row.status == ProposalStatus.PROPOSED else ReviewAction.SKIP) for row in prepared.fields))
        result = export_reviewed_questionnaire(prepared, approval, knowledge=self.knowledge)
        self.assertEqual(sha256(prepared._plan.input_path.read_bytes()).hexdigest(), self.original_digest)
        return Document(result.output_path)

    def assert_choice_review(self, prepared):
        self.assertEqual(len(prepared.fields), 1)
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertIsNone(prepared.fields[0].proposed_value)
        self.assertTrue(any(issue.reason in {"nearby_existing_choice_unmapped", "header_choice_group_needs_review"}
                            and issue.severity == "review" for issue in prepared.diagnostics))
        original = Document(prepared._plan.input_path).element.xml
        self.assertEqual(self.export(prepared).element.xml, original)
        prepared._plan.output_path.unlink()

    def native_document(self, *, legacy=False, separate=False, checked=None):
        document = Document()
        document.add_paragraph("Is the approved quality policy in place?")
        paragraph = None if separate else document.add_paragraph()
        for label in ("Yes", "No", "N/A"):
            target = document.add_paragraph() if separate else paragraph
            (add_legacy_checkbox if legacy else add_checkbox)(target, label, checked=label == checked)
        return document

    async def test_three_option_native_group_fills_true_and_retains_na(self):
        prepared = await self.prepare(self.native_document(), lambda inventory: [self.proposal(inventory)])
        self.assertEqual(prepared.fields[0].selected_options, ("Yes",))
        output = self.export(prepared)
        states = [node.get(qn("w14:val")) for node in output.element.body.iter(qn("w14:checked"))]
        self.assertEqual(states, ["1", "0", "0"])

    async def test_dedicated_blank_receives_the_value_without_appending_to_its_label(self):
        document = Document()
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Quality email:"
        prepared = await self.prepare(document, lambda inventory: [self.proposal(inventory,
            question="t0.r0.c0", targets=["t0.r0.c1.text"], knowledge=("quality.email",), answer_type="text")])
        output = self.export(prepared)
        self.assertEqual(output.tables[0].cell(0, 0).text, "Quality email:")
        self.assertEqual(output.tables[0].cell(0, 1).text, "qa@example.invalid")

    async def test_checkbox_does_not_hide_its_separate_writable_detail_underline(self):
        document = Document()
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "How often are recall exercises performed?"
        add_checkbox(table.cell(0, 1).paragraphs[0], "____________")
        prepared = await self.prepare(document, lambda inventory: [self.proposal(inventory,
            question="t0.r0.c0", targets=[target.target_id for target in inventory.targets
                                         if target.kind.value == "text_placeholder"],
            knowledge=("recall.frequency",), answer_type="text")])
        output = self.export(prepared)
        self.assertIn("Every year", output.tables[0].cell(0, 1).text)
        self.assertNotIn("____", output.tables[0].cell(0, 1).text)
        self.assertEqual([node.get(qn("w14:val")) for node in output.element.body.iter(qn("w14:checked"))], ["0"])

    async def test_blank_paragraph_in_answer_cell_cannot_erase_its_separate_choice_group(self):
        document = Document()
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Is the policy available?"
        table.cell(0, 0).add_paragraph("Policy detail:")
        add_checkbox(table.cell(0, 1).paragraphs[0], "Yes")
        add_checkbox(table.cell(0, 1).paragraphs[0], "No")
        table.cell(0, 1).add_paragraph()

        def fields(inventory):
            controls = [target.target_id for target in inventory.targets if 'checkbox' in target.kind.value]
            return [self.proposal(inventory, question="t0.r0.c0.p0", targets=controls),
                    self.proposal(inventory, question="t0.r0.c0.p1", targets=["t0.r0.c1.p1.text"],
                                  answer_type="text", knowledge=())]

        prepared = await self.prepare(document, fields)
        self.assertEqual(prepared.fields[0].selected_options, ("Yes",))
        self.assertEqual(len(prepared.fields), 1)
        self.assertTrue(any(issue.reason == 'unsupported_control_display' for issue in prepared.diagnostics))
        output = self.export(prepared)
        self.assertEqual([node.get(qn("w14:val")) for node in output.element.body.iter(qn("w14:checked"))], ["1", "0"])

    async def test_model_selected_control_ids_use_the_existing_native_writer(self):
        prepared = await self.prepare(self.native_document(), lambda inventory: [self.proposal(inventory)])
        output = self.export(prepared)
        self.assertEqual([node.get(qn("w14:val")) for node in output.element.body.iter(qn("w14:checked"))], ["1", "0", "0"])

    async def test_three_option_legacy_group_fills_no_without_selecting_na(self):
        prepared = await self.prepare(self.native_document(legacy=True), lambda inventory: [
            self.proposal(inventory, knowledge=("facts.demo.backup",))])
        output = self.export(prepared)
        states = [node.get(qn("w:val")) for node in output.element.body.iter(qn("w:checked"))]
        self.assertEqual(states, ["0", "1", "0"])

    async def test_standalone_option_paragraphs_form_one_group_and_batch_region(self):
        document = self.native_document(separate=True)
        prepared = await self.prepare(document, lambda inventory: [self.proposal(inventory)])
        self.assertEqual(prepared.fields[0].selected_options, ("Yes",))
        self.assertEqual(len(inventory_document(prepared._plan.input_path).regions), 4)
        self.export(prepared)

    async def test_partially_filled_group_is_preserved(self):
        prepared = await self.prepare(self.native_document(checked="N/A"), lambda inventory: [self.proposal(inventory)])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.PRESERVED)
        output = self.export(prepared)
        states = [node.get(qn("w14:val")) for node in output.element.body.iter(qn("w14:checked"))]
        self.assertEqual(states, ["0", "0", "1"])

    async def test_omitting_selected_na_cannot_turn_group_into_a_blank_yes_no_pair(self):
        prepared = await self.prepare(self.native_document(checked="N/A"), lambda inventory: [self.proposal(
            inventory, targets=[target.target_id for target in inventory.targets if target.label != "N/A"])])
        self.assert_choice_review(prepared)

    async def test_adjacent_text_options_keep_answered_na_in_the_complete_group(self):
        for labels in (("Yes ( )", "No ( )", "N/A (X)"), ("O Yes", "O No", "X N/A")):
            with self.subTest(labels=labels):
                document = Document()
                document.add_paragraph("Is the policy approved?")
                for label in labels:
                    document.add_paragraph(label)
                prepared = await self.prepare(document, lambda inventory: [self.proposal(
                    inventory, targets=[target.target_id for target in inventory.targets if target.label != "N/A"])])
                self.assert_choice_review(prepared)
                self.assertEqual(len(inventory_document(prepared._plan.input_path).regions), 4)

    async def test_unknown_boolean_stays_blank_not_no_or_na(self):
        prepared = await self.prepare(self.native_document(), lambda inventory: [self.proposal(inventory, knowledge=())])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        output = self.export(prepared)
        self.assertEqual([node.get(qn("w14:val")) for node in output.element.body.iter(qn("w14:checked"))], ["0"] * 3)

    async def test_proven_false_condition_proposes_na_with_condition_provenance(self):
        document = self.native_document()
        document.paragraphs[0].text = "If a backup policy is approved, confirm this quality policy."
        prepared = await self.prepare(document, lambda inventory: [self.proposal(
            inventory, knowledge=(), requires_condition=True,
            conditions=[{"source_ids": ["p0"], "knowledge_id": "facts.demo.backup", "expected": True}])])
        self.assertEqual(prepared.fields[0].selected_options, ("N/A",))
        self.assertEqual(prepared.fields[0].fact_ids, ("demo.backup",))
        output = self.export(prepared)
        self.assertEqual([node.get(qn("w14:val")) for node in output.element.body.iter(qn("w14:checked"))], ["0", "0", "1"])

    async def test_parenthesized_selection_keeps_labels_and_split_run_formatting(self):
        document = Document()
        document.add_paragraph("Does the approved policy apply?")
        paragraph = document.add_paragraph()
        paragraph.add_run("Y").bold = True
        paragraph.add_run("es ( ").italic = True
        paragraph.add_run(")  No (").underline = True
        paragraph.add_run(" )  N/A ( )")
        prepared = await self.prepare(document, lambda inventory: [self.proposal(inventory)])
        output = self.export(prepared)
        self.assertIn("X)", output.paragraphs[1].text)
        self.assertIn("No ( )  N/A ( )", output.paragraphs[1].text)
        self.assertTrue(output.paragraphs[1].runs[0].bold)
        self.assertTrue(output.paragraphs[1].runs[1].italic)
        self.assertTrue(output.paragraphs[1].runs[2].underline)

    async def test_static_three_options_across_runs_selects_no(self):
        document = Document()
        document.add_paragraph("Is a backup policy approved?")
        paragraph = document.add_paragraph()
        for text in ("☐ Y", "es   ☐ N", "o   ☐ N/A"):
            paragraph.add_run(text)
        prepared = await self.prepare(document, lambda inventory: [self.proposal(inventory, knowledge=("facts.demo.backup",))])
        output = self.export(prepared)
        self.assertEqual(output.paragraphs[1].text, "☐ Yes   ☒ No   ☐ N/A")

    async def test_arbitrary_square_choice_reuses_grounding_and_preserves_run_formatting(self):
        document = Document()
        document.add_paragraph("Choose the recall rehearsal interval.")
        paragraph = document.add_paragraph()
        paragraph.add_run("☐ Month").bold = True
        paragraph.add_run("ly / □ Annu").italic = True
        paragraph.add_run("ally / ☐ Other").underline = True

        def fields(inventory):
            target = next(target for target in inventory.targets if target.label == "Annually")
            return [self.proposal(inventory, knowledge=("recall.frequency",), choice_selections=[{
                "target_id": target.target_id, "knowledge_ids": ["recall.frequency"]}])]

        prepared = await self.prepare(document, fields)
        self.assertEqual(prepared.fields[0].selected_options, ("Annually",))
        self.assertEqual(prepared.fields[0].fact_ids, ("demo.frequency",))
        self.assertEqual(dict(prepared.model_request_counts), {"propose": 1, "correct": 1, "verify": 1})
        output = self.export(prepared)
        self.assertEqual(output.paragraphs[1].text, "☐ Monthly / ☒ Annually / ☐ Other")
        self.assertTrue(output.paragraphs[1].runs[0].bold)
        self.assertTrue(output.paragraphs[1].runs[1].italic)
        self.assertTrue(output.paragraphs[1].runs[2].underline)

    async def test_model_groups_square_options_across_paragraphs_and_selects_several(self):
        self.knowledge.facts["demo.backup"] = self.knowledge.facts["demo.policy"].model_copy(
            update={"predicate": "backup.status"})
        document = Document()
        table = document.add_table(rows=1, cols=2)
        table.cell(0, 0).text = "Which approved policies apply?"
        table.cell(0, 1).text = "☐ Quality policy"
        table.cell(0, 1).add_paragraph("□ Backup policy")
        table.cell(0, 1).add_paragraph()

        def fields(inventory):
            controls = [target for target in inventory.targets if target.kind.value == "static_marker"]
            facts = ["facts.demo.policy", "facts.demo.backup"]
            return [self.proposal(inventory, question="t0.r0.c0", answer_type="multiple_choice",
                targets=[target.target_id for target in controls], knowledge=facts,
                choice_selections=[{"target_id": target.target_id, "knowledge_ids": [fact]}
                                   for target, fact in zip(controls, facts, strict=True)])]

        prepared = await self.prepare(document, fields)
        self.assertEqual(prepared.fields[0].selected_options, ("Quality policy", "Backup policy"))
        self.assertEqual(prepared.fields[0].fact_ids, ("demo.policy", "demo.backup"))
        self.assertEqual(dict(prepared.model_request_counts), {"propose": 1, "correct": 1, "verify": 1})
        output = self.export(prepared)
        self.assertEqual(output.tables[0].cell(0, 0).text, "Which approved policies apply?")
        self.assertEqual(output.tables[0].cell(0, 1).text, "☒ Quality policy\n☒ Backup policy\n")

    async def test_omitting_an_existing_arbitrary_square_selection_keeps_the_group_for_review(self):
        document = Document()
        document.add_paragraph("Choose the recall rehearsal interval.")
        document.add_paragraph("☐ Monthly / ☐ Annually / ☑ Other")

        def fields(inventory):
            controls = [target for target in inventory.targets if target.label != "Other"]
            annual = next(target for target in controls if target.label == "Annually")
            return [self.proposal(inventory, targets=[target.target_id for target in controls],
                knowledge=("recall.frequency",), choice_selections=[{
                    "target_id": annual.target_id, "knowledge_ids": ["recall.frequency"]}])]

        self.assert_choice_review(await self.prepare(document, fields))

    async def test_negative_fact_cannot_select_an_arbitrary_positive_square(self):
        document = Document()
        document.add_paragraph("Which approved policies apply?")
        document.add_paragraph("☐ Quality policy / ☐ Backup policy")

        def fields(inventory):
            backup = next(target for target in inventory.targets if target.label == "Backup policy")
            return [self.proposal(inventory, knowledge=("facts.demo.backup",), answer_type="multiple_choice",
                choice_selections=[{"target_id": backup.target_id, "knowledge_ids": ["facts.demo.backup"]}])]

        prepared = await self.prepare(document, fields)
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertIn("negative_fact_cannot_select_positive_option", {issue.reason for issue in prepared.diagnostics})
        self.assertEqual(self.export(prepared).paragraphs[1].text, "☐ Quality policy / ☐ Backup policy")

    async def test_two_inline_slots_in_same_paragraph_are_written_right_to_left(self):
        document = Document()
        paragraph = document.add_paragraph()
        paragraph.add_run("Contact email: __").bold = True
        paragraph.add_run("___  Recall cadence: ..").italic = True
        paragraph.add_run("...")
        def fields(inventory):
            targets = inventory.targets
            return [self.proposal(inventory, targets=[targets[0].target_id], knowledge=("quality.email",), answer_type="text"),
                    self.proposal(inventory, targets=[targets[1].target_id], knowledge=("recall.frequency",), answer_type="text")]
        prepared = await self.prepare(document, fields)
        self.assertEqual(len(prepared.fields), 2)
        output = self.export(prepared)
        self.assertEqual(output.paragraphs[0].text, "Contact email: qa@example.invalid  Recall cadence: Every year")
        self.assertTrue(output.paragraphs[0].runs[0].bold)
        self.assertTrue(output.paragraphs[0].runs[1].italic)

    async def test_inline_blank_does_not_replace_an_existing_answer_beside_it(self):
        document = Document()
        document.add_paragraph("Existing code: 58   Contact email: _____")
        prepared = await self.prepare(document, lambda inventory: [self.proposal(
            inventory, knowledge=("quality.email",), answer_type="text")])
        self.assertEqual(self.export(prepared).paragraphs[0].text, "Existing code: 58   Contact email: qa@example.invalid")

    async def test_label_end_insertion_preserves_split_label_and_existing_neighbour(self):
        document = Document()
        document.add_paragraph("Existing code: 58")
        paragraph = document.add_paragraph()
        paragraph.add_run("Quality contact ").bold = True
        paragraph.add_run("email:").italic = True
        prepared = await self.prepare(document, lambda inventory: [self.proposal(
            inventory, question="p1", knowledge=("quality.email",), answer_type="text")])
        output = self.export(prepared)
        self.assertEqual(output.paragraphs[0].text, "Existing code: 58")
        self.assertEqual(output.paragraphs[1].text, "Quality contact email: qa@example.invalid")
        self.assertTrue(output.paragraphs[1].runs[0].bold)
        self.assertTrue(output.paragraphs[1].runs[1].italic)

    async def test_already_filled_label_has_no_automatic_insertion_target(self):
        document = Document()
        document.add_paragraph("Quality contact email: employee@example.invalid")
        prepared = await self.prepare(document, lambda inventory: [])
        self.assertFalse(any(target.writable for target in inventory_document(prepared._plan.input_path).targets))
        self.assertFalse(prepared.fields)

    async def test_generic_parenthesized_choices_are_grounded_without_a_label_vocabulary(self):
        document = Document()
        document.add_paragraph("Choose the recall rehearsal interval.")
        for label in ("Monthly", "Annually", "Other"):
            document.add_paragraph(label + " ( )")
        def fields(inventory):
            annual = next(target for target in inventory.targets if target.label == "Annually")
            return [self.proposal(inventory, knowledge=("recall.frequency",), choice_selections=[{
                "target_id": annual.target_id, "knowledge_ids": ["recall.frequency"]}])]
        prepared = await self.prepare(document, fields)
        output = self.export(prepared)
        self.assertEqual(output.paragraphs[1].text, "Monthly ( )")
        self.assertEqual(output.paragraphs[2].text, "Annually ( X)")
        self.assertEqual(output.paragraphs[3].text, "Other ( )")

    async def test_generic_choice_group_cannot_omit_an_existing_other_selection(self):
        document = Document()
        document.add_paragraph("Choose the recall rehearsal interval.")
        document.add_paragraph("Monthly ( ) Annually ( ) Other (X)")
        prepared = await self.prepare(document, lambda inventory: [self.proposal(
            inventory, targets=[target.target_id for target in inventory.targets if target.label != "Other"])])
        self.assert_choice_review(prepared)

    async def test_standalone_positive_yes_option_can_confirm_an_eligible_true_fact(self):
        document = Document()
        document.add_paragraph("Is the approved quality policy in place?")
        document.add_paragraph("Yes ( )")
        prepared = await self.prepare(document, lambda inventory: [self.proposal(inventory, answer_type="boolean_checkbox")])
        self.assertEqual(self.export(prepared).paragraphs[1].text, "Yes ( X)")

    async def test_single_confirmation_box_requires_true(self):
        document = Document()
        document.add_paragraph("We comply with the approved policy.")
        add_checkbox(document.add_paragraph(), "Confirm")
        prepared = await self.prepare(document, lambda inventory: [self.proposal(inventory, answer_type="boolean_checkbox")])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.PROPOSED)
        output = self.export(prepared)
        self.assertEqual(next(output.element.body.iter(qn("w14:checked"))).get(qn("w14:val")), "1")

    async def test_false_confirmation_box_stays_manual(self):
        document = Document()
        document.add_paragraph("We comply with the backup policy.")
        add_checkbox(document.add_paragraph(), "Confirm")
        prepared = await self.prepare(document, lambda inventory: [self.proposal(
            inventory, knowledge=("facts.demo.backup",), answer_type="boolean_checkbox")])
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertEqual(next(self.export(prepared).element.body.iter(qn("w14:checked"))).get(qn("w14:val")), "0")

    async def test_general_choice_uses_grounded_target_selection(self):
        document = Document()
        document.add_paragraph("Choose the recall rehearsal interval.")
        paragraph = document.add_paragraph()
        for label in ("Monthly", "Annually", "Other"):
            add_checkbox(paragraph, label)
        def fields(inventory):
            target = next(target for target in inventory.targets if target.label == "Annually")
            return [self.proposal(inventory, knowledge=("recall.frequency",), choice_selections=[{
                "target_id": target.target_id, "knowledge_ids": ["recall.frequency"]}])]
        prepared = await self.prepare(document, fields)
        self.assertEqual(prepared.fields[0].selected_options, ("Annually",))
        self.assertEqual(prepared.fields[0].fact_ids, ("demo.frequency",))
        output = self.export(prepared)
        self.assertEqual([node.get(qn("w14:val")) for node in output.element.body.iter(qn("w14:checked"))], ["0", "1", "0"])

    async def test_choice_cannot_use_a_fact_that_was_not_offered_for_the_field(self):
        document = self.native_document()
        def fields(inventory):
            return [self.proposal(inventory, choice_selections=[{
                "target_id": inventory.targets[0].target_id, "knowledge_ids": ["made_up"]}])]
        prepared = await self.prepare(document, fields)
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertFalse(prepared.fields[0].selected_options)
        self.assertTrue(any(issue.reason == "knowledge_reference_not_eligible" for issue in prepared.diagnostics))

    async def test_choice_labels_can_point_to_real_table_headings(self):
        document = Document()
        table = document.add_table(rows=2, cols=4)
        for cell, text in zip(table.rows[0].cells, ("Question", "Yes", "No", "N/A")):
            cell.text = text
        table.cell(1, 0).text = "Is the policy approved?"
        def fields(inventory):
            targets = [target for target in inventory.targets if dict(target.coordinates).get("row_index") == 1]
            labels = {target.target_id: f"t0.r0.c{dict(target.coordinates)['cell_index']}" for target in targets}
            return [self.proposal(inventory, question="t0.r1.c0", targets=[target.target_id for target in targets],
                                  option_label_source_ids=labels)]
        prepared = await self.prepare(document, fields)
        output = self.export(prepared)
        self.assertEqual([cell.text for cell in output.tables[0].rows[1].cells], ["Is the policy approved?", "X", "", ""])

    async def test_native_draft_contains_sourced_choices_and_inline_answers(self):
        prepared = await self.prepare(self.native_document(), lambda inventory: [self.proposal(inventory)])
        draft = create_editable_draft(prepared, self.root, knowledge=self.knowledge)
        self.assertEqual(next(Document(draft.path).element.body.iter(qn("w14:checked"))).get(qn("w14:val")), "1")

    async def test_changed_anchor_prevents_writing_instead_of_moving_the_answer(self):
        document = Document()
        document.add_paragraph("Contact email: _____")
        prepared = await self.prepare(document, lambda inventory: [self.proposal(
            inventory, knowledge=("quality.email",), answer_type="text")])
        source = self.root / "changed.docx"
        changed = Document(prepared._plan.input_path)
        changed.paragraphs[0].text = "Contact email: employee-entered value"
        changed.save(source)
        filled = fill_docx_fields(source, self.root / "unchecked.docx", prepared._plan.fields,
                                  prepared._plan.matches, {key: value.value for key, value in prepared._plan.candidates.items()})
        self.assertFalse(filled)
        self.assertEqual(Document(self.root / "unchecked.docx").paragraphs[0].text, changed.paragraphs[0].text)

    async def test_omitting_an_existing_mark_under_na_heading_stays_manual(self):
        document = Document()
        table = document.add_table(rows=2, cols=4)
        for cell, text in zip(table.rows[0].cells, ("Question", "Yes", "No", "N/A")):
            cell.text = text
        table.cell(1, 0).text = "Is the policy approved?"
        table.cell(1, 3).text = "X"
        def fields(inventory):
            targets = [target for target in inventory.targets
                       if dict(target.coordinates).get("row_index") == 1 and not target.current_selected]
            return [self.proposal(inventory, question="t0.r1.c0", targets=[target.target_id for target in targets],
                    option_label_source_ids={target.target_id: f"t0.r0.c{dict(target.coordinates)['cell_index']}" for target in targets})]
        prepared = await self.prepare(document, fields)
        self.assert_choice_review(prepared)

    async def test_paragraph_heading_reference_cannot_bypass_complete_group_check(self):
        document = Document()
        table = document.add_table(rows=2, cols=4)
        for cell, text in zip(table.rows[0].cells, ("Question", "Yes", "No", "N/A")):
            cell.text = text
        table.cell(1, 0).text = "Is the policy approved?"
        table.cell(1, 3).text = "X"
        def fields(inventory):
            targets = [target for target in inventory.targets
                       if dict(target.coordinates).get("row_index") == 1 and not target.current_selected]
            return [self.proposal(inventory, question="t0.r1.c0.p0", targets=[target.target_id for target in targets],
                    option_label_source_ids={target.target_id: f"t0.r0.c{dict(target.coordinates)['cell_index']}.p0" for target in targets})]
        prepared = await self.prepare(document, fields)
        self.assert_choice_review(prepared)

    async def test_shared_review_plan_reuses_three_option_and_parenthesized_writers(self):
        self.knowledge.intents["policy.status"] = IntentDefinition.model_validate({
            "label": "Policy status", "category": "traceability", "questions": {"en": ["Is the policy approved?"]},
            "response_type": "boolean", "selector": {"subject_role": "manufacturer", "predicate": "policy.status"},
        })
        for text in ("O Yes / O No / O N/A", "Yes ( ) / No ( ) / N/A ( )"):
            with self.subTest(text=text):
                document = Document()
                table = document.add_table(rows=1, cols=2)
                table.cell(0, 0).text = "Is the policy approved?"
                table.cell(0, 1).text = text
                source = self.root / "shared-writer.docx"
                document.save(source)
                self.original_digest = sha256(source.read_bytes()).hexdigest()
                prepared = prepare_review_fixture(ProcessingRequest(source, self.root / "final.docx", profile_id="demo",
                    as_of=date(2026, 10, 14)), knowledge=self.knowledge,
                    proposal_stub=lambda fields, **kwargs: [FieldMatch(
                        field_index=fields[0].field_index, knowledge_id="policy.status", confidence=1)])
                output = self.export(prepared)
                self.assertIn("X", output.tables[0].cell(0, 1).text)
                prepared._plan.output_path.unlink()

    async def test_two_separate_choice_groups_in_one_paragraph(self):
        document = Document()
        paragraph = document.add_paragraph("Is the policy approved? ")
        for label in ("Yes", "No", "N/A"):
            add_checkbox(paragraph, label)
        paragraph.add_run("Is a backup policy approved? ")
        for label in ("Yes", "No", "N/A"):
            add_checkbox(paragraph, label)
        def fields(inventory):
            groups = [[target.target_id for target in inventory.targets[start:start + 3]] for start in (0, 3)]
            return [self.proposal(inventory, targets=targets, knowledge=(identifier,))
                    for targets, identifier in zip(groups, ("facts.demo.policy", "facts.demo.backup"), strict=True)]
        prepared = await self.prepare(document, fields)
        self.assertEqual([row.selected_options for row in prepared.fields], [("Yes",), ("No",)])
        output = self.export(prepared)
        self.assertEqual([node.get(qn("w14:val")) for node in output.element.body.iter(qn("w14:checked"))],
                         ["1", "0", "0", "0", "1", "0"])

    async def test_two_static_groups_in_one_paragraph_keep_their_own_markers(self):
        document = Document()
        document.add_paragraph("Policy approved? Yes ( ) No ( ) N/A ( ). Backup approved? Yes ( ) No ( ) N/A ( ).")
        def fields(inventory):
            groups = [[target.target_id for target in inventory.targets[start:start + 3]] for start in (0, 3)]
            return [self.proposal(inventory, targets=targets, knowledge=(identifier,))
                    for targets, identifier in zip(groups, ("facts.demo.policy", "facts.demo.backup"), strict=True)]
        prepared = await self.prepare(document, fields)
        output = self.export(prepared)
        self.assertEqual(output.paragraphs[0].text, "Policy approved? Yes ( X) No ( ) N/A ( ). Backup approved? Yes ( ) No ( X) N/A ( ).")

    async def test_generated_word_field_results_are_not_recast_as_inline_blanks(self):
        document = Document()
        paragraph = document.add_paragraph("Quality email: ")
        field = OxmlElement("w:fldSimple")
        field.set(qn("w:instr"), "DOCPROPERTY QualityEmail")
        run = OxmlElement("w:r")
        text = OxmlElement("w:t")
        text.text = "_____"
        run.append(text)
        field.append(run)
        paragraph._p.append(field)
        source = self.root / "field.docx"
        document.save(source)
        inventory = inventory_document(source)
        self.assertFalse(any(target.writable for target in inventory.targets))
        self.assertTrue(any("field results" in limitation for limitation in inventory.limitations))

    async def test_checkbox_without_a_writable_display_does_not_block_document_review(self):
        document = self.native_document()
        content = next(document.element.body.iter(qn("w:sdtContent")))
        for child in list(content):
            content.remove(child)
        prepared = await self.prepare(document, lambda inventory: [self.proposal(inventory)])
        self.assertFalse(prepared.fields)
        self.assertTrue(any(issue.stage == "writing" and issue.reason == "unsupported_control_display"
                            for issue in prepared.diagnostics))
        draft = create_editable_draft(prepared, self.root, knowledge=self.knowledge)
        self.assertTrue(draft.path.is_file())

    async def test_inline_date_and_number_slots_keep_their_type_checks(self):
        for answer_type in ("date", "number"):
            with self.subTest(answer_type=answer_type):
                document = Document()
                document.add_paragraph("Requested value: _____")
                prepared = await self.prepare(document, lambda inventory: [self.proposal(
                    inventory, knowledge=("quality.email",), answer_type=answer_type)])
                self.assertEqual(prepared.fields[0].answer_type.value, answer_type)
                self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
                self.assertTrue(any(issue.reason == "answer_type_mismatch" for issue in prepared.diagnostics))
