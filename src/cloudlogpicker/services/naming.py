"""Output naming and safe path handling (Windows rules applied on every OS)."""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from cloudlogpicker.domain.errors import UnsafePathError, ValidationError
from cloudlogpicker.domain.models import JobSpec, OutputMode, Provider
from cloudlogpicker.domain.timeutil import utc_to_jst

WINDOWS_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
    | {"COM¹", "COM²", "COM³", "LPT¹", "LPT²", "LPT³"}
)
_FORBIDDEN = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
MAX_BASENAME = 150  # leave room for workspace paths under MAX_PATH-like limits


def validate_basename(name: str) -> str:
    """Validate a user-entered base name (no extension)."""
    if not name or not name.strip():
        raise ValidationError("file name is empty")
    if _FORBIDDEN.search(name):
        raise ValidationError("file name contains forbidden characters")
    if name != name.rstrip(" ."):
        raise ValidationError("file name must not end with dot or space")
    if name.split(".")[0].upper().rstrip(" ") in WINDOWS_RESERVED:
        raise ValidationError("file name is a reserved Windows name")
    if len(name) > MAX_BASENAME:
        raise ValidationError("file name too long")
    return name


def sanitize_component(text: str, max_len: int = 60) -> str:
    """Make an arbitrary label safe for use inside an auto-generated name."""
    s = _FORBIDDEN.sub("_", text).strip(" .")
    s = re.sub(r"\s+", "_", s)
    return s[:max_len] or "_"


def output_extension(spec: JobSpec, merged_ext: str | None = None) -> str:
    if spec.output_mode is OutputMode.RAW_ZIP:
        return ".zip"
    return merged_ext or ".json"


def auto_basename(spec: JobSpec) -> str:
    """e.g. AWS_VPCFlow_123456789012_20261201T000000_20261202T000000_JST."""
    s = utc_to_jst(spec.period.start_utc).strftime("%Y%m%dT%H%M%S")
    e = utc_to_jst(spec.period.end_utc).strftime("%Y%m%dT%H%M%S")
    is_aws = spec.provider is Provider.AWS
    who = (spec.selector.aws_account_id or "unknown") if is_aws else (spec.target_label or "target")
    return (
        f"{spec.provider.value.upper() if spec.provider is Provider.AWS else 'Azure'}_{spec.log_type.short_name}_"
        f"{sanitize_component(who)}_{s}_{e}_JST"
    )


def unique_path(directory: Path, basename: str, ext: str) -> Path:
    """Never overwrite: append (2), (3)... on collision (case-insensitive on Windows)."""
    existing = {p.name.lower() for p in directory.iterdir()} if directory.exists() else set()
    candidate = f"{basename}{ext}"
    n = 2
    while candidate.lower() in existing or (directory / candidate).exists():
        candidate = f"{basename} ({n}){ext}"
        n += 1
    return directory / candidate


def safe_relative_path(key: str) -> PurePosixPath:
    """Convert an untrusted object key to a safe relative POSIX path for ZIP entries / workspace.

    Rejects absolute paths, drive letters, '..' traversal, empty and reserved components.
    Characters forbidden on Windows are percent-encoded so the mapping is reversible
    (the original key is also recorded in the manifest).
    """
    if not key or "\x00" in key:
        raise UnsafePathError("empty or NUL key")
    parts: list[str] = []
    for raw in key.split("/"):
        if raw in ("", "."):
            continue
        if raw == "..":
            raise UnsafePathError("path traversal in key")
        comp = "".join(f"%{ord(ch):02X}" if (_FORBIDDEN.match(ch) or ch == "%") else ch for ch in raw)
        if comp != comp.rstrip(" ."):
            comp = comp[: len(comp.rstrip(" ."))] + "".join(f"%{ord(c):02X}" for c in comp[len(comp.rstrip(" .")) :])
        if comp.split(".")[0].upper() in WINDOWS_RESERVED:
            comp = "%5F" + comp
        parts.append(comp)
    if not parts:
        raise UnsafePathError("empty path")
    if re.match(r"^[A-Za-z]:", parts[0]):
        raise UnsafePathError("drive letter in key")
    return PurePosixPath(*parts)


def ensure_within(base: Path, candidate: Path) -> Path:
    """Resolve and assert ``candidate`` stays inside ``base`` (symlink-safe)."""
    b = base.resolve()
    c = candidate.resolve()
    if c != b and b not in c.parents:
        raise UnsafePathError("path escapes base directory")
    return c
