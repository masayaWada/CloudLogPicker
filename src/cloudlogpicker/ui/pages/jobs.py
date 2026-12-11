"""UI02/UI03 jobs: FIFO list, bytes progress, stages, pause/resume/cancel, confirmation dialog."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSplitter,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from cloudlogpicker.application.runner import Preflight
from cloudlogpicker.domain.errors import CloudLogPickerError, ErrorCode
from cloudlogpicker.domain.models import JobState, OutputMode
from cloudlogpicker.domain.timeutil import utc_to_jst
from cloudlogpicker.storage.repository import JobRecord
from cloudlogpicker.ui.controller import AppController
from cloudlogpicker.ui.i18n import format_bytes, format_duration
from cloudlogpicker.ui.pages.common import fill_row, fit_columns, show_error, title

STAGES = ["DISCOVERING", "PREFLIGHT", "DOWNLOADING", "RECONCILING", "PROCESSING", "VERIFYING"]
STAGES_EXCEL = ["DISCOVERING", "PREFLIGHT", "DOWNLOADING", "RECONCILING", "PROCESSING", "EXPORTING", "VERIFYING"]

log = logging.getLogger(__name__)


class JobsPage(QWidget):
    notify = Signal(str, str)  # (title, message) for tray notifications

    def __init__(self, ctl: AppController) -> None:
        super().__init__()
        self.ctl = ctl
        t = ctl.i18n.tr
        self._preflight: dict[str, Preflight] = {}
        self._asked: set[str] = set()
        lay = QVBoxLayout(self)
        lay.addWidget(title(t("nav.jobs")))
        split = QSplitter(Qt.Orientation.Vertical)
        lay.addWidget(split)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(
            [t("col.order"), t("col.state"), t("col.log_type"), t("col.target"), t("col.period"), t("col.progress")]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setAccessibleName(t("nav.jobs"))
        split.addWidget(self.table)

        detail = QWidget()
        dl = QVBoxLayout(detail)
        self.stage = QLabel("")
        self.stage.setWordWrap(True)
        self.bar = QProgressBar()
        self.bar.setAccessibleName(t("col.progress"))
        self.stats = QLabel("")
        self.preflight_lbl = QLabel("")
        self.preflight_lbl.setWordWrap(True)
        self.reason = QLabel("")
        self.reason.setObjectName("warning")
        self.reason.setWordWrap(True)
        for w in (self.stage, self.bar, self.stats, self.preflight_lbl, self.reason):
            dl.addWidget(w)
        btns = QHBoxLayout()
        self.pause_btn = QPushButton(t("action.pause"))
        self.resume_btn = QPushButton(t("action.resume"))
        self.cancel_btn = QPushButton(t("action.cancel"))
        self.open_btn = QPushButton(t("action.open_folder"))
        for b in (self.pause_btn, self.resume_btn, self.cancel_btn, self.open_btn):
            btns.addWidget(b)
        btns.addStretch()
        dl.addLayout(btns)
        dl.addStretch()
        split.addWidget(detail)

        self.table.itemSelectionChanged.connect(self.refresh_detail)
        self.pause_btn.clicked.connect(lambda: self._act(self.ctl.manager.pause))
        self.resume_btn.clicked.connect(lambda: self._act(self.ctl.manager.resume))
        self.cancel_btn.clicked.connect(self._cancel)
        self.open_btn.clicked.connect(self._open)
        ctl.job_event.connect(self._on_event)
        ctl.progress_tick.connect(self.refresh_detail)
        self.reload()

    def t(self, key: str, **kw: Any) -> str:
        return self.ctl.i18n.tr(key, **kw)

    def _jobs(self) -> list[JobRecord]:
        return [j for j in self.ctl.repo.list_all() if not j.state.is_terminal or j.state is JobState.COMPLETED][-200:]

    def reload(self) -> None:
        sel = self.selected_id()
        jobs = self._jobs()
        self.table.setRowCount(len(jobs))
        for r, j in enumerate(jobs):
            p = j.spec.period
            vals = [
                str(j.queue_order),
                self.t(f"state.{j.state.value}"),
                self.t(f"logtype.{j.spec.log_type.value}"),
                j.spec.target_label or j.spec.destination.display(),
                f"{utc_to_jst(p.start_utc):%Y/%m/%d %H:%M} - {utc_to_jst(p.end_utc):%Y/%m/%d %H:%M} JST",
                f"{format_bytes(j.bytes_done)} / {format_bytes(j.bytes_total)}",
            ]
            fill_row(self.table, r, vals, j.job_id)
            if j.job_id == sel:
                self.table.selectRow(r)
        fit_columns(self.table)
        if sel is None and jobs:
            self.table.selectRow(len(jobs) - 1)
        self.refresh_detail()

    def selected_id(self) -> str | None:
        items = self.table.selectedItems()
        return str(items[0].data(Qt.ItemDataRole.UserRole)) if items else None

    def select(self, job_id: str) -> None:
        self.reload()
        for r in range(self.table.rowCount()):
            it = self.table.item(r, 0)
            if it and it.data(Qt.ItemDataRole.UserRole) == job_id:
                self.table.selectRow(r)

    def refresh_detail(self) -> None:
        jid = self.selected_id()
        if jid is None:
            for b in (self.pause_btn, self.resume_btn, self.cancel_btn, self.open_btn):
                b.setEnabled(False)
            return
        try:
            j = self.ctl.repo.get(jid)
        except KeyError:
            return
        running = self.ctl.manager.running_job_id == jid
        stage_txt = " → ".join(
            f"[{self.t('state.' + s)}]" if s == j.state.value else self.t("state." + s)
            for s in (STAGES_EXCEL if j.spec.excel_output and j.spec.output_mode is OutputMode.MERGED else STAGES)
        )
        self.stage.setText(f"{self.t('label.state')}: {self.t('state.' + j.state.value)}\n{stage_txt}")
        if running:
            snap = self.ctl.runner.progress.snapshot()
            frac = snap.fraction
            if frac is None:
                self.bar.setRange(0, 0)  # indeterminate (total unknown)
            else:
                self.bar.setRange(0, 1000)
                self.bar.setValue(int(frac * 1000))
            self.stats.setText(
                self.t(
                    "progress.detail",
                    done=format_bytes(snap.bytes_done),
                    total=format_bytes(snap.bytes_total),
                    files=snap.files_done,
                    files_total=snap.files_total,
                    failed=snap.files_failed,
                    speed=format_bytes(int(snap.speed_bps)) + "/s",
                    elapsed=format_duration(snap.elapsed_s),
                    remaining=format_duration(snap.remaining_s),
                )
            )
        else:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(1000 * j.bytes_done / j.bytes_total) if j.bytes_total else 0)
            self.stats.setText(
                self.t(
                    "progress.stored",
                    done=format_bytes(j.bytes_done),
                    total=format_bytes(j.bytes_total),
                    files=j.objects_done,
                    files_total=j.objects_total,
                    failed=j.objects_failed,
                )
            )
        pf = self._preflight.get(jid)
        self.preflight_lbl.setText(self._preflight_text(pf) if pf else "")
        reason = []
        if j.reason_code:
            reason.append(self.t(f"reason.pause.{j.reason_code}"))
        if j.error_code:
            reason.append(self.t(f"error.{j.error_code}"))
        if j.state in (JobState.NO_OBJECTS, JobState.NO_RECORDS):
            reason.append(self.t(f"state.desc.{j.state.value}"))
        self.reason.setText("\n".join(reason))
        self.pause_btn.setEnabled(running or j.state is JobState.QUEUED)
        self.resume_btn.setEnabled(j.state.is_resumable)
        self.resume_btn.setText(
            self.t("action.retry_failed" if j.state is JobState.PARTIAL_FAILED else "action.resume")
        )
        self.cancel_btn.setEnabled(not j.state.is_terminal)
        self.open_btn.setEnabled(Path(j.spec.output_dir).exists())

    def _preflight_text(self, pf: Preflight) -> str:
        lines = [
            self.t(
                "preflight.summary",
                count=pf.object_count,
                size=format_bytes(pf.total_bytes),
                duration=format_duration(pf.estimate.seconds),
            ),
        ]
        for v in pf.capacity.volumes:
            lines.append(
                self.t("preflight.volume", path=v.path, required=format_bytes(v.required), free=format_bytes(v.free))
            )
            if v.shortfall:
                lines.append(self.t("preflight.shortfall", size=format_bytes(v.shortfall)))
        if pf.capacity.uncertain:
            lines.append(self.t("preflight.uncertain"))
        if pf.estimate.low_confidence:
            lines.append(self.t("preflight.low_confidence"))
        return "\n".join(lines)

    def _act(self, fn: Any) -> None:
        jid = self.selected_id()
        if not jid:
            return
        try:
            fn(jid)
        except CloudLogPickerError as e:
            show_error(self, self.ctl.i18n, e)
        except Exception as e:  # never fail silently: a windowless GUI has no stderr
            log.warning("job_action_failed", extra={"error_type": type(e).__name__})
            show_error(self, self.ctl.i18n, CloudLogPickerError(type(e).__name__, code=ErrorCode.UNKNOWN))
        self.reload()

    def _cancel(self) -> None:
        jid = self.selected_id()
        if not jid:
            return
        if QMessageBox.question(self, self.t("app.name"), self.t("confirm.cancel")) == QMessageBox.StandardButton.Yes:
            self._act(self.ctl.manager.cancel)

    def _open(self) -> None:
        jid = self.selected_id()
        if jid:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.ctl.repo.get(jid).spec.output_dir))

    def _on_event(self, job_id: str, kind: str, payload: dict[str, Any]) -> None:
        if kind == "preflight":
            self._preflight[job_id] = payload["preflight"]
        if kind in ("state", "queued", "finished", "preflight"):
            self.reload()
        state = payload.get("state")
        if kind == "state" and state == JobState.AWAIT_CONFIRM.value and job_id not in self._asked:
            self._asked.add(job_id)
            self._confirm(job_id)
        if kind == "finished" and state:
            self.notify.emit(
                self.t("app.name"),
                self.t(f"notify.{state}")
                if state
                in ("COMPLETED", "PARTIAL_FAILED", "FAILED", "PARSE_ERROR", "NO_OBJECTS", "NO_RECORDS", "PAUSED")
                else self.t(f"state.{state}"),
            )

    def _confirm(self, job_id: str) -> None:
        pf = self._preflight.get(job_id)
        size = format_bytes(pf.total_bytes) if pf else "-"
        dur = format_duration(pf.estimate.seconds) if pf else "-"
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(self.t("app.name"))
        box.setText(self.t("confirm.long_running", size=size, duration=dur))
        box.setInformativeText(self._preflight_text(pf) if pf else "")
        box.setStandardButtons(QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
        box.setDefaultButton(QMessageBox.StandardButton.No)
        accepted = box.exec() == QMessageBox.StandardButton.Yes
        try:
            self.ctl.manager.confirm(job_id, accepted)
        except CloudLogPickerError as e:
            show_error(self, self.ctl.i18n, e)
        self._asked.discard(job_id)
        self.reload()
