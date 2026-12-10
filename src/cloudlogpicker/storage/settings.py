"""User settings (settings.json, atomic write). No secrets are ever stored here."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any

from cloudlogpicker.domain.errors import ValidationError
from cloudlogpicker.domain.models import validate_role_name
from cloudlogpicker.storage.atomic import atomic_write_text

log = logging.getLogger(__name__)

PARALLELISM_MIN, PARALLELISM_MAX = 1, 20
RETRIES_MIN, RETRIES_MAX = 0, 10
LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL")


@dataclass(frozen=True, slots=True)
class Settings:
    schema_version: int = 1
    aws_role_name: str = ""  # no default role name is hard-coded (docs/04 §5)
    aws_profile: str = ""
    workspace_dir: str = ""  # "" = <output_dir>/.cloudlogpicker-work
    default_output_dir: str = ""
    parallelism: int = 5
    max_retries: int = 3
    capacity_margin_bytes: int = 1_000_000_000  # design proposal, PoC to tune
    capacity_margin_ratio: float = 0.10
    history_retention_days: int = 0  # 0 = unlimited (initial value)
    language: str = "system"  # system | ja | en
    theme: str = "system"  # system | light | dark
    notifications: bool = True
    minimize_to_tray: bool = True
    diagnostic_level: str = "INFO"
    check_updates_on_start: bool = True
    include_prereleases: bool = False

    def validated(self) -> Settings:
        if self.aws_role_name:
            validate_role_name(self.aws_role_name)
        if not PARALLELISM_MIN <= self.parallelism <= PARALLELISM_MAX:
            raise ValidationError("parallelism out of range")
        if not RETRIES_MIN <= self.max_retries <= RETRIES_MAX:
            raise ValidationError("retries out of range")
        if self.history_retention_days < 0:
            raise ValidationError("retention must be >= 0")
        if self.language not in ("system", "ja", "en"):
            raise ValidationError("language")
        if self.theme not in ("system", "light", "dark"):
            raise ValidationError("theme")
        if self.diagnostic_level not in LOG_LEVELS:
            raise ValidationError("diagnostic level")
        if self.capacity_margin_bytes < 0 or not 0 <= self.capacity_margin_ratio <= 1:
            raise ValidationError("capacity margin")
        return self


class SettingsStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def load(self) -> Settings:
        if not self.path.exists():
            return Settings()
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            # Keep the broken file for the user; fall back to defaults visibly.
            backup = self.path.with_suffix(".json.broken")
            try:
                self.path.replace(backup)
            except OSError:
                pass
            log.warning("settings_unreadable")
            return Settings()
        known = {f.name for f in fields(Settings)}
        data: dict[str, Any] = {k: v for k, v in raw.items() if k in known}
        try:
            return replace(Settings(), **data).validated()
        except (ValidationError, TypeError):
            log.warning("settings_invalid_defaults_used")
            return Settings()

    def save(self, settings: Settings) -> None:
        settings.validated()
        atomic_write_text(self.path, json.dumps(asdict(settings), ensure_ascii=False, indent=2))
