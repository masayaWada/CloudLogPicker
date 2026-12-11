"""Optional Excel (.xlsx) export of merged output (synthetic data only).

The merged file stays the source of truth; the workbook is an additional, formatted view:
time columns get a JST companion column, protocol codes get a name column, the header row is
frozen with an autofilter, and large outputs are split into sheets.
"""

import json
from datetime import datetime
from pathlib import Path

import openpyxl
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cloudlogpicker.domain.models import LogType
from cloudlogpicker.processors.excel import ExcelLimitError, export_excel
from cloudlogpicker.providers.base import CancelToken
from tests.conftest import ACCT, VPC_HEADER, nsg_doc

S = 1796086800  # 2026-12-01T01:00:00Z == 2026-12-01 10:00:00 JST


def run(tmp_path: Path, log_type: LogType, merged: Path, **kw):
    out = tmp_path / "out.xlsx"
    res = export_excel(log_type, merged, out, tmpdir=tmp_path, cancel=CancelToken(), **kw)
    return res, openpyxl.load_workbook(out)


def rows(ws) -> list[list]:
    return [list(r) for r in ws.iter_rows(values_only=True)]


def write_vpc_txt(path: Path, lines: list[str]) -> Path:
    path.write_text("\n".join([VPC_HEADER, *lines]) + "\n", encoding="ascii")
    return path


def vpc(start: int, end: int, proto: str = "6", src: str = "192.0.2.10") -> str:
    return f"2 {ACCT} eni-0a1b2c3d {src} 198.51.100.20 443 49152 {proto} 10 840 {start} {end} ACCEPT OK"


# ------------------------------------------------------------------ VPC text
def test_vpc_text_adds_jst_and_protocol_name_columns_and_keeps_original_values(tmp_path):
    merged = write_vpc_txt(tmp_path / "m.txt", [vpc(S, S + 60), vpc(S + 5, S + 65, proto="17"), vpc(S, S, proto="250")])
    res, wb = run(tmp_path, LogType.AWS_VPC_FLOW, merged)
    data = rows(wb["data_1"])
    header = data[0]
    assert header == [
        "version", "account-id", "interface-id", "srcaddr", "dstaddr", "srcport", "dstport",
        "protocol", "protocol_name", "packets", "bytes",
        "start", "start_jst", "end", "end_jst", "action", "log-status",
    ]  # fmt: skip
    first = dict(zip(header, data[1], strict=True))
    assert first["start"] == str(S) and first["end"] == str(S + 60)  # original kept as text
    assert first["start_jst"] == datetime(2026, 12, 1, 10, 0, 0)
    assert first["end_jst"] == datetime(2026, 12, 1, 10, 1, 0)
    assert first["protocol"] == "6" and first["protocol_name"] == "TCP"
    assert first["packets"] == "10" and first["srcport"] == "443"  # numbers not converted (user choice)
    assert dict(zip(header, data[2], strict=True))["protocol_name"] == "UDP"
    assert dict(zip(header, data[3], strict=True))["protocol_name"] is None  # unknown -> blank, number kept
    assert res.rows == 3 and res.sheets == 1 and res.truncated_cells == 0


def test_vpc_text_non_numeric_time_leaves_jst_blank(tmp_path):
    header = VPC_HEADER
    line = f"2 {ACCT} eni-0a1b2c3d - - - - - - - - - NODATA"
    merged = tmp_path / "m.txt"
    merged.write_text(f"{header}\n{line}\n", encoding="ascii")
    _, wb = run(tmp_path, LogType.AWS_VPC_FLOW, merged)
    data = rows(wb["data_1"])
    rec = dict(zip(data[0], data[1], strict=True))
    assert rec["start"] == "-" and rec["start_jst"] is None and rec["protocol_name"] is None


def test_header_frozen_with_autofilter_and_datetime_format(tmp_path):
    merged = write_vpc_txt(tmp_path / "m.txt", [vpc(S, S + 60)])
    _, wb = run(tmp_path, LogType.AWS_VPC_FLOW, merged)
    ws = wb["data_1"]
    assert ws.freeze_panes == "A2"
    assert ws.auto_filter.ref == "A1:Q2"
    assert ws["M2"].number_format == "yyyy/mm/dd hh:mm:ss"
    assert wb.sheetnames[0] == "data_1" and "info" in wb.sheetnames


