import tempfile
import unittest
from pathlib import Path

from scripts.render_docx import prepare_output_directory, render_docx


class RenderDocxTests(unittest.TestCase):
    def test_requires_explicit_overwrite_for_existing_page_images(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory) / "rendered"
            output_directory.mkdir()
            page_path = output_directory / "page-1.png"
            unrelated_path = output_directory / "review-notes.txt"
            page_path.write_bytes(b"old page")
            unrelated_path.write_text("keep", encoding="utf-8")

            with self.assertRaises(FileExistsError):
                prepare_output_directory(output_directory, overwrite=False)

            prepare_output_directory(output_directory, overwrite=True)

            self.assertFalse(page_path.exists())
            self.assertEqual(unrelated_path.read_text(encoding="utf-8"), "keep")

    def test_rejects_unsupported_input_before_starting_conversion(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            input_path = directory / "questionnaire.pdf"
            input_path.write_bytes(b"not used")

            with self.assertRaises(ValueError):
                render_docx(input_path, directory / "rendered")


if __name__ == "__main__":
    unittest.main()
