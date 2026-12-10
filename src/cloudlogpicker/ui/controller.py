"""Application composition root + Qt bridge (worker-thread events -> GUI-thread signals)."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal

from cloudlogpicker.application.manager import JobManager
from cloudlogpicker.application.runner import JobRunner, RunnerConfig
from cloudlogpicker.services.diagnostics import StructuredLogger
from cloudlogpicker.storage.db import Database
from cloudlogpicker.storage.repository import JobRepository
from cloudlogpicker.storage.settings import Settings, SettingsStore
from cloudlogpicker.ui.i18n import Translator

log = logging.getLogger(__name__)


class AppController(QObject):
    job_event = Signal(str, str, dict)
    progress_tick = Signal()
    settings_changed = Signal()
    _raw_event = Signal(str, str, dict)  # worker thread -> GUI thread relay

    def __init__(self, data_dir: Path, demo: bool = False) -> None:
        super().__init__()
        self.data_dir = data_dir
        self.demo = demo
        self.settings_store = SettingsStore(data_dir / "settings.json")
        self.settings: Settings = self.settings_store.load()
        self.i18n = Translator(self.settings.language)
        self.diag = StructuredLogger(data_dir / "diagnostics", self.settings.diagnostic_level)
        self.db = Database(data_dir / ("demo.db" if demo else "cloudlogpicker.db"))
        self.repo = JobRepository(self.db)
        if demo:
            from cloudlogpicker.application.demo import DemoEnvironment

            env = DemoEnvironment()
            self.stores: Any = env
            self.discovery: Any = env
        else:
            from cloudlogpicker.application.discovery_service import LiveDiscoveryService
            from cloudlogpicker.application.stores import CloudStoreFactory

            self.stores = CloudStoreFactory()
            self.discovery = LiveDiscoveryService(self.stores)
        self.runner = JobRunner(
            self.repo,
            self.stores,
            RunnerConfig(
                capacity_margin_bytes=self.settings.capacity_margin_bytes,
                capacity_margin_ratio=self.settings.capacity_margin_ratio,
            ),
            self._emit,
        )
        self.manager = JobManager(self.repo, self.runner, self._emit)
        self.closed = False
        self._raw_event.connect(self._relay)
        self._timer = QTimer(self)
        self._timer.setInterval(500)  # throttled progress refresh (250ms-1s design range)
        self._timer.timeout.connect(self.progress_tick.emit)

    def start(self) -> list[str]:
        recovered = self.manager.recover()
        self.repo.purge_history_older_than(self.settings.history_retention_days)
        self.manager.start()
        self._timer.start()
        self.diag.event("app_start", version=self.settings.schema_version)
        return recovered

    def _emit(self, job_id: str, kind: str, payload: dict[str, Any]) -> None:
        # called from worker threads; Qt queues the signal to the GUI thread
        if kind == "state":
            self.diag.event("job_state", state=payload.get("state"), code=payload.get("error_code"))
        if not self.closed:
            self._raw_event.emit(job_id, kind, dict(payload))

    def _relay(self, job_id: str, kind: str, payload: dict[str, Any]) -> None:
        if not self.closed:  # drop events delivered after shutdown
            self.job_event.emit(job_id, kind, payload)

    def save_settings(self, new: Settings) -> None:
        self.settings_store.save(new)
        old = self.settings
        self.settings = new
        if old.language != new.language:
            self.i18n.set_language(new.language)
        self.diag.set_level(new.diagnostic_level)
        self.runner.cfg = replace(
            self.runner.cfg,
            capacity_margin_bytes=new.capacity_margin_bytes,
            capacity_margin_ratio=new.capacity_margin_ratio,
        )
        self.diag.event("settings_changed")
        self.settings_changed.emit()

    def shutdown(self) -> None:
        if self.closed:
            return
        self._timer.stop()
        self.manager.shutdown(timeout=30)
        self.closed = True
        self.diag.event("app_exit")
        self.diag.close()
        self.db.close()
