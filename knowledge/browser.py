"""Read-only views of canonical knowledge for the local employee workspace.

Records retain their stable JSON paths. Derived contact groups are navigation
views only: they neither merge people nor change fact scope or stored values.
"""

from collections import defaultdict
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path

from knowledge.base import _unusable_source_ids, format_fact_value, superseded_source_ids
from knowledge.certificates import certificate_documents
from knowledge.views import build_knowledge_views
from models.knowledge import KnowledgeBase


CATALOG_KINDS = {
    "entity": "entities", "site": "sites", "product": "products",
    "customer": "customers", "market": "markets", "person": "people",
}
FILE_SUFFIXES = {".pdf", ".docx", ".xlsx", ".png", ".jpg", ".jpeg", ".json"}   # .json: learning reports
PERSON_ATTRIBUTE_TITLES = {
    'person.name': 'Employee name', 'person.email': 'Employee email',
    'person.phone': 'Employee telephone', 'person.function': 'Employee position',
}


def source_file(knowledge: KnowledgeBase, source_id: str, root: Path, *,
                allow_restricted: bool = False) -> Path | None:
    """Resolve an existing evidence file inside the permitted evidence folders."""
    source = knowledge.sources.get(source_id)
    if source is None or (source.confidentiality == "restricted" and not allow_restricted):
        return None
    for folder in (root / "examples", root / "data" / "evidence"):
        folder = folder.resolve()
        for candidate in (folder / source.locator, root / source.locator):
            try:
                path = candidate.resolve()
            except (OSError, RuntimeError):
                continue
            if (path.is_relative_to(folder) and path.suffix.lower() in FILE_SUFFIXES
                    and path.is_file()):
                return path
    return None


