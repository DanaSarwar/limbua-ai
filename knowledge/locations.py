"""Where the company data lives (developer decision 2026-12-01, for the open-source demo).

The code names no company. A company's data sits under one *data root* with the
project's own layout:

    data/knowledge.json   the only answer source
    data/evidence/        evidence files, learned reports
    data/history/         recovery copies of Knowledge (Git-ignored)
    data/learning/        learning suggestions (Git-ignored)
    examples/             questionnaires, blank and filled

The scorecard's answer keys follow the same root (``evaluation/answer_keys.py``);
the application itself never reads them.

The data root is the project folder itself unless ``LIMBUA_DATA_ROOT`` names
another folder with the same layout, for example another company's data. It is
read on every call, so a setting made at start-up applies.
"""

import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_ROOT_SETTING = "LIMBUA_DATA_ROOT"


def data_root(environment=None) -> Path:
    """The folder that holds the company's ``data/`` and ``examples/``."""
    environment = os.environ if environment is None else environment
    configured = environment.get(DATA_ROOT_SETTING, "").strip()
    if not configured:
        return PROJECT_ROOT
    path = Path(configured).expanduser()
    # A relative setting ("demo") means a folder inside the project, wherever the app was started.
    return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()


def knowledge_path(root: Path | None = None) -> Path:
    return (root or data_root()) / "data" / "knowledge.json"
