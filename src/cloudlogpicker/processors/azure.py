"""Azure mergers (NSG flow, VNet flow, App Gateway WAF, Front Door WAF).

Output keeps the source structure: ``{"records": [...]}`` objects stay records objects,
JSON Lines stay JSON Lines (kept lines are byte-identical). Only time extraction and the
minimum structural pruning (empty branches after tuple extraction) are applied; outer
``time``, counters, rule/MAC info and unknown fields are never rewritten.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import ijson

from cloudlogpicker.domain.models import Period
from cloudlogpicker.domain.timeutil import parse_iso8601
from cloudlogpicker.processors.base import MergeResult, Quarantine, SchemaMismatch, open_text_source
from cloudlogpicker.processors.jsonio import detect_format, dumps_preserving, iter_records
from cloudlogpicker.providers.base import CancelToken

_MS_THRESHOLD = 100_000_000_000  # >= 1e11 means milliseconds


class _RecordsWriter:
    def __init__(self, path: Path) -> None:
        self.fp = path.open("w", encoding="utf-8", newline="\n")
        self.fp.write('{"records":[')
        self.first = True

    def write(self, rec: Any) -> None:
        self.fp.write("\n" if self.first else ",\n")
        self.fp.write(dumps_preserving(rec))
        self.first = False

    def close(self) -> None:
        self.fp.write("\n]}\n")
        self.fp.close()


class _AzureMergerBase:
    record_unit = "record"

    def filter_record(self, rec: Any, period: Period, key: str, quarantine: Quarantine, res: MergeResult) -> Any | None:
        raise NotImplementedError

    def line_time_ok(self, obj: Any, period: Period) -> bool:
        raise NotImplementedError

    def merge(
        self,
        inputs: list[tuple[str, Path]],
        period: Period,
        out_path: Path,
        quarantine: Quarantine,
        cancel: CancelToken,
        on_progress: Callable[[int], None],
    ) -> MergeResult:
        res = MergeResult(record_unit=self.record_unit, output_ext=".json")
        formats = {}
        for key, path in inputs:
            fmt = detect_format(path)
            if fmt == "unknown":
                raise SchemaMismatch(f"unrecognized JSON layout in {key!r}")
            if fmt != "empty":
                formats[key] = fmt
        kinds = set(formats.values())
        if len(kinds) > 1:
            raise SchemaMismatch("mixed records-object and JSON Lines inputs")
        kind = kinds.pop() if kinds else "records"
        if kind == "lines":
            return self._merge_lines(inputs, period, out_path, quarantine, cancel, on_progress, res)
        writer = _RecordsWriter(out_path)
        try:
            for key, path in inputs:
                cancel.raise_if_set()
                if key not in formats:
                    res.warnings.append("empty_source_file")
                    on_progress(path.stat().st_size)
                    continue
                with open_text_source(path) as f:
                    try:
                        for rec in iter_records(f):
                            kept = self.filter_record(rec, period, key, quarantine, res)
                            if kept is not None:
                                writer.write(kept)
                    except ijson.JSONError:
                        # Truncated/corrupt document: keep raw file for inspection.
                        quarantine.put(key, b"<corrupt JSON document; original kept in RAW ZIP only>")
                        res.parse_errors += 1
                        res.errors.append({"code": "PARSE_ERROR", "object": key})
                on_progress(path.stat().st_size)
        finally:
            writer.close()
        return res

    def _merge_lines(
        self,
        inputs: list[tuple[str, Path]],
        period: Period,
        out_path: Path,
        quarantine: Quarantine,
        cancel: CancelToken,
        on_progress: Callable[[int], None],
        res: MergeResult,
    ) -> MergeResult:
        with out_path.open("wb") as out:
            for key, path in inputs:
                cancel.raise_if_set()
                with open_text_source(path) as f:
                    for line in f:
                        if not line.strip():
                            continue
                        try:
                            obj = json.loads(line)
                            ok = self.line_time_ok(obj, period)
                        except (ValueError, KeyError, TypeError):
                            quarantine.put(key, line)
                            res.parse_errors += 1
                            res.records_before += 1
                            continue
                        res.records_before += 1
                        if ok:
                            out.write(line if line.endswith(b"\n") else line + b"\n")
                            res.records_after += 1
                on_progress(path.stat().st_size)
        return res


class AzureWafMerger(_AzureMergerBase):
    """App Gateway / Front Door WAF: filter whole records by ISO 8601 ``time``."""

    record_unit = "record"

    def _time_ok(self, rec: Any, period: Period) -> bool:
        t = parse_iso8601(rec["time"])
        return period.start_utc <= t < period.end_utc

    def line_time_ok(self, obj: Any, period: Period) -> bool:
        return self._time_ok(obj, period)

    def filter_record(self, rec: Any, period: Period, key: str, quarantine: Quarantine, res: MergeResult) -> Any | None:
        res.records_before += 1
        try:
            ok = self._time_ok(rec, period)
        except (KeyError, TypeError, ValueError, AttributeError):
            quarantine.put(key, dumps_preserving(rec).encode("utf-8"))
            res.parse_errors += 1
            return None
        if ok:
            res.records_after += 1
            return rec
        return None


class _FlowMergerBase(_AzureMergerBase):
    record_unit = "flow_tuple"
    expect_ms: bool = False

    def line_time_ok(self, obj: Any, period: Period) -> bool:  # pragma: no cover - flow logs are records
        raise KeyError("flow logs in JSON Lines layout are not supported")

    def _tuple_ok(self, tup: Any, period: Period) -> bool:
        if not isinstance(tup, str):
            raise ValueError("tuple not string")
        ts = int(tup.split(",", 1)[0])
        is_ms = ts >= _MS_THRESHOLD
        if is_ms != self.expect_ms:
            raise ValueError("timestamp unit does not match schema")
        sec = ts / 1000 if self.expect_ms else ts
        return period.start_utc.timestamp() <= sec < period.end_utc.timestamp()

    def _filter_tuples(
        self, holder: dict[str, Any], period: Period, key: str, quarantine: Quarantine, res: MergeResult
    ) -> bool:
        tuples = holder.get("flowTuples")
        if not isinstance(tuples, list):
            raise ValueError("flowTuples missing")
        kept = []
        for t in tuples:
            res.records_before += 1
            try:
                if self._tuple_ok(t, period):
                    kept.append(t)
            except (ValueError, TypeError):
                quarantine.put(key, json.dumps(t, ensure_ascii=False).encode("utf-8"))
                res.parse_errors += 1
        res.records_after += len(kept)
        holder["flowTuples"] = kept
        return bool(kept)


class NsgFlowMerger(_FlowMergerBase):
    """records[].properties.flows[].flows[].flowTuples ; tuple[0] = epoch seconds (R08 v1/v2)."""

    expect_ms = False

    def filter_record(self, rec: Any, period: Period, key: str, quarantine: Quarantine, res: MergeResult) -> Any | None:
        try:
            rule_flows = rec["properties"]["flows"]
            new_rules = []
            for rule in rule_flows:
                new_macs = [m for m in rule["flows"] if self._filter_tuples(m, period, key, quarantine, res)]
                if new_macs:
                    rule["flows"] = new_macs
                    new_rules.append(rule)
        except (KeyError, TypeError, ValueError):
            quarantine.put(key, dumps_preserving(rec).encode("utf-8"))
            res.parse_errors += 1
            return None
        if not new_rules:
            return None
        rec["properties"]["flows"] = new_rules
        return rec


class VnetFlowMerger(_FlowMergerBase):
    """records[].flowRecords.flows[].flowGroups[].flowTuples ; tuple[0] = epoch milliseconds.

    The millisecond unit is inferred from R09's example (13 digits); validation task V-AZ-VNET-TS.
    """

    expect_ms = True

    def filter_record(self, rec: Any, period: Period, key: str, quarantine: Quarantine, res: MergeResult) -> Any | None:
        try:
            flows = rec["flowRecords"]["flows"]
            new_flows = []
            for fl in flows:
                groups = [g for g in fl["flowGroups"] if self._filter_tuples(g, period, key, quarantine, res)]
                if groups:
                    fl["flowGroups"] = groups
                    new_flows.append(fl)
        except (KeyError, TypeError, ValueError):
            quarantine.put(key, dumps_preserving(rec).encode("utf-8"))
            res.parse_errors += 1
            return None
        if not new_flows:
            return None
        rec["flowRecords"]["flows"] = new_flows
        return rec
