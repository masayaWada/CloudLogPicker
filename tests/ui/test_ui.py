"""GUI tests (offscreen Qt). T17 GUI responsiveness, T23 restore, T26 theme/lang, T27 single instance."""

import os
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from PySide6.QtCore import QDateTime, Qt
from PySide6.QtWidgets import QMessageBox

from cloudlogpicker.domain.models import JobState, LogType
from cloudlogpicker.ui.controller import AppController
from cloudlogpicker.ui.main_window import MainWindow
from cloudlogpicker.ui.single_instance import SingleInstance

pytestmark = pytest.mark.ui


@pytest.fixture
def win(qtbot, tmp_path: Path, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.StandardButton.Yes)
    ctl = AppController(tmp_path / "data", demo=True)
    w = MainWindow(ctl)
    qtbot.addWidget(w)
    ctl.start()
    w.show()
    yield w
    w._quitting = True
    ctl.manager.shutdown()


def test_sidebar_navigation_and_demo_banner(win):
    assert "DEMO" in win.windowTitle()
    for i in range(6):
        win.sidebar.setCurrentRow(i)
        assert win.stack.currentIndex() == i


def test_validation_messages(win, qtbot):
    page = win.retrieve
    page.submit_btn.click()
    assert page.message.text()  # no destination selected
    page.aws_account.setText("123")
    page._search()
    assert page.message.text()


def _wait_candidates(qtbot, page):
    qtbot.waitUntil(
        lambda: page.candidates.count() > 0 and page.candidates.item(0).text() not in (page.t("status.searching"),),
        timeout=5000,
    )


def test_end_to_end_demo_job(win, qtbot, tmp_path):
    page = win.retrieve
    page.aws_account.setText("123456789012")
    page._search()
    _wait_candidates(qtbot, page)
    page.candidates.setCurrentRow(0)
    assert page.dest_label.text().startswith("s3://demo-log-bucket")
    now = datetime.now()
    page.start.setDateTime(QDateTime(now - timedelta(hours=2)))
    page.end.setDateTime(QDateTime(now - timedelta(hours=1)))
    out = tmp_path / "out"
    out.mkdir()
    page.out_dir.setText(str(out))
    t0 = time.monotonic()
    page.submit_btn.click()
    assert time.monotonic() - t0 < 1.0  # GUI thread not blocked by cloud I/O
    assert win.stack.currentIndex() == 1
    qtbot.waitUntil(lambda: any(j.state is JobState.COMPLETED for j in win.ctl.repo.list_all()), timeout=20000)
    assert list(out.glob("*.zip")) and list(out.glob("*.zip.sha256"))


def test_unsupported_candidates_not_selectable(win, qtbot):
    page = win.retrieve
    page.aws_account.setText("123456789012")
    page._search()
    _wait_candidates(qtbot, page)
    page.candidates.setCurrentRow(1)
    assert page._candidate is None


def test_stale_results_dropped_on_type_change(win, qtbot):
    page = win.retrieve
    page.aws_account.setText("123456789012")
    page._search()
    page.log_type.setCurrentIndex(1)  # WAF -> clears and invalidates
    qtbot.wait(300)
    assert page._candidate is None and page.candidates.count() == 0


def test_history_restore_clears_period(win, qtbot, tmp_path):
    from tests.conftest import make_spec

    jid = win.ctl.repo.create(make_spec(tmp_path))
    win.ctl.repo.set_state(jid, JobState.COMPLETED)
    win.history.reload()
    win.history.table.selectRow(0)
    win.history._restore()
    assert win.stack.currentIndex() == 0
    assert win.retrieve.message.text() == win.ctl.i18n.tr("msg.restored_reenter_period")
    assert win.retrieve._candidate is not None
    with pytest.raises(Exception):
        win.retrieve.build_spec()  # period must be re-entered


