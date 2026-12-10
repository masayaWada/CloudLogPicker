"""AWS automatic destination discovery (read-only management APIs)."""

from __future__ import annotations

from typing import Any

from cloudlogpicker.domain.models import (
    Destination,
    DiscoveredDestination,
    Provider,
    SourceSelector,
    WafScope,
)
from cloudlogpicker.providers.aws.errors import map_aws_error

CLOUDFRONT_API_REGION = "us-east-1"  # WAFv2 Scope=CLOUDFRONT must be called in us-east-1


def parse_s3_arn(arn: str) -> tuple[str, str] | None:
    """arn:aws:s3:::bucket[/prefix] -> (bucket, prefix). Other partitions/services -> None."""
    if not arn.startswith("arn:aws:s3:::"):
        return None
    rest = arn[len("arn:aws:s3:::") :]
    bucket, _, prefix = rest.partition("/")
    if not bucket:
        return None
    prefix = prefix.strip("/")
    return bucket, (prefix + "/" if prefix else "")


def _paginate(fn: Any, key: str, **kw: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    token: str | None = None
    while True:
        args = dict(kw)
        if token:
            args["NextToken"] = token
        resp = fn(**args)
        out.extend(resp.get(key, []))
        token = resp.get("NextToken")
        if not token:
            return out


def discover_vpc_flow_logs(ec2: Any, account_id: str, region: str) -> list[DiscoveredDestination]:
    try:
        logs = _paginate(ec2.describe_flow_logs, "FlowLogs")
    except Exception as exc:
        raise map_aws_error(exc) from exc
    out: list[DiscoveredDestination] = []
    for fl in logs:
        flid = fl.get("FlowLogId", "")
        details = {
            "flow_log_id": flid,
            "resource_id": fl.get("ResourceId", ""),
            "destination_type": fl.get("LogDestinationType", ""),
            "log_format": fl.get("LogFormat", ""),
            "max_aggregation_interval": str(fl.get("MaxAggregationInterval", "")),
            "file_format": str(fl.get("DestinationOptions", {}).get("FileFormat", "")),
            "hive": str(fl.get("DestinationOptions", {}).get("HiveCompatiblePartitions", "")),
            "per_hour": str(fl.get("DestinationOptions", {}).get("PerHourPartition", "")),
        }
        label = f"{flid} ({fl.get('ResourceId', '')})"
        if fl.get("LogDestinationType") != "s3":
            out.append(
                DiscoveredDestination(label, None, SourceSelector(), False, "unsupported_destination_type", details)
            )
            continue
        parsed = parse_s3_arn(fl.get("LogDestination", ""))
        if parsed is None:
            out.append(DiscoveredDestination(label, None, SourceSelector(), False, "unparseable_destination", details))
            continue
        bucket, prefix = parsed
        out.append(
            DiscoveredDestination(
                label,
                Destination(Provider.AWS, bucket, "", prefix),
                SourceSelector(aws_account_id=account_id, regions=(region,), flow_log_id=flid),
                True,
                details=details,
            )
        )
    return out


def list_web_acls(wafv2: Any, scope: WafScope) -> list[dict[str, str]]:
    acls: list[dict[str, str]] = []
    marker: str | None = None
    try:
        while True:
            kw: dict[str, Any] = {"Scope": scope.value, "Limit": 100}
            if marker:
                kw["NextMarker"] = marker
            resp = wafv2.list_web_acls(**kw)
            acls.extend({"name": a["Name"], "arn": a["ARN"], "id": a.get("Id", "")} for a in resp.get("WebACLs", []))
            marker = resp.get("NextMarker")
            if not marker or not resp.get("WebACLs"):
                return acls
    except Exception as exc:
        raise map_aws_error(exc) from exc


def discover_waf_destination(
    wafv2: Any, acl: dict[str, str], account_id: str, scope: WafScope, region: str
) -> DiscoveredDestination:
    label = acl["name"]
    try:
        resp = wafv2.get_logging_configuration(ResourceArn=acl["arn"])
    except Exception as exc:
        err = map_aws_error(exc)
        if err.code.value == "NOT_FOUND":
            return DiscoveredDestination(label, None, SourceSelector(), False, "logging_not_configured")
        raise err from exc
    cfg = resp.get("LoggingConfiguration", {})
    dests = cfg.get("LogDestinationConfigs", [])
    details = {
        "has_logging_filter": str(bool(cfg.get("LoggingFilter"))),
        "redacted_fields": str(len(cfg.get("RedactedFields", []) or [])),
    }
    for arn in dests:
        parsed = parse_s3_arn(arn)
        if parsed:
            bucket, prefix = parsed
            # CloudFront: region folder name is not documented in R05 -> discover region folders.
            regions: tuple[str, ...] = (region,) if scope is WafScope.REGIONAL else ()
            return DiscoveredDestination(
                label,
                Destination(Provider.AWS, bucket, "", prefix),
                SourceSelector(aws_account_id=account_id, regions=regions, web_acl_name=acl["name"]),
                True,
                details=details,
            )
    reason = "unsupported_destination_type" if dests else "logging_not_configured"
    return DiscoveredDestination(label, None, SourceSelector(), False, reason, details)


def list_buckets(s3: Any) -> list[str]:
    try:
        return sorted(b["Name"] for b in s3.list_buckets().get("Buckets", []))
    except Exception as exc:
        raise map_aws_error(exc) from exc


def bucket_region(s3: Any, bucket: str) -> str:
    try:
        loc = s3.get_bucket_location(Bucket=bucket).get("LocationConstraint")
    except Exception as exc:
        raise map_aws_error(exc) from exc
    return loc or "us-east-1"  # None means us-east-1 (S3 API convention)


def list_regions(ec2: Any) -> list[str]:
    try:
        return sorted(r["RegionName"] for r in ec2.describe_regions().get("Regions", []))
    except Exception as exc:
        raise map_aws_error(exc) from exc
