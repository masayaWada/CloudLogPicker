"""T26 Japanese/English resources: no missing keys."""

import json
import re
from importlib import resources
from pathlib import Path

from cloudlogpicker.domain.errors import ErrorCode
from cloudlogpicker.domain.models import JobState, LogType, PauseReason
from cloudlogpicker.ui.i18n import Translator, format_bytes

SRC = Path(__file__).resolve().parents[2] / "src" / "cloudlogpicker"


def load(lang):
    return json.loads(resources.files("cloudlogpicker.resources.i18n").joinpath(f"{lang}.json").read_text("utf-8"))


def test_same_keys_and_placeholders():
    ja, en = load("ja"), load("en")
    assert ja.keys() == en.keys()
    for k in ja:
        assert set(re.findall(r"{(\w+)}", ja[k])) == set(re.findall(r"{(\w+)}", en[k])), k


def test_all_static_keys_used_in_ui_exist():
    keys = load("en").keys()
    used = set()
    for p in (SRC / "ui").rglob("*.py"):
        used |= set(re.findall(r"\bt(?:r)?\(\"([a-z_]+\.[a-z_.]+)\"", p.read_text("utf-8")))
    missing = {k for k in used if k not in keys}
    assert not missing


def test_dynamic_families_complete():
    keys = load("ja").keys()
    for c in ErrorCode:
        assert f"error.{c.value}" in keys
    for s in JobState:
        assert f"state.{s.value}" in keys
    for lt in LogType:
        assert f"logtype.{lt.value}" in keys
    for r in PauseReason:
        assert f"reason.pause.{r.value}" in keys
    for src in (SRC / "providers").rglob("discovery.py"):
        for reason in re.findall(r"\"([a-z_]+)\"\)", src.read_text("utf-8")):
            if reason.endswith(
                ("_type", "_configured", "_destination", "_storage", "_subscription", "_enabled", "_settings")
            ):
                assert f"reason.{reason}" in keys, reason


def test_translator_and_format():
    t = Translator("ja")
    assert t.tr("nav.retrieve") == "ログ取得"
    assert Translator("en").tr("confirm.long_running", size="1.00 GB", duration="0:30:00").startswith("This log")
    assert format_bytes(1_000_000_000) == "1.00 GB"
