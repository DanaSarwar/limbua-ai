"""The model server and company data come from .env, never from the code (2026-12-01)."""

from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
import os

from web import launcher as run_web
from questionnaire import local_settings
from questionnaire.model_client import model_settings
from tests import FIXTURE_SERVER


class LocalSettingsTests(TestCase):
    def write(self, folder, text):
        path = Path(folder) / ".env"
        path.write_text(text, encoding="utf-8")
        return path

    def test_plain_lines_are_read_and_nothing_else(self):
        with TemporaryDirectory() as folder:
            path = self.write(folder, '# comment\n\nLIMBUA_MODEL=  "quoted model" \nexport LIMBUA_DATA_ROOT=demo\n'
                                      "not a setting\nlower_case=1\nLIMBUA_MODEL_AUTH='none'\n")
            self.assertEqual(local_settings.read_settings(path),
                             {"LIMBUA_MODEL": "quoted model", "LIMBUA_DATA_ROOT": "demo", "LIMBUA_MODEL_AUTH": "none"})
            self.assertEqual(local_settings.read_settings(Path(folder) / "missing.env"), {})

    def test_the_terminal_wins_and_another_server_gets_none_of_the_files_model_settings(self):
        with TemporaryDirectory() as folder:
            path = self.write(folder, "\n".join(f"{name}={value}" for name, value in FIXTURE_SERVER.items())
                              + "\nLIMBUA_DATA_ROOT=demo\n")
            environment = {"LIMBUA_MODEL": "chosen-in-terminal"}
            local_settings.load_local_settings(path, environment)
            self.assertEqual(environment["LIMBUA_MODEL"], "chosen-in-terminal")
            self.assertEqual(environment["LIMBUA_MODEL_BASE_URL"], FIXTURE_SERVER["LIMBUA_MODEL_BASE_URL"])
            # Another server chosen in the terminal: the file's model, "no key" and style stay out.
            other = "https://other-model.example.invalid/v1"
            environment = {"LIMBUA_MODEL_BASE_URL": other}
            local_settings.load_local_settings(path, environment)
            self.assertEqual(environment, {"LIMBUA_MODEL_BASE_URL": other, "LIMBUA_DATA_ROOT": "demo"})
            with self.assertRaisesRegex(ValueError, "LIMBUA_MODEL must contain"):
                model_settings(environment)        # nothing from the file completes another server
        local_settings.load_local_settings()          # back to the fixture server for the other tests

    def test_the_app_opens_without_a_model(self):
        with TemporaryDirectory() as folder, patch.object(local_settings, "SETTINGS_FILE", Path(folder) / ".env"), \
                patch.dict(os.environ, {}, clear=True), \
                patch.object(run_web.BrowserOpeningServer, "run") as server, patch("builtins.print") as shown:
            run_web.main()
        server.assert_called_once()
        self.assertIn("No model server is configured", shown.call_args_list[0].args[0])
        local_settings.load_local_settings()
