"""In-memory state of the documentor background jobs.

The jobs run inside the API process (Starlette ``BackgroundTasks``), so their
state lives here too: a plain dict guarded by a lock, because the job thread
writes while request threads read. Nothing is persisted — a restart forgets
every job, and with several uvicorn workers each worker only sees its own.

Two kinds of job live here:

* a per-table job (``create``) that streams one LLM answer, and
* a batch job (``create_batch``) that documents every table that still has
  fields without a description. It works in batches (one page of the
  ``/tables/fields/without-description/`` list at a time), one table after the
  other, and keeps progress counters, a per-table log and a cooperative stop
  flag. Everything it records is served by ``GET /documentor/all/``.
"""

import threading
import uuid
from datetime import datetime, timezone

PENDING = "pending"
RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"
STOPPED = "stopped"

_ACTIVE = (PENDING, RUNNING)


def _now() -> str:
    """UTC timestamp for the status endpoint, e.g. ``2026-11-28T10:15:30+00:00``."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class JobRegistry:
    """Thread-safe ``job_id -> job`` map."""

    def __init__(self) -> None:
        self._jobs: dict[str, dict] = {}
        self._lock = threading.Lock()

    def create(self, table_name: str) -> str:
        """Register a PENDING job for ``table_name`` and return its id."""
        job_id = uuid.uuid4().hex

        with self._lock:
            self._jobs[job_id] = {
                "job_id": job_id,
                "kind": "table",
                "table": table_name,
                "status": PENDING,
                "chunks": [],
                "error": None,
            }

        return job_id

    # -- batch job ("document every table with undocumented fields") --------

    def create_batch(self) -> str | None:
        """Register the PENDING batch job, or return None when one is active.

        There is only ever one batch job: starting a new run drops the previous
        (finished) one. Two runs cannot overlap, so this also prevents two
        requests from documenting the same tables in parallel.
        """
        with self._lock:
            for job in self._jobs.values():
                if job.get("kind") == "batch" and job["status"] in _ACTIVE:
                    return None

            for key in [
                key for key, job in self._jobs.items() if job.get("kind") == "batch"
            ]:
                del self._jobs[key]

            job_id = uuid.uuid4().hex
            self._jobs[job_id] = {
                "job_id": job_id,
                "kind": "batch",
                "status": PENDING,
                "started_at": None,
                "finished_at": None,
                "batches": 0,
                "batch_size": 0,
                "batch_position": 0,
                "tables_done": 0,
                "tables_failed": 0,
                "fields_saved": 0,
                "current_table": None,
                "consecutive_errors": 0,
                "stop_requested": False,
                "log": [],
                "error": None,
            }

            return job_id

    def start_batch(self, job_id: str) -> None:
        with self._lock:
            job = self._batch(job_id)
            if job is not None:
                job["status"] = RUNNING
                job["started_at"] = _now()

    def set_batch_progress(
        self, job_id: str, batches: int, batch_size: int
    ) -> None:
        """Record that batch number ``batches`` (``batch_size`` tables) began."""
        with self._lock:
            job = self._batch(job_id)
            if job is not None:
                job["batches"] = batches
                job["batch_size"] = batch_size
                job["batch_position"] = 0

    def set_batch_current(
        self,
        job_id: str,
        table_name: str | None,
        position: int = 0,
    ) -> None:
        """Record the table being documented right now and its place in the batch."""
        with self._lock:
            job = self._batch(job_id)
            if job is not None:
                job["current_table"] = table_name
                job["batch_position"] = position

    def record_batch_table(
        self,
        job_id: str,
        table_name: str,
        status: str,
        table_job_id: str | None,
        saved_fields: list[str] | None = None,
        missing_fields: list[str] | None = None,
        error: str | None = None,
    ) -> None:
        """Append one finished table to the log and update the counters.

        ``saved_fields`` are the fields whose description was written to
        ``MIS_TableFields``; ``missing_fields`` were undocumented but the LLM
        answer did not describe them. ``table_job_id`` is the per-table job
        whose full LLM answer is served by ``GET /documentor/jobs/{job_id}/``.
        """
        saved = list(saved_fields or [])
        missing = list(missing_fields or [])

        with self._lock:
            job = self._batch(job_id)
            if job is None:
                return

            job["log"].append(
                {
                    "time": _now(),
                    "table": table_name,
                    "status": status,
                    "job_id": table_job_id,
                    "saved_fields": saved,
                    "missing_fields": missing,
                    "error": error,
                }
            )
            job["tables_done"] += 1
            job["fields_saved"] += len(saved)
            job["current_table"] = None
            job["batch_position"] = 0

            if status == FAILED:
                job["tables_failed"] += 1
                job["consecutive_errors"] += 1
            else:
                job["consecutive_errors"] = 0

    def request_batch_stop(self, job_id: str | None = None) -> dict | None:
        """Ask the batch worker to stop; returns the job snapshot or None.

        The flag is cooperative: the worker finishes the table it is on, then
        stops before the next one. Idempotent for a finished job. Without an id
        it targets the one current batch job.
        """
        with self._lock:
            job = self._batch(job_id)
            if job is None:
                return None

            if job["status"] in _ACTIVE:
                job["stop_requested"] = True

            return self._batch_snapshot(job)

    def batch_stop_requested(self, job_id: str) -> bool:
        with self._lock:
            job = self._batch(job_id)

            return job is not None and job["stop_requested"]

    def complete_batch(self, job_id: str) -> None:
        self._finish_batch(job_id, COMPLETED, None)

    def stop_batch(self, job_id: str, reason: str) -> None:
        """Mark a batch as stopped by request (not a failure)."""
        self._finish_batch(job_id, STOPPED, reason)

    def fail_batch(self, job_id: str, error: str) -> None:
        self._finish_batch(job_id, FAILED, error)

    def get_batch(self, job_id: str | None = None) -> dict | None:
        """Snapshot of the batch job with progress, stop flag and log, or None.

        Without an id it returns the one current batch job.
        """
        with self._lock:
            job = self._batch(job_id)

            return None if job is None else self._batch_snapshot(job)

    def _finish_batch(self, job_id: str, status: str, error: str | None) -> None:
        with self._lock:
            job = self._batch(job_id)
            if job is not None:
                job["status"] = status
                job["error"] = error
                job["finished_at"] = _now()
                job["current_table"] = None
                job["batch_position"] = 0

    def _batch(self, job_id: str | None = None) -> dict | None:
        if job_id is None:
            for job in self._jobs.values():
                if job.get("kind") == "batch":
                    return job

            return None

        job = self._jobs.get(job_id)

        return job if job is not None and job.get("kind") == "batch" else None

    @staticmethod
    def _batch_snapshot(job: dict) -> dict:
        return {
            "status": job["status"],
            "started_at": job["started_at"],
            "finished_at": job["finished_at"],
            "batches": job["batches"],
            "batch_size": job["batch_size"],
            "batch_position": job["batch_position"],
            "tables_done": job["tables_done"],
            "tables_failed": job["tables_failed"],
            "fields_saved": job["fields_saved"],
            "current_table": job["current_table"],
            "consecutive_errors": job["consecutive_errors"],
            "stop_requested": job["stop_requested"],
            "error": job["error"],
            "log": [
                {
                    **entry,
                    "saved_fields": list(entry["saved_fields"]),
                    "missing_fields": list(entry["missing_fields"]),
                }
                for entry in job["log"]
            ],
        }

    def start(self, job_id: str) -> None:
        self._set_status(job_id, RUNNING)

    def append(self, job_id: str, text: str) -> None:
        """Keep one streamed chunk, so a RUNNING job already has a partial result."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job["chunks"].append(text)

    def complete(self, job_id: str) -> None:
        self._set_status(job_id, COMPLETED)

    def fail(self, job_id: str, error: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job["status"] = FAILED
                job["error"] = error

    def get(self, job_id: str) -> dict | None:
        """Snapshot of one per-table job (``result`` joined from its chunks).

        A batch job id returns None here: it has its own shape, served by
        ``get_batch``.
        """
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.get("kind") == "batch":
                return None

            result = "".join(job["chunks"])

            return {
                "job_id": job["job_id"],
                "table": job["table"],
                "status": job["status"],
                "result": result if job["chunks"] else None,
                "error": job["error"],
            }

    def clear(self) -> None:
        """Forget every job (tests)."""
        with self._lock:
            self._jobs.clear()

    def _set_status(self, job_id: str, status: str) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is not None:
                job["status"] = status


registry = JobRegistry()