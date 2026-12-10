"""Japanese / English UI resources (JSON). Missing keys are a test failure (T26)."""

from __future__ import annotations

import json
import locale
from importlib import resources
from typing import Any

LANGS = ("ja", "en")


def _load(lang: str) -> dict[str, str]:
    data = resources.files("cloudlogpicker.resources.i18n").joinpath(f"{lang}.json").read_text(encoding="utf-8")
    return dict(json.loads(data))


def system_language() -> str:
    try:
        from PySide6.QtCore import QLocale

        name = QLocale.system().name()
    except Exception:
        name = locale.getlocale()[0] or ""
    return "ja" if name.lower().startswith("ja") else "en"


class Translator:
    def __init__(self, lang: str = "system") -> None:
        self.set_language(lang)

    def set_language(self, lang: str) -> None:
        self.lang = system_language() if lang == "system" else lang
        self._t = _load(self.lang)
        self._fallback = _load("en")

    def tr(self, key: str, **kw: Any) -> str:
        text = self._t.get(key) or self._fallback.get(key) or key
        return text.format(**kw) if kw else text


def format_bytes(n: int | None) -> str:
    if n is None:
        return "-"
    units = ["B", "KB", "MB", "GB", "TB"]
    v = float(n)
    for u in units:
        if v < 1000 or u == units[-1]:
            return f"{v:.0f} {u}" if u == "B" else f"{v:.2f} {u}"
        v /= 1000  # decimal units, consistent with 1 GB = 10^9 bytes
    return f"{n} B"


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "-"
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}"
