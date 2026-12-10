"""AWS WAF JSON Lines merger. Each kept line is written byte-for-byte unchanged."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

from cloudlogpicker.domain.models import Period
from cloudlogpicker.processors.base import MergeResult, Quarantine, open_text_source
from cloudlogpicker.providers.base import CancelToken


class WafJsonlMerger:
    def merge(
        self,
        inputs: list[tuple[str, Path]],
        period: Period,
        out_path: Path,
        quarantine: Quarantine,
        cancel: CancelToken,
        on_progress: Callable[[int], None],
    ) -> MergeResult:
        res = MergeResult(record_unit="record", output_ext=".jsonl")
        s_ms = int(period.start_utc.timestamp() * 1000)
        e_ms = int(period.end_utc.timestamp() * 1000)
        with out_path.open("wb") as out:
            for key, path in inputs:
                cancel.raise_if_set()
                with open_text_source(path) as f:
                    for line in f:
                        if not line.strip():
                            continue
                        res.records_before += 1
                        try:
                            obj = json.loads(line)
                            ts = obj["timestamp"]
                            if not isinstance(ts, int) or isinstance(ts, bool):
                                raise ValueError("timestamp type")
                        except (ValueError, KeyError, TypeError):
                            quarantine.put(key, line)
                            res.parse_errors += 1
                            continue
                        if s_ms <= ts < e_ms:
                            out.write(line if line.endswith(b"\n") else line + b"\n")
                            res.records_after += 1
                on_progress(path.stat().st_size)
        return res