def test_theme_and_language_switch_without_restart(win):
    from dataclasses import replace

    win.ctl.save_settings(replace(win.ctl.settings, theme="dark", language="en"))
    assert win.sidebar.item(0).text() == "Retrieve logs"
    win.ctl.save_settings(replace(win.ctl.settings, theme="light", language="ja"))
    assert win.sidebar.item(0).text() == "ログ取得"


def test_settings_page_validation(win):
    sp = win.settings_page
    sp.role.setText("bad role!")
    sp._save()
    assert sp.msg.text() != win.ctl.i18n.tr("msg.saved")


def test_single_instance(qtbot):
    name = f"CloudLogPicker-test-{os.getpid()}"
    first = SingleInstance(name)
    assert first.try_primary()
    second = SingleInstance(name)
    try:
        with qtbot.waitSignal(first.activate_requested, timeout=3000):
            assert not second.try_primary()
    finally:
        qtbot.wait(100)
        first.close()


def test_jobs_page_preflight_and_cancel(win, qtbot, tmp_path, monkeypatch):
    from tests.conftest import make_spec

    monkeypatch.setattr("cloudlogpicker.application.runner.needs_warning", lambda b, s: True)
    monkeypatch.setattr(QMessageBox, "exec", lambda self: QMessageBox.StandardButton.No)
    spec = make_spec(tmp_path, LogType.AWS_VPC_FLOW)
    jid = win.ctl.manager.submit(spec)
    qtbot.waitUntil(lambda: win.ctl.repo.get(jid).state in (JobState.CANCELED, JobState.NO_OBJECTS), timeout=10000)


def _completed_job(win, tmp_path) -> str:
    from tests.conftest import make_spec

    jid = win.ctl.repo.create(make_spec(tmp_path))
    win.ctl.repo.set_state(jid, JobState.COMPLETED)
    win.jobs.reload()
    win.history.reload()
    return jid


@pytest.mark.parametrize("page", ["jobs", "history"])
def test_table_cells_have_full_text_tooltips_and_fitted_columns(win, qtbot, tmp_path, page):
    """T26: long values (period, log type, target) must not be silently elided."""
    from cloudlogpicker.ui.pages.common import MAX_COLUMN_WIDTH

    win.resize(1800, 900)  # wider than the contents, so a non-stretched last column would show a gap
    win.sidebar.setCurrentRow({"jobs": 1, "history": 2}[page])
    qtbot.wait(50)
    _completed_job(win, tmp_path)  # reload while the table is visible, as on job completion
    qtbot.wait(50)
    table = getattr(win, page).table
    assert table.rowCount() == 1
    for c in range(table.columnCount()):
        item = table.item(0, c)
        assert item.toolTip() == item.text()
    for c in range(table.columnCount() - 1):  # last column stretches
        want = min(table.sizeHintForColumn(c), MAX_COLUMN_WIDTH)
        assert table.columnWidth(c) >= want, (c, table.columnWidth(c), want)
    last = table.columnCount() - 1
    right_edge = table.columnViewportPosition(last) + table.columnWidth(last)
    assert right_edge >= table.viewport().width() - 1  # last column fills the remaining width


def test_history_finished_time_shown_in_jst(win, tmp_path):
    import re

    from cloudlogpicker.domain.timeutil import utc_to_jst

    jid = _completed_job(win, tmp_path)
    ended = datetime.fromisoformat(win.ctl.repo.get(jid).ended_at)
    cell = win.history.table.item(0, 0).text()
    assert re.fullmatch(r"\d{4}/\d{2}/\d{2} \d{2}:\d{2}", cell)
    assert cell == f"{utc_to_jst(ended):%Y/%m/%d %H:%M}"
    assert "JST" in win.history.table.horizontalHeaderItem(0).text()


def test_jst_timestamp_keeps_unparseable_values_visible():
    from cloudlogpicker.ui.pages.common import format_jst_timestamp

    assert format_jst_timestamp(None) == ""
    assert format_jst_timestamp("2026-12-09T15:00:00+00:00") == "2026/12/10 00:00"
    assert format_jst_timestamp("garbage") == "garbage"  # never hide data
    assert format_jst_timestamp("2026-12-09T15:00:00") == "2026-12-09T15:00:00"  # naive: no guessing


