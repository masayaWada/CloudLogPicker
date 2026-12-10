"""Main window: left sidebar navigation, stacked pages, tray, close/quit behavior."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QByteArray, QSettings, Qt
from PySide6.QtGui import QAction, QCloseEvent, QIcon
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMenu,
    QMessageBox,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from cloudlogpicker.ui.controller import AppController
from cloudlogpicker.ui.pages.about import AboutPage, logo_pixmap
from cloudlogpicker.ui.pages.auth import AuthPage
from cloudlogpicker.ui.pages.history import HistoryPage
from cloudlogpicker.ui.pages.jobs import JobsPage
from cloudlogpicker.ui.pages.retrieve import RetrievePage
from cloudlogpicker.ui.pages.settings import SettingsPage
from cloudlogpicker.ui.tasks import TaskRunner
from cloudlogpicker.ui.theme import apply_theme

NAV = ["nav.retrieve", "nav.jobs", "nav.history", "nav.auth", "nav.settings", "nav.about"]


class MainWindow(QMainWindow):
    def __init__(self, ctl: AppController) -> None:
        super().__init__()
        self.ctl = ctl
        self.tasks = TaskRunner(self)
        self._quitting = False
        self.setWindowTitle(ctl.i18n.tr("app.name") + (" — DEMO" if ctl.demo else ""))
        self.setWindowIcon(QIcon(logo_pixmap(256)))
        self.resize(1100, 760)
        self._build()
        self._tray()
        ctl.settings_changed.connect(self._settings_changed)
        self._restore_geometry()

    # ------------------------------------------------------------------ layout
    def _build(self) -> None:
        t = self.ctl.i18n.tr
        central = QWidget()
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        if self.ctl.demo:
            banner = QLabel(t("demo.banner"))
            banner.setObjectName("demoBanner")
            banner.setAlignment(Qt.AlignmentFlag.AlignCenter)
            root.addWidget(banner)
        row = QHBoxLayout()
        root.addLayout(row, 1)
        self.sidebar = QListWidget()
        self.sidebar.setObjectName("sidebar")
        self.sidebar.setFixedWidth(180)
        self.sidebar.setAccessibleName(t("nav.label"))
        self.sidebar.addItems([t(k) for k in NAV])
        self.stack = QStackedWidget()
        self.retrieve = RetrievePage(self.ctl, self.tasks)
        self.jobs = JobsPage(self.ctl)
        self.history = HistoryPage(self.ctl)
        self.auth = AuthPage(self.ctl, self.tasks)
        self.settings_page = SettingsPage(self.ctl)
        self.about = AboutPage(self.ctl, self.tasks)
        for p in (self.retrieve, self.jobs, self.history, self.auth, self.settings_page, self.about):
            self.stack.addWidget(p)
        row.addWidget(self.sidebar)
        row.addWidget(self.stack, 1)
        self.setCentralWidget(central)
        self.sidebar.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.sidebar.setCurrentRow(0)
        self.retrieve.submitted.connect(self.show_job)
        self.history.restore_requested.connect(self._restore)
        self.jobs.notify.connect(self._notify)

    def show_job(self, job_id: str) -> None:
        self.sidebar.setCurrentRow(1)
        self.jobs.select(job_id)

    def _restore(self, spec: Any) -> None:
        self.sidebar.setCurrentRow(0)
        self.retrieve.restore(spec)

    def _settings_changed(self) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            apply_theme(app, self.ctl.settings.theme)
        # Language change: rebuild pages so every label uses the new language (no restart).
        idx = self.sidebar.currentRow()
        old = self.centralWidget()
        self._build()
        if old is not None:
            old.deleteLater()
        self.sidebar.setCurrentRow(idx)

    # ------------------------------------------------------------------ tray
    def _tray(self) -> None:
        t = self.ctl.i18n.tr
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        menu = QMenu()
        show = QAction(t("tray.show"), self)
        quit_ = QAction(t("tray.quit"), self)
        show.triggered.connect(self.bring_to_front)
        quit_.triggered.connect(self.request_quit)
        menu.addAction(show)
        menu.addAction(quit_)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda _r: self.bring_to_front())
        self.tray.messageClicked.connect(lambda: (self.bring_to_front(), self.sidebar.setCurrentRow(1)))
        self.ctl.progress_tick.connect(self._tray_tooltip)
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()

    def _tray_tooltip(self) -> None:
        jid = self.ctl.manager.running_job_id
        if jid is None:
            self.tray.setToolTip(self.ctl.i18n.tr("app.name"))
            return
        snap = self.ctl.runner.progress.snapshot()
        pct = f"{snap.fraction * 100:.0f}%" if snap.fraction is not None else "…"
        self.tray.setToolTip(f"{self.ctl.i18n.tr('app.name')} — {self.ctl.i18n.tr('state.' + snap.stage)} {pct}")

    def _notify(self, title: str, message: str) -> None:
        # In-app result is always visible on the Jobs page; OS notifications are best-effort.
        if self.ctl.settings.notifications and self.tray.isVisible():
            self.tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, 8000)

    def bring_to_front(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------------ close / quit
    def closeEvent(self, event: QCloseEvent) -> None:
        busy = self.ctl.manager.running_job_id is not None
        if not self._quitting and busy and self.ctl.settings.minimize_to_tray and self.tray.isVisible():
            event.ignore()
            self.hide()
            self._notify(self.ctl.i18n.tr("app.name"), self.ctl.i18n.tr("tray.still_running"))
            return
        if (
            not self._quitting
            and busy
            and QMessageBox.question(self, self.ctl.i18n.tr("app.name"), self.ctl.i18n.tr("confirm.quit_running"))
            != QMessageBox.StandardButton.Yes
        ):
            event.ignore()
            return
        self._save_geometry()
        self.tray.hide()
        self.ctl.shutdown()
        event.accept()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def request_quit(self) -> None:
        if self.ctl.manager.running_job_id is not None:
            self.bring_to_front()
            if (
                QMessageBox.question(self, self.ctl.i18n.tr("app.name"), self.ctl.i18n.tr("confirm.quit_running"))
                != QMessageBox.StandardButton.Yes
            ):
                return
        self._quitting = True
        self.close()

    def _save_geometry(self) -> None:
        QSettings("CloudLogPicker", "CloudLogPicker").setValue("geometry", self.saveGeometry())

    def _restore_geometry(self) -> None:
        geo = QSettings("CloudLogPicker", "CloudLogPicker").value("geometry")
        if isinstance(geo, QByteArray | bytes) and self.restoreGeometry(geo):
            # keep the window on a visible screen
            screen = QApplication.screenAt(self.frameGeometry().center())
            if screen is None:
                self.move(100, 100)
