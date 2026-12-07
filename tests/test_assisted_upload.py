"""Real upload/review/export boundaries, with model transport injected offline."""

import asyncio
from dataclasses import replace
from datetime import date
from io import BytesIO
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from docx import Document
from fastapi import HTTPException
from fastapi.testclient import TestClient

from models.processing import ProcessingRequest
from questionnaire import service
from tests.agent_fixtures import complete_agent_replies, request_payload, supported_verification, document_coordinates
from tests.test_discovery import demo_knowledge, FakeClient, response, combined_replies, combined_reply
import web.app as web_app
from tests import FIXTURE_KEYED_SERVER


def document_bytes():
    document = Document()
    document.add_paragraph("Company name")
    document.add_paragraph("")
    data = BytesIO()
    document.save(data)
    return data.getvalue()


def model_reply():
    return response({"fields": [{"question_source_ids": ["p0"], "target_ids": ["p1.text"],
                                 "knowledge_ids": ["organization.legal_name"], "answer_type": "text", "confidence": 0.95}]})


def model_replies():
    return combined_replies(json.loads(model_reply().choices[0].message.content)["fields"])


class AssistedUploadTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.client = TestClient(web_app.app)
        self.addCleanup(self.client.close)
        self.addCleanup(self.clear_sessions)
        self.run_root = patch.object(web_app, "RUN_ROOT", self.root)
        self.run_root.start()
        self.addCleanup(self.run_root.stop)
        self.transport = FakeClient(complete_agent_replies(model_replies()))
        self.keys = []
        self.connection = patch.dict(os.environ, {**FIXTURE_KEYED_SERVER,
            "FIXTURE_MODEL_KEY": "fictional-key-only",
            # These tests cover the web flow with the real Knowledge, not request sizes:
            # a large window keeps them on the whole-form path (sizes: test_request_budget).
            "LIMBUA_MODEL_CONTEXT_TOKENS": "1000000"})
        self.connection.start()
        self.addCleanup(self.connection.stop)

    @staticmethod
    def clear_sessions():
        for session in web_app._sessions.values():
            session.directory.cleanup()
        web_app._sessions.clear()

    async def prepare(self, request, *, api_key):
        self.keys.append(api_key)
        return await service.prepare_assisted_questionnaire(request, client=self.transport)

    def upload(self, mode=None):
        return self.client.post("/api/reviews", files={"file": ("synthetic.docx", document_bytes())},
                                data={"options": json.dumps({} if mode is None else {"processing_mode": mode})})

    def test_assisted_upload_uses_shared_sourced_review_and_explicit_export(self):
        with patch.object(web_app, "prepare_assisted_with_model", self.prepare), \
             patch.dict(os.environ, {"FIXTURE_MODEL_KEY": "fictional-key-only"}):
            uploaded = self.upload()
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        review = uploaded.json()
        self.assertEqual(review["processing_mode"], "assisted")
        self.assertEqual(review["model_request_counts"], {"propose": 1, "correct": 1, "verify": 1, "total": 3})
        self.assertTrue(review["fields"][0]["sources"])
        self.assertNotIn("fictional-key-only", uploaded.text)
        session = web_app._sessions[review["review_id"]]
        self.assertFalse(session.output_path.exists())
        exported = self.client.post(f"/api/reviews/{review['review_id']}/export",
                                    json={"decisions": {"0": "accept"}})
        self.assertEqual(exported.status_code, 200, exported.text)
        downloaded = self.client.get(exported.json()["download_url"])
        output = Document(BytesIO(downloaded.content))
        self.assertEqual(output.paragraphs[1].text, review["fields"][0]["proposed_value"])
        self.assertEqual(len(self.transport.calls), 3)
        self.assertEqual(self.keys, ["fictional-key-only"])
        self.assertEqual(self.client.get(f"/api/reviews/{review['review_id']}").json()["processing_mode"], "assisted")

    def test_missing_key_stops_before_model_and_cleans_upload(self):
        with patch.dict(os.environ, {"FIXTURE_MODEL_KEY": ""}), \
             patch("questionnaire.discovery.create_discovery_client", side_effect=AssertionError("No client")):
            uploaded = self.upload()
        self.assertEqual(uploaded.status_code, 503)
        self.assertIn("API key", uploaded.json()["detail"])
        self.assertFalse(web_app._sessions)
        self.assertFalse(list(self.root.iterdir()))

    def test_model_excluded_location_remains_inspectable_in_the_review_response(self):
        document = Document()
        for text in ("Company name", "", "Telephone", ""):
            document.add_paragraph(text)
        data = BytesIO()
        document.save(data)
        fields = json.loads(model_reply().choices[0].message.content)["fields"]
        async def verify(request):
            payload = request_payload(request)
            result = supported_verification(payload)
            target = next(item["target_id"] for item in payload["document"]["locations"]
                          if document_coordinates(payload, item).get("paragraph_index") == 3 and item["kind"] == "blank_text")
            result["target_decisions"] = [{"target_ids": [target], "disposition": "not_question"}]
            return response(result)

        self.transport = FakeClient([combined_reply(fields),
            response({"field_edits": {}, "fields": [], "target_decisions": [], "remove_question_ids": []}), verify])
        with patch.object(web_app, "prepare_assisted_with_model", self.prepare), \
             patch.dict(os.environ, {"FIXTURE_MODEL_KEY": "fictional-key-only"}):
            uploaded = self.client.post("/api/reviews", files={"file": ("synthetic.docx", data.getvalue())},
                data={"options": json.dumps({})})
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        review = uploaded.json()
        self.assertEqual(review["excluded_locations"], [{"target_id": "p3.text",
            "location": "DOCX paragraph 3", "nearby_text": "Telephone"}])
        # The reply deliberately omitted the two new read-only text anchors.
        self.assertEqual(review["coverage_summary"]["pending_locations"], 2)
        self.assertEqual(review["coverage_summary"]["layout_locations"], 1)
        self.assertTrue(any(issue["reason"] == "excluded_native_targets" for issue in review["diagnostics"]))
        self.assertEqual(len(review["fields"]), 1)
        self.assertEqual(len(self.transport.calls), 3)
        self.assertEqual(self.client.get(f"/api/reviews/{review['review_id']}").json()["excluded_locations"],
                         review["excluded_locations"])

    def test_removed_mode_options_are_rejected_without_preparing(self):
        with patch.object(web_app, "prepare_assisted_with_model") as prepare:
            for mode in ("fast", "assisted", "automatic"):
                with self.subTest(mode=mode):
                    self.assertEqual(self.upload(mode).status_code, 422)
            prepare.assert_not_called()
        self.assertFalse(web_app._sessions)

    def test_model_failure_is_an_error_without_a_successful_empty_review(self):
        self.transport = FakeClient(complete_agent_replies([RuntimeError("PRIVATE provider detail")]))
        with patch.object(web_app, "prepare_assisted_with_model", self.prepare):
            uploaded = self.upload()
        self.assertEqual(uploaded.status_code, 503, uploaded.text)
        self.assertEqual(uploaded.headers["X-Limbua-Preparation-Error"], "aiUnavailable")
        self.assertIn("no question-recognition result", uploaded.json()["detail"])
        self.assertNotIn("PRIVATE provider detail", uploaded.text)
        self.assertFalse(web_app._sessions)
        self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(len(self.transport.calls), 1)

    def test_timeout_or_unusable_reply_has_a_specific_error_and_cleans_the_upload(self):
        for reply, key in ((TimeoutError(), "aiTimedOut"), (response("invalid JSON"), "aiInvalidResponse"),
                           (response(""), "aiInvalidResponse")):
            with self.subTest(key=key, reply=type(reply).__name__):
                self.transport = FakeClient(complete_agent_replies([reply]))
                with patch.object(web_app, "prepare_assisted_with_model", self.prepare):
                    uploaded = self.upload()
                self.assertEqual(uploaded.status_code, 503, uploaded.text)
                self.assertEqual(uploaded.headers["X-Limbua-Preparation-Error"], key)
                self.assertFalse(web_app._sessions)
                self.assertFalse(list(self.root.iterdir()))
                self.assertEqual(len(self.transport.calls), 3)

    def test_capacity_failure_is_explicit_without_a_model_request(self):
        with patch.object(web_app, "prepare_assisted_with_model", self.prepare), \
             patch("questionnaire.discovery.MAX_REQUEST_CHARS", 256):
            uploaded = self.upload()
        self.assertEqual(uploaded.status_code, 422, uploaded.text)
        self.assertEqual(uploaded.headers["X-Limbua-Preparation-Error"], "aiCapacityExceeded")
        self.assertFalse(self.transport.calls)
        self.assertFalse(web_app._sessions)
        self.assertFalse(list(self.root.iterdir()))

    def test_interrupted_reply_keeps_its_valid_suggestion_reviewable(self):
        reply = model_replies()[0]
        reply.choices[0].finish_reason = "length"
        self.transport = FakeClient(complete_agent_replies([reply]))
        with patch.object(web_app, "prepare_assisted_with_model", self.prepare):
            uploaded = self.upload()
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        review = uploaded.json()
        self.assertEqual(len(review["fields"]), 1)
        self.assertEqual(review["fields"][0]["status"], "proposed")
        self.assertIn("incomplete_model_response", {item["reason"] for item in review["diagnostics"]})
        self.assertNotIn("X-Limbua-Preparation-Error", uploaded.headers)
        self.assertEqual(len(self.transport.calls), 3)
        self.assertFalse(web_app._sessions[review["review_id"]].output_path.exists())

    def test_valid_reply_with_no_questions_is_distinct_from_a_failed_request(self):
        self.transport = FakeClient(complete_agent_replies([combined_reply([])]))
        with patch.object(web_app, "prepare_assisted_with_model", self.prepare):
            uploaded = self.upload()
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        self.assertFalse(uploaded.json()["fields"])
        self.assertIn("no_questions_interpreted", {item["reason"] for item in uploaded.json()["diagnostics"]})
        self.assertNotIn("X-Limbua-Preparation-Error", uploaded.headers)

    def test_health_advertises_mode_without_making_a_model_request(self):
        with patch("questionnaire.discovery.create_discovery_client", side_effect=AssertionError("No model")):
            health = self.client.get("/api/health").json()
            self.assertTrue(health["assisted_processing"])
            self.assertEqual(health["assisted_workflow"], "three_step_document_agent")
            self.assertEqual(health["assisted_max_model_requests"], 3)
            self.assertTrue(health["assisted_streaming"])
            self.assertTrue(health["assisted_compact_responses"])


class AssistedLifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_finished_preparation_stops_a_watcher_that_swallows_one_cancel(self):
        class Connection:
            async def is_disconnected(self):
                try:
                    await asyncio.sleep(0)
                except asyncio.CancelledError:
                    pass
                return False
        marker = object()
        async def prepared(*args, **kwargs):
            await asyncio.sleep(0)
            return marker
        with patch.object(web_app, "prepare_assisted_with_model", prepared):
            result = await asyncio.wait_for(web_app._prepare_connected_assisted(None, Connection()), timeout=1)
        self.assertIs(result, marker)

    async def test_disconnect_cancels_preparation_and_waits_for_cleanup(self):
        canceled = asyncio.Event()
        async def prepare(*args, **kwargs):
            try:
                await asyncio.sleep(30)
            finally:
                canceled.set()
        class Disconnected:
            async def is_disconnected(self):
                return True
        with patch.object(web_app, "prepare_assisted_with_model", prepare):
            with self.assertRaises(HTTPException) as error:
                await web_app._prepare_connected_assisted(None, Disconnected())
        self.assertEqual(error.exception.status_code, 499)
        self.assertTrue(canceled.is_set())

    async def test_owned_client_is_closed_after_preparation(self):
        class OwnedClient(FakeClient):
            closed = False
            async def __aenter__(self):
                return self
            async def __aexit__(self, *args):
                self.closed = True
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "input.docx"
            source.write_bytes(document_bytes())
            request = ProcessingRequest(source, source.with_name("draft.docx"), profile_id="demo", as_of=date(2026, 10, 14))
            for environment, key in (({"LIMBUA_MODEL_BASE_URL": "https://model.example.invalid/v1", "LIMBUA_MODEL_API_KEY_ENV": "FIXTURE_KEY"}, "fictional"),
                                     ({"LIMBUA_MODEL_BASE_URL": "http://100.70.0.2:8001/v1", "LIMBUA_MODEL_AUTH": "none"}, "")):
                client = OwnedClient([response({"fields": []})])
                with patch("questionnaire.discovery.create_discovery_client", return_value=client) as create, \
                        patch.dict(os.environ, {"LIMBUA_MODEL": "fictional-qwen-deployment", **environment}, clear=True):
                    prepared = await service.prepare_assisted_with_model(request, api_key=key, knowledge=demo_knowledge())
                self.assertTrue(client.closed)
                self.assertEqual(prepared.processing_mode, "assisted")
                self.assertEqual(create.call_args.args[1].model, "fictional-qwen-deployment")
                self.assertEqual(client.calls[0]["model"], "fictional-qwen-deployment")

    async def test_cli_existing_result_is_preserved_without_another_model_call(self):
        with tempfile.TemporaryDirectory() as temporary:
            source = Path(temporary) / "input.docx"
            source.write_bytes(document_bytes())
            destination = source.with_name("initial-result.docx")
            destination.write_bytes(b"preserve this initial result")
            with patch("questionnaire.discovery.create_discovery_client", side_effect=AssertionError("No model")):
                with self.assertRaises(FileExistsError):
                    await service.run_assisted_questionnaire(ProcessingRequest(source, destination), api_key="fictional")
            self.assertEqual(destination.read_bytes(), b"preserve this initial result")
