"""Explicit 1.4 -> 1.5 import. Preserve variants; never infer employment dates."""

from copy import deepcopy
from datetime import date
import re

from knowledge.serialization import canonical_document
from knowledge.employees import role_intents
from knowledge.browser import knowledge_snapshot
from models.knowledge import FactDefinition, KnowledgeBase, contract_at_least, variant_id


# Recorded 1.4 import vocabulary; retained solely for the existing migration.
_LEGACY_AFTER_HOURS_TERMS = (
    "out of hours",
    "outside office hours",
    "after office hours",
    "after working hours",
    "outside working hours",
    "außerhalb der bürozeiten",
    "außerhalb der geschäftszeiten",
    "außerhalb der arbeitszeiten",
    "24h",
    "24 h",
    "24-hour",
    "24 hour",
    "24/7",
)
_LEGACY_CONTACT_ROLE_ALIASES = {
    "emergency": (
        "emergency",
        "recall",
        "crisis",
        "notfallkontakt",
        "krisenkontakt",
        *_LEGACY_AFTER_HOURS_TERMS,
    ),
    "quality": ("quality management", "quality assurance", "qualitätsmanagement", "qualitätssicherung", "quality", "complaint"),
    "sales": ("sales", "vertrieb"),
    "order": ("order",),
    "manufacturing": ("manufacturing", "production", "produktion"),
    "purchasing": ("purchasing", "procurement", "einkauf"),
    "accounting": ("accounting", "buchhaltung"),
    "warehouse": ("warehouse", "warenannahme", "lager"),
}


def migrate_employee_directory(knowledge: KnowledgeBase, *, root) -> KnowledgeBase:
    if contract_at_least(knowledge.schema_version, "1.5.0"):
        return knowledge.model_copy(deep=True)
    if knowledge.schema_version != "1.4.0":
        raise ValueError("This migration accepts only knowledge contract 1.4.0.")
    document = deepcopy(canonical_document(knowledge))
    document["schema_version"] = "1.5.0"
    document["employee_assignments"] = {}
    roles = document["catalog"]["employee_roles"] = {}
    snapshot = knowledge_snapshot(knowledge, root=root)
    for identifier, intent in list(document["intents"].items()):
        if not identifier.startswith("contact.") or identifier.rsplit(".", 1)[-1] not in {"name", "role", "phone", "email"}:
            continue
        role = identifier.removeprefix("contact.").rsplit(".", 1)[0]
        label = role.replace(".", " ").replace("_", " ").title()
        aliases = list(_LEGACY_CONTACT_ROLE_ALIASES.get(role, (role.replace(".", " "),)))
        if role == "management":
            aliases += ["managing director", "geschäftsführung"]
        roles.setdefault(role, {"name": label, "aliases": aliases})
        intent["selector"]["employee_role"] = role
    for role, definition in roles.items():
        for identifier, intent in role_intents(role, definition["name"], definition["aliases"]).items():
            document["intents"].setdefault(identifier, intent)
    for entry in snapshot["entries"]:
        if entry["kind"] != "employee":
            continue
        existing = [key.removeprefix("people.") for key in entry["related"]["catalog"] if key.startswith("people.")]
        person_id = existing[0] if existing else re.sub(r"[^a-z0-9]+", "_", entry["title"].casefold()).strip("_")
        if not existing and person_id in document["catalog"]["people"]:
            raise ValueError("An imported identity collides with a different existing person. Review it before migrating.")
        if not existing:
            organization = entry["raw"]["assignments"][0]["subject"]["id"]
            document["catalog"]["people"][person_id] = {"name": entry["title"], "organization_id": organization, "active": True}
        for index, assignment in enumerate(entry["raw"]["assignments"]):
            role = assignment["role"]
            if role == "signer" or role not in roles:
                continue
            attributes = {}
            additional = []
            ambiguous = False
            for key in assignment["fact_keys"]:
                fact_id = key.removeprefix("facts.")
                fact = document["facts"][fact_id]
                detail = fact["predicate"].rsplit(".", 1)[-1]
                if detail not in {"name", "phone", "email", "role"}:
                    additional.append(fact_id)
                    continue
                if detail in attributes:
                    ambiguous = True
                    break
                attributes[detail] = fact_id
            if ambiguous or "name" not in attributes:
                continue  # An unconfirmed bundle stays inspectable, never guessed.
            starts = [document["facts"][fid].get("valid_from") for fid in attributes.values() if document["facts"][fid].get("valid_from")]
            ends = [document["facts"][fid].get("valid_until") for fid in attributes.values() if document["facts"][fid].get("valid_until")]
            document["employee_assignments"][f"{person_id}.{role}.imported_{index}"] = {
                "person_id": person_id, "role_id": role, "attributes": attributes,
                "additional_facts": additional,
                "valid_from": max(starts) if starts else None, "valid_until": min(ends) if ends else None,
                "notes": "Imported recorded contact bundle. Unknown responsibility dates need admin confirmation; questionnaire dates are not employment dates."}
    # The developer confirmed that staff contacts are shared across all of the company's offices.
    # Other business facts, including genuine customer exceptions, retain their scope.
    for fact in document["facts"].values():
        if fact["predicate"].startswith("contact.") and fact["predicate"].rsplit(".", 1)[-1] in {"name", "phone", "email", "role"}:
            fact["scope"] = {}
    return KnowledgeBase.model_validate(document)