def test_rows_are_split_into_sheets_with_header_on_each(tmp_path):
    merged = write_vpc_txt(tmp_path / "m.txt", [vpc(S + i, S + i + 60) for i in range(5)])
    res, wb = run(tmp_path, LogType.AWS_VPC_FLOW, merged, rows_per_sheet=2)
    assert [n for n in wb.sheetnames if n.startswith("data_")] == ["data_1", "data_2", "data_3"]
    assert [len(rows(wb[n])) for n in ("data_1", "data_2", "data_3")] == [3, 3, 2]
    assert rows(wb["data_3"])[0][0] == "version"
    assert res.rows == 5 and res.sheets == 3
    assert wb["data_2"].auto_filter.ref == "A1:Q3"


def test_strings_that_look_like_formulas_are_stored_as_text(tmp_path):
    merged = write_vpc_txt(tmp_path / "m.txt", [vpc(S, S + 60, src="=HYPERLINK(1)")])
    _, wb = run(tmp_path, LogType.AWS_VPC_FLOW, merged)
    cell = wb["data_1"]["D2"]
    assert cell.value == "=HYPERLINK(1)" and cell.data_type == "s"


def test_info_sheet_explains_formatting_and_counts(tmp_path):
    merged = write_vpc_txt(tmp_path / "m.txt", [vpc(S, S + 60)])
    res, wb = run(tmp_path, LogType.AWS_VPC_FLOW, merged, info={"period_jst": "2026/12/01 10:00 - 11:00"})
    text = "\n".join(str(v) for r in rows(wb["info"]) for v in r if v is not None)
    assert "_jst" in text and "JST" in text and "protocol_name" in text
    assert "2026/12/01 10:00 - 11:00" in text
    assert str(res.rows) in text


def test_cancel_stops_export(tmp_path):
    merged = write_vpc_txt(tmp_path / "m.txt", [vpc(S, S + 60)])
    tok = CancelToken()
    tok.set("cancel")
    from cloudlogpicker.domain.errors import CanceledError

    with pytest.raises(CanceledError):
        export_excel(LogType.AWS_VPC_FLOW, merged, tmp_path / "o.xlsx", tmpdir=tmp_path, cancel=tok)


def test_progress_reports_bytes(tmp_path):
    merged = write_vpc_txt(tmp_path / "m.txt", [vpc(S + i, S + i + 60) for i in range(50)])
    totals: list[int] = []
    done: list[int] = []
    export_excel(
        LogType.AWS_VPC_FLOW,
        merged,
        tmp_path / "o.xlsx",
        tmpdir=tmp_path,
        cancel=CancelToken(),
        on_total=totals.append,
        on_progress=done.append,
    )
    assert totals and sum(done) == totals[0]


# ------------------------------------------------------------------ VPC Parquet
def test_vpc_parquet_native_types_and_jst(tmp_path):
    tbl = pa.table(
        {
            "version": pa.array([5], pa.int32()),
            "account_id": pa.array([ACCT]),
            "protocol": pa.array([1], pa.int32()),
            "start": pa.array([S], pa.int64()),
            "end": pa.array([S + 60], pa.int64()),
            "action": pa.array(["ACCEPT"]),
        }
    )
    merged = tmp_path / "m.parquet"
    pq.write_table(tbl, merged)
    res, wb = run(tmp_path, LogType.AWS_VPC_FLOW, merged)
    data = rows(wb["data_1"])
    assert data[0] == [
        "version",
        "account_id",
        "protocol",
        "protocol_name",
        "start",
        "start_jst",
        "end",
        "end_jst",
        "action",
    ]
    rec = dict(zip(data[0], data[1], strict=True))
    assert rec["protocol_name"] == "ICMP" and rec["account_id"] == ACCT
    assert rec["start_jst"] == datetime(2026, 12, 1, 10, 0, 0)
    assert rec["start"] == S  # Parquet integers are already typed; kept as numbers
    assert res.rows == 1


