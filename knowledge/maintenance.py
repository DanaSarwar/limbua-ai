"""Local, recoverable knowledge changes with retained audit events.

The live answer source remains knowledge.json. History contains recovery copies,
not alternative answer candidates. Saves and restorations append new events;
explicitly confirmed History deletion removes a selected event and its copies.
No UI, login provider or model is used here.
"""

from contextlib import contextmanager
from datetime import date, datetime, timezone
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory, NamedTemporaryFile
from threading import RLock
from uuid import uuid4

from knowledge.base import _reject_duplicate_keys
from knowledge.changes import (
    collection, knowledge_revision, prepare_change, restricted_fact, RevisionConflictError,
)
from models.knowledge import KnowledgeBase, contract_at_least
from models.maintenance import KnowledgeChangeRequest, Principal, RecordEdit
from knowledge.serialization import canonical_document, knowledge_json_bytes

# Topics change only through a contract migration (their sections), never through an edit.
HISTORY_COLLECTIONS = ("facts", "people", "sources", "products", "employee_roles", "employee_assignments", "intents",
                       "certificates", "entities", "sites", "profiles", "topics", "certifications")


def same_contract(first: str, second: str) -> bool:
    """History restores only within one major contract: 2.x records cannot go back into 1.x shapes."""
    return first.split(".")[0] == second.split(".")[0]


# Developer-only capability for new general question meanings (intents).
EXTEND_MEANINGS = "knowledge.extend_meanings"


class HistoryRecoveryError(ValueError):
    """An interrupted or damaged transaction needs operator inspection."""


class HistoryEventNotFoundError(ValueError):
    """No committed event has that identifier."""


class MaintenancePermissionError(PermissionError):
    """The principal lacks maintenance capabilities (not a filesystem error)."""


_process_lock = RLock()
_event_id = re.compile(r"^[a-f0-9]{32}$")


def _json_bytes(value: dict) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def _decode(data: bytes) -> dict:
    return json.loads(data.decode("utf-8"), object_pairs_hook=_reject_duplicate_keys)


