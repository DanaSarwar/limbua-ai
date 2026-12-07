"""Exact observed-text bindings; no fuzzy label or company-answer matching."""

from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Border, Side

from ingestion.inventory import inventory_document
from knowledge.base import resolve_context
from questionnaire.assistant_knowledge import prepare_assistant_knowledge
from questionnaire.discovery import discover_questions
from questionnaire.combined_interpretation import parse_response
from tests.test_discovery import FakeClient, demo_knowledge, response


class LiteralSourceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        knowledge = demo_knowledge()
        self.snapshot = prepare_assistant_knowledge(knowledge,
            resolve_context(knowledge, "demo", as_of=date(2026, 10, 17)))

    def workbook(self, rows):
        path = self.root / "fictional.xlsx"
        book = Workbook()
        for row in rows:
            book.active.append(row)
            book.active.cell(book.active.max_row, 2).border = Border(bottom=Side(style="thin"))
        book.save(path); book.close()
        return path

    async def mapped(self, path, item):
        original = path.read_bytes()
        result = await discover_questions(inventory_document(path), knowledge=self.snapshot,
            client=FakeClient([response({"fields": [item]})]))
        self.assertEqual(path.read_bytes(), original)
        return result

    async def test_repeated_label_binds_only_its_observed_target_row(self):
        path = self.workbook([['Telephone Number', None], ['Telephone Number', None]])
        result = await self.mapped(path, {'q':['Telephone Number'],'t':['T1.B2'],'mc':0.95})
        self.assertEqual(result.validated.origins[0].question_source_ids, ('s0.r1.c0',))
        self.assertEqual(result.validated.origins[0].target_ids, ('s0.r1.c1.text',))

    async def test_exact_label_in_an_unrelated_row_is_not_substituted(self):
        path = self.workbook([['Telephone', None], ['Quality email', None]])
        result = await self.mapped(path, {'q':['Quality email'],'t':['T1.B1'],'mc':0.95})
        self.assertFalse(result.validated.fields)

    async def test_future_contact_heading_cannot_be_used_as_preceding_context(self):
        path = self.workbook([['Telephone', None], ['Quality Contact', None]])
        result = await self.mapped(path, {'q':['Telephone'],'x':['Quality Contact'],'t':['T1.B1'],'mc':0.95})
        self.assertFalse(result.validated.fields)

    async def test_context_uses_the_nearest_preceding_observed_occurrence(self):
        path = self.workbook([['Quality Contact', None], ['Telephone', None],
                              ['Quality Contact', None], ['Telephone', None]])
        result = await self.mapped(path, {'q':['Telephone'],'x':['Quality Contact'],'t':['T1.B4'],'mc':0.95})
        self.assertEqual(result.validated.origins[0].context_source_ids, ('s0.r2.c0',))

    async def test_whitespace_can_differ_but_words_and_ids_cannot(self):
        path = self.workbook([['Recall\nexercise cadence', None], ['S999', None]])
        good = await self.mapped(path, {'q':['Recall exercise cadence'],'t':['T1.B1'],'mc':0.95})
        self.assertEqual(len(good.validated.fields), 1)
        for item in ({'q':['Recall test cadence'],'t':['T1.B1'],'mc':0.95},
                     {'q':['S999'],'t':['T1.B2'],'mc':0.95}):
            self.assertFalse((await self.mapped(path, item)).validated.fields)

    async def test_duplicate_physical_labels_in_one_row_stay_ambiguous(self):
        path = self.workbook([['Name', None, 'Name']])
        self.assertFalse((await self.mapped(path, {'q':['Name'],'t':['T1.B1'],'mc':0.95})).validated.fields)

    async def test_body_paragraph_blank_can_cite_its_immediately_preceding_question(self):
        path = self.root / 'fictional.docx'
        document = Document(); document.add_paragraph('Recall exercise cadence'); document.add_paragraph(''); document.save(path)
        result = await self.mapped(path, {'q':['Recall exercise cadence'],'t':['T1'],'mc':0.95})
        self.assertEqual(result.validated.origins[0].question_source_ids, ('p0',))

    def test_one_outer_json_fence_is_supported_but_prose_is_not_searched(self):
        value = json.dumps({'fields':[{'q':['S1'],'t':['T1'],'mc':0.95}]})
        parsed = parse_response('```json\n'+value+'\n```')
        self.assertEqual(len(parsed.mapping.fields), 1)
        for invalid in ('Here is JSON: '+value, '```json\n'+value+'\n```\nextra prose'):
            with self.assertRaises(ValueError):
                parse_response(invalid)
