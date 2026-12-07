"""One model connection, configured on the server; the browser never chooses one or sends a key (offline).

2026-12-06: the code names no model provider. The endpoint, the model and the
name of the key's variable come from ``.env``; the key itself only from the
server's environment (the terminal or the start prompt).
"""

from datetime import date
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx
from openai import AsyncOpenAI

from models.processing import ProcessingRequest
from questionnaire import service
from questionnaire.document_images import DocumentImages
from questionnaire.model_client import create_model_client, model_settings
from tests.test_assisted_upload import document_bytes, model_replies
from tests.agent_fixtures import complete_agent_replies
from tests.test_discovery import demo_knowledge, FakeClient
import web.app as web_app
from tests import FIXTURE_KEY_ENV, FIXTURE_KEYED_SERVER, FIXTURE_MODEL, FIXTURE_SERVER

# Headers an older browser tab may still send; the server must ignore them.
OLD_SELECTION_HEADERS = {"X-Limbua-Model-Connection": "another-server", "X-Limbua-Model-Key": "browser-fixture-key"}


class SingleConnectionTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        for target, value in (("RUN_ROOT", self.root), ("_sessions", {})):
            replacement = patch.object(web_app, target, value)
            replacement.start()
            self.addCleanup(replacement.stop)
        environment = patch.dict(os.environ, dict(FIXTURE_SERVER), clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.client = TestClient(web_app.app)
        self.addCleanup(self.client.close)
        self.addCleanup(self.cleanup_reviews)
        self.used = []

    def cleanup_reviews(self):
        for session in web_app._sessions.values():
            session.directory.cleanup()

    async def prepare(self, request, *, api_key, model_configuration=None, on_progress=None):
        self.used.append((model_configuration, api_key))
        return await service.prepare_assisted_questionnaire(request, client=FakeClient(complete_agent_replies(model_replies())),
            model_configuration=model_configuration, on_progress=on_progress)

    def upload(self, headers=None):
        return self.client.post('/api/reviews', headers=headers or {},
            files={"file": ("fictional.docx", document_bytes())}, data={"options": "{}"})

    def test_health_reports_one_connection_and_no_choice(self):
        with patch.object(web_app, 'create_model_client') as create:
            health = self.client.get('/api/health').json()
        self.assertEqual(health['model_name'], FIXTURE_MODEL)
        for removed in ('model_connection_selection', 'model_connections', 'model_connection_id'):
            self.assertNotIn(removed, health)
        create.assert_not_called()

    def test_browser_selection_and_key_headers_are_ignored(self):
        with patch.object(web_app, 'prepare_assisted_with_model', self.prepare):
            response = self.upload(OLD_SELECTION_HEADERS)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual(self.used, [(None, '')])      # the configured keyless server, no browser key
        self.assertNotIn('browser-fixture-key', response.text)

    def test_a_keyed_server_without_its_key_refuses_before_any_work(self):
        with patch.dict(os.environ, dict(FIXTURE_KEYED_SERVER), clear=True), \
             patch.object(web_app, 'prepare_assisted_with_model', self.prepare):
            response = self.upload(OLD_SELECTION_HEADERS)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.headers['X-Limbua-Preparation-Error'], 'aiKeyMissing')
        self.assertNotIn('browser-fixture-key', response.text)
        self.assertFalse(self.used)
        self.assertFalse(web_app._sessions)

    def test_a_keyed_server_uses_only_the_key_from_its_environment(self):
        with patch.dict(os.environ, {**FIXTURE_KEYED_SERVER, FIXTURE_KEY_ENV: 'server-fixture-key'}, clear=True), \
             patch.object(web_app, 'prepare_assisted_with_model', self.prepare):
            response = self.upload(OLD_SELECTION_HEADERS)
        self.assertEqual(response.status_code, 201, response.text)
        self.assertEqual([key for _, key in self.used], ['server-fixture-key'])
        self.assertNotIn('server-fixture-key', response.text)

    def test_browsers_cannot_send_the_old_selection_headers(self):
        headers = {'Origin': 'http://127.0.0.1:5173', 'Access-Control-Request-Method': 'POST',
                   'Access-Control-Request-Headers': 'X-Limbua-Model-Connection, X-Limbua-Model-Key'}
        self.assertEqual(self.client.options('/api/reviews', headers=headers).status_code, 400)
        headers['Access-Control-Request-Headers'] = 'Content-Type, X-Limbua-Preparation-ID'
        self.assertEqual(self.client.options('/api/reviews', headers=headers).status_code, 200)


class ConfiguredConnectionServiceTests(IsolatedAsyncioTestCase):
    async def test_owned_client_and_all_three_requests_use_the_configured_settings(self):
        class Client(FakeClient):
            async def __aenter__(self): return self
            async def __aexit__(self, *args): self.closed = True

        async def images(*args, **kwargs): return DocumentImages()

        with TemporaryDirectory() as directory:
            source = Path(directory) / 'input.docx'
            source.write_bytes(document_bytes())
            settings = model_settings(FIXTURE_KEYED_SERVER)
            client = Client(complete_agent_replies(model_replies()))
            with patch('questionnaire.discovery.create_discovery_client', return_value=client) as create, \
                 patch('questionnaire.document_images.render_document_images', images):
                await service.prepare_assisted_with_model(
                    ProcessingRequest(source, source.with_name('output.docx'), profile_id='demo', as_of=date(2026, 10, 14)),
                    api_key='server-fixture-key', knowledge=demo_knowledge(), model_configuration=settings)
            create.assert_called_once_with('server-fixture-key', settings)
            self.assertTrue(client.closed)
            self.assertEqual(len(client.calls), 3)
            self.assertEqual(client.calls[0]['model'], 'fixture-keyed-model')
            self.assertNotIn('server-fixture-key', json.dumps(client.calls[0]['messages']))

    async def test_the_sdk_sends_an_authorization_header_only_to_a_keyed_server(self):
        for environment in (FIXTURE_KEYED_SERVER, FIXTURE_SERVER):
            settings = model_settings(environment)
            captured = []
            def handle(request):
                captured.append(request)
                return httpx.Response(200, json={'id': 'fixture', 'object': 'chat.completion', 'created': 0,
                    'model': settings.model,
                    'choices': [{'index': 0, 'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': '{}'}}]})
            transport = httpx.AsyncClient(transport=httpx.MockTransport(handle))
            with patch('openai.AsyncOpenAI', side_effect=lambda **options: AsyncOpenAI(**options, http_client=transport)):
                async with create_model_client('server-fixture-key', settings) as client:
                    await client.chat.completions.create(**settings.request_options(),
                        messages=[{'role': 'user', 'content': 'Fictional probe'}])
            self.assertEqual(len(captured), 1)
            self.assertEqual(str(captured[0].url), settings.base_url + '/chat/completions')
            self.assertNotIn('server-fixture-key', captured[0].content.decode())
            if settings.requires_api_key:
                self.assertEqual(captured[0].headers['authorization'], 'Bearer server-fixture-key')
            else:
                self.assertNotIn('authorization', captured[0].headers)
