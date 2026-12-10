"""Application data locations (%LOCALAPPDATA%/CloudLogPicker on Windows)."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from cloudlogpicker import APP_NAME


def app_data_dir() -> Path:
    override = os.environ.get("CLOUDLOGPICKER_HOME")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
        return Path(base) / APP_NAME
    # Development on non-Windows hosts only (Windows 11 is the supported target).
    return Path.home() / ".local" / "share" / APP_NAME
