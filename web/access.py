"""Named editing for the company's trusted local team."""

from urllib.parse import unquote

from models.maintenance import Principal


KNOWLEDGE_WRITE = "knowledge.write"
HISTORY_RESTORE = "history.restore"
HISTORY_DELETE = "history.delete"
KNOWLEDGE_DELETE = "knowledge.delete"


def local_editor(name: str | None = None) -> Principal:
    """Allow local editing without an Admin switch or browser grants.

    The optional name is attribution, not authentication. Service capabilities
    still protect read-only callers and maintenance validation.
    """
    name = unquote(name or "").strip() or "Limbua team"
    if len(name) > 120 or any(ord(character) < 32 or ord(character) == 127 for character in name):
        raise ValueError("Use an ordinary name of up to 120 characters for saved changes.")
    return Principal(identifier="local_team", display_name=name,
                     capabilities=frozenset({KNOWLEDGE_WRITE, HISTORY_RESTORE,
                                            HISTORY_DELETE, KNOWLEDGE_DELETE}),
                     identity_kind="local_team")
