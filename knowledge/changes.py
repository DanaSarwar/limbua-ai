"""Validate human changes in memory before a maintenance save is possible.

No model is called here. Existing knowledge models own schema/reference checks;
this module adds the business safeguards required for deliberate maintenance.
"""

from copy import deepcopy
from datetime import date
from hashlib import sha256
import json
from pathlib import Path

from knowledge.base import _unusable_source_ids
from knowledge.browser import knowledge_snapshot, source_file
from models.knowledge import IntentDefinition, KnowledgeBase, contract_at_least
from models.maintenance import KnowledgeChangeRequest, RecordEdit
from knowledge.serialization import canonical_document


class RevisionConflictError(ValueError):
    """The user reviewed a different knowledge revision."""


def knowledge_revision(knowledge: KnowledgeBase) -> str:
    data = canonical_document(knowledge)
    return sha256(json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


# Collections at the top level of the Knowledge file; the others live in its catalog.
TOP_LEVEL_COLLECTIONS = {"facts", "sources", "employee_assignments", "intents", "profiles", "certifications"}
# Companies, sites and setup profiles decide how every questionnaire is set up.
SETUP_COLLECTIONS = {"entities", "sites", "profiles"}


def collection(document: dict, name: str) -> dict:
    return document.get(name, {}) if name in TOP_LEVEL_COLLECTIONS else document["catalog"].get(name, {})


def restricted_certification(knowledge: KnowledgeBase, identifier: str) -> bool:
    certification = knowledge.certifications.get(identifier)
    return bool(certification and (certification.sensitivity == "restricted" or any(
        knowledge.sources[item.source_id].confidentiality == "restricted" for item in certification.evidence)))


def restricted_fact(knowledge: KnowledgeBase, identifier: str) -> bool:
    fact = knowledge.facts.get(identifier)
    return bool(fact and (fact.sensitivity == "restricted" or any(
        knowledge.sources[item.source_id].confidentiality == "restricted"
        for item in fact.evidence)))


def prepare_change(before: KnowledgeBase, request: KnowledgeChangeRequest,
                   *, root: Path, today: date | None = None, restoring: bool = False,
                   new_meanings: bool = False) -> tuple[KnowledgeBase, list[dict]]:
    """Return a fully validated copy plus exact record-level changes.

    ``new_meanings`` is the developer-reviewed extension path: it may create
    new general question meanings (intents). Existing meanings stay protected.
    """
    if request.expected_revision != knowledge_revision(before):
        raise RevisionConflictError("Knowledge changed while this draft was open. Refresh and review it again.")
    today = today or date.today()
    original = canonical_document(before)
    document = deepcopy(original)
    seen = set()
    for edit in request.edits:
        if not contract_at_least(before.schema_version, "1.5.0") and edit.collection in {"employee_roles", "employee_assignments", "intents"}:
            raise ValueError("Shared employee editing requires the approved 1.5.0 knowledge migration.")
        if edit.collection == "facts" and before.is_derived_fact(edit.identifier):
            raise ValueError("This status comes from a certificate record. Edit the certificate instead.")
        key = (edit.collection, edit.identifier)
        if key in seen:
            raise ValueError("A record can appear only once in a change.")
        seen.add(key)
        old = collection(original, edit.collection).get(edit.identifier)
        if edit.create and old is not None:
            raise ValueError("That identifier already exists. Choose another identifier for the new record.")
        if not edit.create and old is None:
            raise ValueError("The record no longer exists. Refresh before editing.")
        if edit.collection == "facts" and restricted_fact(before, edit.identifier):
            raise ValueError("Restricted facts cannot be edited through local editing.")
        if edit.collection == "certifications" and restricted_certification(before, edit.identifier):
            raise ValueError("Restricted certificates cannot be edited through local editing.")
        if edit.collection == "sources" and old and old["confidentiality"] == "restricted":
            raise ValueError("Restricted sources cannot be edited through local editing.")
        if edit.collection == "employee_assignments" and old and any(
                restricted_fact(before, fid) for fid in [*old["attributes"].values(), *old["additional_facts"]]):
            raise ValueError("Restricted assignments cannot be changed through local editing.")
        if edit.record is None:
            if edit.create:
                raise ValueError("A deletion cannot also create a record.")
            collection(document, edit.collection).pop(edit.identifier)
            continue
        if edit.collection == "facts" and old:
            for field in ("subject", "predicate"):
                if edit.record.get(field) != old[field]:
                    raise ValueError("An existing fact's subject and meaning cannot be reassigned. Create a separate fact.")
            if contract_at_least(before.schema_version, "2.0.0") and edit.record.get("scope", old["scope"]) != old["scope"]:
                raise ValueError("A fact limited to something else is a different fact (contract 2.0). Create a separate fact.")
            if old["predicate"].startswith("contact.") and edit.record.get("scope", {}) != old["scope"]:
                raise ValueError("Contact scope must stay unchanged until the company confirms its responsibilities.")
            if edit.record.get("value", {}).get("type") != old["value"]["type"]:
                raise ValueError("An existing fact's value type cannot be changed.")
            new_value = edit.record.get("value", {})
            old_value = old["value"]
            if (new_value.get("data") != old_value["data"] and old_value.get("display")
                    and new_value.get("display") == old_value["display"]):
                raise ValueError("Update or clear approved display wording when changing the stored value.")
        if edit.collection == "certifications" and old:
            for field in ("scheme", "holder"):
                if edit.record.get(field) != old[field]:
                    raise ValueError("A certificate's standard and holder cannot be reassigned. Add a separate certificate.")
        collection(document, edit.collection)[edit.identifier] = deepcopy(edit.record)

    document["metadata"]["updated_on"] = today.isoformat()
    after = KnowledgeBase.model_validate(document)
    validated = canonical_document(after)
    unavailable_sources = _unusable_source_ids(after, today)
    changes = []
    for edit in request.edits:
        old = collection(original, edit.collection).get(edit.identifier)
        new = collection(validated, edit.collection).get(edit.identifier)
        if old == new:
            continue
        if edit.collection in SETUP_COLLECTIONS and not restoring and not request.approved_for_reuse:
            # Adding, changing or removing a company, site or profile changes every later setup.
            raise ValueError("Confirm the company, site or setup change for reuse before saving.")
        if new is None:
            if edit.collection == "intents" and not restoring and (not old["selector"].get("employee_role")
                    or old["selector"]["employee_role"] in after.catalog.employee_roles):
                raise ValueError("Delete contact mappings only together with their unused responsibility.")
            changes.append({"collection": edit.collection, "identifier": edit.identifier, "before": old, "after": None})
            continue
        if edit.collection == "facts":
            _check_fact(after, after.facts[edit.identifier], old, new, before=before, request=request, today=today,
                        root=root, unavailable_sources=unavailable_sources)
        if edit.collection == "certifications":
            if not request.approved_for_reuse and after.certifications[edit.identifier].approval.status == "approved":
                raise ValueError("Explicitly approve this sourced certificate for reuse before saving it as approved.")
            # The derived status (and issuer) facts get exactly the checks an edited fact gets.
            for fact_id, fact in after.certifications[edit.identifier].derived_facts(edit.identifier).items():
                _check_fact(after, fact, None, None, before=before, request=request, today=today,
                            root=root, unavailable_sources=unavailable_sources)
        if edit.collection == "people" and old and old["organization_id"] != new["organization_id"]:
            raise ValueError("Reassigning an employee's organization needs a separate reviewed identity change.")
        if edit.collection == "people" and old and old["name"] != new["name"] and not contract_at_least(before.schema_version, "1.5.0"):
            raise ValueError("An existing person's identity is retained. Correct sourced name/contact facts separately; identity changes need review.")
        if edit.collection == "people" and old and old["name"] != new["name"] and contract_at_least(before.schema_version, "1.5.0") and not restoring:
            if not request.approved_for_reuse or not any(
                    fact.subject.kind == "person" and fact.subject.id == edit.identifier and fact.predicate == "person.name"
                    and fact.value.data == new["name"] and fact.approval.status == "approved" for fact in after.facts.values()):
                raise ValueError("Confirm an employee name change together with that person's sourced name fact.")
        if edit.collection in {"people", "products", "sources", "entities", "sites", "profiles"}:
            label = {"sources": new.get("title"), "profiles": new.get("label")}.get(edit.collection, new.get("name"))
            if not (label or "").strip():
                raise ValueError("A record needs a non-empty name or title.")
        if edit.collection == "sources":
            if new["confidentiality"] == "restricted":
                raise ValueError("Restricted sources require a separate restricted-data maintenance policy.")
            # Renewals and replacement documents must not change the identity of
            # evidence already used by approved facts (including test statuses).
            identity_fields = ("locator", "issuer", "revision", "issued_on", "valid_until",
                               "file_hash_sha256", "supersedes", "confidentiality", "employee_confirmation")
            changed_identity = {field for field in identity_fields if old and old.get(field) != new.get(field)}
            if changed_identity == {"file_hash_sha256"}:
                if not request.approved_for_reuse:
                    raise ValueError("Confirm the verified evidence checksum before saving.")
                if restoring and old["file_hash_sha256"] and new["file_hash_sha256"] is None:
                    pass  # A validated History restore can undo checksum registration.
                elif old["file_hash_sha256"] is None and new["file_hash_sha256"]:
                    path = source_file(after, edit.identifier, root)
                    if path is None or sha256(path.read_bytes()).hexdigest() != new["file_hash_sha256"].lower():
                        raise ValueError("The checksum must match the existing permitted evidence file.")
                else:
                    raise ValueError("A registered checksum cannot be replaced or removed; register replacement evidence separately.")
            elif changed_identity:
                raise ValueError("Register replacement or corrected evidence as a new source, then review the affected fact references.")
        if edit.collection == "certificates" and not restoring:
            if not request.approved_for_reuse:
                raise ValueError("Confirm the certificate names and existing status links for reuse before saving.")
        if edit.collection == "intents" and not restoring:
            description_only = old is not None and all(
                old[field] == new[field] for field in old if field != "description")
            if description_only:
                if not request.approved_for_reuse:
                    raise ValueError("Confirm the question-meaning explanation for reuse before saving.")
                if not new["description"] or not new["description"].strip():
                    raise ValueError("A question-meaning explanation must be non-empty.")
            elif new_meanings and old is None and not after.intents[edit.identifier].selector.employee_role:
                if not request.approved_for_reuse:
                    raise ValueError("Confirm the new question meaning for reuse before saving.")
            else:
                role_id = after.intents[edit.identifier].selector.employee_role
                if old or not role_id or role_id in before.catalog.employee_roles:
                    raise ValueError("General question mappings cannot be edited through employee maintenance.")
                from knowledge.employees import role_intents
                role = after.catalog.employee_roles[role_id]
                generated = role_intents(role_id, role.name, role.aliases).get(edit.identifier)
                if not generated or after.intents[edit.identifier] != IntentDefinition.model_validate(generated):
                    raise ValueError("New responsibilities use only their generated contact question mappings.")
        if edit.collection == "employee_roles":
            if old and not restoring and old != new:
                raise ValueError("Responsibility vocabulary is retained. Add a separate responsibility or delete an unused one.")
            if not new["name"].strip():
                raise ValueError("A responsibility needs a non-empty name.")
            if not old and not restoring:
                from knowledge.employees import role_intents
                for intent_id, intent in role_intents(edit.identifier, new["name"], new["aliases"]).items():
                    if after.intents.get(intent_id) != IntentDefinition.model_validate(intent):
                        raise ValueError("A new responsibility needs its complete generated contact question mappings.")
        if edit.collection == "employee_assignments":
            if not request.approved_for_reuse:
                raise ValueError("Confirm employee responsibility changes before saving them.")
            assignment = after.employee_assignments[edit.identifier]
            if old and not restoring and any(old[field] != new[field] for field in ("person_id", "role_id", "attributes", "additional_facts")):
                raise ValueError("Retain the recorded contact bundle. Confirm a new employee assignment instead.")
            if not old and not restoring and any(after.facts[fid].subject.kind != "person" for fid in assignment.attributes.values()):
                raise ValueError("New employee assignments need that person's own confirmed contact facts.")
            if any(restricted_fact(after, fid) for fid in [*assignment.attributes.values(), *assignment.additional_facts]):
                raise ValueError("Restricted assignments cannot be changed through local editing.")
        changes.append({"collection": edit.collection, "identifier": edit.identifier,
                        "before": old, "after": new})

    if not changes:
        raise ValueError("There are no changes to save.")
    # An inactive catalog entry alone does not retire entity-scoped contacts.
    snapshot = knowledge_snapshot(before, root=root, as_of=today)
    for edit in request.edits:
        if edit.collection != "people" or edit.record is None or edit.record.get("active", True):
            continue
        person_key = f"people.{edit.identifier}"
        for entry in snapshot["entries"]:
            if person_key not in entry["related"].get("catalog", []):
                continue
            for key in entry["fact_keys"]:
                fact = after.facts[key.removeprefix("facts.")]
                if fact.approval.status != "retired":
                    raise ValueError("Archive the employee together with their active fact assignments.")
    return after, changes


def _check_fact(after: KnowledgeBase, fact, old: dict | None, new: dict | None, *, before: KnowledgeBase,
                request: KnowledgeChangeRequest, today: date, root: Path, unavailable_sources: set[str]) -> None:
    """Business safeguards for one changed fact (also used for certificate-derived facts)."""
    if fact.sensitivity == "restricted":
        raise ValueError("Restricted facts require a separate restricted-data maintenance policy.")
    if not any(intent.selector.predicate == fact.predicate for intent in after.intents.values()):
        raise ValueError("Choose an existing question meaning; new intent definitions need a separate reviewed extension.")
    for intent in after.intents.values():
        if intent.selector.predicate != fact.predicate:
            continue
        permitted = {"text", "enum", "quantity", "date"} if intent.response_type == "text" else {intent.response_type}
        if intent.response_type != "choice" and fact.value.type not in permitted:
            raise ValueError("The fact's value type must match its existing question mappings.")
    if fact.value.type in {"text", "enum", "date"} and (
            not isinstance(fact.value.data, str) or not fact.value.data.strip()):
        raise ValueError("Text and date facts need a non-empty string value.")
    if fact.value.type == "date":
        try:
            date.fromisoformat(fact.value.data)
        except ValueError:
            raise ValueError("Date facts need an ISO date (YYYY-MM-DD).") from None
    if fact.approval.status == "approved":
        if fact.value.type in {"list", "object"} and not fact.value.data:
            raise ValueError("An approved structured answer cannot be empty.")
        if not request.approved_for_reuse:
            raise ValueError("Explicitly approve this sourced change for reuse before saving an approved fact.")
        closing_period = bool(contract_at_least(before.schema_version, "1.5.0") and fact.subject.kind == "person"
            and fact.predicate in {"person.name", "person.email", "person.phone", "person.function"}
            and old and old["value"] == new["value"] and old["evidence"] == new["evidence"]
            and old["approval"] == new["approval"] and old["scope"] == new["scope"]
            and old["valid_from"] == new["valid_from"] and new["valid_until"]
            and (not old["valid_until"] or new["valid_until"] < old["valid_until"]))
        if not closing_period and fact.approval.verified_on > today:
            raise ValueError("Approval cannot be dated in the future.")
        update_due = fact.update_due()
        out_of_date = (fact.valid_until and fact.valid_until < today) or (update_due and update_due < today)
        if not closing_period and out_of_date:
            raise ValueError("An expired or overdue fact cannot be newly approved for current reuse.")
        for evidence in fact.evidence:
            source = after.sources[evidence.source_id]
            if source.confidentiality == "restricted":
                raise ValueError("Restricted evidence cannot support an approved change.")
            if source.employee_confirmation and (fact.predicate not in {"person.name", "person.email", "person.phone", "person.function"}
                    and not (fact.predicate.startswith("contact.") and fact.predicate.rsplit(".", 1)[-1] in {"name", "email", "phone", "role"})):
                raise ValueError("Employee confirmation cannot approve unrelated company claims.")
            if evidence.purpose == "supporting":
                if not closing_period and evidence.source_id in unavailable_sources:
                    raise ValueError("Supporting evidence must be issued, current and not superseded.")
                if not evidence.locator or not evidence.locator.strip():
                    raise ValueError("Add a precise page or section locator for supporting evidence.")
                if not closing_period and not source.employee_confirmation and source_file(after, evidence.source_id, root) is None:
                    raise ValueError("Provide the supporting source file locally before approving this change.")


def employee_archive_edits(knowledge: KnowledgeBase, entry_key: str, *, root: Path) -> list[RecordEdit]:
    """Derive all assignments from the server's corroborated employee projection."""
    snapshot = knowledge_snapshot(knowledge, root=root)
    entry = next((item for item in snapshot["entries"]
                  if item["key"] == entry_key and item["kind"] == "employee"), None)
    if entry is None:
        raise ValueError("Select an existing employee profile to archive.")
    edits = []
    for key in entry["fact_keys"]:
        identifier = key.removeprefix("facts.")
        record = knowledge.facts[identifier].model_dump(mode="json")
        record["approval"]["status"] = "retired"
        edits.append(RecordEdit(collection="facts", identifier=identifier, record=record))
    for key in dict.fromkeys(entry["related"].get("catalog", [])):
        identifier = key.removeprefix("people.")
        record = knowledge.catalog.people[identifier].model_dump(mode="json")
        record["active"] = False
        edits.append(RecordEdit(collection="people", identifier=identifier, record=record))
    if not edits:
        raise ValueError("This profile has no active assignments to archive.")
    return edits
