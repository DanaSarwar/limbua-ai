"""Excel in-cell checkboxes: read as boxes, ticked from approved Knowledge, never overwritten."""

from dataclasses import replace
from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from xml.etree import ElementTree
from zipfile import ZIP_DEFLATED, ZipFile

from openpyxl import Workbook
from openpyxl.styles import Font

from ingestion.inventory import inventory_document
from ingestion.xlsx.package import CELL_CONTROL_URI
from models.knowledge import KnowledgeBase
from models.processing import ProcessingRequest
from models.review import ProposalStatus, ReviewAction, ReviewApproval, ReviewDecision
from questionnaire.service import export_reviewed_questionnaire, prepare_assisted_questionnaire
from tests.agent_fixtures import keep_fixture, verify_fixture
from tests.test_discovery import FakeClient, combined_reply, demo_knowledge

MAIN = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
BAG_PART = "xl/featurePropertyBag/featurePropertyBag.xml"
BAG = ('<FeaturePropertyBags xmlns="http://schemas.microsoft.com/office/spreadsheetml/2022/featurepropertybag">'
       '<bag type="Checkbox"/><bag type="XFControls"><bagId k="CellControl">0</bagId></bag>'
       '<bag type="XFComplement"><bagId k="XFControls">1</bagId></bag></FeaturePropertyBags>')
CHECKBOX_EXT = (f'<extLst><ext uri="{CELL_CONTROL_URI}" '
                'xmlns:xfpb="http://schemas.microsoft.com/office/spreadsheetml/2022/featurepropertybag">'
                '<xfpb:xfComplement i="0"/></ext></extLst>')


def build(path):
    """B2:C2 a Yes/No group, B3 a lone box, B4:C4 a group the customer already answered."""
    rows = [["Question", "Yes", "No"],
            ["Is there a recall procedure?", False, False],
            ["Recall procedure attached", False],
            ["Customer decision", True, False],
            ["Certified?", "Yes", False, "No", False]]       # each box after its caption
    build_rows(path, rows, ("B2", "C2", "B3", "B4", "C4", "C5", "E5"))


def build_rows(path, rows, boxes):
    """Save ``rows`` and turn the cells named in ``boxes`` into Excel in-cell checkboxes."""
    workbook = Workbook()
    sheet = workbook.active
    for row in rows:
        sheet.append(row)
    for coordinate in boxes:
        sheet[coordinate].font = Font(bold=True)       # a style of their own, made a checkbox below
    first = boxes[0]
    plain = path.with_suffix(".plain.xlsx")
    workbook.save(plain)
    with ZipFile(plain) as package:
        sheet_xml = ElementTree.fromstring(package.read("xl/worksheets/sheet1.xml"))
        style = next(cell.get("s") for cell in sheet_xml.iter(f"{MAIN}c") if cell.get("r") == first)
        with ZipFile(path, "w", compression=ZIP_DEFLATED) as output:
            for info in package.infolist():
                data = package.read(info.filename).decode()
                if info.filename == "xl/styles.xml":
                    data = _with_checkbox_style(data, int(style))
                elif info.filename == "[Content_Types].xml":
                    data = data.replace("</Types>", f'<Override PartName="/{BAG_PART}" '
                                        'ContentType="application/vnd.ms-excel.featurepropertybag+xml"/></Types>')
                elif info.filename == "xl/_rels/workbook.xml.rels":
                    data = data.replace("</Relationships>", '<Relationship Id="rIdBag" Type="http://schemas.'
                                        'microsoft.com/office/2022/11/relationships/FeaturePropertyBag" '
                                        'Target="featurePropertyBag/featurePropertyBag.xml"/></Relationships>')
                output.writestr(info, data)
            output.writestr(BAG_PART, BAG)
    plain.unlink()


def _with_checkbox_style(styles, index):
    start = styles.index("<cellXfs")
    position = start
    for _ in range(index + 1):
        position = styles.index("<xf ", position + 1)
    end = styles.index(">", position)
    if styles[end - 1] == "/":                        # <xf .../> becomes <xf ...>ext</xf>
        return styles[:end - 1] + ">" + CHECKBOX_EXT + "</xf>" + styles[end + 1:]
    closing = styles.index("</xf>", end)
    return styles[:closing] + CHECKBOX_EXT + styles[closing:]


