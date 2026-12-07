"""Export the formal JSON Schema from the canonical Pydantic contract."""

from __future__ import annotations

import json
import sys
from pathlib import Path


PROJECT_DIRECTORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_DIRECTORY))

from models.knowledge import KnowledgeBase  # noqa: E402


def main() -> None:
    """Regenerate data/knowledge.schema.json deterministically."""
    schema = KnowledgeBase.model_json_schema(by_alias=True)
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = "knowledge.schema.json"
    schema["title"] = "Limbua AI Questionnaire Knowledge Base"

    output_path = PROJECT_DIRECTORY / "data" / "knowledge.schema.json"
    output_path.write_text(
        json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