# ------------------------------------------------------------------ AWS WAF
def test_aws_waf_flattens_nested_fields_and_keeps_lists_as_json(tmp_path):
    recs = [
        {
            "timestamp": S * 1000 + 123,
            "action": "BLOCK",
            "httpRequest": {
                "clientIp": "192.0.2.1",
                "country": "JP",
                "headers": [{"name": "Host", "value": "example.com"}],
            },
            "labels": [{"name": "awswaf:managed:aws:bot"}],
            "ratio": 1.50,
        },
        {"timestamp": S * 1000, "action": "ALLOW", "httpRequest": {"clientIp": "192.0.2.2"}, "extraTop": True},
    ]
    merged = tmp_path / "m.jsonl"
    merged.write_text("\n".join(json.dumps(r) for r in recs) + "\n", encoding="utf-8")
    res, wb = run(tmp_path, LogType.AWS_WAF, merged)
    data = rows(wb["data_1"])
    header = data[0]
    assert header[:2] == ["timestamp", "timestamp_jst"]
    assert {"httpRequest.clientIp", "httpRequest.country", "httpRequest.headers", "labels", "extraTop"} <= set(header)
    r1 = dict(zip(header, data[1], strict=True))
    r2 = dict(zip(header, data[2], strict=True))
    assert r1["timestamp"] == str(S * 1000 + 123)
    assert r1["timestamp_jst"] == datetime(2026, 12, 1, 10, 0, 0, 123000)
    assert json.loads(r1["httpRequest.headers"]) == [{"name": "Host", "value": "example.com"}]
    assert r1["ratio"] == "1.5" and r2["extraTop"] == "true" and r2["httpRequest.country"] is None
    assert wb["data_1"]["B2"].number_format == "yyyy/mm/dd hh:mm:ss.000"
    assert res.rows == 2


# ------------------------------------------------------------------ Azure WAF
@pytest.mark.parametrize("layout", ["records", "lines"])
def test_azure_waf_time_columns_for_both_layouts(tmp_path, layout):
    recs = [
        {
            "time": "2026-12-01T01:00:00.1234567Z",
            "category": "ApplicationGatewayFirewallLog",
            "properties": {"clientIp": "192.0.2.3", "timeStamp": "2026-12-01T01:00:00+00:00", "action": "Blocked"},
        }
    ]
    merged = tmp_path / "m.json"
    if layout == "records":
        merged.write_text(json.dumps({"records": recs}), encoding="utf-8")
    else:
        merged.write_text(json.dumps(recs[0]) + "\n", encoding="utf-8")
    _, wb = run(tmp_path, LogType.AZURE_APPGW_WAF, merged)
    data = rows(wb["data_1"])
    rec = dict(zip(data[0], data[1], strict=True))
    assert rec["time"] == "2026-12-01T01:00:00.1234567Z"
    assert rec["time_jst"] == datetime(2026, 12, 1, 10, 0, 0, 123000)
    assert rec["properties.timeStamp_jst"] == datetime(2026, 12, 1, 10, 0, 0)
    assert rec["properties.clientIp"] == "192.0.2.3"


# ------------------------------------------------------------------ NSG / VNet flow
def test_nsg_one_row_per_tuple_with_named_fields(tmp_path):
    merged = tmp_path / "m.json"
    merged.write_bytes(nsg_doc([S, S + 30]))
    res, wb = run(tmp_path, LogType.AZURE_NSG_FLOW, merged)
    data = rows(wb["data_1"])
    header = data[0]
    for col in (
        "time", "time_jst", "macAddress", "category", "properties.Version", "unknownField.keep",
        "rule", "mac", "tuple_time", "tuple_time_jst", "src_ip", "dst_ip", "src_port", "dst_port",
        "protocol", "protocol_name", "direction", "decision", "flow_state",
        "packets_src_to_dst", "bytes_src_to_dst", "packets_dst_to_src", "bytes_dst_to_src", "flow_tuple",
    ):  # fmt: skip
        assert col in header, col
    assert len(data) == 3 and res.rows == 2
    r = dict(zip(header, data[2], strict=True))
    assert r["tuple_time"] == str(S + 30) and r["tuple_time_jst"] == datetime(2026, 12, 1, 10, 0, 30)
    assert r["protocol"] == "T" and r["protocol_name"] == "TCP"
    assert r["rule"] == "DefaultRule_DenyAllInBound" and r["decision"] == "D"
    assert r["flow_tuple"].startswith(f"{S + 30},192.0.2.95")
    assert r["unknownField.keep"] == "1.5"


