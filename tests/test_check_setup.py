"""The setup check reports each part plainly and never needs a real server in tests."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts.check_setup import FAIL, OFF, OK, WARN, Unreachable, report, run_checks
from web import APP_VERSION
from web.onlyoffice import EditorSettings


SERVER = "http://server"
ROOT = Path(__file__).resolve().parents[1]


def healthy(**changes) -> dict:
    return {"status": "ready", "version": APP_VERSION, "model_name": "fixture-model",
            "model_key_required": False, "model_key_configured": False, "model_configuration_error": None,
            "document_editor": False, **changes}


def fake_reader(answers: dict):
    """Answer known addresses; any other address behaves like a part that is down."""
    def read(url: str, timeout: float) -> str:
        answer = answers.get(url)
        if answer is None or isinstance(answer, Exception):
            raise answer or Unreachable("connection refused")
        return answer if isinstance(answer, str) else json.dumps(answer)
    return read


def working(**health) -> dict:
    return {f"{SERVER}/api/health": healthy(**health),
            f"{SERVER}/api/knowledge": {"entries": [{}, {}], "fact_count": 7, "updated_on": "2026-11-25"},
            f"{SERVER}/api/models": {"models": ["fixture-model", "Other"]}}


def statuses(answers: dict, root: Path) -> dict:
    return {result.part: result.status for result in run_checks(fake_reader(answers), SERVER, root)}


class CheckSetupTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        source = self.root / "frontend" / "src" / "App.tsx"
        source.parent.mkdir(parents=True)
        source.write_text("code")
        built = self.root / "frontend" / "dist" / "index.html"
        built.parent.mkdir(parents=True)
        built.write_text("built")
        os.utime(source, (1000, 1000))

    def test_everything_working_reports_ok_and_the_optional_editor_as_off(self):
        self.assertEqual(statuses(working(), self.root),
                         {"Server": OK, "Knowledge": OK, "AI model": OK, "Document editor": OFF, "Interface": OK})

    def test_a_stopped_server_skips_the_parts_that_need_it_visibly(self):
        result = statuses({}, self.root)
        self.assertEqual(result["Server"], FAIL)
        self.assertEqual({result[part] for part in ("Knowledge", "AI model", "Document editor")}, {OFF})
        self.assertIn("1 part(s) need attention.", report(run_checks(fake_reader({}), SERVER, self.root)))

    def test_a_server_running_older_code_asks_for_a_restart(self):
        results = run_checks(fake_reader(working(version="0.9.8")), SERVER, self.root)
        self.assertEqual(results[0].status, WARN)
        self.assertIn("Restart", results[0].hint)

    def test_an_unreachable_model_server_fails_with_a_network_hint(self):
        answers = working()
        answers[f"{SERVER}/api/models"] = Unreachable("The configured AI endpoint could not supply its model catalogue.")
        result = run_checks(fake_reader(answers), SERVER, self.root)[2]
        self.assertEqual((result.part, result.status), ("AI model", FAIL))
        self.assertIn("network or VPN", result.hint)

    def test_a_missing_key_fails_without_asking_the_model_server(self):
        answers = working(model_key_required=True, model_key_configured=False)
        del answers[f"{SERVER}/api/models"]
        self.assertEqual(statuses(answers, self.root)["AI model"], FAIL)

    def test_a_model_missing_from_the_catalogue_is_a_warning(self):
        answers = working()
        answers[f"{SERVER}/api/models"] = {"models": ["Other"]}
        self.assertEqual(statuses(answers, self.root)["AI model"], WARN)

    def test_the_editor_is_asked_at_its_own_healthcheck_address(self):
        settings = EditorSettings("http://editor", "http://app", "x" * 40)
        answers = working(document_editor=True)
        with patch("scripts.check_setup.load_editor_settings", return_value=settings):
            self.assertEqual(statuses({**answers, "http://editor/healthcheck": "true"}, self.root)["Document editor"], OK)
            self.assertEqual(statuses(answers, self.root)["Document editor"], FAIL)

    def test_a_frontend_change_after_the_build_asks_for_a_new_build(self):
        os.utime(self.root / "frontend" / "src" / "App.tsx", None)
        os.utime(self.root / "frontend" / "dist" / "index.html", (1000, 1000))
        self.assertEqual(statuses(working(), self.root)["Interface"], WARN)

    def test_the_frontend_package_has_the_same_version_as_the_server(self):
        package = json.loads((ROOT / "frontend" / "package.json").read_text())
        self.assertEqual(package["version"], APP_VERSION)