# Recorded 1.5 -> 1.6 section assignment (developer-approved 2026-11-24). After the
# migration the section lives on each topic in knowledge.json; this table is history.
_TOPIC_SECTIONS = {
    "company": ("company", "contacts", "commercial", "finance", "insurance", "questionnaire_completion"),
    "certificates": ("certifications", "regulatory_compliance", "organic"),
    "quality": ("quality_management", "quality_management_system", "internal_audits", "food_safety",
                "food_safety_training", "testing", "traceability", "recall", "customer_notification",
                "complaints", "nonconformance", "supplier_management", "raw_material_control",
                "finished_product_control", "chemical_contaminants", "product_safety", "rinse_water"),
    "hygiene": ("hygiene", "personnel_hygiene", "pest_control", "foreign_bodies"),
    "allergens": ("allergens", "dietary_suitability"),
    "product": ("product_identity", "product_composition", "technical_specification", "regulatory_claims",
                "packaging", "storage_and_shelf_life"),
    "operations": ("facility", "logistics", "supply_chain"),
    "responsibility": ("employment_and_human_rights", "environment", "ethics"),
}


def migrate_topic_sections(knowledge: KnowledgeBase) -> KnowledgeBase:
    """Explicit 1.5 -> 1.6 migration: give every topic its browsing section.

    An unknown topic stops the migration instead of guessing a section.
    """
    if contract_at_least(knowledge.schema_version, "1.6.0"):
        return knowledge.model_copy(deep=True)
    if knowledge.schema_version != "1.5.0":
        raise ValueError("This migration accepts only knowledge contract 1.5.0.")
    section_of = {topic: section for section, topics in _TOPIC_SECTIONS.items() for topic in topics}
    unknown = sorted(set(knowledge.catalog.topics) - section_of.keys())
    if unknown:
        raise ValueError(f"No section is recorded for these topics: {', '.join(unknown)}.")
    document = deepcopy(canonical_document(knowledge))
    document["schema_version"] = "1.6.0"
    for topic_id, topic in document["catalog"]["topics"].items():
        topic["section"] = section_of[topic_id]
    return KnowledgeBase.model_validate(document)


def migrate_contract_2_1(knowledge: KnowledgeBase) -> KnowledgeBase:
    """Explicit 2.0 -> 2.1 migration (developer-approved 2026-11-29): responsibilities may record
    when their holder was last used. Nothing else changes; no holder has a date yet."""
    if contract_at_least(knowledge.schema_version, "2.1.0"):
        return knowledge.model_copy(deep=True)
    if knowledge.schema_version != "2.0.0":
        raise ValueError("This migration accepts only knowledge contract 2.0.0.")
    document = deepcopy(canonical_document(knowledge))
    document["schema_version"] = "2.1.0"
    return KnowledgeBase.model_validate(document)


