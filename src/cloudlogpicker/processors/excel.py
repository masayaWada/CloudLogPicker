"""Optional Excel (.xlsx) view of a merged output file (user decision 2026-12-11).

The merged file written by the mergers remains the source of truth and is never modified.
This module reads it back and writes an additional workbook with light formatting only:

- every original column/value is kept as-is (text; Parquet keeps its native numbers);
- time columns get a ``<name>_jst`` companion column (Excel datetime, Japan time, UTC+9);
- protocol codes get a ``protocol_name`` companion column (TCP/UDP/...; unknown -> blank);
- nested JSON objects are flattened to ``a.b`` columns; arrays stay compact JSON text;
- Azure flow logs become one row per flow tuple, tuple fields split into named columns;
- header row frozen with an autofilter; rows split into sheets of ``rows_per_sheet``.

Strings are always written with ``write_string`` (never interpreted as formulas). Cells longer
than Excel's limit are truncated by the writer; they are counted and reported (the full value
stays in the merged file). Streaming via XlsxWriter ``constant_memory`` with temp files in
``tmpdir`` (the job workspace), so data never goes to a shared temp folder.
"""

from __future__ import annotations

import errno
import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from cloudlogpicker.domain.errors import DiskFullError
from cloudlogpicker.domain.models import LogType
from cloudlogpicker.domain.timeutil import JST, parse_iso8601
from cloudlogpicker.processors.base import sniff
from cloudlogpicker.processors.jsonio import detect_format, dumps_preserving, iter_records
from cloudlogpicker.providers.base import CancelToken

ROWS_PER_SHEET = 1_000_000  # Excel max is 1,048,576 rows incl. header (user decision: split sheets)
MAX_COLUMNS = 16_384
CELL_MAX = 32_767
_CANCEL_EVERY = 2_000
_EPOCH = datetime(1970, 1, 1)
_JST_OFFSET = timedelta(hours=9)

DATETIME = "datetime"
DATETIME_MS = "datetime_ms"
TEXT = "text"
_FORMATS = {DATETIME: "yyyy/mm/dd hh:mm:ss", DATETIME_MS: "yyyy/mm/dd hh:mm:ss.000"}

# IANA protocol numbers (VPC, VNet) and NSG letters -> names. Unknown codes stay blank.
_IANA = {
    "1": "ICMP",
    "2": "IGMP",
    "4": "IPv4",
    "6": "TCP",
    "17": "UDP",
    "41": "IPv6",
    "47": "GRE",
    "50": "ESP",
    "51": "AH",
    "58": "ICMPv6",
    "89": "OSPF",
    "132": "SCTP",
}
_NSG_PROTO = {"T": "TCP", "U": "UDP"}

# Official field order (Microsoft Learn R08/R09, checked 2026-12-11).
NSG_TUPLE_FIELDS = (
    "tuple_time",
    "src_ip",
    "dst_ip",
    "src_port",
    "dst_port",
    "protocol",
    "direction",
    "decision",
    "flow_state",
    "packets_src_to_dst",
    "bytes_src_to_dst",
    "packets_dst_to_src",
    "bytes_dst_to_src",
)
VNET_TUPLE_FIELDS = (
    "tuple_time",
    "src_ip",
    "dst_ip",
    "src_port",
    "dst_port",
    "protocol",
    "direction",
    "flow_state",
    "encryption",
    "packets_src_to_dst",
    "bytes_src_to_dst",
    "packets_dst_to_src",
    "bytes_dst_to_src",
    "pls_link_id",
    "src_nat_ip",
    "src_nat_port",
)


class ExcelLimitError(Exception):
    """The data cannot be represented in a worksheet (e.g. more than 16,384 columns)."""


@dataclass(frozen=True, slots=True)
class Column:
    name: str
    kind: str = TEXT


@dataclass(frozen=True, slots=True)
class ExcelResult:
    rows: int
    sheets: int
    columns: int
    truncated_cells: int
    truncated_examples: tuple[str, ...] = ()


@dataclass(slots=True)
class _Table:
    columns: list[Column]
    rows: Iterator[list[Any]]
    passes: int = 1


# ------------------------------------------------------------------ value helpers
def epoch_s_to_jst(v: Any) -> datetime | None:
    try:
        return _EPOCH + timedelta(seconds=int(v)) + _JST_OFFSET
    except (TypeError, ValueError, OverflowError):
        return None


