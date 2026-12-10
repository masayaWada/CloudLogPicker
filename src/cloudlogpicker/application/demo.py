"""Explicit demo mode (``--demo``): synthetic data only, always visibly labelled in the UI."""

from __future__ import annotations

import gzip
import json
from datetime import UTC, datetime, timedelta
from typing import Any

from cloudlogpicker.application.discovery_service import Context, ManualTarget, manual_targets_from_store
from cloudlogpicker.domain.models import (
    Destination,
    DiscoveredDestination,
    JobSpec,
    LogType,
    Provider,
    SourceSelector,
)
from cloudlogpicker.providers.memory import MemoryObjectStore
from cloudlogpicker.providers.paths import AZURE_CONTAINERS

DEMO_ACCOUNT = "123456789012"
DEMO_SUB = "00000000-0000-4000-8000-000000000000"
DEMO_TENANT = "00000000-0000-4000-8000-0000000000aa"
DEMO_NSG = (
    f"/subscriptions/{DEMO_SUB}/resourceGroups/rg-demo/providers/Microsoft.Network/networkSecurityGroups/nsg-demo"
)
HEADER = (
    "version account-id interface-id srcaddr dstaddr srcport dstport protocol packets bytes start end action log-status"
)


def _populate(store: MemoryObjectStore, days: int = 3) -> None:
    now = datetime.now(UTC).replace(minute=0, second=0, microsecond=0)
    start = now - timedelta(days=days)
    t = start
    while t < now:
        e = int(t.timestamp())
        if t.minute % 5 == 0:
            lines = [HEADER] + [
                f"2 {DEMO_ACCOUNT} eni-0demo 192.0.2.{i} 198.51.100.7 443 5{i:04d} 6 3 180 "
                f"{e + i} {e + i + 50} ACCEPT OK"
                for i in range(20)
            ]
            store.put(
                f"AWSLogs/{DEMO_ACCOUNT}/vpcflowlogs/ap-northeast-1/{t:%Y/%m/%d}/"
                f"{DEMO_ACCOUNT}_vpcflowlogs_ap-northeast-1_fl-0demo0001_{t:%Y%m%dT%H%MZ}_d3m0d3m0.log.gz",
                gzip.compress(("\n".join(lines) + "\n").encode()),
            )
        if t.minute == 0:
            doc = {
                "records": [
                    {
                        "time": t.isoformat().replace("+00:00", "Z"),
                        "macAddress": "000D3A000001",
                        "category": "NetworkSecurityGroupFlowEvent",
                        "properties": {
                            "Version": 2,
                            "flows": [
                                {
                                    "rule": "DefaultRule_AllowVnetInBound",
                                    "flows": [
                                        {
                                            "mac": "000D3A000001",
                                            "flowTuples": [
                                                f"{e + 60 * i},192.0.2.1,10.0.0.4,443,5000,T,I,A,B,,,,"
                                                for i in range(60)
                                            ],
                                        }
                                    ],
                                }
                            ],
                        },
                    }
                ]
            }
            store.put(
                f"resourceId={DEMO_NSG.upper()}/y={t:%Y}/m={t:%m}/d={t:%d}/h={t:%H}/m=00/"
                "macAddress=000D3A000001/PT1H.json",
                json.dumps(doc).encode(),
            )
        t += timedelta(minutes=5)


class DemoEnvironment:
    demo = True

    def __init__(self) -> None:
        self.store = MemoryObjectStore(source_id="demo://synthetic", page_size=1000, chunk=64 * 1024)
        _populate(self.store)

    # ObjectStore factory
    def __call__(self, spec: JobSpec) -> Any:
        return self.store

    def forget(self) -> None:
        pass

    # DiscoveryService
    def aws_profiles(self) -> list[str]:
        return ["demo-profile"]

    def check_aws(self, ctx: Context) -> str:
        return ctx.aws_account_id

    def aws_regions(self, ctx: Context) -> list[str]:
        return ["ap-northeast-1", "us-east-1"]

    def azure_subscriptions(self, tenant_id: str) -> list[tuple[str, str, str]]:
        return [(DEMO_SUB, "Demo subscription", DEMO_TENANT)]

    def auto_candidates(self, ctx: Context) -> list[DiscoveredDestination]:
        lt = ctx.log_type
        if lt is LogType.AWS_VPC_FLOW:
            return [
                DiscoveredDestination(
                    "fl-0demo0001 (vpc-0demo)",
                    Destination(Provider.AWS, "demo-log-bucket", ""),
                    SourceSelector(
                        aws_account_id=DEMO_ACCOUNT, regions=("ap-northeast-1",), flow_log_id="fl-0demo0001"
                    ),
                    True,
                    details={"destination_type": "s3", "file_format": "plain-text"},
                ),
                DiscoveredDestination(
                    "fl-0demo0002 (vpc-0other)",
                    None,
                    SourceSelector(),
                    False,
                    "unsupported_destination_type",
                    {"destination_type": "cloud-watch-logs"},
                ),
            ]
        if lt is LogType.AZURE_NSG_FLOW:
            return [
                DiscoveredDestination(
                    "nsg-demo (fl-demo)",
                    Destination(Provider.AZURE, "demostorage", AZURE_CONTAINERS[lt]),
                    SourceSelector(azure_resource_id=DEMO_NSG),
                    True,
                )
            ]
        return []

    def manual_containers(self, ctx: Context) -> list[str]:
        return ["demo-log-bucket"] if ctx.log_type.provider is Provider.AWS else ["demostorage"]

    def manual_targets(self, ctx: Context, container: str, prefix: str) -> list[ManualTarget]:
        return manual_targets_from_store(ctx, self.store, container, prefix)
