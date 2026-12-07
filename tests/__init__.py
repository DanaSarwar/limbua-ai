"""Automated tests for Limbua.

The code names no model server (2026-12-01): each installation sets one in
``.env``. Tests never read that file. They use ``fixture_settings.env`` instead,
a local address that is never contacted (requests are mocked), so the results
are the same on every machine.
"""

from pathlib import Path

from questionnaire import local_settings as _local_settings

_local_settings.SETTINGS_FILE = Path(__file__).with_name("fixture_settings.env")
FIXTURE_SERVER = _local_settings.load_local_settings()
FIXTURE_BASE_URL = FIXTURE_SERVER["LIMBUA_MODEL_BASE_URL"]
FIXTURE_MODEL = FIXTURE_SERVER["LIMBUA_MODEL"]

# A server that needs a key, for tests of key handling. The key lives in the
# variable that LIMBUA_MODEL_API_KEY_ENV names; the address is never contacted.
FIXTURE_KEYED_BASE_URL = "https://keyed-model.example.invalid/v1"
FIXTURE_KEY_ENV = "FIXTURE_MODEL_KEY"
FIXTURE_KEYED_SERVER = {"LIMBUA_MODEL_BASE_URL": FIXTURE_KEYED_BASE_URL, "LIMBUA_MODEL": "fixture-keyed-model",
                        "LIMBUA_MODEL_AUTH": "api-key", "LIMBUA_MODEL_API_KEY_ENV": FIXTURE_KEY_ENV}