def epoch_ms_to_jst(v: Any) -> datetime | None:
    try:
        return _EPOCH + timedelta(milliseconds=int(v)) + _JST_OFFSET
    except (TypeError, ValueError, OverflowError):
        return None


def iso_to_jst(v: Any) -> datetime | None:
    if not isinstance(v, str):
        return None
    try:
        dt = parse_iso8601(v)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return None  # ambiguous; leave blank rather than guess
    return dt.astimezone(JST).replace(tzinfo=None)


def protocol_name(v: Any) -> str | None:
    s = str(v).strip() if v is not None else ""
    return _IANA.get(s) or _NSG_PROTO.get(s.upper())


def scalar_text(v: Any) -> Any:
    """JSON scalar -> cell value without changing its text (numbers keep their spelling)."""
    if v is None:
        return None
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, Decimal | int | float):
        return str(v)
    if isinstance(v, dict | list):
        return dumps_preserving(v)
    return str(v)


def flatten(obj: Any, prefix: str = "", out: dict[str, Any] | None = None, skip: str | None = None) -> dict[str, Any]:
    """Objects -> dotted keys; arrays stay JSON text (structure preserved, not exploded)."""
    out = {} if out is None else out
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = f"{prefix}.{k}" if prefix else str(k)
            if skip is not None and key == skip:
                continue
            if isinstance(v, dict) and v:
                flatten(v, key, out, skip)
            else:
                out[key] = scalar_text(v)
    else:
        out[prefix or "value"] = scalar_text(obj)
    return out


def _loads(line: bytes) -> Any:
    return json.loads(line, parse_float=Decimal, parse_int=Decimal)


# ------------------------------------------------------------------ byte-counting readers
class _Progress:
    def __init__(self, on_progress: Callable[[int], None]) -> None:
        self.cb = on_progress

    def lines(self, path: Path) -> Iterator[bytes]:
        with path.open("rb") as f:
            for line in f:
                self.cb(len(line))
                yield line

    def json_records(self, path: Path) -> Iterator[Any]:
        """Records of an Azure-style file: ``{"records": [...]}`` or JSON Lines."""
        if detect_format(path) == "lines":
            for line in self.lines(path):
                if line.strip():
                    yield _loads(line)
            return
        size = path.stat().st_size
        with path.open("rb") as f:
            reported = 0
            for rec in iter_records(f):
                pos = f.tell()
                if pos > reported:
                    self.cb(pos - reported)
                    reported = pos
                yield rec
            if size > reported:
                self.cb(size - reported)


# ------------------------------------------------------------------ table builders
def _with_companions(names: list[str], time_cols: dict[str, str], proto_col: str | None) -> list[Column]:
    cols: list[Column] = []
    for n in names:
        cols.append(Column(n))
        if n in time_cols:
            cols.append(Column(f"{n}_jst", DATETIME_MS if time_cols[n] in ("epoch_ms", "iso") else DATETIME))
        if proto_col is not None and n == proto_col:
            cols.append(Column("protocol_name"))
    return cols


_CONVERT: dict[str, Callable[[Any], datetime | None]] = {
    "epoch_s": epoch_s_to_jst,
    "epoch_ms": epoch_ms_to_jst,
    "iso": iso_to_jst,
}


def _expand(values: dict[str, Any], names: list[str], time_cols: dict[str, str], proto_col: str | None) -> list[Any]:
    row: list[Any] = []
    for n in names:
        v = values.get(n)
        row.append(v)
        if n in time_cols:
            row.append(_CONVERT[time_cols[n]](v))
        if proto_col is not None and n == proto_col:
            row.append(protocol_name(v))
    return row


def _vpc_text(path: Path, prog: _Progress) -> _Table:
    with path.open("rb") as f:
        header = f.readline().rstrip(b"\r\n").decode("utf-8", "replace").split(" ")
    time_cols: dict[str, str] = {c: "epoch_s" for c in ("start", "end") if c in header}
    proto = "protocol" if "protocol" in header else None

    def gen() -> Iterator[list[Any]]:
        it = prog.lines(path)
        next(it, None)  # header
        for raw in it:
            if not raw.strip():
                continue
            parts = raw.rstrip(b"\r\n").decode("utf-8", "replace").split(" ")
            yield _expand(dict(zip(header, parts, strict=False)), header, time_cols, proto)

    return _Table(_with_companions(header, time_cols, proto), gen())


