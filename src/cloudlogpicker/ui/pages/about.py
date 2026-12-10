"""UI07 version information and manual update check."""

from __future__ import annotations

from importlib import resources

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import QLabel, QPushButton, QVBoxLayout, QWidget

from cloudlogpicker import __version__
from cloudlogpicker.services.update import UpdateResult, check_for_update
from cloudlogpicker.ui.controller import AppController
from cloudlogpicker.ui.pages.common import title
from cloudlogpicker.ui.tasks import TaskRunner


def logo_pixmap(width: int = 360) -> QPixmap:
    data = resources.files("cloudlogpicker.resources").joinpath("cloudlogpicker-logo.png").read_bytes()
    pm = QPixmap()
    pm.loadFromData(data)
    return pm.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation) if not pm.isNull() else pm


class AboutPage(QWidget):
    def __init__(self, ctl: AppController, tasks: TaskRunner) -> None:
        super().__init__()
        self.ctl = ctl
        self.tasks = tasks
        t = ctl.i18n.tr
        lay = QVBoxLayout(self)
        lay.addWidget(title(t("nav.about")))
        logo = QLabel()
        logo.setPixmap(logo_pixmap())
        logo.setAccessibleName("CloudLogPicker logo")
        lay.addWidget(logo)
        lay.addWidget(QLabel(t("about.tagline")))
        lay.addWidget(QLabel(t("about.version", version=__version__)))
        self.latest = QLabel(t("about.update_unknown"))
        self.latest.setWordWrap(True)
        lay.addWidget(self.latest)
        self.check = QPushButton(t("action.check_updates"))
        lay.addWidget(self.check, alignment=Qt.AlignmentFlag.AlignLeft)
        self.open_btn = QPushButton(t("action.open_release"))
        self.open_btn.setEnabled(False)
        lay.addWidget(self.open_btn, alignment=Qt.AlignmentFlag.AlignLeft)
        lic = QLabel(t("about.license"))
        lic.setWordWrap(True)
        lay.addWidget(lic)
        lay.addStretch()
        self._url: str | None = None
        self.check.clicked.connect(self.run_check)
        self.open_btn.clicked.connect(lambda: self._url and QDesktopServices.openUrl(QUrl(self._url)))

    def run_check(self) -> None:
        include_pre = self.ctl.settings.include_prereleases
        self.latest.setText(self.ctl.i18n.tr("status.checking"))
        self.tasks.run(
            "update",
            lambda: check_for_update(include_prerelease=include_pre),
            self._show,
            lambda e: self._show(UpdateResult("error")),
        )

    def _show(self, r: UpdateResult) -> None:
        t = self.ctl.i18n.tr
        self.ctl.diag.event("update_check", result=r.status)
        self.latest.setText(t(f"about.update_{r.status}", version=r.latest or ""))
        self._url = r.url
        self.open_btn.setEnabled(bool(r.url) and r.status == "update")