def _fill_demo_form(page, qtbot, out: Path) -> None:
    page.aws_account.setText("123456789012")
    page._search()
    _wait_candidates(qtbot, page)
    page.candidates.setCurrentRow(0)
    now = datetime.now()
    page.start.setDateTime(QDateTime(now - timedelta(hours=2)))
    page.end.setDateTime(QDateTime(now - timedelta(hours=1)))
    page.out_dir.setText(str(out))


def test_excel_option_only_for_merged_output(win, qtbot, tmp_path):
    page = win.retrieve
    assert not page.out_excel.isEnabled() and not page.out_excel.isChecked()
    page.out_merged.setChecked(True)
    assert page.out_excel.isEnabled()
    page.out_excel.setChecked(True)
    out = tmp_path / "out"
    out.mkdir()
    _fill_demo_form(page, qtbot, out)
    assert page.build_spec().excel_output is True
    page.out_zip.setChecked(True)
    assert not page.out_excel.isEnabled() and not page.out_excel.isChecked()
    assert page.build_spec().excel_output is False


def test_excel_option_restored_from_history(win, tmp_path):
    from dataclasses import replace

    from cloudlogpicker.domain.models import OutputMode
    from tests.conftest import make_spec

    spec = replace(make_spec(tmp_path, output_mode=OutputMode.MERGED), excel_output=True)
    jid = win.ctl.repo.create(spec)
    win.ctl.repo.set_state(jid, JobState.COMPLETED)
    win.history.reload()
    win.history.table.selectRow(0)
    win.history._restore()
    assert win.retrieve.out_merged.isChecked() and win.retrieve.out_excel.isChecked()


def test_end_to_end_demo_merged_job_with_excel(win, qtbot, tmp_path):
    page = win.retrieve
    out = tmp_path / "out"
    out.mkdir()
    page.out_merged.setChecked(True)
    page.out_excel.setChecked(True)
    _fill_demo_form(page, qtbot, out)
    page.submit_btn.click()
    qtbot.waitUntil(lambda: any(j.state.is_terminal for j in win.ctl.repo.list_all()), timeout=20000)
    job = win.ctl.repo.list_all()[0]
    assert job.state is JobState.COMPLETED, (job.state, job.error_code)
    assert list(out.glob("*.xlsx")) and list(out.glob("*.txt"))


def test_unexpected_error_in_job_action_is_shown_not_swallowed(win, qtbot, tmp_path, monkeypatch):
    """Regression: a non-domain exception in a button handler vanished under pythonw (no stderr)."""
    jid = _completed_job(win, tmp_path)
    win.ctl.repo.set_state(jid, JobState.PAUSED, reason="user")
    win.jobs.select(jid)
    shown: list = []
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: shown.append(a[2]))

    def boom(job_id):
        raise OSError(5, "denied")

    monkeypatch.setattr(win.ctl.manager, "cancel", boom)
    win.jobs.cancel_btn.click()
    assert len(shown) == 1
    assert win.ctl.i18n.tr("error.UNKNOWN") in shown[0]


def test_search_error_is_shown_in_the_candidate_list(win, qtbot, monkeypatch):
    """Regression (2026-12-11): an Azure search error was only written to the message label at the
    bottom of the page; the candidate list just went empty, which looked like "nothing found"."""
    from cloudlogpicker.domain.errors import AuthError

    page = win.retrieve
    page.aws_account.setText("123456789012")

    def fail(ctx):
        raise AuthError("azure authentication required")

    monkeypatch.setattr(win.ctl.discovery, "auto_candidates", fail)
    page._search()
    _wait_candidates(qtbot, page)
    shown = page.candidates.item(0)
    assert win.ctl.i18n.tr("error.AUTH_REQUIRED") in shown.text()
    assert not shown.flags() & Qt.ItemFlag.ItemIsSelectable
    assert page.message.text()
