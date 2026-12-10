"""Safe external CLI invocation (aws / az).

- Executables are resolved only from absolute PATH entries (never the current directory).
- Arguments are passed as a list (no shell). Because ``az`` is a ``.cmd`` batch file on
  Windows, every argument is validated against a strict allowlist pattern to prevent
  cmd.exe metacharacter injection.
- CLI output is never written to diagnostics in full.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from cloudlogpicker.domain.errors import CloudLogPickerError, ErrorCode, ValidationError

_SAFE_ARG = re.compile(r"^[A-Za-z0-9_.@+=:/-]{1,256}$")
_WIN_EXTS = (".exe", ".cmd", ".bat")


@dataclass(frozen=True, slots=True)
class CliResult:
    returncode: int
    stdout: str
    stderr: str


def find_executable(name: str, path_env: str | None = None) -> Path | None:
    path_env = os.environ.get("PATH", "") if path_env is None else path_env
    exts = _WIN_EXTS if sys.platform == "win32" else ("",)
    for entry in path_env.split(os.pathsep):
        if not entry or not os.path.isabs(entry):
            continue  # ignore relative entries such as "." (planting protection)
        for ext in exts:
            cand = Path(entry) / f"{name}{ext}"
            if cand.is_file() and os.access(cand, os.X_OK):
                return cand
    return None


def validate_args(args: list[str]) -> None:
    for a in args:
        if not _SAFE_ARG.fullmatch(a):
            raise ValidationError("unsafe CLI argument")


def run_cli(exe: Path, args: list[str], timeout: float = 30.0) -> CliResult:
    validate_args(args)
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0
    try:
        p = subprocess.run(  # noqa: S603 - fixed executable, validated args, no shell
            [str(exe), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired as exc:
        raise CloudLogPickerError("CLI timed out", code=ErrorCode.TRANSIENT) from exc
    except OSError as exc:
        raise CloudLogPickerError("CLI could not be started", code=ErrorCode.CLI_NOT_FOUND) from exc
    return CliResult(p.returncode, p.stdout, p.stderr)


def start_interactive(exe: Path, args: list[str]) -> subprocess.Popen[bytes]:
    """Launch an interactive login (browser flow); caller polls for completion off the GUI thread."""
    validate_args(args)
    return subprocess.Popen([str(exe), *args], stdin=subprocess.DEVNULL)  # noqa: S603


def parse_version(text: str, pattern: str) -> tuple[int, ...] | None:
    m = re.search(pattern, text)
    if not m:
        return None
    return tuple(int(x) for x in m.group(1).split("."))