def _parquet_cell(v: Any) -> Any:
    if v is None or isinstance(v, str):
        return v
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return v if abs(v) < 2**53 else str(v)  # beyond Excel's exact integer range -> text
    if isinstance(v, float):
        return v
    return str(v)


def _vpc_parquet(path: Path, prog: _Progress) -> _Table:
    import pyarrow.parquet as pq

    pf = pq.ParquetFile(path)
    names = list(pf.schema_arrow.names)
    time_cols: dict[str, str] = {c: "epoch_s" for c in ("start", "end") if c in names}
    proto = "protocol" if "protocol" in names else None
    size = path.stat().st_size
    groups = max(1, pf.num_row_groups)

    def gen() -> Iterator[list[Any]]:
        for i in range(pf.num_row_groups):
            for row in pf.read_row_group(i).to_pylist():
                yield _expand({k: _parquet_cell(v) for k, v in row.items()}, names, time_cols, proto)
            prog.cb(size // groups if i < groups - 1 else size - (size // groups) * (groups - 1))
        if pf.num_row_groups == 0:
            prog.cb(size)

    return _Table(_with_companions(names, time_cols, proto), gen())


def _check_columns(n: int) -> None:
    if n > MAX_COLUMNS:
        raise ExcelLimitError(f"{n} columns exceed the Excel limit of {MAX_COLUMNS}")


def _json_table(path: Path, prog: _Progress, records: Callable[[], Iterator[Any]], time_cols: dict[str, str]) -> _Table:
    keys: dict[str, None] = {}
    for rec in records():
        for k in flatten(rec):
            keys.setdefault(k, None)
        _check_columns(len(keys) + len(time_cols))
    names = list(keys)
    tc = {k: v for k, v in time_cols.items() if k in keys}
    cols = _with_companions(names, tc, None)
    _check_columns(len(cols))

    def gen() -> Iterator[list[Any]]:
        for rec in records():
            yield _expand(flatten(rec), names, tc, None)

    return _Table(cols, gen(), passes=2)


def _aws_waf(path: Path, prog: _Progress) -> _Table:
    def records() -> Iterator[Any]:
        for line in prog.lines(path):
            if line.strip():
                yield _loads(line)

    return _json_table(path, prog, records, {"timestamp": "epoch_ms"})


def _azure_waf(path: Path, prog: _Progress) -> _Table:
    return _json_table(path, prog, lambda: prog.json_records(path), {"time": "iso", "properties.timeStamp": "iso"})


def _flow_table(
    path: Path,
    prog: _Progress,
    subtree: str,
    walk: Callable[[Any], Iterator[tuple[dict[str, Any], str]]],
    level_names: list[str],
    tuple_fields: tuple[str, ...],
    tuple_time: str,
) -> _Table:
    keys: dict[str, None] = {}
    max_fields = 0
    for rec in prog.json_records(path):
        for k in flatten(rec, skip=subtree):
            keys.setdefault(k, None)
        for _, tup in walk(rec):
            max_fields = max(max_fields, len(str(tup).split(",")))
        _check_columns(len(keys))
    rec_names = list(keys)
    rec_time = {"time": "iso"} if "time" in keys else {}
    extra = [f"tuple_field_{i + 1}" for i in range(len(tuple_fields), max_fields)]
    t_names = list(tuple_fields) + extra
    t_time = {"tuple_time": tuple_time}
    cols = (
        _with_companions(rec_names, rec_time, None)
        + [Column(n) for n in level_names]
        + _with_companions(t_names, t_time, "protocol")
        + [Column("flow_tuple")]
    )
    _check_columns(len(cols))

    def gen() -> Iterator[list[Any]]:
        for rec in prog.json_records(path):
            base = _expand(flatten(rec, skip=subtree), rec_names, rec_time, None)
            for level, tup in walk(rec):
                parts = str(tup).split(",")
                tvals = {n: (parts[i] if i < len(parts) and parts[i] != "" else None) for i, n in enumerate(t_names)}
                yield (
                    base
                    + [scalar_text(level.get(n)) for n in level_names]
                    + _expand(tvals, t_names, t_time, "protocol")
                    + [str(tup)]
                )

    return _Table(cols, gen(), passes=2)


def _nsg_walk(rec: Any) -> Iterator[tuple[dict[str, Any], str]]:
    for rule in rec.get("properties", {}).get("flows", []) or []:
        for mac in rule.get("flows", []) or []:
            for tup in mac.get("flowTuples", []) or []:
                yield {"rule": rule.get("rule"), "mac": mac.get("mac")}, tup


def _vnet_walk(rec: Any) -> Iterator[tuple[dict[str, Any], str]]:
    for fl in rec.get("flowRecords", {}).get("flows", []) or []:
        for grp in fl.get("flowGroups", []) or []:
            for tup in grp.get("flowTuples", []) or []:
                yield {"aclID": fl.get("aclID"), "rule": grp.get("rule")}, tup


def passes_for(log_type: LogType) -> int:
    return 1 if log_type is LogType.AWS_VPC_FLOW else 2


def build_table(log_type: LogType, path: Path, prog: _Progress) -> _Table:
    if log_type is LogType.AWS_VPC_FLOW:
        return _vpc_parquet(path, prog) if sniff(path) == "parquet" else _vpc_text(path, prog)
    if log_type is LogType.AWS_WAF:
        return _aws_waf(path, prog)
    if log_type is LogType.AZURE_NSG_FLOW:
        return _flow_table(path, prog, "properties.flows", _nsg_walk, ["rule", "mac"], NSG_TUPLE_FIELDS, "epoch_s")
    if log_type is LogType.AZURE_VNET_FLOW:
        return _flow_table(path, prog, "flowRecords", _vnet_walk, ["aclID", "rule"], VNET_TUPLE_FIELDS, "epoch_ms")
    return _azure_waf(path, prog)


# ------------------------------------------------------------------ workbook writer
@dataclass(slots=True)
class _Writer:
    wb: Any
    columns: list[Column]
    rows_per_sheet: int
    formats: dict[str, Any] = field(default_factory=dict)
    sheet: Any = None
    sheet_no: int = 0
    row_in_sheet: int = 0
    rows: int = 0
    truncated: int = 0
    examples: list[str] = field(default_factory=list)

    def _new_sheet(self) -> None:
        self._finish_sheet()
        self.sheet_no += 1
        ws = self.wb.add_worksheet(f"data_{self.sheet_no}")
        for c, col in enumerate(self.columns):
            width = (
                21 if col.kind == DATETIME else 25 if col.kind == DATETIME_MS else min(max(len(col.name) + 2, 10), 40)
            )
            ws.set_column(c, c, width)
        ws.freeze_panes(1, 0)
        for c, col in enumerate(self.columns):
            ws.write_string(0, c, col.name, self.formats["header"])
        self.sheet = ws
        self.row_in_sheet = 0

    def _finish_sheet(self) -> None:
        if self.sheet is not None:
            self.sheet.autofilter(0, 0, max(self.row_in_sheet, 1), len(self.columns) - 1)

    def write(self, values: list[Any]) -> None:
        if self.sheet is None or self.row_in_sheet >= self.rows_per_sheet:
            self._new_sheet()
        self.row_in_sheet += 1
        self.rows += 1
        r = self.row_in_sheet
        for c, v in enumerate(values):
            if v is None or v == "":
                continue
            if isinstance(v, datetime):
                self.sheet.write_datetime(r, c, v, self.formats[self.columns[c].kind])
            elif isinstance(v, int | float):
                self.sheet.write_number(r, c, v)
            elif self.sheet.write_string(r, c, _clean(str(v))) == -2:
                self.truncated += 1
                if len(self.examples) < 5:
                    self.examples.append(f"data_{self.sheet_no}!{self.columns[c].name} row {r + 1}")

    def close(self) -> None:
        if self.sheet is None:
            self._new_sheet()  # header-only sheet keeps the column layout visible
        self._finish_sheet()


def _clean(s: str) -> str:
    """Escape XML-illegal control characters the way Excel does (_xHHHH_), keeping tab/CR/LF."""
    if not any(ord(ch) < 32 and ch not in "\t\n\r" for ch in s):
        return s
    return "".join(f"_x{ord(ch):04X}_" if ord(ch) < 32 and ch not in "\t\n\r" else ch for ch in s)


_INFO_NOTES: tuple[tuple[str, str], ...] = (
    (
        "この Excel は統合出力ファイルから作成した表示用の追加ファイルです。正本は統合出力ファイルです。",
        "This workbook is an additional view built from the merged output file, which remains the original.",
    ),
    (
        "*_jst 列：元の時刻を日本時間（JST、UTC+9）の日時に変換した列。元の値は左隣の列にそのまま残しています。",
        "*_jst columns: the original time converted to Japan time (JST, UTC+9); "
        "the original value is kept in the column to the left.",
    ),
    (
        "protocol_name 列：プロトコル番号・記号の名称（TCP/UDP など）。不明な値は空欄で、元の値は左隣の列にあります。",
        "protocol_name column: protocol number/code name (TCP, UDP, ...). "
        "Unknown codes are blank; the original is to the left.",
    ),
    (
        "入れ子の項目は「a.b」形式の列に展開、配列は JSON 文字列のまま 1 セルに格納しています。",
        "Nested objects are flattened to 'a.b' columns; arrays are kept as JSON text in one cell.",
    ),
    (
        f"1 シートあたり最大 {ROWS_PER_SHEET:,} 行。超える場合は data_2, data_3 ... に分割しています。",
        f"Up to {ROWS_PER_SHEET:,} rows per sheet; larger outputs continue in data_2, data_3, ...",
    ),
)


def _write_info(wb: Any, info: dict[str, str], res: ExcelResult, bold: Any) -> None:
    ws = wb.add_worksheet("info")
    ws.set_column(0, 0, 28)
    ws.set_column(1, 1, 110)
    r = 0
    items = [
        *info.items(),
        ("rows", f"{res.rows:,}"),
        ("sheets", str(res.sheets)),
        ("columns", str(res.columns)),
        (
            "truncated_cells",
            f"{res.truncated_cells:,} (cell limit {CELL_MAX:,} chars; full values are in the merged file)",
        ),
    ]
    for k, v in items:
        ws.write_string(r, 0, k, bold)
        ws.write_string(r, 1, _clean(v))
        r += 1
    for ex in res.truncated_examples:
        ws.write_string(r, 1, ex)
        r += 1
    r += 1
    for ja, en in _INFO_NOTES:
        ws.write_string(r, 1, ja)
        ws.write_string(r + 1, 1, en)
        r += 3


def export_excel(
    log_type: LogType,
    merged_path: Path,
    out_path: Path,
    *,
    tmpdir: Path,
    cancel: CancelToken,
    on_progress: Callable[[int], None] = lambda _n: None,
    on_total: Callable[[int], None] = lambda _n: None,
    rows_per_sheet: int = ROWS_PER_SHEET,
    info: dict[str, str] | None = None,
) -> ExcelResult:
    """Write ``out_path`` (.xlsx) from a merged output file. Raises ExcelLimitError/CanceledError."""
    import xlsxwriter

    if not 1 <= rows_per_sheet <= 1_048_575:
        raise ValueError("rows_per_sheet out of range")
    cancel.raise_if_set()
    # JSON layouts are read twice (column discovery, then rows); progress counts both passes.
    on_total(merged_path.stat().st_size * passes_for(log_type))
    table = build_table(log_type, merged_path, _Progress(on_progress))
    wb = xlsxwriter.Workbook(str(out_path), {"constant_memory": True, "tmpdir": str(tmpdir)})
    try:
        formats = {
            "header": wb.add_format({"bold": True, "bg_color": "#DDEBF7", "border": 1}),
            DATETIME: wb.add_format({"num_format": _FORMATS[DATETIME]}),
            DATETIME_MS: wb.add_format({"num_format": _FORMATS[DATETIME_MS]}),
        }
        w = _Writer(wb, table.columns, rows_per_sheet, formats)
        for i, row in enumerate(table.rows):
            if i % _CANCEL_EVERY == 0:
                cancel.raise_if_set()
            w.write(row)
        cancel.raise_if_set()
        w.close()
        res = ExcelResult(w.rows, w.sheet_no, len(table.columns), w.truncated, tuple(w.examples))
        _write_info(
            wb, {"log_type": log_type.value, "source": merged_path.name, **(info or {})}, res, formats["header"]
        )
        wb.worksheets()[0].activate()
        wb.close()
    except BaseException as exc:
        _discard(wb, out_path)
        # XlsxWriter wraps OSError from close() in FileCreateError(original OSError).
        inner = exc.args[0] if exc.args and isinstance(exc.args[0], OSError) else exc
        if isinstance(inner, OSError) and inner.errno == errno.ENOSPC:
            raise DiskFullError("no space left while writing Excel") from exc
        raise
    return res


def _discard(wb: Any, out_path: Path) -> None:
    try:
        wb.fileclosed = True  # do not write a partial workbook on close/GC
    except AttributeError:
        pass
    out_path.unlink(missing_ok=True)