def cells(path):
    with ZipFile(path) as package:
        root = ElementTree.fromstring(package.read("xl/worksheets/sheet1.xml"))
    return {cell.get("r"): cell for cell in root.iter(f"{MAIN}c")}


class ExcelCheckboxReadingTests(unittest.TestCase):
    def test_checkbox_cells_are_boxes_and_a_ticked_one_is_selected(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "form.xlsx"
            build(path)
            inventory = inventory_document(path)
            boxes = {target.target_id: target.current_selected for target in inventory.targets
                     if target.kind.value == "native_checkbox"}
            self.assertEqual(boxes, {"s0.r1.c1.checkbox.0": False, "s0.r1.c2.checkbox.0": False,
                                     "s0.r2.c1.checkbox.0": False, "s0.r3.c1.checkbox.0": True,
                                     "s0.r3.c2.checkbox.0": False, "s0.r4.c2.checkbox.0": False,
                                     "s0.r4.c4.checkbox.0": False})
            texts = {source.source_id: source.text for source in inventory.sources}
            self.assertEqual((texts["s0.r1.c1"], texts["s0.r3.c1"]), ("☐", "☒"))
            targets = {target.target_id: target for target in inventory.targets}
            # "Yes ☐ No ☐" in cells: each box takes the caption just left of it.
            self.assertEqual([targets[f"s0.r4.c{column}.checkbox.0"].label for column in (2, 4)], ["Yes", "No"])
            # Boxes under Yes/No column headings get those headings as an observed hint.
            from questionnaire.response_targets import native_option_column
            hints = [native_option_column(targets[f"s0.r1.c{column}.checkbox.0"], inventory) for column in (1, 2)]
            self.assertEqual([hint.source_id for hint in hints], ["s0.r0.c1", "s0.r0.c2"])
            self.assertIsNone(targets["s0.r2.c1.checkbox.0"].label)      # a lone box beside its question


class ExcelCheckboxFillingTests(unittest.IsolatedAsyncioTestCase):
    async def test_approved_choices_tick_boxes_and_keep_the_package(self):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "form.xlsx"
            build(source)
            digest = sha256(source.read_bytes()).hexdigest()
            data = demo_knowledge().model_dump(mode="json", by_alias=True)
            data["facts"]["recall.procedure"] = {**data["facts"]["demo.frequency"], "predicate": "recall.procedure",
                                                 "value": {"type": "boolean", "data": True}}
            data["intents"]["recall.procedure"] = {"label": "Recall procedure exists", "category": "traceability",
                "questions": {"en": ["Is there a recall procedure?"]},
                "selector": {"subject_role": "manufacturer", "predicate": "recall.procedure"},
                "response_type": "boolean", "semantics": {"topic": "traceability", "answer_kind": "status"}}
            knowledge = KnowledgeBase.model_validate(data)
            request = ProcessingRequest(source, Path(temporary) / "out.xlsx", profile_id="demo",
                                        as_of=date(2026, 11, 5))
            group = ["s0.r1.c1.checkbox.0", "s0.r1.c2.checkbox.0"]
            proposals = [
                {"question_source_ids": ["s0.r1.c0"], "target_ids": group, "answer_type": "single_choice",
                 "confidence": .99, "knowledge_ids": ["recall.procedure"],
                 "option_label_source_ids": dict(zip(group, ["s0.r0.c1", "s0.r0.c2"])),
                 "request": {"kind": "status", "subject_role": "manufacturer"}},
                {"question_source_ids": ["s0.r2.c0"], "target_ids": ["s0.r2.c1.checkbox.0"],
                 "answer_type": "boolean_checkbox", "confidence": .99, "knowledge_ids": ["recall.procedure"],
                 "option_label_source_ids": {"s0.r2.c1.checkbox.0": "s0.r2.c0"},
                 "request": {"kind": "status", "subject_role": "manufacturer"}},
            ]
            client = FakeClient([combined_reply(proposals), keep_fixture, verify_fixture])
            prepared = await prepare_assisted_questionnaire(request, client=client, knowledge=knowledge)
            self.assertEqual([row.status for row in prepared.fields], [ProposalStatus.PROPOSED] * 2,
                             [(issue.reason, issue.field_index) for issue in prepared.diagnostics])
            approval = ReviewApproval(prepared.review_id, tuple(
                ReviewDecision(row.field_index, ReviewAction.ACCEPT) for row in prepared.fields))
            result = export_reviewed_questionnaire(prepared, approval, knowledge=knowledge)
            written = cells(result.output_path)
            original = cells(source)
            # Yes and the lone box are ticked; No stays clear; every box keeps its checkbox style.
            self.assertEqual({ref: written[ref].findtext(f"{MAIN}v") for ref in ("B2", "C2", "B3", "B4", "C4")},
                             {"B2": "1", "C2": "0", "B3": "1", "B4": "1", "C4": "0"})
            for ref in ("B2", "C2", "B3"):
                self.assertEqual((written[ref].get("t"), written[ref].get("s")), ("b", original[ref].get("s")))
            with ZipFile(result.output_path) as package:
                self.assertIn(BAG_PART, package.namelist())
            self.assertEqual(sha256(source.read_bytes()).hexdigest(), digest)

    def test_a_group_with_a_ticked_box_is_never_changed(self):
        from filling.xlsx_filler import _checkbox_ticks
        from models.questionnaire import AnswerType, DocumentField, DocumentOption, OptionControlKind
        from openpyxl import load_workbook
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "form.xlsx"
            build(source)
            options = [DocumentOption(label=label, control_kind=OptionControlKind.NATIVE_CHECKBOX, control_index=0,
                                      sheet_index=0, row_index=3, column_index=column)
                       for label, column in (("Yes", 1), ("No", 2))]
            field = DocumentField(field_index=0, label="Customer decision", answer_type=AnswerType.SINGLE_CHOICE,
                                  options=options)
            workbook = load_workbook(source)
            self.addCleanup(workbook.close)
            self.assertEqual(_checkbox_ticks(source, workbook, field, "No", ["No"], {}), {})
            # The same group, still blank, would be ticked.
            blank = replace_row(field, 1)
            self.assertEqual(_checkbox_ticks(source, workbook, blank, "No", ["No"], {}), {"C2": True})


class ExcelAllergenMatrixTests(unittest.IsolatedAsyncioTestCase):
    """A row of boxes under column headings, answered like an allergen declaration."""

    BOXES = ["s0.r1.c1.checkbox.0", "s0.r1.c2.checkbox.0", "s0.r1.c3.checkbox.0"]
    FACTS = ["crustaceans.contained", "crustaceans.same_line"]

    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "allergens.xlsx"
        # "and products thereof" names one allergen category; it is not a joined request.
        build_rows(self.source, [["Allergens", "Contained", "Traces", "Not contained"],
                                 ["Crustaceans and products thereof", False, False, False]], ("B2", "C2", "D2"))
        data = demo_knowledge().model_dump(mode="json", by_alias=True)
        for identifier in self.FACTS:
            data["facts"][identifier] = {**data["facts"]["demo.frequency"], "predicate": identifier,
                                         "value": {"type": "boolean", "data": False}}
            data["intents"][identifier] = {"label": identifier, "category": "traceability",
                "questions": {"en": [identifier]},
                "selector": {"subject_role": "manufacturer", "predicate": identifier},
                "response_type": "boolean", "semantics": {"topic": "traceability", "answer_kind": "status"}}
        self.knowledge = KnowledgeBase.model_validate(data)

    def proposal(self, **extra):
        return {"question_source_ids": ["s0.r1.c0"], "target_ids": self.BOXES, "answer_type": "single_choice",
                "confidence": .99, "knowledge_ids": self.FACTS,
                "option_label_source_ids": dict(zip(self.BOXES, ["s0.r0.c1", "s0.r0.c2", "s0.r0.c3"])),
                "request": {"kind": "status", "subject_role": "manufacturer"}, **extra}

    async def prepare(self, proposal):
        request = ProcessingRequest(self.source, self.root / "out.xlsx", profile_id="demo", as_of=date(2026, 11, 5))
        client = FakeClient([combined_reply([proposal]), keep_fixture, verify_fixture])
        return await prepare_assisted_questionnaire(request, client=client, knowledge=self.knowledge), client

    async def test_no_facts_tick_not_contained_without_a_plan(self):
        prepared, client = await self.prepare(self.proposal(
            choice_selections=[{"target_id": self.BOXES[2], "knowledge_ids": self.FACTS}]))
        self.assertEqual([row.status for row in prepared.fields], [ProposalStatus.PROPOSED],
                         [(issue.reason, issue.field_index) for issue in prepared.diagnostics])
        # The model may tick Excel boxes: the reply format offers them as selections.
        schema = client.calls[0]["response_format"]["json_schema"]["schema"]
        self.assertNotEqual(_selection_limit(schema), 0)
        approval = ReviewApproval(prepared.review_id, (ReviewDecision(0, ReviewAction.ACCEPT),))
        written = cells(export_reviewed_questionnaire(prepared, approval, knowledge=self.knowledge).output_path)
        self.assertEqual({ref: written[ref].findtext(f"{MAIN}v") for ref in ("B2", "C2", "D2")},
                         {"B2": "0", "C2": "0", "D2": "1"})

    async def test_a_group_without_a_named_box_must_name_one_when_corrected(self):
        prepared, client = await self.prepare(self.proposal())
        self.assertEqual(prepared.fields[0].status, ProposalStatus.MANUAL_REVIEW)
        self.assertIn("choice_selection_missing", {issue.reason for issue in prepared.diagnostics})
        slot = (client.calls[1]["response_format"]["json_schema"]["schema"]
                ["properties"]["field_edits"]["properties"]["F0"])
        repair = slot if "required" in slot else slot["anyOf"][0]
        self.assertIn("choice_selections", repair["required"])
        self.assertEqual(repair["properties"]["choice_selections"]["minItems"], 1)


def _selection_limit(schema):
    """maxItems of the reply's choice_selections (None when unlimited)."""
    for definition in schema.get("$defs", {}).values():
        for name, value in definition.get("properties", {}).items():
            if "choice_selections" in name or name == "cs":
                return value.get("maxItems")
    raise AssertionError("no choice_selections in the reply format")


def replace_row(field, row):
    return field.model_copy(update={"options": [option.model_copy(update={"row_index": row})
                                                for option in field.options]})


if __name__ == "__main__":
    unittest.main()


class GoogleSheetsCheckboxTests(unittest.TestCase):
    """A Google Sheets export keeps its checkboxes only as TRUE/FALSE value cells."""

    def test_plain_true_false_cells_are_boxes_with_the_caption_on_their_right(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "google.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["Art der Geschäftstätigkeit", False, "Erzeugung"])
            sheet.append([None, False, "Handel (mit Produktkontakt)"])
            sheet.append([None, False, "Import"])
            sheet.append(["Ergebnis", "=1=1", None])          # a formula result is never a box
            workbook.save(path)
            inventory = inventory_document(path)
        boxes = {target.target_id: target.label for target in inventory.targets if target.kind.value == "native_checkbox"}
        self.assertEqual(boxes, {"s0.r0.c1.checkbox.0": "Erzeugung", "s0.r1.c1.checkbox.0": "Handel (mit Produktkontakt)",
                                 "s0.r2.c1.checkbox.0": "Import"})

    def test_a_single_typed_false_is_an_existing_answer_not_a_box(self):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "typed.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["Is the product irradiated?", False])   # the customer's own typed answer
            workbook.save(path)
            inventory = inventory_document(path)
        self.assertFalse([target for target in inventory.targets if target.kind.value == "native_checkbox"])
        self.assertFalse([target for target in inventory.targets
                          if dict(target.coordinates).get("column_index") == 1 and target.writable])

    def test_an_exported_formatting_grid_is_not_offered_as_answer_areas(self):
        from openpyxl.styles import Border, Side
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "grid.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet["A1"], sheet["A2"] = "Name des Unternehmens:", "Adresse:"
            line = Border(bottom=Side(style="thin"))
            for row in range(100, 160):              # a formatted grid far below the form
                for column in range(1, 6):
                    sheet.cell(row, column).border = line
            workbook.save(path)
            inventory = inventory_document(path)
        rows = {dict(target.coordinates)["row_index"] for target in inventory.targets}
        self.assertTrue(rows <= set(range(0, 13)), rows)      # only the form's own rows and the rows below text
        self.assertIn("300 empty formatted cells far from the form's text are not answer areas.", inventory.limitations)

    def test_one_box_mapped_alone_is_a_box_that_confirms_its_caption(self):
        from models.interpretation import FieldInterpretation
        from models.questionnaire import AnswerType
        from questionnaire.response_targets import add_native_option_labels, materialize_response
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "certificates.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append([None, "für oben genanntes Unternehmen", "für andere Produktionsstätten", "Nein"])
            sheet.append(["IFS Zertifizierung", False, False, False])
            workbook.save(path)
            inventory = inventory_document(path)
        sources = {source.source_id: source for source in inventory.sources}
        targets = {target.target_id: target for target in inventory.targets}
        def one_box(box):
            mapping = add_native_option_labels(FieldInterpretation(
                question_source_ids=("s0.r1.c0",), target_ids=(box,), answer_type=AnswerType.SINGLE_CHOICE,
                confidence=0.9), inventory, set(sources))
            return materialize_response(mapping, sources, targets, "XLSX")

        location, problem = one_box("s0.r1.c1.checkbox.0")
        self.assertIsNone(problem)
        self.assertEqual(location["answer_type"], AnswerType.BOOLEAN_CHECKBOX)
        self.assertEqual(location["options"][0].label, "für oben genanntes Unternehmen")
        # A lone "Nein" box belongs to a pair: it stays incomplete so the whole group is mapped.
        self.assertEqual(one_box("s0.r1.c3.checkbox.0"), (None, "incomplete_choice_group"))

    def test_a_row_of_boxes_called_a_checkbox_is_one_choice_among_them(self):
        from models.interpretation import FieldInterpretation
        from models.questionnaire import AnswerType
        from questionnaire.choice_planning import _yes_no_captions
        from questionnaire.response_targets import add_native_option_labels, materialize_response
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "food_defense.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["Maßnahme", "wird umgesetzt", "wird nicht umgesetzt"])
            sheet.append(["Besucher werden registriert", False, False])
            sheet.append(["Lager sind abgeschlossen", False, False])
            workbook.save(path)
            inventory = inventory_document(path)
        sources = {source.source_id: source for source in inventory.sources}
        targets = {target.target_id: target for target in inventory.targets}
        mapping = add_native_option_labels(FieldInterpretation(
            question_source_ids=("s0.r1.c0",), target_ids=("s0.r1.c1.checkbox.0", "s0.r1.c2.checkbox.0"),
            answer_type=AnswerType.BOOLEAN_CHECKBOX, confidence=0.9), inventory, set(sources))
        response, reason = materialize_response(mapping, sources, targets, "XLSX")
        self.assertIsNone(reason)
        self.assertEqual(response["answer_type"], AnswerType.SINGLE_CHOICE)
        # The two captions differ only by "nicht": a yes/no fact picks the box.
        labels = {option.label for option in response["options"]}
        self.assertEqual(_yes_no_captions(labels), {"Yes": "wird umgesetzt", "No": "wird nicht umgesetzt"})

    def test_only_captions_differing_by_one_negation_word_are_a_yes_no_pair(self):
        from questionnaire.semantics import negated_pair
        self.assertEqual(negated_pair(["is not implemented", "is implemented"]),
                         {"Yes": "is implemented", "No": "is not implemented"})
        self.assertEqual(negated_pair(["trifft zu", "trifft nicht zu"]), {"Yes": "trifft zu", "No": "trifft nicht zu"})
        self.assertEqual(negated_pair(["für oben genanntes Unternehmen", "für andere Produktionsstätten"]), {})
        self.assertEqual(negated_pair(["not added", "not expected"]), {})
        self.assertEqual(negated_pair(["a", "not a", "b"]), {})

    def test_a_row_label_may_be_question_or_context_and_a_box_is_no_label(self):
        from models.interpretation import FieldInterpretation
        from models.questionnaire import AnswerType
        from questionnaire.interpretation import _xlsx_question_alignment
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "grid.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["Position", "Name", "Telefonnummer"])
            sheet.append(["Geschäftsführer:in", None, None])
            sheet.append(["Art der Geschäftstätigkeit", False, "Erzeugung"])
            sheet.append([None, False, "Produktion"])
            sheet.append([None, False, "Handel"])
            workbook.save(path)
            inventory = inventory_document(path)
        sources = {source.source_id: source for source in inventory.sources}
        targets = {target.target_id: target for target in inventory.targets}

        def check(question, context, target, kind=AnswerType.TEXT):
            return _xlsx_question_alignment(FieldInterpretation(question_source_ids=question, context_source_ids=context,
                target_ids=(target,), answer_type=kind, confidence=0.9), sources, targets)

        self.assertIsNone(check(("s0.r0.c2",), ("s0.r1.c0",), "s0.r1.c2.text"))            # header + row label as context
        self.assertEqual(check(("s0.r0.c2",), (), "s0.r1.c2.text"), "question_target_row_mismatch")
        self.assertIsNone(check(("s0.r2.c0",), (), "s0.r3.c1.checkbox.0", AnswerType.BOOLEAN_CHECKBOX))  # box is no label