def _sync_directory(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _durable_file(path: Path, data: bytes) -> None:
    with path.open("xb") as target:
        os.chmod(path, 0o600)
        target.write(data)
        target.flush()
        os.fsync(target.fileno())


def _atomic_replace(path: Path, data: bytes) -> None:
    """Put a complete, flushed file in place with one filesystem operation."""
    temporary = None
    try:
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}-", delete=False) as target:
            temporary = Path(target.name)
            target.write(data)
            target.flush()
            os.fsync(target.fileno())
        temporary.replace(path)
        _sync_directory(path.parent)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class KnowledgeMaintenance:
    """Serialize writes, reject stale drafts, and recover interrupted saves.

    A process lock protects threads; flock also protects another local process.
    The directory is created only when saving, not when simply browsing knowledge.
    POSIX locking matches the local macOS/Linux deployment; hosted access is a
    separate design. The adapter supplies a Principal with the local team’s editing permissions.
    """

    def __init__(self, path: Path, *, root: Path):
        self.path = Path(path)
        self.root = Path(root)
        self.history = self.path.parent / "history"

    @contextmanager
    def _locked(self, *, create: bool = False):
        with _process_lock:
            if create and not self.history.exists():
                self.history.mkdir(mode=0o700, exist_ok=True)
                _sync_directory(self.history.parent)
            if not self.history.exists():
                yield
                return
            with (self.history / ".lock").open("a+b") as lock_file:
                os.chmod(lock_file.name, 0o600)
                fcntl.flock(lock_file, fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(lock_file, fcntl.LOCK_UN)

    def _read(self) -> tuple[bytes, KnowledgeBase]:
        raw = self.path.read_bytes()
        try:
            return raw, KnowledgeBase.model_validate(_decode(raw))
        except ValueError as error:
            raise HistoryRecoveryError("Canonical knowledge could not be validated. Inspect the local knowledge file before continuing.") from error

    def _transactions(self) -> list[Path]:
        if not self.history.exists():
            return []
        result = []
        for path in self.history.iterdir():
            if path.name.startswith("."):
                continue  # An unpublished staging directory cannot change knowledge.
            if not _event_id.fullmatch(path.name) or not path.is_dir() or path.is_symlink():
                raise HistoryRecoveryError("Unexpected history files. Inspect data/history before continuing.")
            result.append(path)
        return sorted(result)

    def _event(self, directory: Path) -> tuple[dict, str, str | None]:
        try:
            raw = (directory / "event.json").read_bytes()
            event = _decode(raw)
            if event["format_version"] != 1 or event["id"] != directory.name:
                raise ValueError("Invalid event identity")
            digest = sha256(raw).hexdigest()
            marker_path = directory / "result.json"
            marker = _decode(marker_path.read_bytes()) if marker_path.exists() else None
            if marker and (marker["event_sha256"] != digest or marker["status"] not in {"committed", "aborted"}):
                raise ValueError("Invalid audit marker")
            return event, digest, marker["status"] if marker else None
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise HistoryRecoveryError("A history event is incomplete or damaged. Inspect data/history before continuing.") from error

    def _snapshots(self, directory: Path, event: dict) -> tuple[KnowledgeBase, KnowledgeBase]:
        try:
            models = []
            current_format = True
            for side in ("before", "after"):
                raw = (directory / f"{side}.json").read_bytes()
                model = KnowledgeBase.model_validate(_decode(raw))
                if sha256(raw).hexdigest() != event[f"{side}_sha256"]:
                    raise ValueError("Revision does not match audit event")
                # The file is byte-for-byte what was saved. A different recomputed
                # revision only means the Knowledge model gained defaulted fields since.
                current_format = current_format and knowledge_revision(model) == event[f"{side}_revision"]
                models.append(model)
            before, after = [canonical_document(model) for model in models]
            actual = []
            for name in HISTORY_COLLECTIONS:
                old, new = collection(before, name), collection(after, name)
                for identifier in sorted(old.keys() | new.keys()):
                    if old.get(identifier) != new.get(identifier):
                        actual.append({"collection": name, "identifier": identifier,
                                       "before": old.get(identifier), "after": new.get(identifier)})
            expected = sorted(event["changes"], key=lambda item: (item["collection"], item["identifier"]))
            actual = sorted(actual, key=lambda item: (item["collection"], item["identifier"]))
            if not current_format:
                # Older files read with today's defaults: the same records must have changed,
                # but their contents now include fields the event did not record.
                actual = [(item["collection"], item["identifier"]) for item in actual]
                expected = [(item["collection"], item["identifier"]) for item in expected]
            if actual != expected:
                raise ValueError("Record differences do not match audit event")
            return models[0], models[1]
        except (OSError, ValueError, KeyError, TypeError) as error:
            raise HistoryRecoveryError("Retained knowledge does not match its history event. Restore a checked backup before continuing.") from error

    def _mark(self, directory: Path, digest: str, status: str) -> None:
        _atomic_replace(directory / "result.json", _json_bytes({"status": status, "event_sha256": digest}))

    def _recover(self) -> None:
        if self.history.exists():
            for directory in self.history.iterdir():
                if re.fullmatch(r"\.deleting-[a-f0-9]{32}", directory.name):
                    if directory.is_symlink() or not directory.is_dir():
                        raise HistoryRecoveryError("An interrupted History removal needs operator inspection.")
                    shutil.rmtree(directory)
                    _sync_directory(self.history)
        pending = []
        for directory in self._transactions():
            event, digest, status = self._event(directory)
            if status is None:
                pending.append((directory, event, digest))
        if len(pending) > 1:
            raise HistoryRecoveryError("Multiple interrupted changes need inspection. No knowledge was overwritten.")
        for directory, event, digest in pending:
            self._snapshots(directory, event)
            current = sha256(self.path.read_bytes()).hexdigest()
            if current == event["after_sha256"]:
                self._mark(directory, digest, "committed")
            elif current == event["before_sha256"]:
                self._mark(directory, digest, "aborted")
            else:
                raise HistoryRecoveryError("Knowledge differs from an interrupted save. Inspect data/history; automatic recovery will not overwrite it.")

    def load(self) -> KnowledgeBase:
        with self._locked():
            self._recover()
            return self._read()[1]

    @staticmethod
    def _authorize(principal: Principal, *, restoring: bool = False) -> None:
        if not principal.permits("knowledge.write") or (restoring and not principal.permits("history.restore")):
            raise MaintenancePermissionError("Knowledge maintenance permission is required for this permanent change.")
        if not principal.identifier or not principal.display_name.strip():
            raise ValueError("A named maintainer is required.")

    def _save(self, request: KnowledgeChangeRequest, principal: Principal, *, today: date | None,
              action: str = "change", restores: str | None = None, new_meanings: bool = False) -> dict:
        deleting = any(edit.record is None for edit in request.edits)
        if deleting and (not request.confirmed_deletion or not principal.permits("knowledge.delete")):
            raise MaintenancePermissionError("Confirm permanent record deletion before saving with record delete permission.")
        before_raw, before = self._read()
        request = request.model_copy(deep=True)
        # A browser can never supply somebody else's employee confirmation identity.
        for edit in request.edits:
            if action == "change" and edit.collection == "sources" and edit.create and edit.record and edit.record.get("employee_confirmation"):
                edit.record["employee_confirmation"] = {"actor_name": principal.display_name,
                    "recorded_at": datetime.now(timezone.utc).isoformat(), "explanation": request.reason}
                edit.record["issued_on"] = (today or date.today()).isoformat()
                edit.record["captured_on"] = (today or date.today()).isoformat()
        after, changes = prepare_change(before, request, root=self.root, today=today, restoring=action == "restore",
                                        new_meanings=new_meanings)
        if principal.identity_kind == "local_team":
            from knowledge.employees import validate_contact_holders
            validate_contact_holders(after, today or date.today())
        return self._commit_revision(before_raw, before, after, changes, request, principal, action=action, restores=restores)

    def _commit_revision(self, before_raw: bytes, before: KnowledgeBase, after: KnowledgeBase,
                         changes: list[dict], request: KnowledgeChangeRequest, principal: Principal,
                         *, action: str = "change", restores: str | None = None) -> dict:
        """Publish a validated revision with its recovery data in the existing order."""
        after_raw = knowledge_json_bytes(after)
        event = {"format_version": 1, "id": uuid4().hex,
                 "timestamp": datetime.now(timezone.utc).isoformat(),
                 "actor": {"identifier": principal.identifier, "display_name": principal.display_name,
                           "identity_kind": principal.identity_kind},
                 "reason": request.reason, "action": action, "restores_event": restores,
                 "approved_for_reuse": request.approved_for_reuse,
                 "before_revision": knowledge_revision(before), "after_revision": knowledge_revision(after),
                 "before_sha256": sha256(before_raw).hexdigest(), "after_sha256": sha256(after_raw).hexdigest(),
                 "changes": changes}
        event_raw = _json_bytes(event)
        # Publish a complete recovery record before the live file can change.
        with TemporaryDirectory(dir=self.history, prefix=".pending-") as staging:
            directory = Path(staging)
            _durable_file(directory / "before.json", before_raw)
            _durable_file(directory / "after.json", after_raw)
            _durable_file(directory / "event.json", event_raw)
            _sync_directory(directory)
            destination = self.history / event["id"]
            directory.rename(destination)
            _sync_directory(self.history)
        # Check raw bytes too: an external editor does not honor our lock.
        if self.path.read_bytes() != before_raw:
            raise HistoryRecoveryError("Knowledge changed outside the application during saving. Inspect the pending history event.")
        _atomic_replace(self.path, after_raw)
        self._mark(destination, sha256(event_raw).hexdigest(), "committed")
        return {"revision": event["after_revision"], "event_id": event["id"]}

    def save(self, request: KnowledgeChangeRequest, principal: Principal, *, today: date | None = None) -> dict:
        self._authorize(principal)
        with self._locked(create=True):
            self._recover()
            return self._save(request, principal, today=today)

    def extend_meanings(self, request: KnowledgeChangeRequest, principal: Principal, *, today: date | None = None) -> dict:
        """Developer-reviewed save that may also create new general question meanings.

        The browser grants this capability only to learning after export, after the
        employee confirmed an explained summary of every change (web/learning.py).
        Facts in the same request get
        every normal check (evidence, dates, approval), and History records it.
        """
        self._authorize(principal)
        if not principal.permits(EXTEND_MEANINGS):
            raise MaintenancePermissionError("New question meanings need the developer extension permission.")
        with self._locked(create=True):
            self._recover()
            return self._save(request, principal, today=today, action="extend_meanings", new_meanings=True)

    def migrate_employee_directory(self, expected_revision: str, principal: Principal) -> dict:
        """Explicit developer-approved contract migration, never an automatic read."""
        from knowledge.migration import migrate_employee_directory
        return self._migrate(expected_revision, principal, minimum="1.5.0", label="Employee directory",
                             migrate=lambda before: migrate_employee_directory(before, root=self.root),
                             reason="Developer-approved v0.9.5 shared employee directory migration. "
                                    "Preserve recorded variants and unknown dates.")

    def migrate_topic_sections(self, expected_revision: str, principal: Principal) -> dict:
        """Developer-approved 1.6.0 migration: every topic gets its browsing section."""
        from knowledge.migration import migrate_topic_sections
        return self._migrate(expected_revision, principal, minimum="1.6.0", label="Topic section",
                             migrate=migrate_topic_sections,
                             reason="Developer-approved v1.1 Knowledge migration (2026-11-24): every topic "
                                    "gets one of eight browsing sections; answers are unchanged.")

    def migrate_contract_2(self, expected_revision: str, principal: Principal) -> dict:
        """Developer-approved 2.0.0 migration: certificate records, content-based IDs, person contacts.

        The old -> new fact ID map is kept beside the data for answer keys and reviewers.
        """
        from knowledge.migration import plan_contract_2
        mapping: dict[str, str] = {}

        def migrate(before: KnowledgeBase) -> KnowledgeBase:
            after, id_map, _ = plan_contract_2(before)
            mapping.update(id_map)
            return after
        result = self._migrate(expected_revision, principal, minimum="2.0.0", label="Contract 2.0", migrate=migrate,
                               reason="Developer-approved Knowledge contract 2.0 (2026-11-25): certificates become records, "
                                      "every fact ID says what the fact is, contact details belong to their person. "
                                      "Answers are unchanged.")
        target = self.root / "data" / "migrations" / "contract-2.0.0-fact-ids.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        _atomic_replace(target, _json_bytes({"event_id": result.get("event_id"), "fact_ids": dict(sorted(mapping.items()))}))
        return result

    def migrate_contract_2_1(self, expected_revision: str, principal: Principal) -> dict:
        """Developer-approved 2.1.0 migration: responsibilities may record when they were last used."""
        from knowledge.migration import migrate_contract_2_1
        return self._migrate(expected_revision, principal, minimum="2.1.0", label="Contract 2.1",
                             migrate=migrate_contract_2_1,
                             reason="Developer-approved Knowledge contract 2.1 (2026-11-29): a responsibility may "
                                    "have several current holders; each records when it was last used, and the "
                                    "one used last is filled first. Answers are unchanged.")

    def migrate_contract_2_2(self, expected_revision: str, principal: Principal, default_profile: str) -> dict:
        """Developer-approved 2.2.0 migration: Knowledge names its default setup profile."""
        from knowledge.migration import migrate_contract_2_2
        return self._migrate(expected_revision, principal, minimum="2.2.0", label="Contract 2.2",
                             migrate=lambda before: migrate_contract_2_2(before, default_profile),
                             reason="Developer-approved Knowledge contract 2.2 (2026-12-01): Knowledge names its "
                                    f"default setup ({default_profile}), which the code used to name. "
                                    "Answers are unchanged.")

    def _migrate(self, expected_revision: str, principal: Principal, *, minimum: str, label: str,
                 migrate, reason: str) -> dict:
        """Run one explicit contract migration under the lock, recorded in History."""
        self._authorize(principal)
        with self._locked(create=True):
            self._recover()
            before_raw, before = self._read()
            if knowledge_revision(before) != expected_revision:
                raise RevisionConflictError("Knowledge changed before migration. Review the current data.")
            if contract_at_least(before.schema_version, minimum):
                raise ValueError(f"{label} migration is already complete.")
            after = migrate(before)
            after.metadata.updated_on = date.today()
            old, new = canonical_document(before), canonical_document(after)
            changes = []
            for name in HISTORY_COLLECTIONS:
                previous, current = collection(old, name), collection(new, name)
                for identifier in sorted(previous.keys() | current.keys()):
                    if previous.get(identifier) != current.get(identifier):
                        changes.append({"collection": name, "identifier": identifier,
                                        "before": previous.get(identifier), "after": current.get(identifier)})
            person = next(iter(after.catalog.people))
            request = KnowledgeChangeRequest(expected_revision=expected_revision, reason=reason, approved_for_reuse=True,
                                             edits=[RecordEdit(collection="people", identifier=person,
                                                               record=after.catalog.people[person].model_dump(mode="json"))])
            return self._commit_revision(before_raw, before, after, changes, request, principal, action="migration")

    @staticmethod
    def _restricted(change: dict, versions: tuple[KnowledgeBase, ...]) -> bool:
        identifier, name = change["identifier"], change["collection"]
        if name == "facts":
            return any(restricted_fact(model, identifier) for model in versions)
        if name == "sources":
            return any((identifier in model.sources and model.sources[identifier].confidentiality == "restricted")
                       or any(restricted_fact(model, fid) for fid, fact in model.facts.items()
                              if any(e.source_id == identifier for e in fact.evidence)) for model in versions)
        if name == "employee_assignments":
            return any(identifier in model.employee_assignments and any(restricted_fact(model, fid)
                       for fid in [*model.employee_assignments[identifier].attributes.values(),
                                   *model.employee_assignments[identifier].additional_facts]) for model in versions)
        return False

    def _history_revision(self, knowledge: KnowledgeBase) -> str:
        events = [(path.name, self._event(path)[1:]) for path in self._transactions()]
        return sha256(_json_bytes({"knowledge": knowledge_revision(knowledge), "events": events})).hexdigest()

    def history_snapshot(self) -> dict:
        with self._locked():
            self._recover()
            current = self._read()[1]
            events = []
            for directory in self._transactions():
                event, _, status = self._event(directory)
                if status != "committed":
                    continue
                before, after = self._snapshots(directory, event)
                changes = []
                for change in event["changes"]:
                    restricted = self._restricted(change, (current, before, after))
                    changes.append({**change, "restricted": restricted,
                                    "before": None if restricted else change["before"],
                                    "after": None if restricted else change["after"]})
                redacted = any(change["restricted"] for change in changes)
                events.append({"id": event["id"], "timestamp": event["timestamp"],
                               "actor_name": event["actor"]["display_name"],
                               "identity_kind": event["actor"]["identity_kind"],
                               "reason": None if redacted else event["reason"], "action": event["action"],
                               "revision": event["after_revision"], "changes": changes,
                               "restorable": (not redacted and event["action"] != "migration"
                                              and same_contract(after.schema_version, current.schema_version))})
            return {"revision": knowledge_revision(current),
                    "history_revision": self._history_revision(current),
                    "events": sorted(events, key=lambda event: (event["timestamp"], event["id"]), reverse=True)}

    def delete_history(self, event_id: str, expected_history_revision: str, confirmed: bool, principal: Principal) -> dict:
        """Permanently remove one committed event; never change live knowledge."""
        if not principal.permits("history.delete") or not principal.display_name.strip():
            raise MaintenancePermissionError("History delete permission is required.")
        if not confirmed:
            raise ValueError("Confirm that this History entry and its recovery copies will be permanently deleted.")
        with self._locked():
            self._recover()
            current = self._read()[1]
            if expected_history_revision != self._history_revision(current):
                raise RevisionConflictError("History or knowledge changed. Refresh before deleting this entry.")
            if not _event_id.fullmatch(event_id):
                raise HistoryEventNotFoundError("History event not found.")
            directory = self.history / event_id
            if directory not in self._transactions():
                raise HistoryEventNotFoundError("History event not found.")
            event, _, status = self._event(directory)
            if status != "committed":
                raise ValueError("Only a completed History entry can be deleted.")
            self._snapshots(directory, event)
            staged = self.history / f".deleting-{event_id}"
            directory.rename(staged)
            _sync_directory(self.history)
            shutil.rmtree(staged)
            _sync_directory(self.history)
            return {"revision": knowledge_revision(current), "deleted_event_id": event_id,
                    "message": "History entry and its recovery copies permanently deleted. Current knowledge is unchanged."}

    def _restore_request(self, event_id: str, expected_revision: str, reason: str,
                         approved_for_reuse: bool, confirmed_deletion: bool = False) -> KnowledgeChangeRequest:
        if not _event_id.fullmatch(event_id):
            raise HistoryEventNotFoundError("History event not found.")
        directory = self.history / event_id
        if directory not in self._transactions():
            raise HistoryEventNotFoundError("History event not found.")
        event, _, status = self._event(directory)
        if status != "committed":
            raise HistoryEventNotFoundError("History event not found.")
        if event["action"] == "migration":
            raise ValueError("Use the saved v0.9.4 checkpoint and its matching private data backup to reverse the contract migration.")
        before, after = self._snapshots(directory, event)
        current = self._read()[1]
        if not same_contract(after.schema_version, current.schema_version):
            raise ValueError("This History entry was written in an older Knowledge format. It stays readable but cannot be restored.")
        if knowledge_revision(current) != expected_revision:
            raise RevisionConflictError("Knowledge changed while this restoration was open. Refresh and review it again.")
        edits = []
        for change in event["changes"]:
            if self._restricted(change, (current, before, after)):
                raise ValueError("Restricted history cannot be restored through local editing.")
            present = collection(canonical_document(current), change["collection"])
            if change["before"] is None and change["identifier"] not in present:
                continue
            edits.append(RecordEdit(collection=change["collection"], identifier=change["identifier"],
                                    record=change["before"], create=change["before"] is not None and change["identifier"] not in present))
        if not edits:
            raise ValueError("There are no remaining records from this addition to restore.")
        return KnowledgeChangeRequest(expected_revision=expected_revision, reason=reason,
                                      approved_for_reuse=approved_for_reuse, confirmed_deletion=confirmed_deletion, edits=edits)

    def preview_restore(self, event_id: str, expected_revision: str, reason: str, approved_for_reuse: bool,
                        principal: Principal, *, today: date | None = None, confirmed_deletion: bool = False) -> dict:
        self._authorize(principal, restoring=True)
        with self._locked():
            self._recover()
            request = self._restore_request(event_id, expected_revision, reason, approved_for_reuse)
            current = self._read()[1]
            after, changes = prepare_change(current, request, root=self.root, today=today, restoring=True)
            if principal.identity_kind == "local_team":
                from knowledge.employees import validate_contact_holders
                validate_contact_holders(after, today or date.today())
            return {"revision": knowledge_revision(current), "changes": changes}

    def restore(self, event_id: str, expected_revision: str, reason: str, approved_for_reuse: bool,
                principal: Principal, *, today: date | None = None, confirmed_deletion: bool = False) -> dict:
        self._authorize(principal, restoring=True)
        with self._locked():
            self._recover()
            request = self._restore_request(event_id, expected_revision, reason, approved_for_reuse, confirmed_deletion)
            return self._save(request, principal, today=today, action="restore", restores=event_id)
