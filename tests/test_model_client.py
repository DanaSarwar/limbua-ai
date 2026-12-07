"""Offline connection/catalogue checks; these do not establish model accuracy."""

import json
import os
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, Mock, patch

from fastapi.testclient import TestClient
import httpx
from openai import APIStatusError, AsyncOpenAI

from questionnaire.model_client import create_model_client, model_api_key, model_settings
import web.app as web_app
from tests import FIXTURE_BASE_URL, FIXTURE_KEYED_BASE_URL, FIXTURE_KEYED_SERVER, FIXTURE_MODEL, FIXTURE_SERVER


class ModelConnectionTests(TestCase):
    def test_no_server_is_built_in_and_the_configured_one_is_used(self):
        # 2026-12-01: the server address lives in .env, never in the code.
        with self.assertRaisesRegex(ValueError, "No model server is configured"):
            model_settings({})
        settings = model_settings(FIXTURE_SERVER)
        self.assertEqual(settings.model, FIXTURE_MODEL)
        self.assertEqual(settings.base_url, FIXTURE_BASE_URL)
        self.assertFalse(settings.requires_api_key)
        self.assertEqual(settings.context_tokens, 262144)
        without_window = {name: value for name, value in FIXTURE_SERVER.items() if name != "LIMBUA_MODEL_CONTEXT_TOKENS"}
        self.assertEqual(model_settings(without_window).context_tokens, 128000)   # unknown window: the cautious default
        with self.assertRaisesRegex(ValueError, "LIMBUA_MODEL must contain"):
            model_settings({"LIMBUA_MODEL_BASE_URL": FIXTURE_BASE_URL, "LIMBUA_MODEL_AUTH": "none"})
        self.assertEqual(settings.request_options()["extra_body"], {"chat_template_kwargs": {"enable_thinking": False}})

    def test_no_provider_is_built_in(self):
        # 2026-12-06: the code names no model provider; an endpoint alone brings no
        # default model, key or request style.
        with self.assertRaisesRegex(ValueError, "LIMBUA_MODEL must contain"):
            model_settings({"LIMBUA_MODEL_BASE_URL": FIXTURE_KEYED_BASE_URL + "/",
                            "LIMBUA_MODEL_API_KEY_ENV": "FIXTURE_MODEL_KEY"})
        settings = model_settings(FIXTURE_KEYED_SERVER)
        self.assertEqual(settings.base_url, FIXTURE_KEYED_BASE_URL)
        self.assertEqual(settings.request_style, "compatible")
        self.assertTrue(settings.requires_api_key)
        self.assertEqual(settings.request_options(), {"model": "fixture-keyed-model"})

    def test_another_exact_model_id_does_not_inherit_mistral_parameters(self):
        settings = model_settings({"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": FIXTURE_BASE_URL, "LIMBUA_MODEL_AUTH": "none",
                                   "LIMBUA_MODEL": "fictional-qwen-deployment"})
        self.assertEqual(settings.request_style, "compatible")
        self.assertEqual(set(settings.request_options()), {"model", "extra_headers"})
        self.assertEqual(settings.base_url, FIXTURE_BASE_URL)

    def test_thinking_styles_are_explicit_and_do_not_mutate_settings(self):
        for style, expected in (
                ("compatible", {}), ("mistral", {"reasoning_effort": "none"}),
                ("qwen", {"extra_body": {"enable_thinking": False}}),
                ("qwen-vllm", {"extra_body": {"chat_template_kwargs": {"enable_thinking": False}}})):
            with self.subTest(style=style):
                settings = model_settings({**FIXTURE_KEYED_SERVER, "LIMBUA_MODEL": "fixture-model",
                                           "LIMBUA_MODEL_REQUEST_STYLE": style})
                self.assertEqual(settings.request_options(), {"model": "fixture-model", **expected})
                options = settings.request_options()
                options.clear()
                self.assertEqual(settings.request_options(), {"model": "fixture-model", **expected})

    def test_custom_endpoint_requires_deliberate_credential_selection(self):
        environment = {"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": "https://model.example.invalid/v1"}
        with self.assertRaisesRegex(ValueError, "name of the variable that holds this endpoint's key"):
            model_settings(environment)
        settings = model_settings({**environment, "LIMBUA_MODEL_API_KEY_ENV": "FIXTURE_MODEL_KEY"})
        with patch.dict(os.environ, {**FIXTURE_SERVER, "MODEL_API_KEY": "original-secret", "FIXTURE_MODEL_KEY": "chosen-secret"}, clear=True):
            self.assertEqual(model_api_key(settings), "chosen-secret")
        self.assertNotIn("chosen-secret", repr(settings))

    def test_local_endpoint_is_supported_and_remote_plain_http_is_rejected(self):
        for url in ("http://localhost:8001/v1/", "http://127.0.0.1:8001/v1", "http://[::1]:8001/v1"):
            settings = model_settings({"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": url, "LIMBUA_MODEL_API_KEY_ENV": "LOCAL_MODEL_KEY"})
            self.assertEqual(settings.base_url, url.rstrip("/"))
        with self.assertRaises(ValueError):
            model_settings({"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": "http://remote.example.invalid/v1", "LIMBUA_MODEL_API_KEY_ENV": "REMOTE_KEY"})

    def test_invalid_settings_are_rejected_without_echoing_secret_values(self):
        for environment in (
                {"LIMBUA_MODEL": ""}, {"LIMBUA_MODEL": "private-value\nsecond-line"},
                {"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": "https://user:private-value@example.invalid/v1"},
                {"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": "https://example.invalid/v1?key=private-value"},
                {"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": "https://example.invalid:bad-port/v1"},
                {"LIMBUA_MODEL_AUTH": "private-value"},
                {**FIXTURE_KEYED_SERVER, "LIMBUA_MODEL_AUTH": "private-value"},
                {"LIMBUA_MODEL_API_KEY_ENV": "private-value"}, {"LIMBUA_MODEL_REQUEST_STYLE": "private-value"}):
            with self.subTest(environment=list(environment)):
                with self.assertRaises(ValueError) as error:
                    model_settings(environment)
                self.assertNotIn("private-value", str(error.exception))

    def test_client_factory_uses_the_configured_host_without_automatic_retries(self):
        settings = model_settings({"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": "https://model.example.invalid/v1", "LIMBUA_MODEL_API_KEY_ENV": "FIXTURE_KEY"})
        with patch("openai.AsyncOpenAI") as create:
            self.assertIs(create_model_client(" fixture-key ", settings), create.return_value)
            create.assert_called_once_with(api_key="fixture-key", base_url=settings.base_url, max_retries=0, timeout=90)
        with self.assertRaises(ValueError), patch("openai.AsyncOpenAI") as create:
            create_model_client(" ", settings)
        create.assert_not_called()

    def test_tailscale_http_addresses_are_supported_without_allowing_arbitrary_http(self):
        for address in ("100.70.0.2", "[fd7a:115c:a1e0::1234]", "fixture-machine.fixture-tailnet.ts.net"):
            with self.subTest(address=address):
                settings = model_settings({"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": f"http://{address}:8001/v1", "LIMBUA_MODEL_AUTH": "none"})
                self.assertFalse(settings.requires_api_key)
                self.assertEqual(model_api_key(settings), "")
        for address in ("100.128.0.1", "fixture.ts.net.example.invalid"):
            with self.assertRaises(ValueError):
                model_settings({"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": f"http://{address}/v1", "LIMBUA_MODEL_AUTH": "none"})


