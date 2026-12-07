"""Observed stages, request-owned status, cancellation and completed duration."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi import HTTPException
from fastapi.testclient import TestClient

from models.processing import PreparationProgress, ProcessingRequest
from questionnaire import service
from tests.test_assisted_upload import document_bytes, model_replies
from tests.agent_fixtures import complete_agent_replies
from tests.test_discovery import FakeClient, demo_knowledge
from web.preparation_progress import PreparationProgressStore
import web.app as web_app


class ProgressStoreTests(unittest.TestCase):
    def test_status_contains_only_observed_stages_and_freezes_elapsed_time(self):
        store = PreparationProgressStore()
        identifier = str(uuid4())
        with patch("web.preparation_progress.monotonic", return_value=10):
            report = store.start(identifier)
        report(PreparationProgress("interpreting", "interpretation"))
        with patch("web.preparation_progress.monotonic", return_value=72.5):
            store.finish(identifier, "complete")
        report(PreparationProgress("preparing", "upload"))
        with patch("web.preparation_progress.monotonic", return_value=100):
            snapshot = store.snapshot(identifier)
        self.assertEqual(snapshot, {
            **asdict(PreparationProgress("interpreting", "interpretation")),
            "state": "complete", "elapsed_seconds": 62.5,
        })

    def test_unknown_invalid_and_reused_ids_cannot_replace_a_running_request(self):
        store = PreparationProgressStore()
        self.assertIsNone(store.snapshot(str(uuid4())))
        for value in ("", "not-an-id", "../../knowledge"):
            with self.assertRaises(ValueError):
                store.start(value)
        identifier = str(uuid4())
        store.start(identifier)
        with self.assertRaises(FileExistsError):
            store.start(identifier)
        self.assertEqual(store.snapshot(identifier)["state"], "running")

    def test_finished_entries_expire_without_removing_active_work(self):
        store = PreparationProgressStore(retention_seconds=10, max_entries=2)
        first, second, third = (str(uuid4()) for _ in range(3))
        with patch("web.preparation_progress.monotonic", return_value=1):
            store.start(first)
            store.start(second)
            store.finish(first, "failed")
            with self.assertRaises(RuntimeError):
                store.start(third)
        with patch("web.preparation_progress.monotonic", return_value=12):
            self.assertIsNone(store.snapshot(first))
            self.assertEqual(store.snapshot(second)["state"], "running")
            store.start(third)


class PreparationStagesTests(unittest.IsolatedAsyncioTestCase):
    async def test_assisted_reports_real_work_without_writing_or_changing_input(self):
        with TemporaryDirectory() as temporary:
            source = Path(temporary) / "original.docx"
            original = document_bytes()
            source.write_bytes(original)
            output = source.with_name("reviewed.docx")
            request = ProcessingRequest(source, output, profile_id="demo")
            knowledge = demo_knowledge()
            progress = []
            await service.prepare_assisted_questionnaire(request, knowledge=knowledge,
                client=FakeClient(complete_agent_replies(model_replies())), on_progress=progress.append)
            stages = list(dict.fromkeys(item.stage for item in progress))
            self.assertEqual(stages, ["preparing", "proposing", "correcting", "verifying", "validating", "review", "complete"])
            self.assertEqual(progress[0].activity, "knowledge")
            self.assertTrue(any(item.activity == "document" for item in progress))
            self.assertEqual(source.read_bytes(), original)
            self.assertFalse(output.exists())


class PreparationStatusAPITests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for attribute, value in (("RUN_ROOT", self.root), ("_sessions", {}),
                                 ("_preparation_progress", PreparationProgressStore())):
            replacement = patch.object(web_app, attribute, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        self.addCleanup(self.clear_sessions)
        self.client = TestClient(web_app.app)
        self.addCleanup(self.client.close)

    def clear_sessions(self):
        for session in web_app._sessions.values():
            session.directory.cleanup()

    def upload(self, identifier):
        return self.client.post("/api/reviews", headers={"X-Limbua-Preparation-ID": identifier},
            files={"file": ("fictional.docx", document_bytes())},
            data={"options": json.dumps({})})

    def test_live_poll_is_independent_and_duration_stays_with_the_review(self):
        identifier = str(uuid4())
        started, release = Event(), Event()

        async def prepare(request, *, api_key, on_progress):
            on_progress(PreparationProgress("interpreting", "interpretation"))
            started.set()
            await asyncio.to_thread(release.wait, 3)
            return await service.prepare_assisted_questionnaire(request, client=FakeClient(complete_agent_replies(model_replies())),
                                                                on_progress=on_progress)

        with patch.object(web_app, "prepare_assisted_with_model", prepare), ThreadPoolExecutor() as pool:
            pending = pool.submit(self.upload, identifier)
            try:
                self.assertTrue(started.wait(2))
                response = self.client.get(f"/api/preparations/{identifier}")
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers["cache-control"], "no-store")
                snapshot = response.json()
                self.assertEqual(snapshot["stage"], "interpreting")
                self.assertEqual(snapshot["activity"], "interpretation")
                self.assertEqual(set(snapshot), {"stage", "activity", "state", "elapsed_seconds"})
                self.assertNotIn("knowledge_ids", response.text)
            finally:
                release.set()
            uploaded = pending.result(timeout=5)
        self.assertEqual(uploaded.status_code, 201, uploaded.text)
        review = uploaded.json()
        self.assertGreater(review["preparation_seconds"], 0)
        self.assertEqual(self.client.get(f"/api/reviews/{review['review_id']}").json()["preparation_seconds"],
                         review["preparation_seconds"])
        self.assertEqual(self.client.get(f"/api/preparations/{identifier}").json()["state"], "complete")
        self.assertFalse(web_app._sessions[review["review_id"]].output_path.exists())

    def test_errors_and_cancellation_are_reported_without_private_exception_text(self):
        for status, state in ((503, "failed"), (499, "canceled")):
            identifier = str(uuid4())
            async def fail(*args, **kwargs):
                raise HTTPException(status, "Preparation stopped.")
            with patch.object(web_app, "_prepare_connected_assisted", fail):
                self.assertEqual(self.upload(identifier).status_code, status)
            snapshot = self.client.get(f"/api/preparations/{identifier}")
            self.assertEqual(snapshot.json()["state"], state)
            self.assertNotIn("Preparation stopped", snapshot.text)
        self.assertFalse(web_app._sessions)
        self.assertFalse(list(self.root.iterdir()))

    def test_model_transport_failure_finishes_polling_as_failed(self):
        identifier = str(uuid4())
        transport = FakeClient(complete_agent_replies([RuntimeError("PRIVATE connection detail")]))

        async def prepare(request, *, api_key, on_progress):
            return await service.prepare_assisted_questionnaire(request, client=transport,
                                                                on_progress=on_progress)

        with patch.object(web_app, "prepare_assisted_with_model", prepare):
            uploaded = self.upload(identifier)
        self.assertEqual(uploaded.status_code, 503, uploaded.text)
        snapshot = self.client.get(f"/api/preparations/{identifier}")
        self.assertEqual(snapshot.json()["state"], "failed")
        self.assertNotIn("PRIVATE connection detail", uploaded.text + snapshot.text)
        self.assertFalse(web_app._sessions)
        self.assertFalse(list(self.root.iterdir()))
        self.assertEqual(len(transport.calls), 1)

    def test_invalid_reused_and_missing_status_ids_are_explicit(self):
        self.assertTrue(self.client.get("/api/health").json()["preparation_progress"])
        self.assertEqual(self.upload("invalid").status_code, 422)
        identifier = str(uuid4())
        web_app._preparation_progress.start(identifier)
        self.assertEqual(self.upload(identifier).status_code, 409)
        self.assertEqual(self.client.get(f"/api/preparations/{uuid4()}").status_code, 404)
        self.assertFalse(list(self.root.iterdir()))
