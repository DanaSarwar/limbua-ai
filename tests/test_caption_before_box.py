"""A checkbox whose Yes/No/N/A caption comes before it is still named (Smart Organic layout)."""

from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from ingestion.docx.inventory import inventory_docx

BOX = f"""<w:sdt {nsdecls('w', 'w14')}><w:sdtPr><w14:checkbox><w14:checked w14:val="0"/></w14:checkbox></w:sdtPr>
<w:sdtContent>{{content}}</w:sdtContent></w:sdt>"""


def block_box():
    """A checkbox stored as its own block in the cell: <w:sdt><w:p>☐</w:p></w:sdt>."""
    return parse_xml(BOX.format(content=f'<w:p {nsdecls("w")}><w:r><w:t>☐</w:t></w:r></w:p>'))


def inline_box():
    return parse_xml(BOX.format(content=f'<w:r {nsdecls("w")}><w:t>☐</w:t></w:r>'))


class CaptionBeforeBoxTests(unittest.TestCase):
    def inventory(self, build):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "form.docx"
            document = Document()
            table = document.add_table(rows=1, cols=4)
            table.cell(0, 0).text = "Does your company have a HACCP system?"
            build(table)
            document.save(path)
            return inventory_docx(path, sha256(path.read_bytes()).hexdigest())

    def boxes(self, inventory):
        return {target.target_id: target for target in inventory.targets if target.control_index is not None}

    def test_caption_paragraph_then_box_block_names_each_box(self):
        def build(table):
            for column, caption in ((1, "Yes "), (2, "No "), (3, "N/A ")):
                cell = table.cell(0, column)
                cell.paragraphs[0].add_run(caption)
                cell._tc.append(block_box())
        boxes = self.boxes(self.inventory(build))
        labels = {target.target_id.split(".")[2]: target.label for target in boxes.values()}
        self.assertEqual(labels, {"c1": "Yes", "c2": "No", "c3": "N/A"})
        # The label cites the caption's own paragraph, so the writer and checks can trace it.
        self.assertTrue(all(target.label_source_id.endswith(".p0") for target in boxes.values()))

    def test_inline_caption_before_a_single_box(self):
        def build(table):
            paragraph = table.cell(0, 1).paragraphs[0]
            paragraph.add_run("Yes ")
            paragraph._p.append(inline_box())
        (box,) = self.boxes(self.inventory(build)).values()
        self.assertEqual(box.label, "Yes")

    def test_other_words_or_two_boxes_stay_unnamed(self):
        def build(table):
            other = table.cell(0, 1)
            other.paragraphs[0].add_run("Signed ")
            other._tc.append(block_box())
            two = table.cell(0, 2)
            two.paragraphs[0].add_run("Yes ")
            two._tc.append(block_box())
            two._tc.append(block_box())
        boxes = self.boxes(self.inventory(build))
        self.assertEqual(len(boxes), 3)
        self.assertTrue(all(target.label is None for target in boxes.values()))


class TypedBoxCaptionTests(unittest.TestCase):
    """Typed ☐ boxes: the caption before a box wins only when every box follows one."""

    def labels(self, text):
        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "form.docx"
            document = Document()
            document.add_paragraph("Is the material certified as Kosher?")
            document.add_paragraph(text)
            document.save(path)
            inventory = inventory_docx(path, sha256(path.read_bytes()).hexdigest())
        return [target.label for target in inventory.targets
                if target.kind.value == "static_marker" and target.source_id == "p1"]

    def test_caption_then_box_keeps_each_caption_with_its_own_box(self):
        # Box-then-caption reading would label Yes's box "No" and tick it for "No".
        self.assertEqual(self.labels("Yes ☐ No ☐ N/A ☐"), ["Yes", "No", "N/A"])
        self.assertEqual(self.labels("Is the material ready to eat Yes ☐ No ☐?"), ["Yes", "No"])
        self.assertEqual(self.labels("filters ☐ metal detector ☐ other ☐"),
                         ["filters", "metal detector", "other"])

    def test_box_then_caption_is_unchanged(self):
        self.assertEqual(self.labels("☐ Yes ☐ No ☐ N/A"), ["Yes", "No", "N/A"])
        self.assertEqual(self.labels("☐ Yes     ☐ No\tAre incoming ingredients inspected?"), ["Yes", "No"])

    def test_a_long_question_before_the_first_box_names_no_option(self):
        # Neither reading is safe, so the boxes keep the old box-then-caption labels.
        labels = self.labels("Do you hold a valid certificate for this site ☐ granted ☐ pending ☐")
        self.assertNotEqual(labels[0], "Do you hold a valid certificate for this site")


if __name__ == "__main__":
    unittest.main()
