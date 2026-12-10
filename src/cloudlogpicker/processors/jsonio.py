"""Streaming JSON helpers that preserve number text and key order."""

from __future__ import annotations

import json
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path
from typing import IO, Any

import ijson

from cloudlogpicker.processors.base import open_text_source


def dumps_preserving(v: Any) -> str:
    """Serialize ijson output (Decimal numbers) without changing numeric text."""
    if isinstance(v, dict):
        return "{" + ",".join(f"{json.dumps(k, ensure_ascii=False)}:{dumps_preserving(x)}" for k, x in v.items()) + "}"
    if isinstance(v, list):
        return "[" + ",".join(dumps_preserving(x) for x in v) + "]"
    if isinstance(v, Decimal):
        return str(v)
    return json.dumps(v, ensure_ascii=False)


def detect_format(path: Path) -> str:
    """Return 'records' for ``{"records": [...]}``, 'lines' for JSON Lines, or 'unknown'.

    Azure Monitor resource-log blobs may be either form (R11 text is ambiguous;
    validation task V-AZ-JSON-FORMAT).
    """
    with open_text_source(path) as f:
        try:
            for prefix, event, value in ijson.parse(f):
                if prefix == "" and event == "map_key":
                    if value == "records":
                        return "records"
                    break
                if prefix == "" and event not in ("start_map",):
                    return "unknown"
        except ijson.JSONError:
            pass
    # fallback: JSON Lines if the first non-empty line is a standalone object
    with open_text_source(path) as f:
        for line in f:
            if line.strip():
                try:
                    return "lines" if isinstance(json.loads(line), dict) else "unknown"
                except ValueError:
                    return "unknown"
    return "empty"


def iter_records(fp: IO[bytes]) -> Iterator[Any]:
    yield from ijson.items(fp, "records.item", use_float=False)
