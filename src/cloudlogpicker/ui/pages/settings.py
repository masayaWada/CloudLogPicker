"""UI06 settings and UI08 diagnostics."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import Any

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from cloudlogpicker.domain.errors import CloudLogPickerError
from cloudlogpicker.services.diagnostics import build_preview, export_zip
from cloudlogpicker.storage.settings import LOG_LEVELS
from cloudlogpicker.ui.controller import AppController
from cloudlogpicker.ui.pages.common import error_text, title


class DiagnosticsDialog(QDialog):
    """Shows exactly what will be exported; user saves manually. Nothing is sent."""

    def __init__(self, ctl: AppController, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.ctl = ctl
        t = ctl.i18n.tr
        self.setWindowTitle(t("diag.title"))
        self.resize(760, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(t("diag.note")))
        self.preview = build_preview(ctl.data_dir / "diagnostics")
        tabs = QTabWidget()
        for name, content in self.preview.items():
            ed = QPlainTextEdit(content)
            ed.setReadOnly(True)
            tabs.addTab(ed, name)
        lay.addWidget(tabs)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Close)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _save(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, self.ctl.i18n.tr("diag.title"), "CloudLogPicker-diagnostics.zip", "ZIP (*.zip)"
        )
        if path:
            export_zip(self.preview, Path(path))
            self.accept()


class SettingsPage(QWidget):
    def __init__(self, ctl: AppController) -> None:
        super().__init__()
        self.ctl = ctl
        t = ctl.i18n.tr
        s = ctl.settings
        lay = QVBoxLayout(self)
        lay.addWidget(title(t("nav.settings")))
        form = QFormLayout()
        self.role = QLineEdit(s.aws_role_name)
        self.role.setPlaceholderText(t("hint.role_name"))
        self.profile = QLineEdit(s.aws_profile)
        self.workspace = QLineEdit(s.workspace_dir)
        self.workspace.setPlaceholderText(t("hint.workspace_default"))
        ws_btn = QPushButton(t("action.browse"))
        ws_row = QHBoxLayout()
        ws_row.addWidget(self.workspace, 1)
        ws_row.addWidget(ws_btn)
        self.out_dir = QLineEdit(s.default_output_dir)
        self.parallel = QSpinBox()
        self.parallel.setRange(1, 20)
        self.parallel.setValue(s.parallelism)
        self.retries = QSpinBox()
        self.retries.setRange(0, 10)
        self.retries.setValue(s.max_retries)
        self.retention = QSpinBox()
        self.retention.setRange(0, 36500)
        self.retention.setValue(s.history_retention_days)
        self.retention.setSpecialValueText(t("settings.unlimited"))
        self.margin = QSpinBox()
        self.margin.setRange(0, 1_000_000)
        self.margin.setSuffix(" MB")
        self.margin.setValue(s.capacity_margin_bytes // 1_000_000)
        self.lang = QComboBox()
        for v in ("system", "ja", "en"):
            self.lang.addItem(t(f"lang.{v}"), v)
        self.lang.setCurrentIndex(self.lang.findData(s.language))
        self.theme = QComboBox()
        for v in ("system", "light", "dark"):
            self.theme.addItem(t(f"theme.{v}"), v)
        self.theme.setCurrentIndex(self.theme.findData(s.theme))
        self.notify = QCheckBox()
        self.notify.setChecked(s.notifications)
        self.tray = QCheckBox()
        self.tray.setChecked(s.minimize_to_tray)
        self.level = QComboBox()
        self.level.addItems(list(LOG_LEVELS))
        self.level.setCurrentText(s.diagnostic_level)
        self.updates = QCheckBox()
        self.updates.setChecked(s.check_updates_on_start)
        rows: list[tuple[str, Any]] = [
            ("settings.role", self.role),
            ("settings.profile", self.profile),
            ("settings.workspace", ws_row),
            ("settings.output_dir", self.out_dir),
            ("settings.parallelism", self.parallel),
            ("settings.retries", self.retries),
            ("settings.retention", self.retention),
            ("settings.margin", self.margin),
            ("settings.language", self.lang),
            ("settings.theme", self.theme),
            ("settings.notifications", self.notify),
            ("settings.tray", self.tray),
            ("settings.diag_level", self.level),
            ("settings.update_check", self.updates),
        ]
        for key, w in rows:
            form.addRow(t(key), w)
        lay.addLayout(form)
        lay.addWidget(QLabel(t("settings.note_no_buffer")))
        self.msg = QLabel("")
        lay.addWidget(self.msg)
        btns = QHBoxLayout()
        save = QPushButton(t("action.save"))
        save.setObjectName("primary")
        diag = QPushButton(t("diag.title"))
        btns.addWidget(diag)
        btns.addStretch()
        btns.addWidget(save)
        lay.addLayout(btns)
        lay.addStretch()
        save.clicked.connect(self._save)
        diag.clicked.connect(lambda: DiagnosticsDialog(ctl, self).exec())
        ws_btn.clicked.connect(self._browse_ws)

    def _browse_ws(self) -> None:
        d = QFileDialog.getExistingDirectory(self, self.ctl.i18n.tr("settings.workspace"), self.workspace.text())
        if d:
            self.workspace.setText(d)

    def _save(self) -> None:
        new = replace(
            self.ctl.settings,
            aws_role_name=self.role.text().strip(),
            aws_profile=self.profile.text().strip(),
            workspace_dir=self.workspace.text().strip(),
            default_output_dir=self.out_dir.text().strip(),
            parallelism=self.parallel.value(),
            max_retries=self.retries.value(),
            history_retention_days=self.retention.value(),
            capacity_margin_bytes=self.margin.value() * 1_000_000,
            language=str(self.lang.currentData()),
            theme=str(self.theme.currentData()),
            notifications=self.notify.isChecked(),
            minimize_to_tray=self.tray.isChecked(),
            diagnostic_level=self.level.currentText(),
            check_updates_on_start=self.updates.isChecked(),
        )
        try:
            self.ctl.save_settings(new)
        except CloudLogPickerError as e:
            self.msg.setText(error_text(self.ctl.i18n, e))
            return
        self.msg.setText(self.ctl.i18n.tr("msg.saved"))
