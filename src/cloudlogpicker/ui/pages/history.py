"""UI04 history: restore conditions, delete (outputs are never deleted)."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QMessageBox,
    QPushButton,
    QTableWidget,
    QVBoxLayout,
    QWidget,
)

from cloudlogpicker.domain.models import JobSpec
from cloudlogpicker.domain.timeutil import utc_to_jst
from cloudlogpicker.ui.controller import AppController
from cloudlogpicker.ui.i18n import format_bytes
from cloudlogpicker.ui.pages.common import fill_row, fit_columns, format_jst_timestamp, title


class HistoryPage(QWidget):
    restore_requested = Signal(object)  # JobSpec

    def __init__(self, ctl: AppController) -> None:
        super().__init__()
        self.ctl = ctl
        t = ctl.i18n.tr
        lay = QVBoxLayout(self)
        lay.addWidget(title(t("nav.history")))
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(
            [
                t("col.finished"),
                t("col.log_type"),
                t("col.target"),
                t("col.period"),
                t("col.state"),
                t("col.objects"),
                t("col.size"),
            ]
        )
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setStretchLastSection(True)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        self.restore_btn = QPushButton(t("action.restore"))
        self.open_btn = QPushButton(t("action.open_folder"))
        self.delete_btn = QPushButton(t("action.delete_selected"))
        self.delete_all_btn = QPushButton(t("action.delete_all"))
        for b in (self.restore_btn, self.open_btn, self.delete_btn, self.delete_all_btn):
            row.addWidget(b)
        row.addStretch()
        lay.addLayout(row)
        self.restore_btn.clicked.connect(self._restore)
        self.open_btn.clicked.connect(self._open)
        self.delete_btn.clicked.connect(lambda: self._delete(self._selected()))
        self.delete_all_btn.clicked.connect(lambda: self._delete([j.job_id for j in self.ctl.repo.history()]))
        ctl.job_event.connect(lambda *_: self.reload())
        self.reload()

    def t(self, key: str, **kw: Any) -> str:
        return self.ctl.i18n.tr(key, **kw)

    def reload(self) -> None:
        jobs = self.ctl.repo.history()
        self.table.setRowCount(len(jobs))
        for r, j in enumerate(jobs):
            p = j.spec.period
            vals = [
                format_jst_timestamp(j.ended_at),
                self.t(f"logtype.{j.spec.log_type.value}"),
                j.spec.target_label or j.spec.destination.display(),
                f"{utc_to_jst(p.start_utc):%Y/%m/%d %H:%M} - {utc_to_jst(p.end_utc):%Y/%m/%d %H:%M} JST",
                self.t(f"state.{j.state.value}"),
                f"{j.objects_done}/{j.objects_total}",
                format_bytes(j.bytes_total),
            ]
            fill_row(self.table, r, vals, j.job_id)
        fit_columns(self.table)

    def _selected(self) -> list[str]:
        return sorted({str(i.data(Qt.ItemDataRole.UserRole)) for i in self.table.selectedItems()})

    def _restore(self) -> None:
        ids = self._selected()
        if ids:
            spec: JobSpec = self.ctl.repo.get(ids[0]).spec
            self.restore_requested.emit(spec)

    def _open(self) -> None:
        ids = self._selected()
        if ids:
            QDesktopServices.openUrl(QUrl.fromLocalFile(self.ctl.repo.get(ids[0]).spec.output_dir))

    def _delete(self, ids: list[str]) -> None:
        if not ids:
            return
        if (
            QMessageBox.question(self, self.t("app.name"), self.t("confirm.delete_history"))
            != QMessageBox.StandardButton.Yes
        ):
            return
        self.ctl.repo.delete_history(ids)
        self.reload()
