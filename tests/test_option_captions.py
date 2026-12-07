"""Literal option captions retain footnotes and never establish question groups."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from docx import Document
from ingestion.docx.text_spans import choice_label
from ingestion.inventory import inventory_document
from questionnaire.response_targets import is_response_label,native_option_column


class OptionCaptionTests(unittest.TestCase):
    def test_only_exact_footnoted_captions_are_normalized(self):
        for caption,expected in (('YES *','Yes'),('No†','No'),('JA¹','Yes'),('N/A ‡','N/A')):
            self.assertEqual(choice_label(caption),expected)
            self.assertTrue(is_response_label(caption))
        for text in ('Yes * if the certificate is valid','No employee is available',
                     'Yes / No','Not applicable unless required','No (explain)'):
            self.assertIsNone(choice_label(text))

    def test_a_bare_control_observes_its_column_beyond_preceding_control_rows(self):
        with TemporaryDirectory() as directory:
            document=Document();table=document.add_table(rows=8,cols=3)
            table.cell(0,1).text='YES *';table.cell(0,2).text='NO'
            for row in range(1,8):
                table.cell(row,0).text=f'Independent requirement {row}'
                table.cell(row,1).text='☐';table.cell(row,2).text='☐'
            document.add_paragraph('* Attach supporting copies; no status is inferred here.')
            path=Path(directory)/'choices.docx';document.save(path)
            original=path.read_bytes();inventory=inventory_document(path)
            for column,label in ((1,'YES *'),(2,'NO')):
                target=next(item for item in inventory.targets
                    if item.target_id==f't0.r7.c{column}.p0.static_marker.0')
                source=native_option_column(target,inventory)
                self.assertEqual(source.text,label)
                self.assertIsNone(target.label)
            self.assertEqual(path.read_bytes(),original)
