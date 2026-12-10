"""GUI entry point."""

from __future__ import annotations

import sys

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication, QMessageBox

from cloudlogpicker import APP_NAME
from cloudlogpicker.storage.db import MigrationError
from cloudlogpicker.storage.paths import app_data_dir
from cloudlogpicker.ui.single_instance import SingleInstance
from cloudlogpicker.ui.theme import apply_theme


def run(argv: list[str]) -> int:
    demo = "--demo" in argv
    app = QApplication(argv)
    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_NAME)
    app.setQuitOnLastWindowClosed(False)
    single = SingleInstance(f"{APP_NAME}-demo" if demo else None)
    if not single.try_primary():
        return 0  # existing instance was asked to come to front

    from cloudlogpicker.ui.controller import AppController
    from cloudlogpicker.ui.main_window import MainWindow

    data = app_data_dir() / ("demo" if demo else "")
    try:
        ctl = AppController(data, demo=demo)
    except MigrationError as exc:
        QMessageBox.critical(None, APP_NAME, f"Database migration failed. A backup is kept.\n{exc}")
        return 2
    apply_theme(app, ctl.settings.theme)
    win = MainWindow(ctl)
    single.activate_requested.connect(win.bring_to_front)
    recovered = ctl.start()
    win.show()
    if recovered:
        win.show_job(recovered[0])
    if ctl.settings.check_updates_on_start:
        QTimer.singleShot(3000, win.about.run_check)
    return int(app.exec())


if __name__ == "__main__":
    sys.exit(run(sys.argv))
