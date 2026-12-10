"""Persistent FIFO job manager: one running job at a time, survives restarts."""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Any

from cloudlogpicker.application.runner import JobRunner
from cloudlogpicker.domain.errors import ValidationError
from cloudlogpicker.domain.models import JobSpec, JobState
from cloudlogpicker.providers.base import CancelToken
from cloudlogpicker.services.workspace import Workspace
from cloudlogpicker.storage.repository import JobRepository

log = logging.getLogger(__name__)


class JobManager:
    def __init__(
        self,
        repo: JobRepository,
        runner: JobRunner,
        events: Callable[[str, str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.repo = repo
        self.runner = runner
        self.events = events or (lambda *_: None)
        self._cv = threading.Condition()
        self._running_id: str | None = None
        self._token: CancelToken | None = None
        self._stop = False
        self._thread: threading.Thread | None = None

    # ---------------------------------------------------------------- lifecycle
    def recover(self) -> list[str]:
        return self.repo.recover_active()

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._loop, name="job-dispatcher", daemon=True)
        self._thread.start()

    def shutdown(self, timeout: float = 30.0) -> bool:
        """Pause the running job (kept for resume) and stop the dispatcher."""
        with self._cv:
            self._stop = True
            if self._token is not None:
                self._token.set("shutdown")
            self._cv.notify_all()
        if self._thread is not None:
            self._thread.join(timeout)
            return not self._thread.is_alive()
        return True

    @property
    def running_job_id(self) -> str | None:
        return self._running_id

    def _loop(self) -> None:
        while True:
            with self._cv:
                while not self._stop and self.repo.next_queued() is None:
                    self._cv.wait(timeout=1.0)
                if self._stop:
                    return
                job = self.repo.next_queued()
                if job is None:
                    continue
                self._running_id = job.job_id
                self._token = CancelToken()
                token = self._token
            try:
                final = self.runner.run(job.job_id, token)
                self.events(job.job_id, "finished", {"state": final.value})
            except Exception:
                log.exception("dispatcher_error")
            finally:
                with self._cv:
                    self._running_id = None
                    self._token = None
                    self._cv.notify_all()

    def wait_idle(self, timeout: float = 10.0) -> bool:
        """Test helper: wait until no job is queued or running."""
        with self._cv:
            return self._cv.wait_for(
                lambda: self._running_id is None and self.repo.next_queued() is None, timeout=timeout
            )

    # ---------------------------------------------------------------- commands
    def submit(self, spec: JobSpec) -> str:
        if spec.parallelism < 1 or spec.parallelism > 20:
            raise ValidationError("parallelism out of range")
        jid = self.repo.create(spec, workspace=str(Path(spec.workspace_root)))
        self.events(jid, "queued", {})
        with self._cv:
            self._cv.notify_all()
        return jid

    def pause(self, job_id: str) -> None:
        with self._cv:
            if self._running_id == job_id and self._token is not None:
                self._token.set("user")
                return
        rec = self.repo.get(job_id)
        if rec.state is JobState.QUEUED:
            # A queued job that never started has no active stage; mark paused.
            self.repo.set_state(job_id, JobState.PAUSED, reason="user")
            self.events(job_id, "state", {"state": JobState.PAUSED.value})

    def cancel(self, job_id: str) -> None:
        """Explicit cancel: delete the job workspace only; not resumable. Final outputs untouched."""
        with self._cv:
            if self._running_id == job_id and self._token is not None:
                self._token.set("cancel")
                return
        rec = self.repo.get(job_id)
        if rec.state.is_terminal:
            return
        Workspace(Path(rec.spec.workspace_root), job_id).delete()
        self.repo.set_state(job_id, JobState.CANCELED, reason="user")
        self.events(job_id, "state", {"state": JobState.CANCELED.value})

    def resume(self, job_id: str) -> None:
        rec = self.repo.get(job_id)
        if not rec.state.is_resumable:
            raise ValidationError("job is not resumable")
        self.repo.reset_failed(job_id)
        self.repo.requeue(job_id)
        self.events(job_id, "state", {"state": JobState.QUEUED.value})
        with self._cv:
            self._cv.notify_all()

    retry_failed = resume  # re-fetch only failed objects; succeeded ones are verified and kept

    def confirm(self, job_id: str, accept: bool) -> None:
        rec = self.repo.get(job_id)
        if rec.state is not JobState.AWAIT_CONFIRM:
            raise ValidationError("job is not awaiting confirmation")
        if not accept:
            self.cancel(job_id)
            return
        self.repo.update_counters(job_id, confirmed=max(rec.bytes_total, 1))
        self.repo.set_state(job_id, JobState.QUEUED)
        with self._cv:
            self._cv.notify_all()
