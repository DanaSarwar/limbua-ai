"""Explicit reference contact choices for offline benchmarks, never production."""

from datetime import date

from knowledge.employees import eligible_assignments, first_holder


def reference_contacts(knowledge, source_id: str, as_of: date) -> dict[str, str]:
    """Choose the bundles evidenced in this reference, like a reviewer dropdown.

    Customer context itself must never select an employee. A benchmark records
    this deliberate contact choice independently of its business context.
    """
    selected = {}
    for role, options in eligible_assignments(knowledge, as_of).items():
        matches = [option for option in options if any(
            evidence.source_id == source_id and evidence.purpose == "supporting"
            for evidence in knowledge.facts[option["fact_ids"]["name"]].evidence)]
        if matches:
            # Several holders may be evidenced by one reference (one person's details serve all of their
            # responsibilities): choose as production does, the holder filled first.
            selected[role] = first_holder(matches)["id"]
    return selected
