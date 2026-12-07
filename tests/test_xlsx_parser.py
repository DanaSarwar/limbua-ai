import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook
from openpyxl.chart import BarChart, Reference
from openpyxl.styles import Border, Side
from openpyxl.worksheet.worksheet import Worksheet

from ingestion.xlsx import extract_xlsx_fields
from models.questionnaire import AnswerType


class XlsxParserTests(unittest.TestCase):
    def test_question_table_does_not_expand_a_sparse_million_row_sheet(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sparse.xlsx"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["Question", "Answer"])
            sheet["A2"] = "Company name"
            sheet["Z1048576"].border = Border(bottom=Side(style="thin"))
            workbook.save(path)
            workbook.close()
            original = path.read_bytes()
            cell = Worksheet.cell

            def bounded_cell(worksheet, row, column, value=None):
                if row > 10:
                    self.fail("Reading a question table must not expand unrelated blank rows.")
                return cell(worksheet, row, column, value)

            with patch.object(Worksheet, "cell", bounded_cell):
                fields = extract_xlsx_fields(path)
            self.assertEqual([(field.label, field.row_index, field.column_index) for field in fields],
                             [("Company name", 1, 1)])
            self.assertEqual(path.read_bytes(), original)

    def test_active_chart_sheet_has_an_actionable_unsupported_layout_error(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "chart.xlsx"
            workbook = Workbook()
            workbook.active.append(["Count", 1])
            chart = BarChart()
            chart.add_data(Reference(workbook.active, min_col=2, min_row=1))
            chart_sheet = workbook.create_chartsheet("Overview")
            chart_sheet.add_chart(chart)
            workbook.active = 1
            workbook.save(path)
            workbook.close()
            original = path.read_bytes()
            with self.assertRaisesRegex(ValueError, "not an ordinary worksheet"):
                extract_xlsx_fields(path)
            self.assertEqual(path.read_bytes(), original)

    @staticmethod
    def _style_answer_cell(worksheet, coordinate: str) -> None:
        worksheet[coordinate].border = Border(bottom=Side(style="thin"))

    def test_extracts_questions_values_and_coordinates(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            worksheet["B2"] = "Question"
            worksheet["C2"] = "Answer"
            worksheet["B3"] = "Company name"
            worksheet["B4"] = "   "
            worksheet["B5"] = "BRC certified?"
            worksheet["C5"] = "Existing value"
            workbook.save(input_path)

            fields = extract_xlsx_fields(input_path)

        self.assertEqual(len(fields), 2)
        self.assertEqual(fields[0].label, "Company name")
        self.assertIsNone(fields[0].current_value)
        self.assertEqual(fields[0].sheet_index, 0)
        self.assertEqual(fields[0].row_index, 2)
        self.assertEqual(fields[0].column_index, 2)
        self.assertEqual(fields[1].label, "BRC certified?")
        self.assertEqual(fields[1].current_value, "Existing value")

    def test_requires_question_and_answer_headers(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            workbook.active["A1"] = "Question"
            workbook.save(input_path)

            with self.assertRaisesRegex(ValueError, "'Answer' column"):
                extract_xlsx_fields(input_path)

    def test_extracts_numbered_rows_with_adjacent_merged_answer_areas(
            self,
    ) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            worksheet.merge_cells("B2:E2")
            worksheet.merge_cells("F2:I2")
            worksheet["A2"] = 1
            worksheet["B2"] = "Company name"
            worksheet.merge_cells("B3:I3")
            worksheet["A3"] = 2
            worksheet["B3"] = "Section title without an answer area"
            worksheet.merge_cells("B4:F4")
            worksheet.merge_cells("G4:I4")
            worksheet["B4"] = "Do you have an environmental policy?"
            worksheet["G4"] = "Existing answer"
            workbook.save(input_path)

            fields = extract_xlsx_fields(input_path)

        self.assertEqual(len(fields), 2)
        self.assertEqual(fields[0].label, "Company name")
        self.assertEqual(fields[0].row_index, 1)
        self.assertEqual(fields[0].column_index, 5)
        self.assertEqual(fields[1].row_index, 3)
        self.assertEqual(fields[1].column_index, 6)
        self.assertEqual(fields[1].current_value, "Existing answer")

    def test_classifies_multiline_and_sensitive_form_rows(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            labels = (
                "Address Name: Street: Postal Code: City: Country:",
                "Sales contact Name: E-mail: Phone No.:",
                "Product range - please send catalogues and leaflets",
                "Bank account number and SWIFT:",
                "General contact Name: E-mail: Phone No.:",
                "Do you comply with environmental legislation?",
            )
            for row_index, label in enumerate(labels, start=2):
                worksheet.cell(row=row_index, column=1, value=row_index - 1)
                worksheet.merge_cells(
                    start_row=row_index,
                    start_column=2,
                    end_row=row_index,
                    end_column=5,
                )
                worksheet.cell(row=row_index, column=2, value=label)
                worksheet.merge_cells(
                    start_row=row_index,
                    start_column=6,
                    end_row=row_index,
                    end_column=9,
                )
            workbook.save(input_path)

            fields = extract_xlsx_fields(input_path)

        self.assertEqual(
            [field.answer_type.value for field in fields],
            [
                "multiline_text",
                "multiline_text",
                "text",
                "manual_only",
                "manual_only",
                "text",
            ],
        )

    def test_extracts_reusable_completion_block_above_form_labels(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            labels = {
                "B3": "Questionnaire was fulfilled by",
                "H3": "Name and Position",
                "B6": "E-Mail address",
                "H7": "Signature",
                "B9": "Tel. No.",
                "B12": "Signature / Supplier",
                "G12": "Date",
            }
            targets = ("B2", "H2", "B5", "H6", "B8", "B11", "G11")
            for coordinate, label in labels.items():
                worksheet[coordinate] = label
            for coordinate in targets:
                worksheet[coordinate] = "........................"
            workbook.save(input_path)

            fields = extract_xlsx_fields(input_path)

        self.assertEqual(
            [field.label for field in fields],
            [
                "Completed by name",
                "Completed by position",
                "Completed by email",
                "Signature",
                "Completed by phone",
                "Signature",
                "Date",
            ],
        )
        self.assertEqual(
            [field.answer_type for field in fields],
            [
                AnswerType.TEXT,
                AnswerType.TEXT,
                AnswerType.TEXT,
                AnswerType.SIGNATURE,
                AnswerType.TEXT,
                AnswerType.SIGNATURE,
                AnswerType.DATE,
            ],
        )
        self.assertEqual(
            [field.row_index for field in fields],
            [1, 1, 4, 5, 7, 10, 10],
        )
        self.assertTrue(all(field.current_value is None for field in fields))
        self.assertTrue(
            all(
                field.context_labels == ["Questionnaire completed by"]
                for field in fields
            )
        )

    def test_extracts_reusable_inline_signoff_block(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            for row_index, label in enumerate(
                    ("Signature:", "Name:", "Position:", "Date:"),
                    start=2,
            ):
                worksheet.merge_cells(
                    start_row=row_index,
                    start_column=1,
                    end_row=row_index,
                    end_column=2,
                )
                worksheet.cell(row=row_index, column=1, value=label)
            workbook.save(input_path)

            fields = extract_xlsx_fields(input_path)

        self.assertEqual(
            [field.label for field in fields],
            ["Signature", "Signer name", "Signer position", "Date"],
        )
        self.assertEqual(
            [field.answer_type for field in fields],
            [
                AnswerType.SIGNATURE,
                AnswerType.TEXT,
                AnswerType.TEXT,
                AnswerType.DATE,
            ],
        )
        self.assertEqual(
            [field.write_prefix for field in fields],
            ["Signature: ", "Name: ", "Position: ", "Date: "],
        )
        self.assertEqual([field.row_index for field in fields], [1, 2, 3, 4])

    def test_conditional_description_rows_are_manual_only(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            worksheet.merge_cells("A1:B1")
            worksheet["A1"] = "19. CONTROLS"
            labels = (
                "Are genetically modified products processed here?",
                "If yes, please describe how they are controlled.",
                "Do you process irradiated food?",
                "If yes, please explain how it is controlled.",
            )
            for row_index, label in enumerate(labels, start=2):
                worksheet.cell(row=row_index, column=1, value=label)
                self._style_answer_cell(worksheet, f"B{row_index}")
            workbook.save(input_path)

            fields = extract_xlsx_fields(input_path)

        self.assertEqual(
            [field.answer_type for field in fields],
            [
                AnswerType.TEXT,
                AnswerType.MANUAL_ONLY,
                AnswerType.TEXT,
                AnswerType.MANUAL_ONLY,
            ],
        )

    def test_generic_other_detail_is_manual_but_other_wording_is_not(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            worksheet.merge_cells("A1:B1")
            worksheet["A1"] = "4. CERTIFICATION"
            labels = (
                "FDA",
                "Other: (please specify)",
                "Do you import products from other countries?",
                "Other:",
            )
            for row_index, label in enumerate(labels, start=2):
                worksheet.cell(row=row_index, column=1, value=label)
                self._style_answer_cell(worksheet, f"B{row_index}")
            workbook.save(input_path)

            fields = extract_xlsx_fields(input_path)

        self.assertEqual(
            [field.answer_type for field in fields],
            [
                AnswerType.TEXT,
                AnswerType.MANUAL_ONLY,
                AnswerType.TEXT,
                AnswerType.MANUAL_ONLY,
            ],
        )

    def test_generic_specify_inherits_question_only_within_same_section(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            book = Workbook()
            sheet = book.active
            for row, label in [(1, "4. CERTIFICATION"), (5, "5. PACKAGING")]:
                sheet.merge_cells(start_row=row, start_column=1, end_row=row, end_column=2)
                sheet.cell(row, 1, label)
            for row, label in [(2, "Do you hold GFSI certification?"), (3, "Please specify"),
                               (4, "FDA"), (6, "Please specify"), (7, "What packaging is used?")]:
                sheet.cell(row, 1, label)
                self._style_answer_cell(sheet, f"B{row}")
            book.save(input_path)
            fields = {field.row_index + 1: field for field in extract_xlsx_fields(input_path)}
        self.assertEqual(fields[3].context_labels, ["4. CERTIFICATION", "Do you hold GFSI certification?"])
        self.assertEqual(fields[6].context_labels, ["5. PACKAGING"])

    def test_extracts_repeated_leading_column_form_with_context(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            worksheet.merge_cells("A1:B1")
            worksheet["A1"] = "1. SUPPLIER CONTACT"
            labels = (
                "Supplier Name",
                "Quality Contact",
                "Telephone Number",
                "E-Mail",
                "Emergency Contact",
                "Position",
                "Telephone Number",
            )
            for row_index, label in enumerate(labels, start=2):
                worksheet.cell(row=row_index, column=1, value=label)
                self._style_answer_cell(worksheet, f"B{row_index}")
            worksheet["B2"] = "Existing supplier"
            workbook.save(input_path)

            fields = extract_xlsx_fields(input_path)

        self.assertEqual(len(fields), 7)
        self.assertEqual(fields[0].current_value, "Existing supplier")
        self.assertEqual(fields[0].column_index, 1)
        self.assertEqual(fields[2].context_labels, [
            "1. SUPPLIER CONTACT",
            "Quality Contact",
        ])
        self.assertEqual(fields[5].context_labels, [
            "1. SUPPLIER CONTACT",
            "Emergency Contact",
        ])
        self.assertEqual(fields[6].context_labels, [
            "1. SUPPLIER CONTACT",
            "Emergency Contact",
        ])

    def test_does_not_treat_one_decorative_leading_label_as_a_form(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            worksheet["A1"] = "Document owner"
            self._style_answer_cell(worksheet, "B1")
            workbook.save(input_path)

            with self.assertRaisesRegex(ValueError, "adjacent form rows"):
                extract_xlsx_fields(input_path)

    def test_applies_explicit_xlsx_section_conditions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            worksheet.merge_cells("A1:B1")
            worksheet["A1"] = (
                "5. ORGANIC (this section is relevant only for organic products)"
            )
            worksheet["A2"] = "Are the farmers organic certified?"
            worksheet.merge_cells("A3:B3")
            worksheet["A3"] = "9. LABORATORY TESTING"
            worksheet["A4"] = "Do you use an internal laboratory?"
            worksheet.merge_cells("A5:B5")
            worksheet["A5"] = "If GFSI certified, please go to section 19"
            worksheet.merge_cells("A6:B6")
            worksheet["A6"] = "10. FOOD FRAUD"
            worksheet["A7"] = "Did you perform a vulnerability analysis?"
            worksheet["A8"] = "Is the analysis documented?"
            worksheet.merge_cells("A9:B9")
            worksheet["A9"] = "19. FOREIGN BODY MANAGEMENT"
            worksheet["A10"] = "Is glass controlled?"
            for row_index in (2, 4, 7, 8, 10):
                self._style_answer_cell(worksheet, f"B{row_index}")
            workbook.save(input_path)

            unresolved = extract_xlsx_fields(input_path)
            resolved = extract_xlsx_fields(
                input_path,
                {
                    "product_is_organic": True,
                    "gfsi_certified": True,
                },
            )

        self.assertEqual(
            [field.applicability.value for field in unresolved],
            ["unknown", "applicable", "unknown", "unknown", "applicable"],
        )
        self.assertEqual(
            [field.applicability.value for field in resolved],
            [
                "applicable",
                "applicable",
                "not_applicable",
                "not_applicable",
                "applicable",
            ],
        )

    def test_rejects_non_xlsx_files(self) -> None:
        with self.assertRaisesRegex(ValueError, "Expected a .xlsx file"):
            extract_xlsx_fields("questionnaire.docx")

    def test_reports_invalid_xlsx_files(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            input_path.write_text("not an Excel workbook", encoding="utf-8")

            with self.assertRaisesRegex(ValueError, "Could not open XLSX file"):
                extract_xlsx_fields(input_path)


if __name__ == "__main__":
    unittest.main()