class ModelNoKeyTests(IsolatedAsyncioTestCase):
    async def test_default_completion_uses_qwen_without_reading_another_endpoints_key(self):
        requests = []

        def handle(request):
            requests.append(request)
            return httpx.Response(200, json={"id": "fixture", "object": "chat.completion",
                "created": 0, "model": FIXTURE_MODEL, "choices": [{"index": 0, "finish_reason": "stop",
                    "message": {"role": "assistant", "content": "{}"}}]})

        transport = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        with patch.dict(os.environ, {**FIXTURE_SERVER, "MODEL_API_KEY": "unrelated-secret"}, clear=True), \
                patch("openai.AsyncOpenAI", side_effect=lambda **options: AsyncOpenAI(**options, http_client=transport)):
            settings = model_settings()
            async with create_model_client(model_api_key(settings), settings) as client:
                await client.chat.completions.create(**settings.request_options(),
                    messages=[{"role": "user", "content": "Synthetic test"}])
        self.assertEqual(len(requests), 1)
        self.assertEqual(str(requests[0].url), FIXTURE_BASE_URL + "/chat/completions")
        self.assertNotIn("authorization", requests[0].headers)
        self.assertNotIn("unrelated-secret", str(requests[0].headers))
        payload = json.loads(requests[0].content)
        self.assertEqual(payload["model"], FIXTURE_MODEL)
        self.assertEqual(payload["chat_template_kwargs"], {"enable_thinking": False})
        self.assertNotIn("reasoning_effort", payload)
        self.assertTrue(transport.is_closed)

    async def test_sdk_omits_authentication_when_server_explicitly_needs_no_key(self):
        requests = []
        def handle(request):
            requests.append(request)
            return httpx.Response(200, json={"object": "list", "data": [{"id": "fixture-model", "object": "model"}]})
        transport = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        settings = model_settings({"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": "http://100.70.0.2:8001/v1", "LIMBUA_MODEL_AUTH": "none"})
        with patch.dict(os.environ, {**FIXTURE_SERVER, "MODEL_API_KEY": "unrelated-secret"}, clear=True), \
                patch("openai.AsyncOpenAI", side_effect=lambda **options: AsyncOpenAI(**options, http_client=transport)):
            async with create_model_client(model_api_key(settings), settings) as client:
                result = await client.models.list(extra_headers=settings.request_headers())
        self.assertEqual(result.data[0].id, "fixture-model")
        self.assertNotIn("authorization", requests[0].headers)
        self.assertNotIn("unrelated-secret", str(requests[0].headers))
        self.assertTrue(transport.is_closed)