def test_vnet_tuple_milliseconds_and_iana_protocol(tmp_path):
    ms = S * 1000 + 500
    doc = {
        "records": [
            {
                "time": "2026-12-01T01:00:00Z",
                "flowLogVersion": 4,
                "macAddress": "00224871C205",
                "category": "FlowLogFlowEvent",
                "flowRecords": {
                    "flows": [
                        {
                            "aclID": "00000000-1234-abcd-ef00-c1c2c3c4c5c6",
                            "flowGroups": [
                                {
                                    "rule": "DefaultRule_AllowInternetOutBound",
                                    "flowTuples": [f"{ms},10.0.0.6,192.0.2.180,23956,443,6,O,E,NX,3,767,2,1580"],
                                }
                            ],
                        }
                    ]
                },
            }
        ]
    }
    merged = tmp_path / "m.json"
    merged.write_text(json.dumps(doc), encoding="utf-8")
    _, wb = run(tmp_path, LogType.AZURE_VNET_FLOW, merged)
    data = rows(wb["data_1"])
    r = dict(zip(data[0], data[1], strict=True))
    assert r["aclID"].startswith("00000000") and r["rule"] == "DefaultRule_AllowInternetOutBound"
    assert r["tuple_time_jst"] == datetime(2026, 12, 1, 10, 0, 0, 500000)
    assert r["protocol"] == "6" and r["protocol_name"] == "TCP"
    assert r["flow_state"] == "E" and r["encryption"] == "NX" and r["bytes_dst_to_src"] == "1580"
    assert "flowRecords.flows" not in data[0]


# ------------------------------------------------------------------ limits
def test_overlong_cell_is_truncated_counted_and_reported(tmp_path):
    long_value = "x" * 40000
    merged = tmp_path / "m.jsonl"
    merged.write_text(json.dumps({"timestamp": S * 1000, "big": long_value}) + "\n", encoding="utf-8")
    res, wb = run(tmp_path, LogType.AWS_WAF, merged)
    data = rows(wb["data_1"])
    assert len(dict(zip(data[0], data[1], strict=True))["big"]) == 32767
    assert res.truncated_cells == 1 and res.truncated_examples
    text = "\n".join(str(v) for r in rows(wb["info"]) for v in r if v is not None)
    assert "32767" in text or "32,767" in text


def test_too_many_columns_raises_limit_error(tmp_path):
    merged = tmp_path / "m.jsonl"
    merged.write_text(json.dumps({"timestamp": S * 1000, **{f"k{i}": i for i in range(16400)}}) + "\n")
    with pytest.raises(ExcelLimitError):
        export_excel(LogType.AWS_WAF, merged, tmp_path / "o.xlsx", tmpdir=tmp_path, cancel=CancelToken())


def test_control_characters_do_not_break_the_workbook(tmp_path):
    merged = tmp_path / "m.jsonl"
    merged.write_text(json.dumps({"timestamp": S * 1000, "ua": "a\x00b\x07c"}) + "\n", encoding="utf-8")
    _, wb = run(tmp_path, LogType.AWS_WAF, merged)
    data = rows(wb["data_1"])
    assert dict(zip(data[0], data[1], strict=True))["ua"] is not None


def test_disk_full_while_storing_workbook_becomes_disk_full_error(tmp_path, monkeypatch):
    import errno

    import xlsxwriter

    from cloudlogpicker.domain.errors import DiskFullError

    def no_space(self):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(xlsxwriter.Workbook, "_store_workbook", no_space)
    merged = write_vpc_txt(tmp_path / "m.txt", [vpc(S, S + 60)])
    out = tmp_path / "o.xlsx"
    with pytest.raises(DiskFullError):
        export_excel(LogType.AWS_VPC_FLOW, merged, out, tmpdir=tmp_path, cancel=CancelToken())
    assert not out.exists()


def test_other_store_errors_propagate_and_leave_no_file(tmp_path, monkeypatch):
    import xlsxwriter

    def denied(self):
        raise PermissionError(13, "denied")

    monkeypatch.setattr(xlsxwriter.Workbook, "_store_workbook", denied)
    merged = write_vpc_txt(tmp_path / "m.txt", [vpc(S, S + 60)])
    out = tmp_path / "o.xlsx"
    with pytest.raises(Exception) as ei:
        export_excel(LogType.AWS_VPC_FLOW, merged, out, tmpdir=tmp_path, cancel=CancelToken())
    assert not isinstance(ei.value, AssertionError)
    assert not out.exists()
