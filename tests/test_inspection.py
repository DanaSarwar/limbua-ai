import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls
from openpyxl import Workbook

import ingestion.docx.parser as docx_parser_module
from ingestion.docx.package import open_docx_document
from questionnaire.inspection import inspect_document
from models.questionnaire import AnswerType
from tests.docx_fixture_utils import mark_docx_package_as_template


def add_checkbox(paragraph, label: str) -> None:
    """Add one unchecked native Word checkbox to an inspection fixture."""
    checkbox = parse_xml(
        f"""
        <w:sdt {nsdecls('w', 'w14')}>
          <w:sdtPr>
            <w14:checkbox><w14:checked w14:val="0"/></w14:checkbox>
          </w:sdtPr>
          <w:sdtContent><w:r><w:t>☐</w:t></w:r></w:sdtContent>
        </w:sdt>
        """
    )
    paragraph._p.append(checkbox)
    paragraph.add_run(f" {label} ")


class DocumentInspectionTests(unittest.TestCase):
    def test_inspects_docx_structure_and_supported_fields(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "Company name"
            document.save(input_path)

            with patch.object(
                    docx_parser_module,
                    "open_docx_document",
                    wraps=open_docx_document,
            ) as mocked_open:
                inspection = inspect_document(input_path)

        self.assertEqual(inspection.format_name, "DOCX")
        self.assertEqual(mocked_open.call_count, 1)
        self.assertIsNone(inspection.parser_error)
        self.assertIn("top-level tables: 1", inspection.structure_lines)
        self.assertEqual(len(inspection.fields), 1)
        self.assertEqual(inspection.fields[0].label, "Company name")
        self.assertEqual(inspection.choice_fields, ())

    def test_inspects_native_docx_choice_groups_separately(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "Is allergen control implemented?"
            option_paragraph = table.cell(0, 1).paragraphs[0]
            add_checkbox(option_paragraph, "Yes")
            add_checkbox(option_paragraph, "No")
            document.save(input_path)

            inspection = inspect_document(input_path)

        self.assertEqual(len(inspection.fields), 0)
        self.assertEqual(len(inspection.choice_fields), 1)
        self.assertEqual(
            inspection.choice_fields[0].answer_type,
            AnswerType.SINGLE_CHOICE,
        )
        self.assertEqual(
            [option.label for option in inspection.choice_fields[0].options],
            ["Yes", "No"],
        )

    def test_inspects_renamed_dotx_package_without_modifying_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.docx"
            document = Document()
            table = document.add_table(rows=1, cols=2)
            table.cell(0, 0).text = "Company name"
            document.save(input_path)
            mark_docx_package_as_template(input_path)
            original_bytes = input_path.read_bytes()

            inspection = inspect_document(input_path)

            self.assertEqual(input_path.read_bytes(), original_bytes)

        self.assertEqual(len(inspection.fields), 1)
        self.assertEqual(inspection.fields[0].label, "Company name")

    def test_inspects_readable_but_unsupported_xlsx_layout(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "questionnaire.xlsx"
            workbook = Workbook()
            workbook.active.title = "PART 1"
            workbook.active["B8"] = "Company name"
            workbook.create_sheet("PART 2")
            workbook.save(input_path)

            inspection = inspect_document(input_path)

        self.assertEqual(inspection.format_name, "XLSX")
        self.assertEqual(len(inspection.fields), 0)
        self.assertIn("'Question' column", inspection.parser_error or "")
        self.assertIn("worksheets: 2", inspection.structure_lines)
        self.assertIn("active worksheet: PART 1", inspection.structure_lines)

    def test_rejects_unsupported_inspection_file_type(self) -> None:
        with self.assertRaisesRegex(ValueError, "must be a .docx or .xlsx"):
            inspect_document("questionnaire.pdf")


if __name__ == "__main__":
    unittest.main()
