from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime
from pathlib import Path

import pytest

from cloudlogpicker.domain.models import (
    Destination,
    DestinationMode,
    JobSpec,
    LogType,
    OutputMode,
    Period,
    Provider,
    SourceSelector,
)
from cloudlogpicker.providers.memory import MemoryObjectStore
from cloudlogpicker.storage.db import Database
from cloudlogpicker.storage.repository import JobRepository

# Synthetic identifiers only (never real environments).
ACCT = "123456789012"
SUB = "00000000-0000-4000-8000-000000000000"
NSG_ID = f"/subscriptions/{SUB}/resourceGroups/rg-example/providers/Microsoft.Network/networkSecurityGroups/nsg-example"

VPC_HEADER = (
    "version account-id interface-id srcaddr dstaddr srcport dstport protocol packets bytes start end action log-status"
)


def utc(*a: int) -> datetime:
    return datetime(*a, tzinfo=UTC)


def vpc_line(start: int, end: int, src: str = "192.0.2.10") -> str:
    return f"2 {ACCT} eni-0a1b2c3d {src} 198.51.100.20 443 49152 6 10 840 {start} {end} ACCEPT OK"


def vpc_gz(lines: list[str], header: str = VPC_HEADER) -> bytes:
    return gzip.compress(("\n".join([header, *lines]) + "\n").encode())


def vpc_key(ts: datetime, region: str = "ap-northeast-1", flid: str = "fl-0123abcd") -> str:
    return (
        f"AWSLogs/{ACCT}/vpcflowlogs/{region}/{ts:%Y/%m/%d}/"
        f"{ACCT}_vpcflowlogs_{region}_{flid}_{ts:%Y%m%dT%H%MZ}_abcd1234.log.gz"
    )


def waf_key(ts: datetime, acl: str = "example-acl", region: str = "us-east-1") -> str:
    return (
        f"AWSLogs/{ACCT}/WAFLogs/{region}/{acl}/{ts:%Y/%m/%d/%H/%M}/"
        f"{ACCT}_waflogs_{region}_{acl}_{ts:%Y%m%dT%H%MZ}_e0ca43b5.log.gz"
    )


def nsg_key(ts: datetime, mac: str = "000D3AF8801A") -> str:
    return f"resourceId={NSG_ID.upper()}/y={ts:%Y}/m={ts:%m}/d={ts:%d}/h={ts:%H}/m=00/macAddress={mac}/PT1H.json"


def nsg_doc(tuples_by_time: list[int]) -> bytes:
    return json.dumps(
        {
            "records": [
                {
                    "time": "2026-12-01T01:00:00.1234567Z",
                    "macAddress": "000D3AF8801A",
                    "category": "NetworkSecurityGroupFlowEvent",
                    "properties": {
                        "Version": 2,
                        "flows": [
                            {
                                "rule": "DefaultRule_DenyAllInBound",
                                "flows": [
                                    {
                                        "mac": "000D3AF8801A",
                                        "flowTuples": [
                                            f"{t},192.0.2.95,10.1.0.4,51529,5358,T,I,D,B,,,," for t in tuples_by_time
                                        ],
                                    }
                                ],
                            }
                        ],
                    },
                    "unknownField": {"keep": 1.50},
                }
            ]
        }
    ).encode()


@pytest.fixture
def repo(tmp_path: Path) -> JobRepository:
    return JobRepository(Database(tmp_path / "db" / "cloudlogpicker.db"))


@pytest.fixture
def store() -> MemoryObjectStore:
    return MemoryObjectStore()


def make_spec(
    tmp_path: Path,
    log_type: LogType = LogType.AWS_VPC_FLOW,
    output_mode: OutputMode = OutputMode.RAW_ZIP,
    period: Period | None = None,
    selector: SourceSelector | None = None,
    parallelism: int = 3,
    max_retries: int = 2,
) -> JobSpec:
    period = period or Period(utc(2026, 12, 1, 1, 0), utc(2026, 12, 1, 2, 0))
    prov = log_type.provider
    if selector is None:
        if prov is Provider.AWS:
            selector = SourceSelector(
                aws_account_id=ACCT,
                regions=("ap-northeast-1",) if log_type is LogType.AWS_VPC_FLOW else ("us-east-1",),
                web_acl_name="example-acl" if log_type is LogType.AWS_WAF else None,
            )
        else:
            selector = SourceSelector(azure_resource_id=NSG_ID)
    dest = (
        Destination(Provider.AWS, "example-log-bucket", "", "")
        if prov is Provider.AWS
        else Destination(Provider.AZURE, "examplestorage", "insights-logs-networksecuritygroupflowevent")
    )
    out = tmp_path / "out"
    out.mkdir(exist_ok=True)
    return JobSpec(
        log_type=log_type,
        mode=DestinationMode.MANUAL,
        output_mode=output_mode,
        period=period,
        destination=dest,
        selector=selector,
        output_dir=str(out),
        output_basename="result",
        workspace_root=str(out / ".cloudlogpicker-work"),
        parallelism=parallelism,
        max_retries=max_retries,
        target_label="nsg-example",
    )
