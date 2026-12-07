import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from openpyxl import Workbook

from scripts.inspect_reference_pair import inspect_reference_pair, parse_page_range


class ReferencePairInspectionScriptTests(unittest.TestCase):
    def test_page_range_validation(self) -> None:
        self.assertEqual(parse_page_range("4-8"), (4, 8))
        self.assertEqual(parse_page_range("7"), (7, 7))
        with self.assertRaises(ValueError):
            parse_page_range("8-4")

    def test_creates_read_only_paired_report(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            workbook_path = root / "questionnaire.xlsx"
            reference_path = root / "reference.pdf"
            workbook = Workbook()
            sheet = workbook.active
            sheet.append(["Question", "Answer"])
            sheet.append(["Is there a policy?", ""])
            workbook.save(workbook_path)
            workbook.close()
            reference_path.write_bytes(b"%PDF-test")
            workbook_before = workbook_path.read_bytes()
            reference_before = reference_path.read_bytes()

            completed = type("Completed", (), {"stdout": "page four\fpage five\f"})()
            with patch("scripts.inspect_reference_pair.shutil.which", return_value="pdftotext"), patch(
                    "scripts.inspect_reference_pair.subprocess.run", return_value=completed,
            ) as run:
                report = inspect_reference_pair(
                    workbook_path, reference_path, pages="4-5",
                )

            self.assertEqual(report["questionnaire"]["fields"][0]["worksheet_row"], 2)
            self.assertEqual(
                [page["page"] for page in report["reference"]["pages"]],
                [4, 5],
            )
            self.assertIn("-f", run.call_args.args[0])
            self.assertEqual(workbook_path.read_bytes(), workbook_before)
            self.assertEqual(reference_path.read_bytes(), reference_before)


if __name__ == "__main__":
    unittest.main()
