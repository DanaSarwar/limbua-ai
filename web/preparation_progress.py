"""Short-lived, value-free status for an existing upload request.

This is polling metadata, not a background job or durable questionnaire history.
The upload request still owns preparation, cancellation and review creation.
"""

from dataclasses import asdict, dataclass, field
from threading import Lock
from time import monotonic
from typing import Literal
from uuid import UUID

from models.processing import PreparationProgress, ProgressCallback


@dataclass
class _Run:
    started_at: float
    progress: PreparationProgress = field(default_factory=lambda: PreparationProgress("preparing", "upload"))
    state: Literal["running", "complete", "failed", "canceled"] = "running"
    finished_at: float | None = None


class PreparationProgressStore:
    """Thread-safe progress snapshots for concurrent preparation and polling."""

    def __init__(self, *, retention_seconds: float = 600, max_entries: int = 128):
        self._runs: dict[str, _Run] = {}
        self._lock = Lock()
        self._retention_seconds = retention_seconds
        self._max_entries = max_entries

    def _cleanup(self, now: float) -> None:
        expired = [identifier for identifier, run in self._runs.items()
                   if run.finished_at is not None and now - run.finished_at >= self._retention_seconds]
        for identifier in expired:
            del self._runs[identifier]

    def start(self, identifier: str) -> ProgressCallback:
        if str(UUID(identifier)) != identifier:
            raise ValueError("Invalid preparation ID.")
        with self._lock:
            now = monotonic()
            self._cleanup(now)
            if identifier in self._runs:
                raise FileExistsError("Preparation ID already used.")
            if len(self._runs) >= self._max_entries:
                raise RuntimeError("Too many preparations. Retry shortly.")
            self._runs[identifier] = _Run(now)
        return lambda progress: self.update(identifier, progress)

    def update(self, identifier: str, progress: PreparationProgress) -> None:
        with self._lock:
            run = self._runs.get(identifier)
            if run is not None and run.state == "running":
                run.progress = progress

    def finish(self, identifier: str, state: Literal["complete", "failed", "canceled"]) -> None:
        with self._lock:
            run = self._runs.get(identifier)
            if run is not None and run.state == "running":
                run.state = state
                run.finished_at = monotonic()

    def snapshot(self, identifier: str) -> dict | None:
        with self._lock:
            now = monotonic()
            self._cleanup(now)
            run = self._runs.get(identifier)
            if run is None:
                return None
            return {**asdict(run.progress), "state": run.state,
                    "elapsed_seconds": round((run.finished_at if run.finished_at is not None else now)
                                             - run.started_at, 3)}
