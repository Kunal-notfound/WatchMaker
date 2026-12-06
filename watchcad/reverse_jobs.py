"""In-memory progress/cancel/failure tracking for reverse-engineering jobs.

This is deliberately not a durable queue.  Jobs are process-local, cooperative
and cancellable; every state transition is mirrored into the existing
``analysis_reports`` table through a caller-supplied persistence callback, so
intermediate results and terminal status survive a browser refresh.  A worker
must call ``job.progress`` / ``job.checkpoint`` for cancellation to be observed.
"""

from __future__ import annotations

import math
import threading
import time
import traceback
from typing import Any, Callable

from .agent.context import AgentCancelled, AgentTimeout, RunControl

JOB_SCHEMA_VERSION = 1
JOB_STATUSES = ("queued", "running", "succeeded", "failed", "cancelled")
TERMINAL_STATUSES = ("succeeded", "failed", "cancelled")


class JobError(ValueError):
    """Raised for an invalid job request."""


def new_job_id(prefix: str = "job") -> str:
    import uuid
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class Job:
    """One cancellable, inspectable unit of work."""

    def __init__(self, job_id: str, session_id: str, kind: str,
                 payload: dict | None = None, *, timeout_s: float = 300.0):
        self.id = str(job_id)
        self.session_id = str(session_id)
        self.kind = str(kind or "job")
        self.payload: dict = dict(payload or {})
        self.status = "queued"
        self.progress_value = 0.0
        self.stage = "queued"
        self.message = "waiting to start"
        self.result: dict = {}
        self.error = ""
        self.created_at = round(time.time(), 3)
        self.updated_at = self.created_at
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self.control = RunControl(timeout_s=max(1.0, float(timeout_s or 300.0)))
        self._lock = threading.RLock()

    @property
    def terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES

    def to_dict(self) -> dict:
        with self._lock:
            return {
                "schema_version": JOB_SCHEMA_VERSION,
                "id": self.id,
                "session_id": self.session_id,
                "kind": self.kind,
                "status": self.status,
                "progress": round(self.progress_value, 4),
                "stage": self.stage,
                "message": self.message,
                "result": dict(self.result),
                "error": self.error,
                "created_at": self.created_at,
                "updated_at": self.updated_at,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "cancellable": not self.terminal,
            }

    def progress(self, value: Any, stage: str = "", message: str = "",
                 *, result: dict | None = None) -> None:
        """Record cooperative progress and abort if cancelled or timed out."""
        self.checkpoint()
        try:
            number = float(value)
        except (TypeError, ValueError):
            number = self.progress_value
        if not math.isfinite(number):
            number = self.progress_value
        with self._lock:
            self.progress_value = round(max(0.0, min(1.0, number)), 4)
            if stage:
                self.stage = str(stage)[:120]
            if message:
                self.message = str(message)[:240]
            if result is not None:
                self.result = dict(result)
            self.updated_at = round(time.time(), 3)

    def checkpoint(self) -> None:
        self.control.check()


class JobManager:
    """Registry of process-local jobs with persisted status snapshots."""

    def __init__(self, persist: Callable[[dict], None] | None = None):
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._persist = persist

    def register(self, job: Job) -> Job:
        with self._lock:
            self._jobs[job.id] = job
        self._save(job)
        return job

    def start(self, session_id: str, kind: str, worker: Callable[[Job, dict], dict],
              payload: dict | None = None, *, timeout_s: float = 300.0) -> Job:
        job = Job(new_job_id(), session_id, kind, payload, timeout_s=timeout_s)
        self.register(job)

        def run() -> None:
            with job._lock:
                job.status = "running"
                job.started_at = round(time.time(), 3)
                job.progress_value = 0.02
                job.stage = "starting"
                job.message = "job started"
                job.updated_at = round(time.time(), 3)
            self._save(job)
            try:
                result = worker(job, dict(job.payload))
                with job._lock:
                    job.result = dict(result or {})
                    job.progress_value = 1.0
                    job.stage = "finished"
                    job.status = "succeeded"
                    job.message = "job completed"
            except (AgentCancelled, KeyboardInterrupt):
                with job._lock:
                    job.status = "cancelled"
                    job.stage = "cancelled"
                    job.message = "job cancelled"
            except AgentTimeout as exc:
                with job._lock:
                    job.status = "failed"
                    job.stage = "failed"
                    job.error = str(exc)
                    job.message = "job failed"
            except Exception as exc:  # noqa: BLE001 - terminal state must be visible
                with job._lock:
                    job.status = "failed"
                    job.stage = "failed"
                    job.error = f"{type(exc).__name__}: {exc}"
                    job.message = "job failed"
                    job.result = {"traceback": traceback.format_exc(limit=6)}
            finally:
                with job._lock:
                    job.finished_at = round(time.time(), 3)
                    job.updated_at = job.finished_at
                self._save(job)

        thread = threading.Thread(target=run, name=f"re-job-{job.id}", daemon=True)
        thread.start()
        return job

    def get(self, job_id: str, session_id: str | None = None) -> Job | None:
        with self._lock:
            job = self._jobs.get(str(job_id or ""))
        if job is None:
            return None
        if session_id is not None and job.session_id != str(session_id):
            return None
        return job

    def list(self, session_id: str, *, limit: int = 40) -> list[Job]:
        with self._lock:
            jobs = [job for job in self._jobs.values()
                    if job.session_id == str(session_id)]
        jobs.sort(key=lambda item: item.created_at, reverse=True)
        return jobs[:max(1, min(200, int(limit or 40)))]

    def cancel(self, job_id: str, session_id: str | None = None) -> Job | None:
        job = self.get(job_id, session_id)
        if job is None:
            return None
        if job.terminal:
            raise JobError("job already finished")
        job.control.cancel()
        with job._lock:
            job.stage = "cancelling"
            job.message = "cancellation requested"
            job.updated_at = round(time.time(), 3)
        self._save(job)
        return job

    def _save(self, job: Job) -> None:
        if callable(self._persist):
            self._persist(job.to_dict())
