"""Signature and stamp blanks stay manual even when the model picks the wrong cell."""

from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from docx import Document

from ingestion.inventory import inventory_document
from questionnaire.interpretation import protected_caption


def signature_block(path: Path, captions=("Place, date", "Position, name", "Signature, stamp")) -> Path:
    """Blanks in one row, captions below them, with different merged widths (like real forms)."""
    document = Document()
    table = document.add_table(rows=3, cols=8)
    table.cell(0, 0).text = "Is your company certified?"
    for first, last in ((0, 2), (3, 5), (6, 7)):            # blank row: columns 0-2, 3-5, 6-7
        table.cell(1, first).merge(table.cell(1, last))
    for (first, last), caption in zip(((0, 1), (2, 4), (5, 7)), captions):   # caption row
        merged = table.cell(2, first).merge(table.cell(2, last))
        merged.text = caption
    document.save(path)
    return path


class ProtectedCaptionTests(unittest.TestCase):
    def captions(self, **kwargs):
        with TemporaryDirectory() as folder:
            inventory = inventory_document(signature_block(Path(folder) / "form.docx", **kwargs))
        sources = {source.source_id: source for source in inventory.sources}
        blanks = [target for target in inventory.targets if target.source_id.startswith("t0.r1.")]
        return {target.source_id: protected_caption(target, sources) for target in blanks}

    def test_blank_above_a_signature_caption_is_protected(self):
        captions = self.captions()
        self.assertEqual(captions["t0.r1.c6"], "Signature, stamp")

    def test_neighbouring_blanks_follow_their_own_caption(self):
        captions = self.captions()
        # "Position, name" overlaps the middle blank most, although it starts one column earlier.
        self.assertIsNone(captions["t0.r1.c3"])
        self.assertIsNone(captions["t0.r1.c0"])

    def test_german_and_bank_captions_are_protected(self):
        captions = self.captions(captions=("Ort, Datum", "IBAN", "Unterschrift, Stempel"))
        self.assertEqual(captions["t0.r1.c3"], "IBAN")
        self.assertEqual(captions["t0.r1.c6"], "Unterschrift, Stempel")


    def test_labelled_blanks_follow_their_own_label(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "form.docx"
            document = Document()
            table = document.add_table(rows=3, cols=2)
            for row, label in enumerate(("Signature:", "Name:", "Date:")):
                table.cell(row, 0).text = label
            document.add_paragraph("Professional position:\tSignature and company stamp:")
            document.save(path)
            inventory = inventory_document(path)
        sources = {source.source_id: source for source in inventory.sources}
        protected = {target.target_id for target in inventory.targets if protected_caption(target, sources)}
        self.assertIn("t0.r0.c1.text", protected)          # blank right of "Signature:"
        self.assertIn("p0.seg1.label_end", protected)      # inline blank after "Signature ...:"
        # "Name:" and "Date:" sit next to the signature row but have their own labels.
        self.assertNotIn("t0.r1.c1.text", protected)
        self.assertNotIn("t0.r2.c1.text", protected)
        self.assertNotIn("p0.seg0.label_end", protected)   # "Professional position:" stays writable

if __name__ == "__main__":
    unittest.main()
