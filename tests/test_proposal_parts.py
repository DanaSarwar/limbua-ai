"""A large form's first proposal runs in parts; the parts join without losses."""

from dataclasses import replace
from datetime import date
from pathlib import Path
import re
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from docx import Document

from ingestion.inventory import inventory_document
from knowledge.base import resolve_context
from models.interpretation import DocumentInterpretation
from models.processing import ProcessingRequest
from questionnaire import proposal_parts
from questionnaire.assistant_knowledge import prepare_assistant_knowledge
from questionnaire.discovery import discover_questions
from questionnaire.discovery_payload import prepare_discovery_document
from questionnaire.proposal_parts import merge_parts, plan_parts
from questionnaire.service import prepare_assisted_questionnaire
from tests.agent_fixtures import keep_fixture, request_payload, verify_fixture
from tests.test_discovery import FakeClient, combined_reply, demo_knowledge
from tests import FIXTURE_SERVER


def question(source, target, ids):
    return {'question_source_ids': [source], 'target_ids': list(target) if isinstance(target, tuple) else [target],
            'answer_type': 'text', 'confidence': .99, 'knowledge_ids': list(ids),
            'request': {'kind': 'other', 'subject_role': 'manufacturer'}}


INTERVAL = question('p0', 'p1.text', ('recall.frequency',))
EMAIL = question('p2', 'p3.text', ('quality.email',))


class ProposalPartsTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.source = Path(temporary.name) / 'source.docx'
        document = Document()
        for text in ('State the exercise interval', '', 'Quality email', '', 'Already answered by the employee'):
            document.add_paragraph(text)
        document.save(self.source)
        self.knowledge = demo_knowledge()
        self.inventory = inventory_document(self.source)
        context = resolve_context(self.knowledge, 'demo', as_of=date(2026, 11, 5))
        self.snapshot = prepare_assistant_knowledge(self.knowledge, context)
        self.packed = prepare_discovery_document(self.inventory, knowledge=self.snapshot)
        # Two answer locations per part: this tiny form then has three parts.
        self.parts = plan_parts(self.packed, part_targets=2)

    def part_of(self, request):
        instruction = request['messages'][-1]['content'][-1]['text']
        number = int(re.match(r'PART (\d+) OF', instruction)[1])
        return self.parts[number - 1]

    def test_parts_cover_every_location_once_and_in_document_order(self):
        self.assertEqual(len(self.parts), 3)
        owned = [identifier for part in self.parts for identifier in part.own_target_ids]
        self.assertEqual(sorted(owned), sorted(self.packed.target_ids))
        self.assertEqual(len(owned), len(set(owned)))
        self.assertIn('p1.text', self.parts[0].own_target_ids)
        self.assertIn('p3.text', self.parts[0].field_target_ids)   # margin after part 1
        self.assertNotIn('p3.text', self.parts[0].own_target_ids)
        self.assertEqual(plan_parts(self.packed), ())               # small forms stay one request

    async def test_parts_run_together_on_the_whole_document_and_join_into_one_review(self):
        async def reply(request):
            stage = request_payload(request)['stage']
            if stage == 'correct':
                return await keep_fixture(request)
            if stage == 'verify':
                return await verify_fixture(request)
            # Like a real model, each part proposes every question it is offered,
            # including one in its margin that the next part owns.
            part = self.part_of(request)
            return combined_reply([item for item in (INTERVAL, EMAIL)
                                   if item['target_ids'][0] in part.field_target_ids])

        client = FakeClient([reply] * 6)
        request = ProcessingRequest(self.source, self.source.with_name('output.docx'),
                                    profile_id='demo', as_of=date(2026, 11, 5))
        with patch.object(proposal_parts, 'PART_TARGETS', 2):
            prepared = await prepare_assisted_questionnaire(request, client=client, knowledge=self.knowledge)
        proposals = [call for call in client.calls if request_payload(call)['stage'] == 'combined']
        self.assertEqual(len(proposals), 3)
        # Every part reads the same complete document; only its instruction differs.
        self.assertEqual(len({call['messages'][-1]['content'][0]['text'] for call in proposals}), 1)
        self.assertEqual(dict(prepared.model_request_counts)['propose'], 3)
        self.assertEqual([row.proposed_value for row in prepared.fields], ['Every year', 'qa@example.invalid'])
        self.assertNotIn('agent_part_boundary_conflict', {item.reason for item in prepared.diagnostics})

    async def test_a_failed_part_keeps_the_questions_of_the_other_parts(self):
        class ServerError(Exception):
            status_code = 500

        async def reply(request):
            stage = request_payload(request)['stage']
            if stage == 'correct':
                return await keep_fixture(request)
            if stage == 'verify':
                return await verify_fixture(request)
            part = self.part_of(request)
            if part.number == 3:
                raise ServerError()
            return combined_reply([INTERVAL] if part.number == 1 else [])

        client = FakeClient([reply] * 6)
        request = ProcessingRequest(self.source, self.source.with_name('output.docx'),
                                    profile_id='demo', as_of=date(2026, 11, 5))
        with patch.object(proposal_parts, 'PART_TARGETS', 2):
            prepared = await prepare_assisted_questionnaire(request, client=client, knowledge=self.knowledge)
        self.assertEqual([row.proposed_value for row in prepared.fields], ['Every year'])
        reasons = {item.reason for item in prepared.diagnostics}
        self.assertTrue({'model_http_500', 'agent_proposal_incomplete'} <= reasons)

    async def propose_parts(self, replies, *, reach=None):
        results = []
        for part, reply in zip(self.parts, replies):
            results.append(await discover_questions(self.inventory, knowledge=self.snapshot,
                client=FakeClient([combined_reply(reply)]), deadline_seconds=30, part=part))
        if reach:   # let part 1's first question also claim these locations
            first = results[0].interpretation.fields[0]
            longer = first.model_copy(update={'target_ids': (*first.target_ids, *reach)})
            results[0] = replace(results[0], interpretation=DocumentInterpretation(fields=(longer,)))
        return merge_parts(self.parts, results, inventory=self.inventory, packed=self.packed)

    async def test_a_question_is_kept_only_by_the_part_where_it_starts(self):
        merged = await self.propose_parts([[INTERVAL, EMAIL], [], [EMAIL]])
        self.assertEqual([proposal.target_ids for proposal in merged.interpretation.fields],
                         [('p1.text',), ('p3.text',)])
        self.assertEqual(merged.question_ids, ('Q1', 'Q2'))
        coverage = {item.target_id: item for item in merged.coverage}
        self.assertEqual((coverage['p1.text'].question_id, coverage['p3.text'].question_id), ('Q1', 'Q2'))
        self.assertEqual(merged.attempted_calls, 3)

    async def test_a_question_reaching_into_the_next_part_wins_over_a_later_overlap(self):
        merged = await self.propose_parts([[INTERVAL], [], [EMAIL]], reach=('p3.text',))
        self.assertEqual([proposal.target_ids for proposal in merged.interpretation.fields],
                         [('p1.text', 'p3.text')])
        self.assertIn('agent_part_boundary_conflict', {issue.reason for issue in merged.issues})
        coverage = {item.target_id: item for item in merged.coverage}
        self.assertEqual(coverage['p3.text'].question_id, 'Q1')

    async def test_an_answer_issue_names_the_joined_question(self):
        unknown = question('p2', 'p3.text', ('not.a.fact',))
        merged = await self.propose_parts([[INTERVAL], [], [unknown]])
        issue = next(issue for issue in merged.issues if issue.reason == 'knowledge_reference_not_eligible')
        self.assertEqual(issue.reference_ids, ('Q2',))



class ParallelLimitTests(unittest.IsolatedAsyncioTestCase):
    """A busy shared server can be given one request at a time."""

    async def test_requests_wait_for_a_free_slot(self):
        import asyncio
        from questionnaire.model_client import model_settings
        from questionnaire.model_request import request_model
        from tests.test_discovery import response

        running, peak = 0, 0

        async def slow(request):
            nonlocal running, peak
            running += 1
            peak = max(peak, running)
            await asyncio.sleep(.02)
            running -= 1
            return response({"ok": True})

        for limit, expected in (("1", 1), ("3", 3)):
            with self.subTest(limit=limit):
                running, peak = 0, 0
                configuration = model_settings({**FIXTURE_SERVER, "LIMBUA_MODEL_MAX_PARALLEL": limit})
                client = FakeClient([slow] * 3)
                await asyncio.gather(*(request_model(client=client, configuration=configuration,
                    messages=[{"role": "user", "content": "x"}], response_format={}, timeout=5) for _ in range(3)))
                self.assertEqual(peak, expected)

    def test_the_limit_must_be_small_and_whole(self):
        from questionnaire.model_client import model_settings
        for value in ("0", "9", "two"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                model_settings({**FIXTURE_SERVER, "LIMBUA_MODEL_MAX_PARALLEL": value})


if __name__ == '__main__':
    unittest.main()
