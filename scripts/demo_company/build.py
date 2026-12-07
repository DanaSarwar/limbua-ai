"""Build the fictional demo company (docs/OPEN_SOURCE.md, step 3):

    .venv/bin/python -m scripts.demo_company.build

First the source documents are written (``documents.py``), then Knowledge, which
stores each document's checksum, then the questionnaires and their answer keys
(``forms.py``). Knowledge passes the same contract as real company data.
The demo lives in ``demo/`` of the private project and at the top of the public
copy (see ``demo_root``).
"""

from datetime import date
from hashlib import sha256
from pathlib import Path

from knowledge.locations import PROJECT_ROOT, knowledge_path
from knowledge.serialization import knowledge_json_bytes
from models.knowledge import KnowledgeBase
from scripts.demo_company.catalog import COMPANY, CUSTOMERS, ENTITIES, PEOPLE, PRODUCTS, PROFILES, SITES
from scripts.demo_company.facts import FACT_GROUPS
from scripts.demo_company.documents import write_documents
from scripts.demo_company.meanings import all_meanings, fact_labels, shared_vocabulary
from scripts.demo_company.records import CERTIFICATES, RESPONSIBILITIES, VERIFIED_ON, all_documents, subject_name
from scripts.demo_company.values import fact_value

UPDATED_ON = date(2026, 12, 2)


def demo_root(project: Path = PROJECT_ROOT) -> Path:
    """``demo/`` when it exists, else the project folder if its Knowledge already is the demo company.

    The public copy has no ``demo/`` folder: the demo company is the project itself.
    The project folder is only used when its Knowledge names the demo company, so a
    rebuild can never overwrite a real company's data.
    """
    folder = project / "demo"
    if folder.is_dir():
        return folder
    knowledge = knowledge_path(project)
    if knowledge.exists() and COMPANY in knowledge.read_text(encoding="utf-8"):
        return project
    raise SystemExit(f"No demo company found in {project}: expected demo/ or the demo's own data/.")


DEMO_ROOT = demo_root()
EVIDENCE = DEMO_ROOT / "data" / "evidence"
GOVERNANCE = {
    "restricted_data_policy": "Bank details, signatures and government identification numbers are never auto-filled.",
    "certification_policy": "A certificate answers only for its exact holder, product scope, market and validity period.",
    "product_context_policy": "Product-dependent facts need an explicitly chosen product; a product is never guessed.",
}


def _approval(owner: str) -> dict:
    return {"status": "approved", "owner": owner, "verified_on": VERIFIED_ON}


def _sources() -> dict:
    sources = {}
    for identifier, document in all_documents().items():
        path = EVIDENCE / f"{identifier}.pdf"
        sources[identifier] = {
            "title": f"{document.title} (fictional demo)", "kind": document.kind, "authority": "primary",
            "locator": path.name, "issued_on": document.issued_on, "valid_until": document.valid_until,
            "file_hash_sha256": sha256(path.read_bytes()).hexdigest(),
            "confidentiality": document.confidentiality, "supersedes": list(document.supersedes)}
    return sources


def _facts() -> dict:
    facts, labels = {}, fact_labels()
    for group in FACT_GROUPS:
        for predicate, value in group.values.items():
            identifier = f"{group.kind}.{group.subject}.{predicate}"
            if identifier in facts:
                raise ValueError(f"Fact {identifier} is written twice.")
            facts[identifier] = {
                "subject": {"kind": group.kind, "id": group.subject}, "predicate": predicate, "value": fact_value(value),
                "evidence": [{"source_id": group.source, "locator": f"{subject_name(group.kind, group.subject)}: {labels[predicate]}"}],
                "approval": _approval(group.owner), "sensitivity": group.sensitivity}
    return facts


def _certifications() -> dict:
    return {
        f"{item.scheme}.{item.kind}.{item.holder}": {
            "scheme": item.scheme, "holder": {"kind": item.kind, "id": item.holder}, "held": item.held, "issuer": item.issuer,
            "scope": {"products": list(item.products)}, "valid_from": item.valid_from, "valid_until": item.valid_until,
            "evidence": [{"source_id": item.document_id()}], "approval": _approval("regulatory")}
        for item in CERTIFICATES}


def _assignments() -> dict:
    return {
        f"{item.person}.{item.role}": {
            "person_id": item.person, "role_id": item.role,
            "attributes": {detail: f"person.{item.person}.person.{stored}"
                           for detail, stored in (("name", "name"), ("email", "email"), ("phone", "phone"), ("role", "function"))},
            "last_used_on": item.last_used_on}
        for item in RESPONSIBILITIES}


def build() -> KnowledgeBase:
    """The complete demo Knowledge; the source documents must already exist."""
    vocabulary = shared_vocabulary()
    people = {identifier: {"name": name, "organization_id": company} for identifier, (name, company) in PEOPLE.items()}
    profiles = {
        identifier: {"label": label, "roles": {role: {"kind": kind, "id": target} for role, (kind, target) in roles.items()}}
        for identifier, (label, roles) in PROFILES.items()}
    return KnowledgeBase.model_validate({
        "$schema": "./knowledge.schema.json", "schema_version": "2.2.0",
        "metadata": {"knowledge_base_id": "demo_coffee_supplier_questionnaires",
                     "title": f"{COMPANY} Supplier Questionnaire Knowledge Base (fictional demo)",
                     "updated_on": UPDATED_ON, "governance": GOVERNANCE, "default_profile": "general_eu_supplier"},
        "catalog": {"entities": ENTITIES, "sites": SITES, "products": PRODUCTS, "customers": CUSTOMERS,
                    "people": people, **vocabulary},
        "profiles": profiles, "sources": _sources(), "facts": _facts(), "certifications": _certifications(),
        "employee_assignments": _assignments(), "intents": all_meanings(vocabulary), "resolution_policy": {}})


def main() -> None:
    write_documents(EVIDENCE)
    path = knowledge_path(DEMO_ROOT)
    knowledge = build()
    path.write_bytes(knowledge_json_bytes(knowledge))
    # The questionnaires and their keys are written from the Knowledge just saved.
    from scripts.demo_company.forms import write_all
    write_all(DEMO_ROOT)
    print(f"Wrote {path.relative_to(PROJECT_ROOT)}: {sum(len(group.values) for group in FACT_GROUPS)} facts, "
          f"{len(knowledge.sources)} sources, {len(knowledge.intents)} meanings")


if __name__ == "__main__":
    main()
