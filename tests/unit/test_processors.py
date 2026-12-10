"""T07-T10, T13 merged output: period extraction, structure preserved, failures visible."""

import gzip
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from cloudlogpicker.domain.models import LogType, Period
from cloudlogpicker.processors.azure import AzureWafMerger, NsgFlowMerger, VnetFlowMerger
from cloudlogpicker.processors.base import Quarantine, SchemaMismatch
from cloudlogpicker.processors.registry import merger_for
from cloudlogpicker.processors.vpc_parquet import VpcParquetMerger
from cloudlogpicker.processors.vpc_text import MissingTimeField, VpcTextMerger
from cloudlogpicker.processors.waf_jsonl import WafJsonlMerger
from cloudlogpicker.providers.base import CancelToken
from tests.conftest import VPC_HEADER, nsg_doc, utc, vpc_gz, vpc_line

P = Period(utc(2026, 12, 1, 1), utc(2026, 12, 1, 2))
S = int(P.start_utc.timestamp())
E = int(P.end_utc.timestamp())


def _run(merger, files: list[bytes], tmp_path: Path, suffix=".gz"):
    inputs = []
    for i, data in enumerate(files):
        p = tmp_path / f"in{i}{suffix}"
        p.write_bytes(data)
        inputs.append((f"key{i}", p))
    out = tmp_path / "out"
    q = Quarantine(tmp_path / "q.txt")
    res = merger.merge(inputs, P, out, q, CancelToken(), lambda n: None)
    q.close()
    return res, out, q


def test_vpc_text_header_once_and_overlap(tmp_path):
    f1 = vpc_gz([vpc_line(S - 120, S - 1), vpc_line(S - 60, S)])
    f2 = vpc_gz([vpc_line(E - 1, E + 30), vpc_line(E, E + 60)])
    res, out, q = _run(VpcTextMerger(), [f1, f2], tmp_path)
    lines = out.read_text().splitlines()
    assert lines[0] == VPC_HEADER and lines.count(VPC_HEADER) == 1
    assert lines[1:] == [vpc_line(S - 60, S), vpc_line(E - 1, E + 30)]
    assert (res.records_before, res.records_after, res.parse_errors) == (4, 2, 0)


def test_vpc_text_nodata_quarantined_not_dropped(tmp_path):
    nodata = f"2 123456789012 eni-1 - - - - - - - {S} {S + 60} - NODATA"
    nodata_no_time = "2 123456789012 eni-1 - - - - - - - - - - SKIPDATA"
    res, out, q = _run(VpcTextMerger(), [vpc_gz([nodata, nodata_no_time])], tmp_path)
    assert res.records_after == 1 and res.parse_errors == 1
    assert "SKIPDATA" in q.path.read_text()


def test_vpc_text_header_mismatch(tmp_path):
    with pytest.raises(SchemaMismatch):
        _run(VpcTextMerger(), [vpc_gz([]), vpc_gz([], header="version start end")], tmp_path)


def test_vpc_custom_format_without_time(tmp_path):
    with pytest.raises(MissingTimeField):
        _run(VpcTextMerger(), [vpc_gz([], header="version srcaddr dstaddr")], tmp_path)


def _parquet(rows) -> bytes:
    tbl = pa.table(
        {
            "version": pa.array([2] * len(rows), pa.int32()),
            "srcaddr": pa.array(["192.0.2.1"] * len(rows)),
            "start": pa.array([r[0] for r in rows], pa.int64()),
            "end": pa.array([r[1] for r in rows], pa.int64()),
        }
    )
    sink = pa.BufferOutputStream()
    pq.write_table(tbl, sink)
    return sink.getvalue().to_pybytes()


def test_vpc_parquet_types_preserved(tmp_path):
    res, out, q = _run(
        VpcParquetMerger(), [_parquet([(S - 10, S - 5), (S, S + 5)]), _parquet([(E, E + 1)])], tmp_path, ".parquet"
    )
    t = pq.read_table(out)
    assert t.num_rows == 1 and t.schema.field("version").type == pa.int32()
    assert (res.records_before, res.records_after) == (3, 1)


def test_registry_rejects_mixed_vpc_formats(tmp_path):
    a = tmp_path / "a"
    a.write_bytes(_parquet([(S, S)]))
    b = tmp_path / "b"
    b.write_bytes(vpc_gz([]))
    with pytest.raises(SchemaMismatch):
        merger_for(LogType.AWS_VPC_FLOW, [("a", a), ("b", b)])