def migrate_contract_2_2(knowledge: KnowledgeBase, default_profile: str) -> KnowledgeBase:
    """Explicit 2.1 -> 2.2 migration (developer-approved 2026-12-01): Knowledge names its default
    setup profile, which the code used to name. Nothing else changes."""
    if contract_at_least(knowledge.schema_version, "2.2.0"):
        return knowledge.model_copy(deep=True)
    if knowledge.schema_version != "2.1.0":
        raise ValueError("This migration accepts only knowledge contract 2.1.0.")
    document = deepcopy(canonical_document(knowledge))
    document["schema_version"] = "2.2.0"
    document["metadata"]["default_profile"] = default_profile
    return KnowledgeBase.model_validate(document)


# ---- Contract 2.0 (developer-approved 2026-11-25), see docs/KNOWLEDGE_CONTRACT_2.md ----

_STATUS_ORDER = {"approved": 0, "needs_review": 1, "retired": 2}


def _preference(item: tuple[str, dict]) -> tuple:
    """Which record of a group keeps the plain ID: approved, open-ended, newest, then by old ID."""
    identifier, record = item
    until = record.get("valid_until")
    start = record.get("valid_from")
    return (_STATUS_ORDER[record["approval"]["status"]], until is not None,
            "" if until is None else "".join(chr(255 - ord(c)) for c in until),
            "" if start is None else "".join(chr(255 - ord(c)) for c in start), identifier)


def _dates(record: dict) -> dict:
    return {"valid_from": date.fromisoformat(record["valid_from"]) if record.get("valid_from") else None,
            "valid_until": date.fromisoformat(record["valid_until"]) if record.get("valid_until") else None}


