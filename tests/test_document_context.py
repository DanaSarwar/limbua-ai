"""Native customer naming unlocks only that customer's approved scoped facts."""

from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from docx import Document
from openpyxl import Workbook

from ingestion.inventory import inventory_document
from models.knowledge import CustomerDefinition, KnowledgeBase, RoleReference
from models.processing import ProcessingRequest
from models.review import ProposalStatus
from questionnaire.document_context import document_customer
from questionnaire.service import prepare_assisted_questionnaire
from tests.agent_fixtures import keep_fixture, request_payload, verify_fixture
from tests.test_discovery import FakeClient, combined_reply, demo_knowledge


class DocumentCustomerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.customers = {'buyer': CustomerDefinition(name='Acme', aliases=['Acme Trading']),
                          'other': CustomerDefinition(name='Other Buyer')}

    def inventory(self, paragraphs, *, name='unseen.docx'):
        source = self.root / name
        document = Document()
        for text in paragraphs:
            document.add_paragraph(text)
        document.save(source)
        return inventory_document(source)

    def test_renaming_the_file_cannot_select_a_customer(self):
        for name in ('Acme.docx', 'Other Buyer.docx'):
            self.assertIsNone(document_customer(self.inventory(['An ordinary questionnaire'], name=name), self.customers))

    def test_full_names_and_standalone_captions_supply_actual_source_citations(self):
        for text in ('Acme', 'Supplier declaration for Acme Trading', 'Other Buyer questionnaire'):
            inventory = self.inventory([text])
            selected = document_customer(inventory, self.customers)
            self.assertIsNotNone(selected)
            self.assertEqual(selected.source_ids, ('p0',))
            self.assertEqual(selected.identifier, 'other' if 'Other' in text else 'buyer')

    def test_short_brand_needs_independent_containers_not_duplicate_views(self):
        source = self.root / 'repeated.docx'
        document = Document()
        table = document.add_table(rows=1, cols=1)
        table.cell(0, 0).text = 'Please inform Acme of changes.'
        document.save(source)
        self.assertIsNone(document_customer(inventory_document(source), self.customers))
        table.add_row().cells[0].text = 'Send Acme the current documents.'
        document.save(source)
        self.assertEqual(document_customer(inventory_document(source), self.customers).identifier, 'buyer')

    def test_substrings_and_multiple_customer_names_do_not_choose_a_customer(self):
        for paragraphs in (['Acmeology', 'An acmeological example'], ['Acme Trading', 'Other Buyer']):
            self.assertIsNone(document_customer(self.inventory(paragraphs), self.customers))

    def test_excel_formulas_and_hidden_cells_are_not_naming_evidence(self):
        source = self.root / 'sheet.xlsx'
        workbook = Workbook()
        sheet = workbook.active
        sheet['A1'] = '="Acme Trading"'
        sheet['A2'] = 'Acme Trading'
        sheet.row_dimensions[2].hidden = True
        workbook.save(source)
        self.assertIsNone(document_customer(inventory_document(source), self.customers))
        sheet['A3'] = 'Acme Trading supplier questionnaire'
        workbook.save(source)
        self.assertEqual(document_customer(inventory_document(source), self.customers).identifier, 'buyer')


class DocumentCustomerPreparationTests(unittest.IsolatedAsyncioTestCase):
    async def test_all_three_requests_use_the_same_validated_customer_and_scope_gates(self):
        for override in ('absent', None, 'other', 'expired'):
            with self.subTest(override=override), TemporaryDirectory() as directory:
                root = Path(directory)
                source, output = root / 'new-name.docx', root / 'reviewed.docx'
                document = Document()
                for text in ('Acme Trading supplier questionnaire', 'Exercise interval', ''):
                    document.add_paragraph(text)
                document.save(source)
                original = source.read_bytes()
                data = demo_knowledge().model_dump(mode='json', by_alias=True)
                data['catalog']['customers'] = {'buyer': {'name': 'Acme Trading'}, 'other': {'name': 'Other Buyer'}}
                data['facts']['demo.frequency']['scope'] = {'customers': ['buyer']}
                if override == 'expired':
                    data['facts']['demo.frequency']['valid_until'] = '2026-01-01'
                knowledge = KnowledgeBase.model_validate(data)
                overrides = {} if override in ('absent', 'expired') else {
                    'customer': RoleReference(kind='customer', id='other') if override == 'other' else None}
                expected = 'other' if override == 'other' else None if override is None else 'buyer'
                eligible = override == 'absent'
                seen = []

                async def reply(request):
                    payload = request_payload(request)
                    roles = payload['company_context']['run_context']['roles']
                    self.assertEqual(roles.get('customer', {}).get('id'), expected)
                    answers = payload['company_context']['eligible_answers']
                    self.assertEqual('recall.frequency' in {item['knowledge_id'] for item in answers}, eligible)
                    seen.append(payload['stage'])
                    if payload['stage'] == 'correct':
                        return await keep_fixture(request)
                    if payload['stage'] == 'verify':
                        return await verify_fixture(request)
                    return combined_reply([{'question_source_ids': ['p1'], 'target_ids': ['p2.text'],
                        'confidence': .99, 'answer_confidence': .99 if eligible else 0,
                        'knowledge_ids': ['recall.frequency'] if eligible else [],
                        'request': {'kind': 'frequency', 'subject_role': 'manufacturer'}}])

                client = FakeClient([reply, reply, reply])
                prepared = await prepare_assisted_questionnaire(ProcessingRequest(source, output,
                    profile_id='demo', as_of=date(2026, 11, 6), role_overrides=overrides),
                    knowledge=knowledge, client=client)
                self.assertEqual(seen, ['combined', 'correct', 'verify'])
                self.assertEqual(prepared.fields[0].status,
                    ProposalStatus.PROPOSED if eligible else ProposalStatus.MANUAL_REVIEW)
                self.assertEqual(source.read_bytes(), original)
                self.assertFalse(output.exists())
