"""Native render-copy scope, bounded pages and cancellation without a real AI."""

import asyncio
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from zipfile import ZipFile

from docx import Document
from lxml import etree
from openpyxl import Workbook

from ingestion.inventory import inventory_document
from questionnaire.document_images import _command, _render_copy, render_document_images


class DocumentImageTests(IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "fictional.docx"
        document = Document()
        document.add_paragraph("Fictional questionnaire")
        document.add_paragraph("")
        document.save(self.source)
        self.original = self.source.read_bytes()
        self.inventory = inventory_document(self.source)

    def tearDown(self):
        self.assertEqual(self.source.read_bytes(), self.original)

    def test_excel_render_copy_only_changes_sheet_visibility(self):
        source = self.root / "fictional.xlsx"
        workbook = Workbook()
        workbook.active['A1'] = 'Other sheet retained'
        active = workbook.create_sheet('Questionnaire')
        active['A1'] = 'Question'; active['B1'] = '=1+2'
        workbook.active = 1
        workbook.save(source); workbook.close()
        original = source.read_bytes()
        output = self.root / "render-copy.xlsx"
        _render_copy(source, output)
        with ZipFile(source) as before, ZipFile(output) as after:
            self.assertEqual(before.namelist(), after.namelist())
            self.assertEqual([name for name in before.namelist() if before.read(name) != after.read(name)], ['xl/workbook.xml'])
            xml = etree.fromstring(after.read('xl/workbook.xml'))
            sheets = xml.findall('{*}sheets/{*}sheet')
            self.assertEqual([sheet.get('state') for sheet in sheets], ['hidden', 'visible'])
        self.assertEqual(source.read_bytes(), original)

    def test_inactive_print_ranges_are_removed_only_from_the_private_render_copy(self):
        source = self.root / 'print-ranges.xlsx'
        workbook = Workbook()
        first = workbook.active
        first.title = 'Reference values'
        first['A1'] = 3
        first.print_area = 'A1:C12'
        first.print_title_rows = '1:2'
        active = workbook.create_sheet('Questionnaire')
        active['A1'] = 'Supported active-sheet question'
        active['B2'] = "='Reference values'!A1"
        active.print_area = 'A1:D20'
        active.print_title_rows = '1:1'
        workbook.create_sheet('Other form').print_area = 'A1:B8'
        workbook.active = 1
        workbook.save(source)
        workbook.close()
        original = source.read_bytes()
        output = self.root / 'active-render.xlsx'
        _render_copy(source, output)
        with ZipFile(source) as before, ZipFile(output) as after:
            changed = [name for name in before.namelist() if before.read(name) != after.read(name)]
            self.assertEqual(changed, ['xl/workbook.xml'])
            before_xml = etree.fromstring(before.read('xl/workbook.xml'))
            after_xml = etree.fromstring(after.read('xl/workbook.xml'))
            retained = after_xml.findall('{*}definedNames/{*}definedName')
            expected = [name for name in before_xml.findall('{*}definedNames/{*}definedName')
                        if name.get('localSheetId') == '1']
            self.assertEqual([(name.get('name'), name.get('localSheetId'), name.text) for name in retained],
                             [(name.get('name'), name.get('localSheetId'), name.text) for name in expected])
            self.assertEqual(len(after_xml.findall('{*}sheets/{*}sheet')), 3)
        self.assertEqual(source.read_bytes(), original)

    async def test_missing_tools_are_explicit_and_do_not_start_conversion(self):
        with patch('questionnaire.document_images._binary', return_value=None), \
             patch.object(Path, 'is_file', return_value=False):
            result = await render_document_images(self.inventory)
        self.assertEqual(result.issues, ('document_images_unavailable',))
        self.assertFalse(result.pages)

    async def test_page_limit_never_silently_sends_the_first_pages_only(self):
        paths = []
        async def command(arguments, **kwargs):
            if str(arguments[0]).endswith('soffice'):
                pdf = Path(arguments[-1]).with_suffix('.pdf')
                pdf.write_bytes(b'fictional PDF stub')
                paths.append(pdf)
                return b''
            return b'Pages: 33\n'
        with patch('questionnaire.document_images._binary', side_effect=lambda name: '/fake/'+name), \
             patch('questionnaire.document_images._command', command):
            result = await render_document_images(self.inventory)
        self.assertEqual(result.issues, ('document_images_page_limit',))
        self.assertFalse(result.pages)
        self.assertTrue(all(not path.exists() for path in paths))

    async def test_renderer_does_not_inherit_api_credentials(self):
        environments = []
        async def command(arguments, **kwargs):
            environments.append(kwargs['environment'])
            raise ValueError('private converter details')
        with patch.dict(os.environ, {'MODEL_API_KEY': 'fictional-secret', 'OTHER_API_KEY': 'fictional-secret'}), \
             patch('questionnaire.document_images._binary', side_effect=lambda name: '/fake/'+name), \
             patch('questionnaire.document_images._command', command):
            result = await render_document_images(self.inventory)
        self.assertEqual(result.issues, ('document_images_failed',))
        self.assertFalse(any(key.endswith('_API_KEY') for key in environments[0]))
        self.assertNotIn('fictional-secret', repr(result))
        self.assertNotIn('private', repr(result))

    async def test_cancellation_terminates_the_owned_process_group(self):
        started = asyncio.Event()
        waited = asyncio.Event()
        async def communicate():
            started.set()
            await asyncio.Event().wait()
        async def wait():
            waited.set()
        process = SimpleNamespace(pid=123456, communicate=communicate, wait=wait)
        async def spawn(*args, **kwargs):
            return process
        with patch('questionnaire.document_images.asyncio.create_subprocess_exec', spawn), \
             patch('questionnaire.document_images.os.killpg') as terminate:
            task = asyncio.create_task(_command(['/fictional/converter'], environment={}, deadline=monotonic()+10))
            await started.wait()
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            terminate.assert_called_once()
            self.assertTrue(waited.is_set())
