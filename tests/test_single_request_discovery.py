"""Combined interpretation: one wire reply, explicit coverage and safe edits."""

import asyncio
from datetime import date
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from docx import Document
from openpyxl import Workbook
from openpyxl.styles import Border, Side

from ingestion.inventory import inventory_document
from knowledge.base import resolve_context
from questionnaire.answer_planning import plan_assisted_answers
from questionnaire.assistant_knowledge import prepare_assistant_knowledge
from questionnaire.combined_interpretation import parse_response, response_format
from questionnaire.discovery import discover_questions
from questionnaire.model_references import ModelReferences
from questionnaire.document_images import DocumentImage, DocumentImages
from tests.test_discovery import FakeClient, combined_reply, demo_knowledge, response
from tests.agent_fixtures import request_payload
from tests import FIXTURE_SERVER


def field(question="p0", target="p1.text", knowledge=("recall.frequency",), **changes):
    return {"question_source_ids": [question], "target_ids": [target], "confidence": 0.95,
            "answer_confidence": 0.95, "knowledge_ids": list(knowledge),
            "request": {"kind": "other", "subject_role": "unspecified", "topic": None,
                        "contact_role": None, "answered_by": "supplier"}, **changes}


class CombinedParsingTests(unittest.TestCase):
    def test_bad_answer_keeps_its_native_mapping_and_valid_sibling(self):
        parsed = parse_response(json.dumps({"fields": [field(knowledge_ids="wrong type"), field()]}))
        self.assertEqual(len(parsed.mapping.fields), 2)
        self.assertEqual([answer.question_id for answer in parsed.answers], ["1"])
        self.assertEqual(parsed.errors[0]["stage"], "knowledge")

    def test_missing_or_malformed_meaning_cannot_approve_an_answer(self):
        for meaning in (None, {}, {"k": "phone", "kind": "email"}):
            item = field(request=meaning)
            parsed = parse_response(json.dumps({"fields": [item]}))
            self.assertEqual(len(parsed.mapping.fields), 1)
            self.assertFalse(parsed.answers)

    def test_unknown_properties_reject_only_the_answer_not_its_question(self):
        parsed = parse_response(json.dumps({"fields": [field(invented_answer="PRIVATE")]}))
        self.assertEqual(len(parsed.mapping.fields), 1)
        self.assertFalse(parsed.answers)
        self.assertEqual(parsed.errors[0]["type"], "extra_forbidden")

    def test_compact_and_readable_contracts_bind_the_same_values(self):
        compact = {"q": ["p0"], "t": ["p1.text"], "mc": .95, "ac": .95,
                   "k": ["recall.frequency"], "m": {"k": "frequency", "r": "unspecified",
                   "contact": None, "topic": None, "by": "supplier"}}
        parsed = parse_response('```json\n' + json.dumps({"fields": [compact]}) + '\n```')
        self.assertEqual(parsed.answers[0].request.kind, "frequency")
        self.assertEqual(parsed.mapping.fields[0].confidence, .95)

    def test_each_new_field_requires_separate_mapping_and_answer_confidence(self):
        item = field()
        del item["answer_confidence"]
        parsed = parse_response(json.dumps({"fields": [item]}))
        self.assertEqual(len(parsed.mapping.fields), 1)
        self.assertFalse(parsed.answers)

    def test_schema_exposes_one_joint_field_contract(self):
        schema = response_format(source_ids=["S1"], target_ids=["T1"], region_ids=["R1"],
                                 answer_ids=["recall.frequency"])["json_schema"]["schema"]
        properties = schema["$defs"]["ResponseField"]["properties"]
        self.assertTrue({"mc", "ac", "m", "k"} <= set(properties))
        self.assertTrue({"q", "t", "a", "option_label_source_ids"} <= set(properties))
        self.assertNotIn("i", properties)
        self.assertIn("k", schema["$defs"]["ResponseField"]["required"])
        self.assertEqual(set(schema["properties"]), {"fields", "target_decisions"})
        self.assertTrue({"q", "t"} <= set(schema["$defs"]["ResponseField"]["required"]))
        # The model always says whether the wording joins separate requests (2026-11-26).
        self.assertEqual(set(schema["$defs"]["ResponseMeaning"]["required"]), {"k", "r", "separate_requests"})
        requirement = schema["$defs"]["AnswerRequirement"]
        self.assertIn("negative_wording", requirement["required"])
        self.assertNotIn("expected", requirement["properties"])

    def test_condition_schema_offers_boolean_ids_without_hiding_other_answers(self):
        schema = response_format(source_ids=['S1'], target_ids=['T1'], region_ids=['R1'],
            answer_ids=['K1', 'K2'], condition_answer_ids=['K2'])['json_schema']['schema']
        self.assertEqual(schema['$defs']['KnowledgeReference']['enum'], ['K1', 'K2'])
        self.assertEqual(schema['$defs']['BooleanKnowledgeReference']['enum'], ['K2'])
        schema = response_format(source_ids=['S1'], target_ids=['T1'], region_ids=['R1'],
            answer_ids=['K1'], condition_answer_ids=[])['json_schema']['schema']
        self.assertEqual(schema['$defs']['ResponseField']['properties']['conditions']['maxItems'], 0)

    def test_omitted_null_meaning_details_preserve_declared_defaults(self):
        full = field(request={"kind": "frequency", "subject_role": "manufacturer",
                              "contact_role": None, "topic": None, "answered_by": "supplier"})
        compact = field(request={"k": "frequency", "r": "manufacturer"})
        self.assertEqual(parse_response(json.dumps({"fields": [full]})).answers,
                         parse_response(json.dumps({"fields": [compact]})).answers)


class SingleRequestDiscoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temporary = TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.source = self.root / "fictional.docx"
        self.document("Recall exercise cadence", "", "Quality email", "")
        self.knowledge = demo_knowledge()
        self.snapshot = prepare_assistant_knowledge(self.knowledge,
            resolve_context(self.knowledge, "demo", as_of=date(2026, 10, 26)))

    def document(self, *paragraphs):
        document = Document()
        for text in paragraphs:
            document.add_paragraph(text)
        document.save(self.source)
        self.original = self.source.read_bytes()
        self.inventory = inventory_document(self.source)

    def tearDown(self):
        self.assertEqual(self.source.read_bytes(), self.original)

    async def discover(self, *fields, replies=None, **options):
        client = FakeClient(replies if replies is not None else [combined_reply(fields)])
        result = await discover_questions(self.inventory, knowledge=self.snapshot, client=client, **options)
        return result, plan_assisted_answers(result, self.snapshot, inventory=self.inventory), client

    async def test_one_request_has_complete_document_canonical_history_and_all_eligible_values(self):
        result, planned, client = await self.discover(field(), field("p2", "p3.text", ("quality.email",)))
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(dict(result.request_counts), {"combined": 1})
        self.assertEqual([match.knowledge_id for match in planned.matches], ["recall.frequency", "quality.email"])
        payload = request_payload(client.calls[0])
        self.assertEqual(payload["stage"], "combined")
        self.assertIn("Quality email", payload["document"]["text_sources"].values())
        company = payload["company_context"]
        self.assertEqual({answer["knowledge_id"] for answer in company["eligible_answers"]}, self.snapshot.candidate_ids)
        self.assertEqual({answer["id"] for answer in company["eligible_answers"]}, {"K1", "K2"})
        self.assertIn("qa@example.invalid", json.dumps(company))
        self.assertNotIn("document_access", payload)
        self.assertNotIn("reasoning_effort", client.calls[0])
        self.assertEqual(client.calls[0]["extra_body"], {"chat_template_kwargs": {"enable_thinking": False}})
        self.assertEqual(client.options[0]["max_retries"], 0)

    async def test_short_answer_references_resolve_exactly_without_hiding_values_or_mutating_knowledge(self):
        original = json.dumps(self.snapshot.request_context(), sort_keys=True)
        references = ModelReferences.for_document(self.inventory, self.snapshot)
        item = field(knowledge=(references.answers['recall.frequency'],))
        _, planned, client = await self.discover(item)
        self.assertEqual(planned.matches[0].knowledge_id, 'recall.frequency')
        company = request_payload(client.calls[0])['company_context']
        expected = {answer['id']: answer for answer in self.snapshot.context['eligible_answers']}
        for answer in company['eligible_answers']:
            native = answer.pop('knowledge_id')
            self.assertEqual(answer.pop('id'), references.answers[native])
            self.assertEqual(answer, {key: value for key, value in expected[native].items() if key != 'id'})
        self.assertIn('fact_context', company)
        self.assertIn('fact_context', company['answer_reference_contract'])
        self.assertEqual(json.dumps(self.snapshot.request_context(), sort_keys=True), original)

    def test_short_answer_references_do_not_collide_with_real_record_ids(self):
        from types import SimpleNamespace
        references = ModelReferences.for_document(self.inventory,
            SimpleNamespace(candidate_ids={'K1', 'quality.email'}))
        self.assertTrue(set(references.answers).isdisjoint(references.answers.values()))

    async def test_qwen_connection_keeps_the_same_grounding_and_single_request(self):
        from questionnaire.model_client import model_settings
        configuration = model_settings({**FIXTURE_SERVER, "LIMBUA_MODEL": "fictional-qwen-deployment", "LIMBUA_MODEL_REQUEST_STYLE": "qwen-vllm"})
        result, planned, client = await self.discover(field(), model_configuration=configuration)
        self.assertEqual(len(client.calls), 1)
        self.assertEqual(client.calls[0]["model"], "fictional-qwen-deployment")
        self.assertNotIn("reasoning_effort", client.calls[0])
        self.assertEqual(client.calls[0]["extra_body"], {"chat_template_kwargs": {"enable_thinking": False}})
        self.assertEqual([match.knowledge_id for match in planned.matches], ["recall.frequency"])
        self.assertEqual(result.attempted_calls, 1)

    async def test_native_order_is_preserved_when_model_returns_reversed_items(self):
        _, planned, _ = await self.discover(field("p2", "p3.text", ("quality.email",)), field())
        self.assertEqual([match.knowledge_id for match in planned.matches], ["recall.frequency", "quality.email"])

    async def test_unknown_answer_and_bad_condition_keep_both_questions(self):
        for changes in ({"knowledge_ids": ["invented"]}, {"conditions": [
                {"source_ids": ["unobserved"], "knowledge_id": "recall.frequency", "expected": True}]}):
            result, planned, client = await self.discover(field(**changes), field("p2", "p3.text", ("quality.email",)))
            self.assertEqual(len(result.validated.fields), 2)
            self.assertEqual([match.knowledge_id for match in planned.matches], [None, "quality.email"])
            self.assertEqual(len(client.calls), 1)

    async def test_missing_question_remains_unprocessed_without_a_repair_call(self):
        result, _, client = await self.discover(field())
        self.assertEqual([item.state for item in result.coverage if not item.target_id.endswith(".inspect")], ["mapped", "unprocessed"])
        self.assertEqual(len(client.calls), 1)

    async def test_proposal_defers_location_classification_to_final_verification(self):
        result, planned, client = await self.discover(replies=[combined_reply([field()],
            target_decisions=[{"target_ids": ["p3.text"], "disposition": "not_question"}])])
        self.assertEqual([item.state for item in result.coverage if not item.target_id.endswith(".inspect")], ["mapped", "unprocessed"])
        self.assertEqual([match.knowledge_id for match in planned.matches], ["recall.frequency"])
        self.assertIn("model_schema.classification_reserved_for_verification", {issue.reason for issue in result.issues})
        self.assertEqual(len(client.calls), 1)

    async def test_unsupported_proposal_classification_does_not_poison_valid_native_bindings(self):
        result, planned, client = await self.discover(replies=[combined_reply([
            field(), field("p2", "p3.text", ("quality.email",))],
            target_decisions=[{"target_ids": ["p1.text"], "disposition": "not_question"}])])
        self.assertEqual(result.coverage[0].state, "mapped")
        self.assertEqual([match.knowledge_id for match in planned.matches], ["recall.frequency", "quality.email"])
        self.assertIn("model_schema.classification_reserved_for_verification", {issue.reason for issue in result.issues})
        self.assertFalse(any(issue.reason == "excluded_native_targets" for issue in planned.issues))
        self.assertEqual(len(client.calls), 1)

    async def test_low_mapping_or_answer_confidence_prevents_an_automatic_value(self):
        for changes in ({"confidence": .6}, {"answer_confidence": .6}):
            result, planned, _ = await self.discover(field(**changes))
            self.assertEqual(len(result.validated.fields), 1)
            self.assertIsNone(planned.matches[0].knowledge_id)

    async def test_duplicate_native_locations_and_invented_targets_cannot_write(self):
        for items in ((field(), field(knowledge=("quality.email",))), (field(target="T999"),)):
            result, planned, _ = await self.discover(*items)
            self.assertTrue(all(match.knowledge_id is None for match in planned.matches))
            self.assertTrue(result.issues)

    async def test_malformed_sibling_does_not_erase_good_work(self):
        result, planned, _ = await self.discover(field(knowledge_ids="bad"), field("p2", "p3.text", ("quality.email",)))
        self.assertEqual(len(result.validated.fields), 2)
        self.assertEqual([match.knowledge_id for match in planned.matches], [None, "quality.email"])

    async def test_explicit_unknown_answer_stays_a_question(self):
        result, planned, _ = await self.discover(field(knowledge=(), answer_confidence=0.0))
        self.assertEqual(len(result.validated.fields), 1)
        self.assertIsNone(planned.matches[0].knowledge_id)

    async def test_every_rejected_native_sibling_keeps_its_selected_evidence(self):
        document = Document()
        table = document.add_table(rows=1, cols=3)
        table.cell(0, 0).text = 'Bank account details'
        document.save(self.source)
        self.original = self.source.read_bytes()
        self.inventory = inventory_document(self.source)
        item = field('t0.r0.c0', target_ids=['t0.r0.c1.text', 't0.r0.c2.text'])
        result, _, _ = await self.discover(item)
        self.assertEqual(len(result.rejected_mappings), 2)
        self.assertFalse(result.validated.fields)
        for record in result.rejected_mappings:
            self.assertIn('protected_question', record.reasons)
            self.assertEqual(record.proposal.knowledge_ids, ('recall.frequency',))

    async def test_model_request_for_tools_cannot_start_a_second_inference(self):
        reply = combined_reply([field()], read_requests=[{"kind": "knowledge_records", "ids": ["index"]}])
        _, planned, client = await self.discover(replies=[reply])
        self.assertEqual(planned.matches[0].knowledge_id, "recall.frequency")
        self.assertEqual(len(client.calls), 1)

    async def test_provider_image_rejection_is_visible_and_never_retries(self):
        error = RuntimeError("PRIVATE provider body")
        error.status_code = 400
        error.body = {"error": "Image inputs are unsupported PRIVATE"}
        result, _, client = await self.discover(replies=[error],
            document_images=DocumentImages((DocumentImage("P1", "data:image/jpeg;base64,AA=="),)))
        self.assertEqual(len(client.calls), 1)
        self.assertIn("document_images_not_supported", {item.reason for item in result.issues})
        self.assertNotIn("PRIVATE", repr(result))

    async def test_provider_token_limit_is_reported_without_truncation_or_retry(self):
        error = RuntimeError('PRIVATE provider body')
        error.status_code = 400
        error.body = {'message': 'Maximum context length exceeded: too many input tokens PRIVATE'}
        result, _, client = await self.discover(replies=[error])
        self.assertIn('single_request_context_exceeds_limit', {issue.reason for issue in result.issues})
        self.assertNotIn('PRIVATE', str(result.issues))
        self.assertEqual(len(client.calls), 1)

    async def test_provider_input_length_limit_keeps_a_safe_capacity_diagnostic(self):
        for message, expected in (
                ("Input length (267682) exceeds model's maximum context length (262144). PRIVATE", True),
                ('Input length is invalid for this unrelated field. PRIVATE', False)):
            error = RuntimeError('PRIVATE provider body')
            error.status_code = 400
            error.body = {'message':message}
            result, _, client = await self.discover(replies=[error])
            reasons = {issue.reason for issue in result.issues}
            self.assertEqual('single_request_context_exceeds_limit' in reasons, expected)
            if expected:
                self.assertIn('model_context_limit.262144', reasons)
            else:
                self.assertIn('model_http_400', reasons)
            self.assertNotIn('PRIVATE', repr(result))
            self.assertEqual(len(client.calls), 1)

    async def test_images_accompany_the_same_request_as_actual_company_values(self):
        images = DocumentImages((DocumentImage("P1", "data:image/jpeg;base64,AA=="),))
        result, _, client = await self.discover(field(), document_images=images)
        content = client.calls[0]["messages"][-1]["content"]
        self.assertIn("Every year", content[0]["text"])
        self.assertEqual(content[-1]["image_url"]["url"], images.pages[0].data_url)
        self.assertEqual(result.image_pages_submitted, 1)

    async def test_separate_knowledge_text_cannot_bypass_the_whole_request_limit(self):
        self.snapshot.canonical.metadata.title = 'Large canonical Knowledge title. ' * 2000
        with patch('questionnaire.discovery.MAX_REQUEST_CHARS', 30000):
            result, _, client = await self.discover(field())
        self.assertFalse(client.calls)
        self.assertIn('single_request_context_exceeds_limit', {issue.reason for issue in result.issues})

    async def test_unknown_native_reference_and_region_as_question_are_rejected(self):
        for changes in ({"context_source_ids": ["R999"]}, {"question_source_ids": ["R1"]}):
            result, _, _ = await self.discover(field(**changes))
            self.assertFalse(result.validated.fields)

    async def test_observed_region_expands_to_its_original_context_text(self):
        result, _, _ = await self.discover(field("p2", "p3.text", ("quality.email",), context_source_ids=["R1"]))
        self.assertEqual(result.validated.origins[0].context_source_ids, ("p0",))

    async def test_a_compound_text_answer_is_not_duplicated_into_separate_blanks(self):
        document = Document()
        table = document.add_table(rows=1, cols=3)
        table.cell(0, 0).text = "Contact name and email"
        document.save(self.source)
        self.original = self.source.read_bytes()
        self.inventory = inventory_document(self.source)
        result, planned, _ = await self.discover(field("t0.r0.c0", "t0.r0.c1.text",
            target_ids=["t0.r0.c1.text", "t0.r0.c2.text"]))
        self.assertEqual(len(result.validated.fields), 2)
        self.assertTrue(all(match.knowledge_id is None for match in planned.matches))
        self.assertIn("compound_answer_requires_single_location", {item.reason for item in result.issues})

    async def test_observed_three_option_group_uses_one_boolean_answer(self):
        self.document("Policy status", "Yes ( ) No ( ) N/A ( )")
        result, _, _ = await self.discover(field(target_ids=[target.target_id for target in self.inventory.targets
            if target.kind.value == "parenthesized_marker"], knowledge=(), answer_type="single_choice"))
        self.assertEqual([option.label for option in result.validated.fields[0].options], ["Yes", "No", "N/A"])

    async def test_large_form_still_uses_one_call_and_keeps_all_items(self):
        texts = [text for index in range(130) for text in (f"Exercise {index} cadence", "")]
        self.document(*texts)
        fields = [field(f"p{index * 2}", f"p{index * 2 + 1}.text") for index in range(130)]
        result, planned, client = await self.discover(*fields)
        self.assertEqual(len(result.validated.fields), 130)
        self.assertTrue(all(match.knowledge_id == "recall.frequency" for match in planned.matches))
        self.assertEqual(len(client.calls), 1)

    async def test_oversized_document_is_not_silently_replaced_by_its_first_part(self):
        self.document("Long observed instruction " * 80, "Recall cadence", "")
        result, _, client = await self.discover(field(), max_content_chars=900)
        self.assertFalse(client.calls)
        self.assertIn("single_request_document_exceeds_limit", {item.reason for item in result.issues})

    async def test_cancellation_and_timeout_do_not_retry(self):
        started = asyncio.Event()
        async def stalled(_):
            started.set()
            await asyncio.Event().wait()
        result, _, client = await self.discover(replies=[TimeoutError()], deadline_seconds=1)
        self.assertEqual(len(client.calls), 1)
        self.assertIn("discovery_deadline_exhausted", {item.reason for item in result.issues})
        self.assertNotIn("no_questions_interpreted", {item.reason for item in result.issues})
        task = asyncio.create_task(self.discover(replies=[stalled]))
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_failed_or_invalid_request_is_not_reported_as_zero_question_recognition(self):
        for reply, reason in ((RuntimeError("private provider failure"), "discovery_request_failed"),
                              (response("invalid JSON"), "invalid_interpretation_response")):
            result, _, client = await self.discover(replies=[reply])
            self.assertIn(reason, {item.reason for item in result.issues})
            self.assertNotIn("no_questions_interpreted", {item.reason for item in result.issues})
            self.assertFalse(result.response_complete)
            self.assertEqual(len(client.calls), 1)

    async def test_complete_empty_reply_keeps_the_real_no_question_finding(self):
        result, _, client = await self.discover()
        self.assertTrue(result.response_complete)
        self.assertIn("no_questions_interpreted", {item.reason for item in result.issues})
        self.assertEqual(len(client.calls), 1)

    async def test_changed_input_cannot_be_transmitted_or_written(self):
        self.source.write_bytes(b"changed")
        self.original = self.source.read_bytes()
        with self.assertRaisesRegex(ValueError, "Input changed"):
            await self.discover(field())

    async def test_input_changed_during_a_reply_cannot_supply_answers(self):
        async def change_input(_):
            self.source.write_bytes(b"changed during inference")
            self.original = self.source.read_bytes()
            return combined_reply([field()])
        with self.assertRaisesRegex(ValueError, "Input changed"):
            await self.discover(replies=[change_input])

    async def test_invalid_or_refused_envelope_cannot_retry_or_recover_values(self):
        refused = response({"fields": [field()]})
        refused.choices[0].message.refusal = "PRIVATE refusal"
        for reply in (refused, response("prose before {}"), response([]), object()):
            with self.subTest(reply_type=type(reply).__name__):
                result, planned, client = await self.discover(replies=[reply])
                self.assertFalse(planned.matches)
                self.assertEqual(len(client.calls), 1)
                self.assertNotIn("PRIVATE", repr(result))


class PlanPolarityWireTests(unittest.TestCase):
    """The model writes negative_wording; inside, the plan keeps expected (2026-11-26)."""

    def test_wire_polarity_round_trips(self):
        from questionnaire.combined_interpretation import _plan_from_wire, _plan_to_wire
        plan = {"operation": "all", "requirements": [
            {"quote": "Do you handle irradiated food?", "expected": True},
            {"quote": "Products are not irradiated", "expected": False}]}
        wire = _plan_to_wire(plan)
        self.assertEqual([item["negative_wording"] for item in wire["requirements"]], [False, True])
        self.assertEqual(_plan_from_wire({"answer_plan": wire})["answer_plan"], plan)

    def test_compose_parts_have_no_polarity(self):
        from questionnaire.combined_interpretation import _plan_from_wire
        values = {"answer_plan": {"operation": "compose", "requirements": [
            {"quote": "Name", "negative_wording": False}]}}
        self.assertIsNone(_plan_from_wire(values)["answer_plan"]["requirements"][0]["expected"])
