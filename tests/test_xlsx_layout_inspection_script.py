import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Border, Side

from scripts.inspect_xlsx_layout import inspect_xlsx_layout


class XlsxLayoutInspectionScriptTests(unittest.TestCase):
    def test_reports_layout_without_modifying_source(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            input_path = Path(temporary_directory) / "sample.xlsx"
            workbook = Workbook()
            worksheet = workbook.active
            worksheet.title = "Form"
            worksheet.merge_cells("A1:B1")
            worksheet["A1"] = "1. Section"
            worksheet["A2"] = "Question?"
            worksheet["B2"].border = Border(bottom=Side(style="thin"))
            workbook.save(input_path)
            original = input_path.read_bytes()

            report = inspect_xlsx_layout(input_path)

            self.assertEqual(input_path.read_bytes(), original)
            self.assertEqual(report["package"]["worksheets"], 1)
            self.assertEqual(report["sheets"][0]["title"], "Form")
            self.assertEqual(report["sheets"][0]["merged_ranges"], ["A1:B1"])
            self.assertEqual(report["sheets"][0]["rows"][1]["row"], 2)


if __name__ == "__main__":
    unittest.main()
