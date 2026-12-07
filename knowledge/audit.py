"""Read-only maintenance checks, reporting IDs and reasons rather than answers."""

from collections import defaultdict
from datetime import date
from hashlib import file_digest
import json
from pathlib import Path

from knowledge.base import _candidate_fact_ids, _unusable_source_ids, compile_knowledge, resolve_context
from knowledge.browser import source_file
from knowledge.employees import eligible_assignments
from knowledge.views import contact_value_key


def _source_files(knowledge, root):
    results = []
    for identifier, source in sorted(knowledge.sources.items()):
        if source.confidentiality == "restricted":
            status = "restricted"
        elif source.employee_confirmation is not None:
            status = "recorded_confirmation"
        else:
            path = source_file(knowledge, identifier, root)
            status = "missing"
            if path is not None:
                try:
                    with path.open("rb") as stream:
                        digest = file_digest(stream, "sha256").hexdigest()
                    status = ("checksum_missing" if source.file_hash_sha256 is None else
                              "verified" if digest == source.file_hash_sha256.lower() else "hash_mismatch")
                except OSError:
                    status = "unreadable"
        results.append({"source_id": identifier, "status": status})
    return results


def _phone_formats(knowledge):
    groups = defaultdict(list)
    for identifier, fact in sorted(knowledge.facts.items()):
        if fact.predicate.rsplit(".", 1)[-1] not in {"phone", "fax"} or not isinstance(fact.value.data, str):
            continue
        normalized = contact_value_key("phone", fact.value.data)
        if not normalized:
            continue
        key = (fact.subject.kind, fact.subject.id, fact.predicate,
               json.dumps(fact.scope.model_dump(mode="json"), sort_keys=True), normalized)
        groups[key].append(identifier)
    return [{"fact_ids": identifiers, "reason": "equivalent_phone_formatting"}
            for identifiers in groups.values()
            if len({knowledge.facts[identifier].value.data for identifier in identifiers}) > 1]


def _unlinked_statuses(knowledge):
    linked = {identifier for scheme in knowledge.catalog.certificates.values()
              for identifier in scheme.status_intents.values()}
    groups = defaultdict(list)
    for identifier, intent in sorted(knowledge.intents.items()):
        if (identifier not in linked and intent.response_type == "boolean"
                and intent.value_transform == "identity"
                and intent.selector.predicate.startswith("certification.")
                and intent.selector.predicate.endswith(".active")):
            groups[intent.selector.predicate].append(identifier)
    # A generic environmental-standard status can legitimately be unlinked.
    # Review items are not instructions to invent a named scheme or approval.
    return [{"intent_ids": identifiers, "reason": "status_without_named_vocabulary"}
            for identifiers in groups.values()]


def _competing_facts(knowledge, contexts):
    issues = []
    offered = defaultdict(lambda: {"intent_ids": set(), "context_ids": set()})
    for context_id, context in sorted(contexts.items()):
        blocked = _unusable_source_ids(knowledge, context.as_of)
        selectors = defaultdict(list)
        for identifier, intent in knowledge.intents.items():
            selector = intent.selector
            if not selector.employee_role:
                selectors[(selector.subject_role, selector.predicate, selector.inherit_product_facts)].append(identifier)
        for (role, predicate, inherit), intent_ids in selectors.items():
            facts = _candidate_fact_ids(knowledge, context, role, predicate, inherit, blocked)
            if not facts:
                continue
            best = max((rank, fact.scope.specificity()) for _, fact, rank in facts)
            identifiers = sorted(identifier for identifier, fact, rank in facts
                                 if (rank, fact.scope.specificity()) == best)
            if len(identifiers) > 1:
                issues.append({"context_id": context_id, "intent_ids": sorted(intent_ids),
                               "fact_ids": identifiers, "reason": "equally_ranked_eligible_facts"})
        for candidate in compile_knowledge(knowledge, context):
            for identifier in candidate.component_fact_ids or [candidate.fact_id]:
                if identifier in knowledge.facts:
                    offered[identifier]["intent_ids"].add(candidate.intent_id)
                    offered[identifier]["context_ids"].add(context_id)
    return issues, offered


