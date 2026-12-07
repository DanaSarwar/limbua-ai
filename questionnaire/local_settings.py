"""Local settings from the Git-ignored ``.env`` file (developer decision 2026-12-01).

The code names no model server and no company. Each installation writes its own
``.env`` (see ``.env.example``): the model endpoint, the model, and optionally
the data root of another company (``LIMBUA_DATA_ROOT``). A value already set in
the environment, for example in the terminal, wins over the file.

Only plain ``NAME=value`` lines are read; nothing in the file is executed.
"""

import os
import re
from pathlib import Path

from knowledge.locations import PROJECT_ROOT

SETTINGS_FILE = PROJECT_ROOT / ".env"
_LINE = re.compile(r"\s*(?:export\s+)?([A-Z][A-Z0-9_]*)\s*=\s*(.*?)\s*")

# What the file named, kept so the browser can offer "the configured server" by name.
loaded: dict[str, str] = {}


def read_settings(path: Path | None = None) -> dict[str, str]:
    """NAME=value pairs of the file; comments, blank and malformed lines are skipped."""
    path = path or SETTINGS_FILE          # looked up on each call, so tests can point it elsewhere
    if not path.is_file():
        return {}
    settings = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        match = _LINE.fullmatch(line)
        if match is None:
            continue
        name, value = match.groups()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]          # NAME="value" and NAME='value' mean value
        settings[name] = value
    return settings


MODEL_PREFIX = "LIMBUA_MODEL"


def load_local_settings(path: Path | None = None, environment=None) -> dict[str, str]:
    """Copy the file's settings into the environment without replacing values already set there.

    The model settings belong together: when the environment already names another
    server (for example one chosen in the terminal), none of the file's model
    settings are added, so one server never gets another server's model or key rule.
    """
    environment = os.environ if environment is None else environment
    settings = read_settings(path)
    loaded.clear()
    loaded.update(settings)
    chosen = environment.get(f"{MODEL_PREFIX}_BASE_URL", "").strip().rstrip("/")
    other_server = bool(chosen) and chosen != settings.get(f"{MODEL_PREFIX}_BASE_URL", "").strip().rstrip("/")
    for name, value in settings.items():
        if other_server and name.startswith(MODEL_PREFIX):
            continue
        environment.setdefault(name, value)
    return settings
