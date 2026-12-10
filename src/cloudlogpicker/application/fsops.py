from __future__ import annotations

import os
import sys
from pathlib import Path

from cloudlogpicker.domain.errors import CloudLogPickerError, ErrorCode


def rename_no_overwrite(src: Path, dst: Path) -> None:
    """Atomic rename that never replaces an existing file (Windows rename semantics everywhere)."""
    if sys.platform == "win32":
        os.rename(src, dst)  # raises FileExistsError if dst exists
        return
    try:
        os.link(src, dst)
    except FileExistsError as exc:
        raise CloudLogPickerError("output exists", code=ErrorCode.OUTPUT_EXISTS) from exc
    os.unlink(src)