def _employee_links(knowledge, as_of, offered):
    issues = []
    choices = eligible_assignments(knowledge, as_of)
    for role, assignments in sorted(choices.items()):
        if len(assignments) > 1:
            issues.append({"role_id": role, "assignment_ids": sorted(item["id"] for item in assignments),
                           "reason": "multiple_current_contacts"})
    current_ids = {item["id"] for assignments in choices.values() for item in assignments}
    for identifier, assignment in sorted(knowledge.employee_assignments.items()):
        if identifier in current_ids:
            continue
        for fact_id in sorted(assignment.additional_facts):
            if fact_id in offered:
                issues.append({"assignment_id": identifier, "fact_id": fact_id,
                               "intent_ids": sorted(offered[fact_id]["intent_ids"]),
                               "context_ids": sorted(offered[fact_id]["context_ids"]),
                               "reason": "historical_assignment_additional_fact_still_offered"})
    return issues


def _unused_filled_questionnaires(knowledge):
    """Filled references that no fact cites yet: their answers were never extracted.

    Held-out evaluation references are intentionally left unextracted; the
    report lists them too, so a person decides, not this check.
    """
    cited = {evidence.source_id for fact in knowledge.facts.values() for evidence in fact.evidence}
    return [{"source_id": identifier, "issued_on": source.issued_on.isoformat() if source.issued_on else None,
             "reason": "filled_questionnaire_without_facts"}
            for identifier, source in sorted(knowledge.sources.items())
            if source.kind == "filled_questionnaire" and identifier not in cited]


def audit_knowledge_health(knowledge, *, root: Path, as_of: date | None = None, contexts=None):
    """Check metadata/files and resolver competition without modifying knowledge.

    Callers may add ordinary setup contexts. Saved profiles are always checked.
    Equal phone formats and historical links are review items, never merge rules.
    No fact values, notes, phone numbers or source file contents enter the report.
    """
    today = as_of or date.today()
    checks = {identifier: context for identifier, context in (contexts or {}).items() if context is not None}
    context_issues = [{"context_id": identifier, "reason": "context_unavailable"}
                      for identifier, context in sorted((contexts or {}).items()) if context is None]
    for identifier in sorted(knowledge.profiles):
        try:
            checks[f"profile:{identifier}"] = resolve_context(knowledge, identifier, as_of=today, completion_date=today)
        except ValueError:
            context_issues.append({"context_id": f"profile:{identifier}", "reason": "context_unavailable"})
    competition, offered = _competing_facts(knowledge, checks)
    phones = _phone_formats(knowledge)
    employees = _employee_links(knowledge, today, offered)
    sources = _source_files(knowledge, root)
    vocabulary = _unlinked_statuses(knowledge)
    unused = _unused_filled_questionnaires(knowledge)
    return {
        "summary": {
            "as_of": today.isoformat(), "contexts_checked": len(checks),
            "unavailable_contexts": len(context_issues), "competing_fact_groups": len(competition),
            "equivalent_phone_groups": len(phones), "employee_link_review_items": len(employees),
            "source_files_missing": sum(item["status"] == "missing" for item in sources),
            "source_files_unreadable": sum(item["status"] == "unreadable" for item in sources),
            "source_hash_mismatches": sum(item["status"] == "hash_mismatch" for item in sources),
            "source_checksums_missing": sum(item["status"] == "checksum_missing" for item in sources),
            "source_checksums_verified": sum(item["status"] == "verified" for item in sources),
            "certificate_statuses_without_vocabulary": len(vocabulary),
            "filled_questionnaires_without_facts": len(unused),
        },
        "context_review": context_issues, "competing_facts": competition,
        "equivalent_phone_formats": phones, "employee_link_review": employees,
        "source_files": sources, "unlinked_certificate_statuses": vocabulary,
        "unused_filled_questionnaires": unused,
    }
