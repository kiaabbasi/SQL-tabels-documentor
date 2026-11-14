"""In-memory state of the documentor background jobs.

The jobs run inside the API process (Starlette ``BackgroundTasks``), so their
state lives here too: a plain dict guarded by a lock, because the job thread
writes while request threads read. Nothing is persisted — a restart forgets
every job, and with several uvicorn workers each worker only sees its own.

Two kinds of job live here:

* a per-table job (``create``) that streams one LLM answer, and
* a batch job (``create_batch``) that documents every field without a
  description, keeping progress, a per-field log and a cooperative stop flag.
"""

import threading
import uuid

PENDING = "pending"
RUNNING = "running"
COMPLETED = "completed"
FAILED = "failed"
STOPPED = "stopped"

_ACTIVE = (PENDING, RUNNING)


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

    # -- batch jobs ("document every field") --------------------------------

    def create_batch(self) -> str | None:
        """Register the PENDING batch job, or return None when one is active.

        There is only ever one batch job: starting a new run drops the previous
        (finished) one. Two runs cannot overlap, so this also prevents two
        requests from documenting the same fields in parallel.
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
                "total_fields": 0,
                "done": 0,
                "failed": 0,
                "current_table": None,
                "current_field": None,
                "consecutive_errors": 0,
                "stop_requested": False,
                "log": [],
                "error": None,
            }

            return job_id

    def start_batch(self, job_id: str) -> None:
        self._set_status(job_id, RUNNING)

    def set_batch_total(self, job_id: str, total_fields: int) -> None:
        """Record how many field rows the batch found once the worker has them."""
        with self._lock:
            job = self._batch(job_id)
            if job is not None:
                job["total_fields"] = total_fields

    def set_batch_current(
        self,
        job_id: str,
        table_name: str | None,
        field_name: str | None,
    ) -> None:
        """Record the field and table being documented right now."""
        with self._lock:
            job = self._batch(job_id)
            if job is not None:
                job["current_table"] = table_name
                job["current_field"] = field_name

    def record_batch_field(
        self,
        job_id: str,
        table_name: str | None,
        field_name: str | None,
        status: str,
        table_job_id: str | None,
        error: str | None = None,
    ) -> None:
        """Append one finished field to the log and update the counters."""
        with self._lock:
            job = self._batch(job_id)
            if job is None:
                return

            job["log"].append(
                {
                    "table": table_name,
                    "field": field_name,
                    "status": status,
                    "job_id": table_job_id,
                    "error": error,
                }
            )
            job["done"] += 1
            job["current_table"] = None
            job["current_field"] = None

            if status == FAILED:
                job["failed"] += 1
                job["consecutive_errors"] += 1
            else:
                job["consecutive_errors"] = 0

    def request_batch_stop(self, job_id: str | None = None) -> dict | None:
        """Ask the batch worker to stop; returns the job snapshot or None.

        The flag is cooperative: the worker finishes the field it is on, then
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
        with self._lock:
            job = self._batch(job_id)
            if job is not None:
                job["status"] = COMPLETED
                job["current_table"] = None
                job["current_field"] = None

    def stop_batch(self, job_id: str, reason: str) -> None:
        """Mark a batch as stopped by request (not a failure)."""
        with self._lock:
            job = self._batch(job_id)
            if job is not None:
                job["status"] = STOPPED
                job["error"] = reason
                job["current_table"] = None
                job["current_field"] = None

    def fail_batch(self, job_id: str, error: str) -> None:
        with self._lock:
            job = self._batch(job_id)
            if job is not None:
                job["status"] = FAILED
                job["error"] = error
                job["current_table"] = None
                job["current_field"] = None

    def get_batch(self, job_id: str | None = None) -> dict | None:
        """Snapshot of the batch job with progress, stop flag and log, or None.

        Without an id it returns the one current batch job.
        """
        with self._lock:
            job = self._batch(job_id)

            return None if job is None else self._batch_snapshot(job)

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
            "total_fields": job["total_fields"],
            "done": job["done"],
            "remaining": max(job["total_fields"] - job["done"], 0),
            "failed": job["failed"],
            "current_table": job["current_table"],
            "current_field": job["current_field"],
            "consecutive_errors": job["consecutive_errors"],
            "stop_requested": job["stop_requested"],
            "error": job["error"],
            "log": [dict(entry) for entry in job["log"]],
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

            return {
                "job_id": job["job_id"],
                "table": job["table"],
                "status": job["status"],
                "result": "".join(job["chunks"]) or None,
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