def knowledge_snapshot(knowledge: KnowledgeBase, *, root: Path,
                       as_of: date | None = None) -> dict:
    """Cover every knowledge collection without calling a model or writing files.

    Approval and date flags are maintenance information, not a promise that a
    fact will resolve for a particular questionnaire. Restricted values and
    notes never cross this API boundary, including through derived summaries.
    """
    today = as_of or date.today()
    records: dict[str, dict] = {}
    predicate_intents: dict[str, list[str]] = defaultdict(list)
    for identifier, intent in knowledge.intents.items():
        predicate_intents[intent.selector.predicate].append(identifier)
    unusable_sources = _unusable_source_ids(knowledge, today)
    superseded_sources = superseded_source_ids(knowledge, today)

    def add(kind: str, identifier: str, title: str, raw: dict, **extra) -> dict:
        key = f"{kind}.{identifier}"
        record = {
            "key": key, "kind": kind, "id": identifier, "title": title,
            "subtitle": "", "values": None, "topics": [], "flags": [],
            "related": {}, "raw": raw, "source_url": None,
            **extra,
        }
        records[key] = record
        return record

    def link(owner: str, group: str, target: str) -> None:
        if owner in records and target in records:
            links = records[owner]["related"].setdefault(group, [])
            if target not in links:
                links.append(target)

    def ref_key(reference) -> str:
        return f"{CATALOG_KINDS[reference.kind]}.{reference.id}"

    def ref_name(reference) -> str:
        return getattr(knowledge.catalog, CATALOG_KINDS[reference.kind])[reference.id].name

    def scope_names(scope) -> list[str]:
        kinds = {"respondents": "entities", "manufacturers": "entities"}
        return [getattr(knowledge.catalog, kinds.get(kind, kind))[identifier].name
                for kind, ids in scope.model_dump().items() for identifier in ids]

    def date_flags(start=None, end=None, review=None) -> list[str]:
        flags = []
        if start and start > today:
            flags.append("future")
        if end and end < today:
            flags.append("expired")
        elif end and end <= today + timedelta(days=30):
            flags.append("expires_soon")
        if review and review < today:
            flags.append("review_overdue")
        elif review and review <= today + timedelta(days=30):
            flags.append("review_soon")
        return flags

    # Preserve all properties, including optional/default fields, for inspection.
    for kind in type(knowledge.catalog).model_fields:
        for identifier, item in getattr(knowledge.catalog, kind).items():
            raw = item.model_dump(mode="json")
            title = raw.get("name") or raw.get("display_name") or raw.get("label") or identifier
            add(kind, identifier, title, raw,
                subtitle=raw.get("description") or "",
                flags=(["inactive"] if kind == "people" and not item.active else []))

    for identifier, source in knowledge.sources.items():
        raw = source.model_dump(mode="json")
        restricted = source.confidentiality == "restricted"
        # A replaced document needs no renewal, whatever its own end date says.
        flags = (["superseded"] if identifier in superseded_sources
                 else date_flags(source.issued_on, source.valid_until))
        if restricted:
            flags.append("restricted")
            for field in ("locator", "notes", "file_hash_sha256", "employee_confirmation"):
                raw[field] = None
        path = source_file(knowledge, identifier, root)
        if path is None and not restricted and not source.employee_confirmation:
            flags.append("file_unavailable")
        add("sources", identifier, source.title, raw, flags=flags,
            subtitle=source.kind,
            source_url=f"/api/knowledge/sources/{identifier}/file" if path else None)

    # Contract 2.0: one record per certificate status; its status facts are derived from it.
    for identifier, certification in knowledge.certifications.items():
        raw = certification.model_dump(mode="json")
        restricted = certification.sensitivity == "restricted" or any(
            knowledge.sources[item.source_id].confidentiality == "restricted" for item in certification.evidence)
        flags = [certification.approval.status, *date_flags(
            certification.valid_from, certification.valid_until, certification.approval.review_due)]
        if any(item.purpose == "supporting" and item.source_id in unusable_sources for item in certification.evidence):
            flags.append("evidence_unavailable")
        if restricted:
            flags.append("restricted")
            raw["notes"] = None
            for evidence in raw["evidence"]:
                evidence["locator"] = None
        scheme = knowledge.catalog.certificates[certification.scheme]
        add("certifications", identifier, f"{scheme.display_name} · {ref_name(certification.holder)}", raw, flags=flags,
            subtitle=" · ".join(scope_names(certification.scope)),
            values={"en": "Held" if certification.held else "Not held",
                    "de": "Vorhanden" if certification.held else "Nicht vorhanden"})

    for identifier, intent in knowledge.intents.items():
        add("intents", identifier, intent.label, intent.model_dump(mode="json"),
            subtitle=intent.description or intent.category,
            topics=[intent.semantics.topic] if intent.semantics else [])
    for identifier, profile in knowledge.profiles.items():
        add("profiles", identifier, profile.label, profile.model_dump(mode="json"),
            subtitle=profile.description or "")

    contact_groups: dict[str, list[str]] = defaultdict(list)
    for identifier, fact in knowledge.facts.items():
        intent_ids = predicate_intents.get(fact.predicate, [])
        titles = [knowledge.intents[item].label for item in intent_ids
                  if knowledge.intents[item].value_transform == "identity"]
        title = titles[0] if titles else fact.predicate.replace(".", " · ").replace("_", " ")
        topics = sorted({knowledge.intents[item].semantics.topic for item in intent_ids
                         if knowledge.intents[item].semantics})
        if fact.subject.kind == 'person' and fact.predicate in PERSON_ATTRIBUTE_TITLES:
            # A reusable person detail is not itself a selected questionnaire
            # signer. Keep the actual question links separate from its UI label.
            title = PERSON_ATTRIBUTE_TITLES[fact.predicate]
            if 'contacts' in knowledge.catalog.topics:
                topics = sorted(set(topics) | {'contacts'})
        restricted = fact.sensitivity == "restricted" or any(
            knowledge.sources[item.source_id].confidentiality == "restricted"
            for item in fact.evidence
        )
        raw = fact.model_dump(mode="json")
        flags = [fact.approval.status, *date_flags(
            fact.valid_from, fact.valid_until, fact.update_due(),
        )]
        if fact.approval.verified_on and fact.approval.verified_on > today and "future" not in flags:
            flags.append("future")
        if any(item.purpose == "supporting" and item.source_id in unusable_sources
               for item in fact.evidence):
            flags.append("evidence_unavailable")
        if restricted:
            flags.append("restricted")
            raw["value"] = {"type": fact.value.type, "data": None, "unit": None, "display": {}}
            raw["notes"] = None
            for evidence in raw["evidence"]:
                evidence["locator"] = None
        add("facts", identifier, title, raw, topics=topics, flags=flags,
            subtitle=" · ".join([ref_name(fact.subject), *scope_names(fact.scope)]),
            values=None if restricted else {language: format_fact_value(fact.value, language)
                                           for language in ("en", "de")})
        # Contacts are grouped by an explicit role, exact subject, and full scope.
        # Never join assignments merely because they contain the same name.
        if fact.predicate.startswith("contact."):
            role = fact.predicate.rsplit(".", 1)[0]
            group = json.dumps([fact.subject.model_dump(), role, fact.scope.model_dump()], sort_keys=True)
            contact_groups[group].append(identifier)

    for group, fact_ids in contact_groups.items():
        subject, role, scope = json.loads(group)
        first = knowledge.facts[fact_ids[0]]
        names = [records[f"facts.{identifier}"]["values"] for identifier in fact_ids
                 if knowledge.facts[identifier].predicate.endswith(".name")
                 and records[f"facts.{identifier}"]["values"] is not None]
        title = " / ".join(dict.fromkeys(item["en"] for item in names)) or role.replace(".", " · ")
        identifier = sha256(group.encode()).hexdigest()[:20]
        add("contacts", identifier, title,
            {"assignment": role, "subject": subject, "scope": scope, "fact_ids": fact_ids},
            subtitle=" · ".join([role.removeprefix("contact.").replace(".", " · ").replace("_", " "),
                                 ref_name(first.subject), *scope_names(first.scope)]),
            topics=["contacts"] if "contacts" in knowledge.catalog.topics else [],
            flags=sorted({flag for item in fact_ids for flag in records[f"facts.{item}"]["flags"]
                          if flag != "approved"}),
            related={"facts": [f"facts.{item}" for item in fact_ids]})

    # Cross-links navigate between records; they are not runtime resolution.
    for identifier, assignment in knowledge.employee_assignments.items():
        keys = [f"facts.{fid}" for fid in dict.fromkeys([*assignment.attributes.values(), *assignment.additional_facts])]
        restricted = any("restricted" in records[key]["flags"] for key in keys)
        raw = assignment.model_dump(mode="json")
        if restricted:
            raw["notes"] = None
        add("employee_assignments", identifier, knowledge.catalog.employee_roles[assignment.role_id].name,
            raw, flags=[*date_flags(assignment.valid_from, assignment.valid_until), *(["restricted"] if restricted else []),
                       *(["superseded"] if assignment.superseded else [])], related={"facts": keys, "people": [f"people.{assignment.person_id}"]})
        for key in keys:
            link(f"people.{assignment.person_id}", "facts", key)
            link(key, "employees", f"people.{assignment.person_id}")
        link(f"people.{assignment.person_id}", "assignments", f"employee_assignments.{identifier}")
        link(f"employee_roles.{assignment.role_id}", "assignments", f"employee_assignments.{identifier}")
    for identifier, fact in knowledge.facts.items():
        key = f"facts.{identifier}"
        link(key, "subject", ref_key(fact.subject))
        link(ref_key(fact.subject), "facts", key)
        for kind, ids in fact.scope.model_dump().items():
            catalog_kind = {"respondents": "entities", "manufacturers": "entities"}.get(kind, kind)
            for item in ids:
                link(key, "scope", f"{catalog_kind}.{item}")
                link(f"{catalog_kind}.{item}", "facts", key)
        for item in fact.evidence:
            link(key, "sources", f"sources.{item.source_id}")
            link(f"sources.{item.source_id}", "facts", key)
        for item in predicate_intents.get(fact.predicate, []):
            link(key, "intents", f"intents.{item}")
            link(f"intents.{item}", "facts", key)
        for topic in records[key]["topics"]:
            link(key, "topics", f"topics.{topic}")
            link(f"topics.{topic}", "facts", key)
    for identifier, intent in knowledge.intents.items():
        if intent.semantics:
            link(f"intents.{identifier}", "topics", f"topics.{intent.semantics.topic}")
            link(f"topics.{intent.semantics.topic}", "intents", f"intents.{identifier}")
    for identifier, certificate in knowledge.catalog.certificates.items():
        for intent_id in certificate.status_intents.values():
            link(f"certificates.{identifier}", "intents", f"intents.{intent_id}")
            for fact_key in records[f"intents.{intent_id}"]["related"].get("facts", []):
                link(f"certificates.{identifier}", "facts", fact_key)
                link(fact_key, "certificates", f"certificates.{identifier}")
    # Available documents are navigation links, not newly approved evidence.
    # Different holders/sites remain visible and must be checked by the reviewer.
    for source_id, schemes in certificate_documents(knowledge).items():
        for scheme in schemes:
            source_key = f"sources.{source_id}"
            link(f"certificates.{scheme}", "certificate_files", source_key)
            for fact_id, fact in knowledge.facts.items():
                if (fact.predicate.startswith(f"certification.{scheme}.")
                        and "restricted" not in records[f"facts.{fact_id}"]["flags"]):
                    link(f"facts.{fact_id}", "certificate_files", source_key)
    for identifier, certification in knowledge.certifications.items():
        key = f"certifications.{identifier}"
        link(key, "subject", ref_key(certification.holder))
        link(ref_key(certification.holder), "certifications", key)
        link(key, "certificates", f"certificates.{certification.scheme}")
        link(f"certificates.{certification.scheme}", "certifications", key)
        for item in certification.evidence:
            link(key, "sources", f"sources.{item.source_id}")
            link(f"sources.{item.source_id}", "certifications", key)
        for fact_id in certification.derived_facts(identifier):
            link(key, "facts", f"facts.{fact_id}")
            link(f"facts.{fact_id}", "certification", key)
    for identifier, profile in knowledge.profiles.items():
        for ref in profile.roles.values():
            link(f"profiles.{identifier}", "context", ref_key(ref))
    for identifier, product in knowledge.catalog.products.items():
        if product.parent_id:
            link(f"products.{identifier}", "parent", f"products.{product.parent_id}")
            link(f"products.{product.parent_id}", "variants", f"products.{identifier}")
        for entity in set(product.approved_manufacturers + ([product.default_manufacturer] if product.default_manufacturer else [])):
            link(f"products.{identifier}", "entities", f"entities.{entity}")
        for site in set(product.approved_sites + ([product.default_site] if product.default_site else [])):
            link(f"products.{identifier}", "sites", f"sites.{site}")
    for identifier, person in knowledge.catalog.people.items():
        link(f"people.{identifier}", "entities", f"entities.{person.organization_id}")
    for identifier, site in knowledge.catalog.sites.items():
        if site.operated_by:
            link(f"sites.{identifier}", "entities", f"entities.{site.operated_by}")
    for identifier, source in knowledge.sources.items():
        for previous in source.supersedes:
            link(f"sources.{identifier}", "supersedes", f"sources.{previous}")
            link(f"sources.{previous}", "replaced_by", f"sources.{identifier}")

    add("system", "metadata", knowledge.metadata.title, {
        "$schema": knowledge.schema_uri, "schema_version": knowledge.schema_version,
        "metadata": knowledge.metadata.model_dump(mode="json"),
    })
    add("system", "resolution_policy", "Resolution policy", knowledge.resolution_policy.model_dump(mode="json"))
    return {
        "as_of": today.isoformat(), "updated_on": knowledge.metadata.updated_on.isoformat(),
        "schema_version": knowledge.schema_version,
        "records": list(records.values()),
        **build_knowledge_views(records),
    }
