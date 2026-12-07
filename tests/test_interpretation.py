"""Untrusted discovery cannot invent text, reuse targets or authorize writing."""

from dataclasses import replace
import json
from pathlib import Path
import tempfile
import unittest

from docx import Document
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Border, Side

from filling.docx_filler import fill_docx_fields
from filling.xlsx_filler import fill_xlsx_fields
from ingestion.inventory import inventory_document
from models.answers import FieldMatch
from models.interpretation import (
    DocumentInterpretation, FieldInterpretation, NativeRegion, NativeSource, NativeTarget,
    NativeTargetKind,
)
from models.questionnaire import AnswerType, FieldApplicability
from questionnaire.interpretation import parse_interpretation, validate_interpretation


class InterpretationValidationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)
        document = Document()
        document.add_paragraph("Traceability")
        document.add_paragraph("Describe the tracing process")
        document.add_paragraph()
        document.add_paragraph("Existing private answer")
        self.source = self.directory / "form.docx"
        document.save(str(self.source))
        self.inventory = inventory_document(self.source)

    def proposal(self, **changes):
        values = {
            "question_source_ids": ("p1",), "context_source_ids": ("p0",),
            "target_ids": ("p2.text",), "confidence": 0.95,
        }
        values.update(changes)
        return FieldInterpretation(**values)

    def validate(self, *proposals, **kwargs):
        return validate_interpretation(
            self.inventory, DocumentInterpretation(fields=proposals), **kwargs,
        )

    def test_grounded_labels_context_and_coordinates_use_local_sources(self):
        result = self.validate(self.proposal())
        self.assertFalse(result.issues)
        self.assertEqual(len(result.fields), 1)
        field = result.fields[0]
        self.assertEqual(field.label, "Describe the tracing process")
        self.assertEqual(field.context_labels, ["Traceability"])
        self.assertEqual(field.paragraph_index, 2)
        self.assertIsNone(field.current_value)
        self.assertEqual(field.applicability, FieldApplicability.UNKNOWN)
        self.assertEqual(result.origins[0].question_source_ids, ("p1",))
        self.assertEqual(result.origins[0].target_ids, ("p2.text",))
        self.assertEqual(set(result.unclaimed_target_ids), {'p0.inspect', 'p1.inspect', 'p3.inspect'})

    def test_excel_row_association_needs_review_without_losing_the_mapping(self):
        source = self.directory / "rows.xlsx"
        workbook = Workbook()
        workbook.active.append(["Describe the product flow", None])
        workbook.active.append(["ISO 22000", None])
        for row in (1, 2):
            workbook.active.cell(row, 2).border = Border(bottom=Side(style="thin"))
        workbook.save(source)
        workbook.close()
        inventory = inventory_document(source)
        item = self.proposal(question_source_ids=("s0.r0.c0",), context_source_ids=(), target_ids=("s0.r1.c1.text",))
        result = validate_interpretation(inventory, DocumentInterpretation(fields=(item,)))
        self.assertEqual(len(result.fields), 1)
        self.assertEqual(result.issues[0].reason, "question_target_row_mismatch")
        self.assertEqual(result.issues[0].severity, "review")
        item = item.model_copy(update={"question_source_ids": ("s0.r1.c0",), "context_source_ids": ("s0.r0.c0",)})
        result = validate_interpretation(inventory, DocumentInterpretation(fields=(item,)))
        self.assertEqual(result.fields[0].label, "ISO 22000")

    def test_word_distance_is_advice_and_owner_checks_remain_separate(self):
        document = Document()
        document.add_paragraph("Company name")
        document.add_paragraph("")
        for number in range(8):
            document.add_paragraph(f"Unrelated section {number}")
        document.add_paragraph("For the customer's review")
        document.add_table(rows=1, cols=1)
        document.save(self.source)
        self.inventory = inventory_document(self.source)
        result = self.validate(self.proposal(question_source_ids=("p0",), context_source_ids=(),
                                            target_ids=("t0.r0.c0.text",)))
        self.assertEqual(len(result.fields), 1)
        self.assertEqual(result.issues[0].reason, "question_target_location_mismatch")
        self.assertEqual(result.issues[0].severity, "advisory")
        # The first blank remains correctly associated with its own company label.
        result = self.validate(self.proposal(question_source_ids=("p0",), context_source_ids=(), target_ids=("p1.text",)))
        self.assertEqual(len(result.fields), 1)

    def test_word_question_before_a_table_and_distant_aligned_header_remain_supported(self):
        document = Document()
        document.add_paragraph("Describe the requested process")
        table = document.add_table(rows=10, cols=2)
        table.cell(0, 1).text = "Email"
        document.save(self.source)
        self.inventory = inventory_document(self.source)
        result = self.validate(
            self.proposal(question_source_ids=("p0",), context_source_ids=(), target_ids=("t0.r0.c0.text",)),
            self.proposal(question_source_ids=("t0.r0.c1",), context_source_ids=(), target_ids=("t0.r9.c1.text",)),
        )
        self.assertFalse(result.issues)
        self.assertEqual(len(result.fields), 2)

    def test_word_contact_row_cannot_borrow_a_neighbouring_responsibility_label(self):
        document = Document()
        table = document.add_table(rows=3, cols=3)
        table.cell(0, 1).text = "Name"
        table.cell(0, 2).text = "Email"
        table.cell(1, 0).text = "Sales"
        table.cell(2, 0).text = "Manufacturing"
        document.save(self.source)
        self.inventory = inventory_document(self.source)
        for question, target in (("t0.r1.c0", "t0.r2.c1.text"), ("t0.r2.c0", "t0.r1.c2.text")):
            with self.subTest(question=question, target=target):
                result = self.validate(self.proposal(question_source_ids=(question,),
                    context_source_ids=(), target_ids=(target,)))
                self.assertEqual(len(result.fields), 1)
                self.assertEqual(result.issues[0].reason, "question_target_row_mismatch")
                self.assertEqual(result.issues[0].severity, "review")
        for question, context in (("t0.r2.c0", "t0.r0.c1"), ("t0.r0.c1", "t0.r2.c0")):
            result = self.validate(self.proposal(question_source_ids=(question,),
                context_source_ids=(context,), target_ids=("t0.r2.c1.text",)))
            self.assertFalse(result.issues)
            self.assertEqual(len(result.fields), 1)

    def test_excel_answer_below_a_question_and_vertically_merged_labels_still_work(self):
        for merge in (False, True):
            with self.subTest(merged_label=merge):
                source = self.directory / "vertical.xlsx"
                workbook = Workbook()
                workbook.active["A1"] = "Describe the product flow"
                if merge:
                    workbook.active.merge_cells("A1:A2")
                workbook.active["B2"].border = Border(bottom=Side(style="thin"))
                workbook.save(source)
                workbook.close()
                inventory = inventory_document(source)
                item = self.proposal(question_source_ids=("s0.r0.c0",), context_source_ids=(), target_ids=("s0.r1.c1.text",))
                result = validate_interpretation(inventory, DocumentInterpretation(fields=(item,)))
                self.assertFalse(result.issues)
                self.assertEqual(len(result.fields), 1)

    def test_blank_row_containers_do_not_invalidate_a_real_grounded_question(self):
        for changes in [{"question_source_ids": ("p1", "p2")},
                        {"context_source_ids": ("p0", "p2")}]:
            with self.subTest(changes=changes):
                result = self.validate(self.proposal(**changes))
                self.assertFalse(result.issues)
                self.assertEqual(result.fields[0].label, "Describe the tracing process")
                self.assertEqual(result.fields[0].context_labels, ["Traceability"])

    def test_schema_feedback_contains_paths_and_types_without_private_values(self):
        payload = {"fields": [{"question_source_ids": ["p1"], "target_ids": ["p2.text"],
                  "confidence": "PRIVATE-CONFIDENCE", "PRIVATE-EXTRA-PROPERTY": "PRIVATE-VALUE"}]}
        with self.assertRaises(ValueError) as captured:
            parse_interpretation(json.dumps(payload))
        details = captured.exception.details
        self.assertTrue(any(item["path"] == ["fields", 0, "confidence"] for item in details))
        self.assertTrue(any(item["type"] == "extra_forbidden" for item in details))
        self.assertNotIn("PRIVATE", json.dumps(details))
        self.assertNotIn("PRIVATE", repr(captured.exception))

    def test_schema_rejects_invented_text_values_coordinates_and_business_scope(self):
        for extra in ["label", "context_labels", "value", "knowledge_id", "paragraph_index", "applicability", "role"]:
            with self.subTest(extra=extra):
                payload = {
                    "fields": [{
                        "question_source_ids": ["p1"], "target_ids": ["p2.text"],
                        "confidence": 0.95, extra: "PRIVATE-INJECTED-VALUE",
                    }],
                }
                with self.assertRaises(ValueError) as captured:
                    parse_interpretation(json.dumps(payload))
                self.assertNotIn("PRIVATE-INJECTED-VALUE", str(captured.exception))
        with self.assertRaises(ValueError):
            parse_interpretation('{"fields": [], "answer": "invented"}')

    def test_schema_accepts_reference_only_json_and_rejects_malformed_envelopes(self):
        payload = {"fields": [{
            "question_source_ids": ["p1"], "context_source_ids": ["p0"],
            "target_ids": ["p2.text"], "answer_type": "multiline_text", "confidence": 0.95,
        }]}
        response = parse_interpretation(json.dumps(payload))
        self.assertEqual(response.fields[0].answer_type, AnswerType.MULTILINE_TEXT)
        self.assertEqual(len(validate_interpretation(self.inventory, response).fields), 1)
        for malformed in ["not JSON", "[]", '{"fields": [{}]}', '{"fields": [], "unresolved_source_ids": 2}']:
            with self.subTest(malformed=malformed):
                with self.assertRaises(ValueError):
                    parse_interpretation(malformed)

    def test_unknown_empty_and_duplicate_source_references_are_explained(self):
        cases = [
            ({"question_source_ids": ("invented",)}, "unknown_source_reference"),
            ({"question_source_ids": ("p2",)}, "empty_source_reference"),
            ({"question_source_ids": ("p1", "p1")}, "duplicate_source_reference"),
            ({"context_source_ids": ("p1",)}, "duplicate_source_reference"),
        ]
        for changes, reason in cases:
            with self.subTest(reason=reason, changes=changes):
                result = self.validate(self.proposal(**changes))
                self.assertFalse(result.fields)
                self.assertEqual(result.issues[0].reason, reason)
                self.assertIn("p2.text", result.unclaimed_target_ids)

    def test_unknown_and_duplicate_targets_are_explained(self):
        for identifiers, reason in [
            (("p99.text",), "unknown_target_reference"),
            (("p2.text", "p2.text"), "duplicate_target_reference"),
        ]:
            result = self.validate(self.proposal(target_ids=identifiers))
            self.assertFalse(result.fields)
            self.assertEqual(result.issues[0].reason, reason)

    def test_known_but_unoffered_references_are_not_accepted(self):
        result = self.validate(self.proposal(), offered_source_ids=frozenset({"p1"}))
        self.assertEqual(result.issues[0].reason, "source_reference_not_offered")
        result = self.validate(self.proposal(), offered_target_ids=frozenset())
        self.assertEqual(result.issues[0].reason, "target_reference_not_offered")
        for values in [
            {"offered_source_ids": frozenset({"unknown"})},
            {"offered_target_ids": frozenset({"unknown"})},
        ]:
            with self.assertRaisesRegex(ValueError, "Offered references"):
                self.validate(self.proposal(), **values)

    def test_two_proposals_cannot_silently_choose_the_same_blank_target(self):
        result = self.validate(self.proposal(), self.proposal(question_source_ids=("p3",)))
        self.assertFalse(result.fields)
        self.assertEqual([issue.reason for issue in result.issues], [
            "overlapping_targets", "overlapping_targets",
        ])
        self.assertEqual(set(result.unclaimed_target_ids), {target.target_id for target in self.inventory.targets})

    def test_whole_cell_and_paragraph_targets_overlap_but_separate_paragraphs_do_not(self):
        coordinates = (("table_index", 0), ("row_index", 0), ("cell_index", 0))
        sources = self.inventory.sources + (
            NativeSource("cell", "row", "", coordinates),
            NativeSource("cell.p0", "cell", "", coordinates + (("cell_paragraph_index", 0),)),
            NativeSource("cell.p1", "cell", "", coordinates + (("cell_paragraph_index", 1),)),
        )
        targets = (
            NativeTarget("cell.text", "cell", NativeTargetKind.BLANK_TEXT, coordinates),
            NativeTarget("cell.p0.text", "cell.p0", NativeTargetKind.BLANK_TEXT, sources[-2].coordinates),
            NativeTarget("cell.p1.text", "cell.p1", NativeTargetKind.BLANK_TEXT, sources[-1].coordinates),
        )
        regions = tuple(replace(region, target_ids=()) for region in self.inventory.regions) + (
            NativeRegion("row", ("cell", "cell.p0", "cell.p1"), tuple(target.target_id for target in targets)),)
        inventory = replace(self.inventory, sources=sources, targets=targets, regions=regions)
        interpretation = DocumentInterpretation(fields=(
            self.proposal(target_ids=("cell.text",)), self.proposal(target_ids=("cell.p0.text",)),
        ))
        result = validate_interpretation(inventory, interpretation)
        self.assertFalse(result.fields)
        self.assertEqual(len(result.issues), 2)
        result = validate_interpretation(inventory, DocumentInterpretation(fields=(
            self.proposal(target_ids=("cell.p0.text",)), self.proposal(target_ids=("cell.p1.text",)),
        )))
        self.assertEqual(len(result.fields), 2)

    def test_unsupported_controls_cannot_be_recast_as_text_answers(self):
        target = self.inventory.targets[0]
        for kind in NativeTargetKind:
            if kind == NativeTargetKind.BLANK_TEXT:
                continue
            with self.subTest(kind=kind):
                inventory = replace(self.inventory, targets=(replace(target, kind=kind),))
                result = validate_interpretation(inventory, DocumentInterpretation(fields=(self.proposal(),)))
                self.assertFalse(result.fields)
                self.assertEqual(result.issues[0].reason, "unsupported_target_kind")

    def test_unsupported_types_stay_unclaimed_and_low_confidence_stays_visible_for_review(self):
        for response_type in [AnswerType.DROPDOWN, AnswerType.SIGNATURE]:
            result = self.validate(self.proposal(answer_type=response_type))
            self.assertFalse(result.fields)
            self.assertEqual(result.issues[0].reason, "unsupported_response_type")
        manual = self.validate(self.proposal(answer_type=AnswerType.MANUAL_ONLY))
        self.assertEqual(manual.fields[0].answer_type, AnswerType.MANUAL_ONLY)
        self.assertNotIn("p2.text", manual.unclaimed_target_ids)
        result = self.validate(self.proposal(confidence=0.79))
        self.assertEqual(result.issues[0].reason, "low_interpretation_confidence")
        self.assertEqual(result.issues[0].severity, "review")
        self.assertEqual(len(result.fields), 1)
        self.assertNotIn("p2.text", result.unclaimed_target_ids)

    def test_protected_questions_cannot_become_writable_text(self):
        for label in ["Signature", "Company stamp", "Unterschrift", "IBAN", "Bank account", "SWIFT"]:
            with self.subTest(label=label):
                sources = tuple(replace(source, text=label) if source.source_id == "p1" else source
                                for source in self.inventory.sources)
                inventory = replace(self.inventory, sources=sources)
                result = validate_interpretation(inventory, DocumentInterpretation(fields=(self.proposal(),)))
                self.assertFalse(result.fields)
                self.assertEqual(result.issues[0].reason, "protected_question")

    def test_nonblank_selected_and_hidden_targets_are_never_materialized(self):
        target = self.inventory.targets[0]
        sources = tuple(replace(source, text="Existing answer") if source.source_id == "p2" else source
                        for source in self.inventory.sources)
        result = validate_interpretation(replace(self.inventory, sources=sources),
                                        DocumentInterpretation(fields=(self.proposal(),)))
        self.assertEqual(result.issues[0].reason, "target_is_not_blank")
        result = validate_interpretation(replace(self.inventory, targets=(replace(target, current_selected=True),)),
                                        DocumentInterpretation(fields=(self.proposal(),)))
        self.assertEqual(result.issues[0].reason, "target_is_not_blank")
        sources = tuple(replace(source, hidden=True) if source.source_id == "p2" else source
                        for source in self.inventory.sources)
        result = validate_interpretation(replace(self.inventory, sources=sources),
                                        DocumentInterpretation(fields=(self.proposal(),)))
        self.assertEqual(result.issues[0].reason, "hidden_target_reference")

    def test_hidden_questions_cannot_supply_context(self):
        sources = tuple(replace(source, hidden=True) if source.source_id == "p0" else source
                        for source in self.inventory.sources)
        result = validate_interpretation(replace(self.inventory, sources=sources),
                                        DocumentInterpretation(fields=(self.proposal(),)))
        self.assertEqual(result.issues[0].reason, "hidden_source_reference")

    def test_bank_context_protects_generic_name_and_number_questions(self):
        sources = tuple(replace(source, text="Bank details") if source.source_id == "p0" else source
                        for source in self.inventory.sources)
        result = validate_interpretation(replace(self.inventory, sources=sources),
                                        DocumentInterpretation(fields=(self.proposal(),)))
        self.assertEqual(result.issues[0].reason, "protected_question")

    def test_formula_sources_cannot_supply_questions_context_or_unresolved_text(self):
        sources = tuple(replace(source, has_formula=True) if source.source_id == "p0" else source
                        for source in self.inventory.sources)
        inventory = replace(self.inventory, sources=sources)
        response = DocumentInterpretation(fields=(self.proposal(),), unresolved_source_ids=("p0",))
        result = validate_interpretation(inventory, response)
        self.assertFalse(result.fields)
        self.assertFalse(result.unresolved_source_ids)
        self.assertEqual([issue.reason for issue in result.issues], [
            "formula_source_reference", "invalid_unresolved_source_reference",
        ])

    def test_coordinates_cannot_mix_formats_or_depart_from_their_source(self):
        target = self.inventory.targets[0]
        for coordinates in [
            (("paragraph_index", -1),), (("paragraph_index", True),),
            (("paragraph_index", 2), ("sheet_index", 0)),
            (("paragraph_index", 2), ("paragraph_index", 2)),
            (("paragraph_index", 99),),
        ]:
            with self.subTest(coordinates=coordinates):
                inventory = replace(self.inventory, targets=(replace(target, coordinates=coordinates),))
                result = validate_interpretation(inventory, DocumentInterpretation(fields=(self.proposal(),)))
                self.assertEqual(result.issues[0].reason, "invalid_native_coordinates")

    def test_explicit_unresolved_sources_and_unused_targets_are_retained(self):
        response = DocumentInterpretation(unresolved_source_ids=("p1", "p1", "unknown", "p2"))
        result = validate_interpretation(self.inventory, response)
        self.assertEqual(result.unresolved_source_ids, ("p1",))
        self.assertEqual(len(result.issues), 3)
        self.assertEqual(set(result.unclaimed_target_ids), {target.target_id for target in self.inventory.targets})
        self.assertEqual(result.limitations, self.inventory.limitations)
        result = validate_interpretation(self.inventory, response, offered_source_ids=frozenset())
        self.assertFalse(result.unresolved_source_ids)

    def test_stale_input_invalid_inventory_and_invalid_threshold_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "IDs must be unique"):
            validate_interpretation(replace(self.inventory, sources=self.inventory.sources * 2),
                                    DocumentInterpretation())
        with self.assertRaisesRegex(ValueError, "existing inventory sources"):
            validate_interpretation(replace(self.inventory, targets=(replace(
                self.inventory.targets[0], source_id="invented",
            ),)), DocumentInterpretation())
        with self.assertRaisesRegex(ValueError, "between zero and one"):
            self.validate(self.proposal(), minimum_confidence=1.1)
        self.source.write_bytes(self.source.read_bytes() + b"changed after inventory")
        with self.assertRaisesRegex(ValueError, "Input changed"):
            self.validate(self.proposal())

    def test_new_fields_use_existing_native_word_writer_without_changing_questions(self):
        original = self.source.read_bytes()
        result = self.validate(self.proposal())
        output = self.directory / "reviewed.docx"
        matches = [
            FieldMatch(field_index=0, knowledge_id="test.local.value", confidence=1),
        ]
        values = {"test.local.value": "Approved local fixture value"}
        self.assertEqual(fill_docx_fields(
            self.source, output, result.fields, matches, values,
        ), [])
        # Simulate the trusted service checking an unconditional fixture. The
        # interpreter itself has no authority to declare applicability.
        applicable_fields = tuple(field.model_copy(update={
            "applicability": FieldApplicability.APPLICABLE,
        }) for field in result.fields)
        written = fill_docx_fields(self.source, output, applicable_fields, matches, values)
        self.assertEqual(written, [0])
        self.assertEqual(self.source.read_bytes(), original)
        paragraphs = Document(str(output)).paragraphs
        self.assertEqual(paragraphs[1].text, "Describe the tracing process")
        self.assertEqual(paragraphs[2].text, "Approved local fixture value")
        self.assertEqual(paragraphs[3].text, "Existing private answer")

    def test_new_fields_use_existing_native_excel_writer_without_changing_cells(self):
        workbook = Workbook()
        worksheet = workbook.active
        worksheet["A1"] = "Describe your tracing process"
        worksheet["D4"].border = Border(bottom=Side(style="thin"))
        worksheet["E4"] = "Preserved existing value"
        source = self.directory / "form.xlsx"
        workbook.save(source)
        workbook.close()
        original = source.read_bytes()
        inventory = inventory_document(source)
        response = DocumentInterpretation(fields=(FieldInterpretation(
            question_source_ids=("s0.r0.c0",), target_ids=("s0.r3.c3.text",), confidence=0.95,
        ),))
        result = validate_interpretation(inventory, response)
        output = self.directory / "reviewed.xlsx"
        matches = [
            FieldMatch(field_index=0, knowledge_id="test.local.value", confidence=1),
        ]
        values = {"test.local.value": "Approved local fixture value"}
        self.assertEqual(fill_xlsx_fields(source, output, result.fields, matches, values), [])
        applicable_fields = tuple(field.model_copy(update={
            "applicability": FieldApplicability.APPLICABLE,
        }) for field in result.fields)
        written = fill_xlsx_fields(source, output, applicable_fields, matches, values)
        self.assertEqual(written, [0])
        self.assertEqual(source.read_bytes(), original)
        workbook = load_workbook(output)
        try:
            self.assertEqual(workbook.active["D4"].value, "Approved local fixture value")
            self.assertEqual(workbook.active["A1"].value, "Describe your tracing process")
            self.assertEqual(workbook.active["E4"].value, "Preserved existing value")
            self.assertEqual(workbook.active["D4"].border.bottom.style, "thin")
        finally:
            workbook.close()
