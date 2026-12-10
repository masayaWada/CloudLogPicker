"""Merged-output processors.

Rules (docs/01 §4, docs/03): only extract by time and keep structure; never transform
values; never silently drop unparseable data (it goes to a quarantine file and the
job ends in PARSE_ERROR); heterogeneous schemas stop the merge (user is guided to RAW ZIP).
"""

from __future__ import annotations

import gzip
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Protocol

from cloudlogpicker.domain.models import Period
from cloudlogpicker.providers.base import CancelToken

GZIP_MAGIC = b"\x1f\x8b"
PARQUET_MAGIC = b"PAR1"


def sniff(path: Path) -> str:
    with path.open("rb") as f:
        head = f.read(4)
    if head[:2] == GZIP_MAGIC:
        return "gzip"
    if head == PARQUET_MAGIC:
        return "parquet"
    return "plain"


def open_text_source(path: Path) -> IO[bytes]:
    """Open possibly-gzipped source for binary line reading."""
    if sniff(path) == "gzip":
        return gzip.open(path, "rb")  # type: ignore[return-value]
    return path.open("rb")


@dataclass(slots=True)
class MergeResult:
    records_before: int = 0
    records_after: int = 0
    parse_errors: int = 0
    record_unit: str = "record"
    warnings: list[str] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)
    output_ext: str = ".json"


class SchemaMismatch(Exception):
    """Inputs have incompatible structure; merging stopped (use RAW ZIP)."""


class Quarantine:
    """Writes unparseable raw input fragments verbatim (lazy file creation)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self._fp: IO[bytes] | None = None
        self.count = 0

    def put(self, source_key: str, raw: bytes) -> None:
        if self._fp is None:
            self._fp = self.path.open("wb")
        self._fp.write(f"# source: {source_key!r}\n".encode())
        self._fp.write(raw if raw.endswith(b"\n") else raw + b"\n")
        self.count += 1

    def close(self) -> None:
        if self._fp is not None:
            self._fp.close()


class Merger(Protocol):
    def merge(
        self,
        inputs: list[tuple[str, Path]],
        period: Period,
        out_path: Path,
        quarantine: Quarantine,
        cancel: CancelToken,
        on_progress: Callable[[int], None],
    ) -> MergeResult: ...
