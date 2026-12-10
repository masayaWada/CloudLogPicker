"""AWS VPC Flow Logs text (space separated, gzip) merger.

- Header line written once; all inputs must share the exact same header (LogFormat).
- Records kept verbatim (original bytes) when ``start < E and end >= S``.
- Records whose start/end are '-' (e.g. NODATA/SKIPDATA without times) or non-numeric are
  quarantined and reported (never silently dropped).
- If the LogFormat lacks start or end, merging is impossible (MISSING_TIME_FIELD).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from cloudlogpicker.domain.models import Period
from cloudlogpicker.domain.timeutil import interval_overlaps
from cloudlogpicker.processors.base import MergeResult, Quarantine, SchemaMismatch, open_text_source
from cloudlogpicker.providers.base import CancelToken


class MissingTimeField(Exception):
    pass


class VpcTextMerger:
    def merge(
        self,
        inputs: list[tuple[str, Path]],
        period: Period,
        out_path: Path,
        quarantine: Quarantine,
        cancel: CancelToken,
        on_progress: Callable[[int], None],
    ) -> MergeResult:
        res = MergeResult(record_unit="record", output_ext=".txt")
        header: bytes | None = None
        idx_start = idx_end = -1
        with out_path.open("wb") as out:
            for key, path in inputs:
                cancel.raise_if_set()
                with open_text_source(path) as f:
                    first = f.readline()
                    if not first:
                        res.warnings.append("empty_source_file")
                        on_progress(path.stat().st_size)
                        continue
                    h = first.rstrip(b"\r\n")
                    if header is None:
                        cols = h.decode("ascii", "replace").split(" ")
                        if "start" not in cols or "end" not in cols:
                            raise MissingTimeField("LogFormat lacks start/end")
                        idx_start, idx_end = cols.index("start"), cols.index("end")
                        header = h
                        out.write(first if first.endswith(b"\n") else first + b"\n")
                    elif h != header:
                        raise SchemaMismatch("VPC flow log header differs between files")
                    ncols = header.count(b" ") + 1
                    for line in f:
                        if not line.strip():
                            continue
                        res.records_before += 1
                        parts = line.rstrip(b"\r\n").split(b" ")
                        try:
                            if len(parts) != ncols:
                                raise ValueError("column count")
                            s = int(parts[idx_start])
                            e = int(parts[idx_end])
                        except ValueError:
                            quarantine.put(key, line)
                            res.parse_errors += 1
                            continue
                        if interval_overlaps(s, e, period):
                            out.write(line if line.endswith(b"\n") else line + b"\n")
                            res.records_after += 1
                on_progress(path.stat().st_size)
        return res
