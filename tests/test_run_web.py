"""The local launcher prompts only when the selected endpoint requires a key."""

import asyncio
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import webbrowser
from unittest import TestCase
from unittest.mock import patch

import web.launcher as run_web
import uvicorn
from tests import FIXTURE_KEY_ENV, FIXTURE_KEYED_SERVER, FIXTURE_SERVER


class RunWebTests(TestCase):
    def test_there_is_no_connection_choice(self):
        # 2026-12-06: one connection, from .env; the code names no provider to switch to.
        with patch.dict(os.environ, dict(FIXTURE_SERVER), clear=True), \
                patch.object(run_web.BrowserOpeningServer, "run") as server, \
                patch("sys.stderr"), self.assertRaises(SystemExit):
            run_web.main(["--connection", "server"])
        server.assert_not_called()

    def test_root_launcher_keeps_missing_key_guard_from_another_working_directory(self):
        launcher = Path(__file__).resolve().parents[1] / "run_web.py"
        environment = os.environ.copy()
        for name in tuple(environment):
            if name.startswith("LIMBUA_MODEL"):
                environment.pop(name)
        environment.update(FIXTURE_KEYED_SERVER)
        environment.pop(FIXTURE_KEY_ENV, None)
        with TemporaryDirectory() as directory:
            result = subprocess.run([sys.executable, str(launcher)], cwd=directory,
                                    env=environment, stdin=subprocess.DEVNULL,
                                    capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 1)
        self.assertIn(f"{FIXTURE_KEY_ENV} is missing", result.stderr)
        self.assertNotIn("Limbua AI will open", result.stdout)

    def test_prompts_once_when_key_is_missing(self):
        with patch.dict(os.environ, dict(FIXTURE_KEYED_SERVER), clear=True), \
                patch("web.launcher.sys.stdin.isatty", return_value=True), \
                patch("web.launcher.getpass", return_value="  private-test-key  ") as prompt, \
                patch.object(run_web.BrowserOpeningServer, "run") as server:
            run_web.main()
            self.assertEqual(os.environ[FIXTURE_KEY_ENV], "private-test-key")
        prompt.assert_called_once()
        server.assert_called_once_with()

    def test_uses_existing_environment_key_without_prompting(self):
        with patch.dict(os.environ, {**FIXTURE_KEYED_SERVER, FIXTURE_KEY_ENV: "existing"}, clear=True), \
                patch("web.launcher.getpass") as prompt, \
                patch.object(run_web.BrowserOpeningServer, "run") as server:
            run_web.main()
        prompt.assert_not_called()
        server.assert_called_once()

    def test_selected_endpoint_prompts_for_its_own_key(self):
        environment = {"LIMBUA_MODEL": "fixture-qwen", "LIMBUA_MODEL_BASE_URL": "https://example.invalid/v1",
                       "LIMBUA_MODEL_API_KEY_ENV": "FIXTURE_QWEN_KEY", "MODEL_API_KEY": "different-endpoint-key"}
        with patch.dict(os.environ, environment, clear=True), \
                patch("web.launcher.sys.stdin.isatty", return_value=True), \
                patch("web.launcher.getpass", return_value="chosen-key") as prompt, \
                patch.object(run_web.BrowserOpeningServer, "run"):
            run_web.main()
            self.assertEqual(os.environ["FIXTURE_QWEN_KEY"], "chosen-key")
            self.assertEqual(os.environ["MODEL_API_KEY"], "different-endpoint-key")
        self.assertIn("FIXTURE_QWEN_KEY", prompt.call_args.args[0])

    def test_tailscale_server_without_api_key_does_not_prompt_for_one(self):
        environment = {"LIMBUA_MODEL": "fixture-qwen", "LIMBUA_MODEL_BASE_URL": "http://100.70.0.2:8001/v1",
                       "LIMBUA_MODEL_AUTH": "none"}
        with patch.dict(os.environ, environment, clear=True), patch("web.launcher.getpass") as prompt, \
                patch.object(run_web.BrowserOpeningServer, "run") as server:
            run_web.main()
        prompt.assert_not_called()
        server.assert_called_once()

    def test_keyless_server_starts_without_prompting_or_using_an_unrelated_key(self):
        with patch.dict(os.environ, {**FIXTURE_SERVER, "MODEL_API_KEY": "unrelated-key"}, clear=True), \
                patch("web.launcher.getpass") as prompt, \
                patch.object(run_web.BrowserOpeningServer, "run") as server:
            run_web.main()
        prompt.assert_not_called()
        server.assert_called_once()

    def test_empty_key_starts_the_app_without_a_model(self):
        with patch.dict(os.environ, dict(FIXTURE_KEYED_SERVER), clear=True), \
                patch("web.launcher.sys.stdin.isatty", return_value=True), \
                patch("web.launcher.getpass", return_value="  ") as prompt, \
                patch.object(run_web.BrowserOpeningServer, "run") as server:
            run_web.main()
            self.assertNotIn(FIXTURE_KEY_ENV, os.environ)      # no empty key is stored
        prompt.assert_called_once()
        server.assert_called_once()

    def test_noninteractive_missing_key_exits_before_start(self):
        with patch.dict(os.environ, dict(FIXTURE_KEYED_SERVER), clear=True), \
                patch("web.launcher.sys.stdin.isatty", return_value=False), \
                patch.object(run_web.BrowserOpeningServer, "run") as server:
            with self.assertRaises(SystemExit):
                run_web.main()
        server.assert_not_called()

    def test_developer_reload_keeps_existing_key_and_uses_importable_app(self):
        with patch.dict(os.environ, {**FIXTURE_KEYED_SERVER, FIXTURE_KEY_ENV: "existing"}, clear=True), \
                patch("web.launcher.getpass") as prompt, \
                patch("web.launcher.uvicorn.run") as reload_server, \
                patch.object(run_web.BrowserOpeningServer, "run") as ordinary_server:
            run_web.main(["--reload"])
            self.assertEqual(os.environ[FIXTURE_KEY_ENV], "existing")
        prompt.assert_not_called()
        ordinary_server.assert_not_called()
        self.assertEqual(reload_server.call_args.args, ("web.app:app",))
        self.assertTrue(reload_server.call_args.kwargs["reload"])
        self.assertEqual(reload_server.call_args.kwargs["host"], "127.0.0.1")

    def test_browser_opens_only_after_successful_startup(self):
        async def successful_startup(server, sockets=None):
            server.started = True

        async def failed_startup(server, sockets=None):
            server.started = False

        config = uvicorn.Config("web.app:app", host="127.0.0.1", port=8000)
        with patch.object(uvicorn.Server, "startup", successful_startup), \
                patch("web.launcher.webbrowser.open_new_tab") as open_tab:
            asyncio.run(run_web.BrowserOpeningServer(config).startup())
        open_tab.assert_called_once_with(run_web.LOCAL_URL)

        with patch.object(uvicorn.Server, "startup", failed_startup), \
                patch("web.launcher.webbrowser.open_new_tab") as open_tab:
            asyncio.run(run_web.BrowserOpeningServer(config).startup())
        open_tab.assert_not_called()

    def test_missing_browser_does_not_stop_server_startup(self):
        async def successful_startup(server, sockets=None):
            server.started = True

        config = uvicorn.Config("web.app:app", host="127.0.0.1", port=8000)
        with patch.object(uvicorn.Server, "startup", successful_startup), \
                patch("web.launcher.webbrowser.open_new_tab", side_effect=webbrowser.Error("No browser")):
            server = run_web.BrowserOpeningServer(config)
            asyncio.run(server.startup())
        self.assertTrue(server.started)
