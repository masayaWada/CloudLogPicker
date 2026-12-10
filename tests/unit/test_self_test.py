"""T30: packaging self-test must report failures as data, never raise.

The frozen EXE is a windowed app; an uncaught exception there opens a modal
bootloader dialog and blocks the build script forever.
"""

from __future__ import annotations

import importlib
import sys

import pytest

from cloudlogpicker import __main__ as entry


def test_self_test_all_ok_in_dev_env() -> None:
    res = entry.self_test()
    assert res["i18n"] == "ok"
    assert all(v == "ok" for v in res.values())


def test_self_test_reports_import_error_without_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    real_import = importlib.import_module

    def fake_import(name: str, package: str | None = None) -> object:
        if name == "ijson":
            raise PermissionError("locked")
        return real_import(name, package)

    monkeypatch.setattr(importlib, "import_module", fake_import)
    res = entry.self_test()
    assert res["ijson"] == "error: PermissionError"


def test_self_test_reports_i18n_failure_without_raising(monkeypatch: pytest.MonkeyPatch) -> None:
    from cloudlogpicker.ui import i18n

    class Broken:
        def __init__(self, *_: object) -> None:
            raise PermissionError("locked")

    monkeypatch.setattr(i18n, "Translator", Broken)
    res = entry.self_test()
    assert res["i18n"] == "error: PermissionError"


def test_main_self_test_returns_1_on_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(entry, "self_test", lambda: {"x": "error: OSError"})
    monkeypatch.setattr(sys, "argv", ["CloudLogPicker.exe", "--self-test"])
    assert entry.main() == 1
    assert "error: OSError" in capsys.readouterr().out


def test_main_self_test_returns_1_on_unexpected_exception(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def boom() -> dict[str, str]:
        raise RuntimeError("unexpected")

    monkeypatch.setattr(entry, "self_test", boom)
    monkeypatch.setattr(sys, "argv", ["CloudLogPicker.exe", "--self-test"])
    assert entry.main() == 1
    assert "RuntimeError" in capsys.readouterr().out
