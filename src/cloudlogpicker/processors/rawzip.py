"""RAW ZIP builder: source bytes stored unchanged, original hierarchy kept (ZIP64)."""

from __future__ import annotations

import zipfile
from collections.abc import Callable
from pathlib import Path

from cloudlogpicker.providers.base import CancelToken
from cloudlogpicker.services.naming import safe_relative_path

_COMPRESSED_SUFFIXES = (".gz", ".parquet", ".zip")
CHUNK = 1024 * 1024


def build_raw_zip(
    entries: list[tuple[str, Path]],
    zip_path: Path,
    manifest_bytes: bytes,
    cancel: CancelToken,
    on_progress: Callable[[int], None],
) -> dict[str, str]:
    """Write entries; return mapping {zip entry name: original key} for altered names."""
    mapping: dict[str, str] = {}
    used: set[str] = set()
    with zipfile.ZipFile(zip_path, "w", allowZip64=True) as zf:
        for key, src in entries:
            cancel.raise_if_set()
            arc = str(safe_relative_path(key))
            if arc.lower() in used or arc.lower() == "manifest.json":
                raise ValueError("duplicate archive entry")
            used.add(arc.lower())
            if arc != key:
                mapping[arc] = key
            comp = zipfile.ZIP_STORED if key.endswith(_COMPRESSED_SUFFIXES) else zipfile.ZIP_DEFLATED
            zi = zipfile.ZipInfo(arc)
            zi.compress_type = comp
            zi.file_size = src.stat().st_size
            with src.open("rb") as fin, zf.open(zi, "w", force_zip64=True) as fout:
                while chunk := fin.read(CHUNK):
                    cancel.raise_if_set()
                    fout.write(chunk)
                    on_progress(len(chunk))
        zf.writestr("manifest.json", manifest_bytes, compress_type=zipfile.ZIP_DEFLATED)
    return mapping
