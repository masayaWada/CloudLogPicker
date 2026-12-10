"""Diagnostics: allowlisted structured events, masking, rotation, user-reviewed ZIP export.

Even at DEBUG level only allowlisted event names and allowlisted fields are written; any
string value is passed through ``sanitize`` which masks account/subscription ids, ARNs,
URLs, IPs, emails, paths, key material and long tokens. Nothing is ever sent anywhere.
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import platform
import re
import sys
import zipfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cloudlogpicker import __version__

ALLOWED_EVENTS = frozenset(
    {
        "app_start",
        "app_exit",
        "job_state",
        "job_error",
        "object_retry",
        "object_failed",
        "preflight",
        "auth_check",
        "update_check",
        "settings_changed",
        "db_migration",
        "ui_error",
    }
)
ALLOWED_FIELDS = frozenset(
    {
        "state",
        "code",
        "provider",
        "log_type",
        "stage",
        "attempt",
        "count",
        "bytes",
        "elapsed_ms",
        "output_mode",
        "result",
        "level",
        "setting",
        "version",
        "job_ref",
    }
)

_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"-----BEGIN [A-Z ]+-----.*?-----END [A-Z ]+-----", re.S), "<PEM>"),
    (re.compile(r"\b(AKIA|ASIA)[A-Z0-9]{16}\b"), "<AWS_KEY_ID>"),
    (re.compile(r"(?i)(sig|se|sp|sv|skoid|sktid)=[^&\s]+"), r"\1=<SAS>"),
    (re.compile(r"(?i)\b(bearer|token|secret|password|accountkey)\s*[=:]\s*\S+"), r"\1=<SECRET>"),
    (re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]*"), "<JWT>"),
    (re.compile(r"\barn:aws[a-z-]*:[^\s\"']+"), "<ARN>"),
    (re.compile(r"(?i)\bhttps?://[^\s\"']+"), "<URL>"),
    (re.compile(r"(?i)\bs3://[^\s\"']+"), "<S3_URL>"),
    (re.compile(r"(?i)/subscriptions/[^\s\"']+"), "<ARM_ID>"),
    (re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"), "<GUID>"),
    (re.compile(r"\b\d{12}\b"), "<ACCOUNT>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "<EMAIL>"),
    (re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b"), "<IP>"),
    (re.compile(r"\b(?:[0-9a-fA-F]{1,4}:){2,7}[0-9a-fA-F]{0,4}\b"), "<IP6>"),
    (re.compile(r"(?i)\b[a-z]:\\[^\s\"']*"), "<PATH>"),
    (re.compile(r"(?<![\w<])/(?:Users|home|var|tmp|private|opt|etc)/[^\s\"']*"), "<PATH>"),
    (re.compile(r"\b[A-Za-z0-9+/=_-]{32,}\b"), "<TOKEN>"),
]


def sanitize(text: str) -> str:
    out = text
    for pat, repl in _PATTERNS:
        out = pat.sub(repl, out)
    return out[:500]


def _sanitize_value(v: Any) -> Any:
    if isinstance(v, bool | int | float) or v is None:
        return v
    return sanitize(str(v))


class StructuredLogger:
    def __init__(self, directory: Path, level: str = "INFO", max_bytes: int = 10_000_000, backups: int = 5) -> None:
        self.directory = directory
        directory.mkdir(parents=True, exist_ok=True)
        self._logger = logging.getLogger("cloudlogpicker.diagnostics")
        self._logger.propagate = False
        for h in list(self._logger.handlers):
            self._logger.removeHandler(h)
            h.close()
        handler = logging.handlers.RotatingFileHandler(
            directory / "diagnostics.log", maxBytes=max_bytes, backupCount=backups, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(message)s"))
        self._logger.addHandler(handler)
        self.set_level(level)

    def set_level(self, level: str) -> None:
        self._logger.setLevel(getattr(logging, level, logging.INFO))

    def event(self, name: str, level: int = logging.INFO, **fields: Any) -> None:
        if name not in ALLOWED_EVENTS:
            name = "unlisted_event"
        rec = {
            "ts": datetime.now(UTC).isoformat(timespec="seconds"),
            "level": logging.getLevelName(level),
            "event": name,
            **{k: _sanitize_value(v) for k, v in fields.items() if k in ALLOWED_FIELDS},
        }
        self._logger.log(level, json.dumps(rec, ensure_ascii=False))

    def close(self) -> None:
        for h in list(self._logger.handlers):
            h.close()
            self._logger.removeHandler(h)


def environment_info() -> dict[str, str]:
    import importlib.metadata as md

    deps = {}
    for pkg in ("PySide6-Essentials", "boto3", "botocore", "azure-identity", "azure-storage-blob", "pyarrow"):
        try:
            deps[pkg] = md.version(pkg)
        except md.PackageNotFoundError:
            deps[pkg] = "not installed"
    return {
        "app_version": __version__,
        "python": sys.version.split()[0],
        "os": f"{platform.system()} {platform.release()} {platform.machine()}",
        **{f"dep:{k}": v for k, v in deps.items()},
    }


def build_preview(directory: Path) -> dict[str, str]:
    """Exactly the files that would go into the ZIP; contents re-sanitized for review."""
    files: dict[str, str] = {"environment.json": json.dumps(environment_info(), indent=2)}
    for p in sorted(directory.glob("diagnostics.log*")):
        text = p.read_text(encoding="utf-8", errors="replace")
        files[p.name] = "\n".join(sanitize(line) for line in text.splitlines())
    return files


def export_zip(preview: dict[str, str], target: Path) -> Path:
    """Write the reviewed preview. Never includes SQLite, settings, manifests or logs content."""
    from cloudlogpicker.services.naming import unique_path

    final = unique_path(target.parent, target.stem, ".zip")
    with zipfile.ZipFile(final, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in preview.items():
            zf.writestr(name, content)
    return final
