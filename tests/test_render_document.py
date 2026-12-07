import tempfile
import unittest
from pathlib import Path

from scripts.render_document import render_document


class RenderDocumentTests(unittest.TestCase):
    def test_rejects_unsupported_input_before_starting_conversion(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            directory = Path(temporary_directory)
            input_path = directory / "questionnaire.txt"
            input_path.write_text("not used", encoding="utf-8")

            with self.assertRaises(ValueError):
                render_document(input_path, directory / "rendered")


if __name__ == "__main__":
    unittest.main()