def test_waf_jsonl_lines_byte_identical(tmp_path):
    keep = b'{"timestamp":%d,"action":"BLOCK","ruleGroupList":[{"x":[1,2]}],"unknown":1.50}' % (S * 1000)
    drop = b'{"timestamp":%d,"action":"ALLOW"}' % (E * 1000)
    bad = b'{"action":"ALLOW"}'
    res, out, q = _run(WafJsonlMerger(), [gzip.compress(keep + b"\n" + drop + b"\n" + bad + b"\n")], tmp_path)
    assert out.read_bytes() == keep + b"\n"
    assert res.parse_errors == 1 and res.records_after == 1


def test_nsg_tuple_extraction_keeps_structure(tmp_path):
    res, out, q = _run(NsgFlowMerger(), [nsg_doc([S - 1, S, E - 1, E])], tmp_path, ".json")
    doc = json.loads(out.read_text())
    rec = doc["records"][0]
    tuples = rec["properties"]["flows"][0]["flows"][0]["flowTuples"]
    assert [int(t.split(",")[0]) for t in tuples] == [S, E - 1]
    assert rec["time"] == "2026-12-01T01:00:00.1234567Z"  # outer time untouched
    assert '"keep":1.5' in out.read_text()  # number text preserved from source JSON
    assert (res.records_before, res.records_after, res.record_unit) == (4, 2, "flow_tuple")


def test_nsg_record_without_matching_tuples_pruned(tmp_path):
    res, out, q = _run(NsgFlowMerger(), [nsg_doc([S - 100])], tmp_path, ".json")
    assert json.loads(out.read_text()) == {"records": []}
    assert res.records_after == 0


def test_nsg_rejects_millisecond_tuple(tmp_path):
    res, out, q = _run(NsgFlowMerger(), [nsg_doc([S * 1000])], tmp_path, ".json")
    assert res.parse_errors == 1


def test_vnet_ms_tuples(tmp_path):
    doc = {
        "records": [
            {
                "time": "2026-12-01T01:00:00Z",
                "flowLogVersion": 4,
                "flowRecords": {
                    "flows": [
                        {
                            "aclID": "00000000-0000-0000-0000-000000000000",
                            "flowGroups": [
                                {
                                    "rule": "DefaultRule_AllowInternetOutBound",
                                    "flowTuples": [
                                        f"{S * 1000 + 599},10.0.0.6,192.0.2.180,23956,443,6,O,B,NX,0,0,0,0",
                                        f"{E * 1000},10.0.0.6,192.0.2.180,23956,443,6,O,B,NX,0,0,0,0",
                                    ],
                                }
                            ],
                        }
                    ]
                },
            }
        ]
    }
    res, out, q = _run(VnetFlowMerger(), [json.dumps(doc).encode()], tmp_path, ".json")
    kept = json.loads(out.read_text())["records"][0]["flowRecords"]["flows"][0]["flowGroups"][0]["flowTuples"]
    assert len(kept) == 1 and res.parse_errors == 0


def test_azure_waf_records_and_bad_time(tmp_path):
    doc = {
        "records": [
            {"time": "2026-12-01T01:00:00.0000000Z", "properties": {"action": "Blocked"}},
            {"time": "2026-12-01T02:00:00Z"},
            {"properties": {}},
        ]
    }
    res, out, q = _run(AzureWafMerger(), [json.dumps(doc).encode()], tmp_path, ".json")
    assert len(json.loads(out.read_text())["records"]) == 1 and res.parse_errors == 1


def test_azure_waf_json_lines_layout_preserved(tmp_path):
    l1 = b'{"time": "2026-12-01T01:30:00Z", "category": "ApplicationGatewayFirewallLog"}'
    l2 = b'{"time": "2026-12-01T00:30:00Z", "category": "ApplicationGatewayFirewallLog"}'
    res, out, q = _run(AzureWafMerger(), [l1 + b"\n" + l2 + b"\n"], tmp_path, ".json")
    assert out.read_bytes() == l1 + b"\n"


def test_azure_mixed_layouts_rejected(tmp_path):
    l1 = b'{"time": "2026-12-01T01:30:00Z"}\n'
    doc = json.dumps({"records": []}).encode()
    with pytest.raises(SchemaMismatch):
        _run(AzureWafMerger(), [l1, doc], tmp_path, ".json")


def test_corrupt_json_visible(tmp_path):
    res, out, q = _run(NsgFlowMerger(), [b'{"records": [{"properties": {"flows": ['], tmp_path, ".json")
    assert res.parse_errors >= 1


def test_cancel_stops_merge(tmp_path):
    tok = CancelToken()
    tok.set("cancel")
    p = tmp_path / "a.gz"
    p.write_bytes(vpc_gz([]))
    from cloudlogpicker.domain.errors import CanceledError

    with pytest.raises(CanceledError):
        VpcTextMerger().merge([("a", p)], P, tmp_path / "o", Quarantine(tmp_path / "q"), tok, lambda n: None)
