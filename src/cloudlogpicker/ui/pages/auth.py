"""UI05 authentication: CLI detection, login launch, session checks."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QComboBox, QFormLayout, QGroupBox, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from cloudlogpicker.domain.errors import CloudLogPickerError
from cloudlogpicker.ui.controller import AppController
from cloudlogpicker.ui.pages.common import error_text, title
from cloudlogpicker.ui.tasks import TaskRunner


class AuthPage(QWidget):
    def __init__(self, ctl: AppController, tasks: TaskRunner) -> None:
        super().__init__()
        self.ctl = ctl
        self.tasks = tasks
        t = ctl.i18n.tr
        lay = QVBoxLayout(self)
        lay.addWidget(title(t("nav.auth")))
        if ctl.discovery.demo:
            lay.addWidget(QLabel(t("demo.auth_disabled")))

        aws = QGroupBox("AWS")
        af = QFormLayout(aws)
        self.aws_cli = QLabel("-")
        self.aws_profile = QComboBox()
        self.aws_profile.setEditable(True)
        self.aws_detect = QPushButton(t("action.detect_cli"))
        self.aws_login = QPushButton(t("action.login"))
        self.aws_msg = QLabel("")
        self.aws_msg.setWordWrap(True)
        af.addRow(t("label.cli"), self.aws_cli)
        af.addRow(t("field.aws_profile"), self.aws_profile)
        af.addRow(self.aws_detect, self.aws_login)
        af.addRow(self.aws_msg)
        af.addRow(QLabel(t("auth.aws_note")))
        lay.addWidget(aws)

        az = QGroupBox("Azure")
        zf = QFormLayout(az)
        self.az_cli = QLabel("-")
        self.az_tenant = QLineEdit()
        self.az_tenant.setPlaceholderText(t("hint.optional"))
        self.az_detect = QPushButton(t("action.detect_cli"))
        self.az_login = QPushButton(t("action.login"))
        self.az_msg = QLabel("")
        self.az_msg.setWordWrap(True)
        zf.addRow(t("label.cli"), self.az_cli)
        zf.addRow(t("field.tenant"), self.az_tenant)
        zf.addRow(self.az_detect, self.az_login)
        zf.addRow(self.az_msg)
        zf.addRow(QLabel(t("auth.azure_note")))
        lay.addWidget(az)
        lay.addStretch()

        for w in (self.aws_detect, self.aws_login, self.az_detect, self.az_login):
            w.setEnabled(not ctl.discovery.demo)
        self.aws_detect.clicked.connect(self._detect_aws)
        self.aws_login.clicked.connect(self._login_aws)
        self.az_detect.clicked.connect(self._detect_az)
        self.az_login.clicked.connect(self._login_az)
        self.tasks.run(
            "auth_profiles",
            ctl.discovery.aws_profiles,
            lambda p: (self.aws_profile.addItems(p), self.aws_profile.setCurrentText(ctl.settings.aws_profile)),
            lambda e: None,
        )

    def t(self, key: str, **kw: Any) -> str:
        return self.ctl.i18n.tr(key, **kw)

    def _err(self, label: QLabel, e: CloudLogPickerError) -> None:
        label.setText(error_text(self.ctl.i18n, e))

    def _detect_aws(self) -> None:
        from cloudlogpicker.providers.aws.auth import detect_cli

        def ok(st: Any) -> None:
            ver = ".".join(map(str, st.version)) if st.version else "-"
            self.aws_cli.setText(
                self.t("auth.cli_ok", version=ver) if st.ok else self.t(f"error.{st.error.value}") + f" ({ver})"
            )
            self._aws_status = st

        self.aws_cli.setText(self.t("status.checking"))
        self.tasks.run("aws_cli", detect_cli, ok, lambda e: self._err(self.aws_msg, e))

    def _login_aws(self) -> None:
        from cloudlogpicker.providers.aws.auth import detect_cli, launch_login

        profile = self.aws_profile.currentText().strip()

        def work() -> int:
            proc = launch_login(detect_cli(), profile)
            return int(proc.wait(timeout=600))

        self.aws_msg.setText(self.t("auth.login_started"))
        self.tasks.run(
            "aws_login",
            work,
            lambda rc: self.aws_msg.setText(self.t("auth.login_done" if rc == 0 else "auth.login_failed")),
            lambda e: self._err(self.aws_msg, e),
        )

    def _detect_az(self) -> None:
        from cloudlogpicker.providers.azure.auth import detect_cli

        def ok(st: Any) -> None:
            ver = ".".join(map(str, st.version)) if st.version else "-"
            self.az_cli.setText(
                self.t("auth.cli_ok", version=ver)
                if st.ok
                else self.t("error.CLI_NOT_FOUND")
                if st.path is None
                else self.t("error.CLI_TOO_OLD") + f" ({ver})"
            )

        self.az_cli.setText(self.t("status.checking"))
        self.tasks.run("az_cli", detect_cli, ok, lambda e: self._err(self.az_msg, e))

    def _login_az(self) -> None:
        from cloudlogpicker.providers.azure.auth import detect_cli, launch_login

        tenant = self.az_tenant.text().strip() or None

        def work() -> int:
            return int(launch_login(detect_cli(), tenant).wait(timeout=600))

        self.az_msg.setText(self.t("auth.login_started"))
        self.tasks.run(
            "az_login",
            work,
            lambda rc: (
                self.az_msg.setText(self.t("auth.login_done" if rc == 0 else "auth.login_failed")),
                self.ctl.stores.forget(),
            ),
            lambda e: self._err(self.az_msg, e),
        )
