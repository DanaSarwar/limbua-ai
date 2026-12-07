"""Helpers for tests that rebuild today's Knowledge in an older contract."""

from copy import deepcopy


def without_default_profile(document: dict) -> dict:
    """A copy without the 2.2 default profile, which older contracts cannot hold."""
    document = deepcopy(document)
    document["metadata"].pop("default_profile", None)
    return document


def without_last_used(document: dict) -> dict:
    """A copy without the 2.1 "last used" dates (and the 2.2 default profile), which older contracts cannot hold."""
    document = without_default_profile(document)
    for assignment in document.get("employee_assignments", {}).values():
        assignment.pop("last_used_on", None)
    return document


def last_used_cleared(document: dict) -> dict:
    """Today's 2.1 document as the 2.0 -> 2.1 migration leaves it: no holder used yet."""
    document = deepcopy(document)
    for assignment in document.get("employee_assignments", {}).values():
        assignment["last_used_on"] = None
    return document