def plan_contract_2(knowledge: KnowledgeBase) -> tuple[KnowledgeBase, dict[str, str], dict]:
    """Build the 2.0.0 Knowledge, the old -> new fact ID map and a readable report.

    Nothing is guessed: an unknown scheme, a non-boolean status, a contact detail
    shared by two people or an ID collision stops the migration.
    """
    if knowledge.schema_version != "1.6.0":
        raise ValueError("This migration accepts only knowledge contract 1.6.0.")
    document = deepcopy(canonical_document(knowledge))
    facts: dict[str, dict] = document["facts"]
    id_map: dict[str, str] = {}
    report: dict = {"certifications": [], "merged_issuers": [], "kept_issuer_facts": [], "moved_contacts": 0, "renamed": 0}

    # 1. Certificate status facts become certification records.
    # A named standard's status; a general claim ("any environmental standard") stays a fact.
    status = {fid: fact for fid, fact in facts.items()
              if fact["predicate"].startswith("certification.") and fact["predicate"].endswith(".active")
              and fact["predicate"].split(".")[1] in document["catalog"]["certificates"]}
    report["general_certificate_claims"] = sorted(
        fid for fid, fact in facts.items() if fact["predicate"].startswith("certification.")
        and fact["predicate"].endswith(".active") and fid not in status)
    for fid, fact in status.items():
        if fact["subject"]["kind"] not in ("entity", "site") or fact["value"]["type"] != "boolean":
            raise ValueError(f"Certificate status {fid} is not a company or site yes/no status.")
    issuers = {fid: fact for fid, fact in facts.items()
               if fact["predicate"].startswith("certification.") and fact["predicate"].endswith(".issuer")}

    def same_certificate(issuer: dict, active: dict) -> bool:
        """The issuer belongs to this status: same standard, holder, coverage, approval and documents."""
        documents = lambda record: sorted({item["source_id"] for item in record["evidence"]})
        return (issuer["predicate"].split(".")[1] == active["predicate"].split(".")[1]
                and issuer["subject"] == active["subject"] and issuer["scope"] == active["scope"]
                and "restricted" not in (issuer["sensitivity"], active["sensitivity"])
                and issuer["approval"]["status"] == active["approval"]["status"]
                and documents(issuer) == documents(active) and issuer["value"]["type"] == "text")

    strictness = {"public": 0, "internal": 1, "restricted": 2}

    certifications: dict[str, dict] = {}
    groups: dict[str, list[tuple[str, dict]]] = {}
    for fid, fact in status.items():
        base = f"{fact['predicate'].split('.')[1]}.{fact['subject']['kind']}.{fact['subject']['id']}"
        groups.setdefault(base, []).append((fid, fact))
    used_issuers: set[str] = set()
    for base in sorted(groups):
        taken = set(certifications)
        for fid, fact in sorted(groups[base], key=_preference):
            identifier = variant_id(base, taken, **_dates(fact))
            taken.add(identifier)
            matches = [iid for iid, issuer in issuers.items() if iid not in used_issuers and same_certificate(issuer, fact)]
            issuer_id = matches[0] if len(matches) == 1 else None
            issuer = issuers[issuer_id] if issuer_id else None
            # A merged issuer keeps its own page locator and note; the stricter sensitivity wins.
            evidence = fact["evidence"] + [item for item in (issuer or {}).get("evidence", []) if item not in fact["evidence"]]
            notes = " ".join(dict.fromkeys(note for note in (fact["notes"], (issuer or {}).get("notes")) if note)) or None
            sensitivity = max(fact["sensitivity"], (issuer or fact)["sensitivity"], key=strictness.__getitem__)
            certifications[identifier] = {
                "scheme": fact["predicate"].split(".")[1], "holder": fact["subject"], "held": fact["value"]["data"],
                "scope": fact["scope"], "issuer": issuer["value"]["data"] if issuer else None,
                "certificate_number": None, "valid_from": fact["valid_from"], "valid_until": fact["valid_until"],
                "evidence": evidence, "approval": fact["approval"], "sensitivity": sensitivity, "notes": notes}
            id_map[fid] = f"certification.{identifier}.active"
            report["certifications"].append(f"{fid} -> {identifier}")
            if issuer_id:
                used_issuers.add(issuer_id)
                id_map[issuer_id] = f"certification.{identifier}.issuer"
                report["merged_issuers"].append(f"{issuer_id} -> {identifier}")
    report["kept_issuer_facts"] = sorted(set(issuers) - used_issuers)
    for fid in list(status) + sorted(used_issuers):
        del facts[fid]

    # 2. Contact details of an employee bundle are about that person.
    owners: dict[str, str] = {}
    for assignment_id, assignment in document["employee_assignments"].items():
        for fid in [*assignment["attributes"].values(), *assignment["additional_facts"]]:
            if owners.setdefault(fid, assignment["person_id"]) != assignment["person_id"]:
                raise ValueError(f"Contact fact {fid} is shared by two people; it cannot be moved to one person.")
    for fid, person in owners.items():
        subject = {"kind": "person", "id": person}
        if facts[fid]["subject"] != subject:
            facts[fid]["subject"] = subject
            report["moved_contacts"] += 1

    # 3. Every stored fact gets the ID that says what it is.
    by_base: dict[str, list[tuple[str, dict]]] = {}
    for fid, fact in facts.items():
        by_base.setdefault(FactDefinition.model_validate(fact).base_id(), []).append((fid, fact))
    renamed: dict[str, str] = {}
    taken: set[str] = set()
    for base, items in by_base.items():
        for fid, fact in sorted(items, key=_preference):
            identifier = variant_id(base, taken, **_dates(fact))
            taken.add(identifier)
            renamed[fid] = identifier
    document["facts"] = {renamed[fid]: fact for fid, fact in facts.items()}   # keep the file's order
    id_map.update(renamed)
    report["renamed"] = sum(1 for old, new in renamed.items() if old != new)
    for assignment in document["employee_assignments"].values():
        assignment["attributes"] = {detail: id_map[fid] for detail, fid in assignment["attributes"].items()}
        assignment["additional_facts"] = [id_map[fid] for fid in assignment["additional_facts"]]

    document["certifications"] = certifications
    document["schema_version"] = "2.0.0"
    return KnowledgeBase.model_validate(document), id_map, report


def migrate_contract_2(knowledge: KnowledgeBase) -> KnowledgeBase:
    """Explicit 1.6 -> 2.0 migration (the maintenance service records it in History)."""
    if contract_at_least(knowledge.schema_version, "2.0.0"):
        return knowledge.model_copy(deep=True)
    return plan_contract_2(knowledge)[0]