class ModelCatalogueTests(TestCase):
    def setUp(self):
        self.client = TestClient(web_app.app)
        self.environment = patch.dict(os.environ, {**FIXTURE_KEYED_SERVER, "FIXTURE_MODEL_KEY": "fixture-secret"}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_catalogue_sends_no_completion_request_and_closes_its_client(self):
        models = SimpleNamespace(data=[SimpleNamespace(id=value) for value in ("fixture-qwen", "fixture-mistral", "fixture-qwen")])
        connection = Mock()
        connection.models.list = AsyncMock(return_value=models)
        connection.__aenter__ = AsyncMock(return_value=connection)
        connection.__aexit__ = AsyncMock(return_value=False)
        connection.with_options.return_value = connection
        with patch.object(web_app, "create_model_client", return_value=connection):
            response = self.client.get("/api/models")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["models"], ["fixture-mistral", "fixture-qwen"])
        self.assertEqual(response.headers["cache-control"], "no-store")
        connection.models.list.assert_awaited_once_with(extra_headers={})
        connection.chat.completions.create.assert_not_called()
        connection.__aexit__.assert_awaited_once()
        self.assertNotIn("fixture-secret", response.text)

    def test_missing_credentials_do_not_open_a_client(self):
        with patch.dict(os.environ, {"FIXTURE_MODEL_KEY": ""}), patch.object(web_app, "create_model_client") as create:
            response = self.client.get("/api/models")
        self.assertEqual(response.status_code, 503)
        create.assert_not_called()

    def test_catalogue_provider_error_does_not_expose_its_body_or_secret(self):
        connection = Mock()
        connection.models.list = AsyncMock(side_effect=APIStatusError("fixture-secret", response=httpx.Response(
            401, request=httpx.Request("GET", "https://example.invalid/models")), body={"credential": "fixture-secret"}))
        connection.__aenter__ = AsyncMock(return_value=connection)
        connection.__aexit__ = AsyncMock(return_value=False)
        connection.with_options.return_value = connection
        with patch.object(web_app, "create_model_client", return_value=connection):
            response = self.client.get("/api/models")
        self.assertEqual(response.status_code, 503)
        self.assertIn("status 401", response.text)
        self.assertNotIn("fixture-secret", response.text)
        connection.__aexit__.assert_awaited_once()

    def test_health_reports_the_selected_model_and_selected_key_presence(self):
        with patch.dict(os.environ, {"LIMBUA_MODEL_BASE_URL": "https://model.example.invalid/v1", "LIMBUA_MODEL_AUTH": "api-key",
                                     "LIMBUA_MODEL": "fixture-qwen", "LIMBUA_MODEL_API_KEY_ENV": "QWEN_FIXTURE_KEY", "QWEN_FIXTURE_KEY": "chosen-secret"}):
            response = self.client.get("/api/health")
        self.assertEqual(response.json()["model_name"], "fixture-qwen")
        self.assertTrue(response.json()["model_key_configured"])
        self.assertNotIn("chosen-secret", response.text)
        with patch.dict(os.environ, {"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": "https://example.invalid/v1?secret=private-value"}):
            response = self.client.get("/api/health")
        self.assertFalse(response.json()["model_key_configured"])
        self.assertTrue(response.json()["model_configuration_error"])
        self.assertNotIn("private-value", response.text)

    def test_no_key_server_health_distinguishes_missing_from_not_required(self):
        with patch.dict(os.environ, {"LIMBUA_MODEL": FIXTURE_MODEL, "LIMBUA_MODEL_BASE_URL": "http://100.70.0.2:8001/v1", "LIMBUA_MODEL_AUTH": "none"}):
            response = self.client.get("/api/health")
        self.assertFalse(response.json()["model_key_required"])
        self.assertFalse(response.json()["model_key_configured"])
        self.assertIsNone(response.json()["model_configuration_error"])

    def test_default_health_ignores_an_unrelated_key(self):
        with patch.dict(os.environ, {**FIXTURE_SERVER, "MODEL_API_KEY": "unrelated-secret"}, clear=True):
            response = self.client.get("/api/health")
        self.assertEqual(response.json()["model_name"], FIXTURE_MODEL)
        self.assertEqual(response.json()["model_endpoint"], FIXTURE_BASE_URL)
        self.assertEqual(response.json()["model_request_style"], "qwen-vllm")
        self.assertFalse(response.json()["model_key_required"])
        self.assertFalse(response.json()["model_key_configured"])
        self.assertNotIn("unrelated-secret", response.text)
