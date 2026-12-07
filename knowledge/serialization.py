"""Compact storage and stable revisions, including retained History from older contracts."""

import json

from models.knowledge import KnowledgeBase


def knowledge_json_bytes(knowledge: KnowledgeBase) -> bytes:
    """Store one line per fact/source/mapping/assignment/certificate without expanding defaults.

    Omitted model defaults are restored during validation. Arbitrary fact data,
    including false, zero, null and empty containers, is kept verbatim. Revision
    hashes still use the complete canonical_document below, not this layout.
    """
    document = knowledge.model_dump(mode="json", by_alias=True, exclude_defaults=True)
    fields = []
    for name, value in document.items():
        if name in {"facts", "sources", "intents", "employee_assignments", "certifications"} and value:
            records = [
                "    " + json.dumps(identifier, ensure_ascii=False) + ": "
                + json.dumps(record, ensure_ascii=False, separators=(",", ":"))
                for identifier, record in value.items()
            ]
            rendered = "{\n" + ",\n".join(records) + "\n  }"
        else:
            rendered = json.dumps(value, ensure_ascii=False, indent=2).replace("\n", "\n  ")
        fields.append("  " + json.dumps(name, ensure_ascii=False) + ": " + rendered)
    return ("{\n" + ",\n".join(fields) + "\n}\n").encode("utf-8")


def canonical_document(knowledge: KnowledgeBase) -> dict:
    document = knowledge.model_dump(mode="json", by_alias=True)
    if tuple(map(int, knowledge.schema_version.split("."))) < (1, 5, 0):
        document.pop("employee_assignments", None)
        document["catalog"].pop("employee_roles", None)
        for source in document["sources"].values():
            source.pop("employee_confirmation", None)
        for intent in document["intents"].values():
            intent["selector"].pop("employee_role", None)
    if tuple(map(int, knowledge.schema_version.split("."))) < (2, 2, 0):
        # The default profile arrived with 2.2.0; older revisions must hash exactly as they did.
        document["metadata"].pop("default_profile", None)
    if tuple(map(int, knowledge.schema_version.split("."))) < (2, 1, 0):
        # "Last used" arrived with 2.1.0; older revisions must hash exactly as they did.
        for assignment in document.get("employee_assignments", {}).values():
            assignment.pop("last_used_on", None)
    if tuple(map(int, knowledge.schema_version.split("."))) < (2, 0, 0):
        # Certifications arrived with 2.0.0; older revisions must hash exactly as they did.
        document.pop("certifications", None)
    if tuple(map(int, knowledge.schema_version.split("."))) < (1, 6, 0):
        # Topic sections arrived with 1.6.0; older revisions must hash exactly as they did.
        for topic in document["catalog"]["topics"].values():
            topic.pop("section", None)
    return document
