"""Provider-standard storage path layouts.

Sources (verified 2026-12-07, see docs/decision_log.md):
- R03 VPC Flow Logs S3 path: ``<prefix>/AWSLogs/<acct>/vpcflowlogs/<region>/YYYY/MM/DD/[HH/]`` and the
  Hive form ``aws-account-id=/aws-service=vpcflowlogs/aws-region=/year=/month=/day=/[hour=/]``.
  File: ``<acct>_vpcflowlogs_<region>_<flow-log-id>_YYYYMMDDTHHmmZ_<hash>.log.gz``.
- R05 WAF: ``AWSLogs/<acct>/WAFLogs/<Region>/<web-acl-name>/YYYY/MM/dd/HH/mm/`` and
  ``<acct>_waflogs_<Region>_<web-acl-name>_YYYYMMddTHHmmZ_<hash>.log.gz``.
- R08/R11 Azure: ``insights-logs-<category>/resourceId=/SUBSCRIPTIONS/.../y=YYYY/m=MM/d=DD/h=HH/m=00/
  [macAddress=<mac>/]PT1H.json``.
- VNet flow logs (R09/R10): container ``insights-logs-flowlogflowevent`` with ``flowLogResourceID=/...``.
  The exact segment layout is NOT confirmed by R09; the parser below is generic (any segments before
  ``y=``) and must be validated against real blobs (validation task V-AZ-VNET-PATH).

Keys are untrusted input. Parsing never touches the filesystem.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from cloudlogpicker.domain.models import LogType, SourceSelector
from cloudlogpicker.domain.timeutil import SearchWindow

AZURE_CONTAINERS: dict[LogType, str] = {
    LogType.AZURE_NSG_FLOW: "insights-logs-networksecuritygroupflowevent",
    LogType.AZURE_VNET_FLOW: "insights-logs-flowlogflowevent",
    LogType.AZURE_APPGW_WAF: "insights-logs-applicationgatewayfirewalllog",
    LogType.AZURE_FRONTDOOR_WAF: "insights-logs-frontdoorwebapplicationfirewalllog",
}

_AWS_TS = r"(?P<ts>\d{8}T\d{4}Z)"
_VPC_FILE = re.compile(
    r"^(?P<acct>\d{12})_vpcflowlogs_(?P<region>[a-z0-9-]+)_(?P<flid>fl-[0-9a-zA-Z]+)_" + _AWS_TS + r"_[^/]+$"
)
_WAF_FILE = re.compile(
    r"^(?P<acct>\d{12})_waflogs_(?P<region>[A-Za-z0-9-]+)_(?P<acl>.+)_" + _AWS_TS + r"_[0-9a-zA-Z]+\.[^/]+$"
)
_AZ_TIME = re.compile(r"/y=(?P<y>\d{4})/m=(?P<mo>\d{2})/d=(?P<d>\d{2})/h=(?P<h>\d{2})/m=(?P<mi>\d{2})/")
_AZ_MAC = re.compile(r"/macAddress=(?P<mac>[0-9A-Fa-f]{12})/")


@dataclass(frozen=True, slots=True)
class KeyInfo:
    unit_start: datetime
    aws_account_id: str | None = None
    region: str | None = None
    flow_log_id: str | None = None
    web_acl_name: str | None = None
    azure_path_id: str | None = None  # path segment between container root and /y=
    mac: str | None = None


def _parse_aws_ts(ts: str) -> datetime:
    return datetime.strptime(ts, "%Y%m%dT%H%MZ").replace(tzinfo=UTC)


def parse_key(log_type: LogType, key: str) -> KeyInfo | None:
    """Return parsed info or None if the key is not a log file of ``log_type``."""
    name = key.rsplit("/", 1)[-1]
    if log_type is LogType.AWS_VPC_FLOW:
        if "vpcflowlogs" not in key:
            return None
        m = _VPC_FILE.match(name)
        if not m:
            return None
        return KeyInfo(
            unit_start=_parse_aws_ts(m["ts"]),
            aws_account_id=m["acct"],
            region=m["region"],
            flow_log_id=m["flid"],
        )
    if log_type is LogType.AWS_WAF:
        if "/WAFLogs/" not in f"/{key}":
            return None
        m = _WAF_FILE.match(name)
        if not m:
            return None
        return KeyInfo(
            unit_start=_parse_aws_ts(m["ts"]),
            aws_account_id=m["acct"],
            region=m["region"],
            web_acl_name=m["acl"],
        )
    # Azure hourly blobs
    if not name.endswith(".json"):
        return None
    tm = _AZ_TIME.search("/" + key)
    if not tm:
        return None
    try:
        unit = datetime(int(tm["y"]), int(tm["mo"]), int(tm["d"]), int(tm["h"]), tzinfo=UTC)
    except ValueError:
        return None
    if tm["mi"] != "00":
        return None
    path_id = ("/" + key)[: tm.start()].lstrip("/")
    mac_m = _AZ_MAC.search("/" + key)
    return KeyInfo(unit_start=unit, azure_path_id=path_id, mac=mac_m["mac"].upper() if mac_m else None)


def _norm_arm(value: str) -> str:
    return value.strip().strip("/").upper()


def key_matches(log_type: LogType, info: KeyInfo, selector: SourceSelector) -> bool:
    """Selector filter. Never mixes other targets into a job."""
    if log_type.provider.value == "aws":
        if selector.aws_account_id and info.aws_account_id != selector.aws_account_id:
            return False
        if selector.regions and info.region not in selector.regions:
            return False
        if log_type is LogType.AWS_VPC_FLOW and selector.flow_log_id and info.flow_log_id != selector.flow_log_id:
            return False
        return not (
            log_type is LogType.AWS_WAF and selector.web_acl_name and info.web_acl_name != selector.web_acl_name
        )
    path_id = info.azure_path_id or ""
    if selector.azure_flow_log_path_id:
        return _norm_arm(path_id) == _norm_arm(selector.azure_flow_log_path_id)
    if selector.azure_resource_id:
        # path_id looks like "resourceId=/SUBSCRIPTIONS/.../NETWORKSECURITYGROUPS/NAME"
        _, _, rid = path_id.partition("=")
        return _norm_arm(rid) == _norm_arm(selector.azure_resource_id)
    # An Azure job must be pinned to exactly one target.
    return False


def _days(window: SearchWindow) -> list[datetime]:
    d = window.start_utc.replace(hour=0, minute=0, second=0, microsecond=0)
    out = []
    while d < window.end_utc:
        out.append(d)
        d += timedelta(days=1)
    return out


def _hours(window: SearchWindow) -> list[datetime]:
    h = window.start_utc.replace(minute=0, second=0, microsecond=0)
    out = []
    while h < window.end_utc:
        out.append(h)
        h += timedelta(hours=1)
    return out


def _join(prefix: str, rest: str) -> str:
    p = prefix.strip("/")
    return f"{p}/{rest}" if p else rest


def aws_listing_prefixes(
    log_type: LogType, base_prefix: str, selector: SourceSelector, regions: list[str], window: SearchWindow
) -> list[str]:
    """Day-level (VPC) or hour-level (WAF) prefixes to list. Requires account id."""
    acct = selector.aws_account_id
    if not acct:
        raise ValueError("aws_account_id required")
    out: list[str] = []
    if log_type is LogType.AWS_VPC_FLOW:
        for region in regions:
            for d in _days(window):
                out.append(_join(base_prefix, f"AWSLogs/{acct}/vpcflowlogs/{region}/{d:%Y/%m/%d}/"))
                out.append(
                    _join(
                        base_prefix,
                        f"AWSLogs/aws-account-id={acct}/aws-service=vpcflowlogs/aws-region={region}/"
                        f"year={d:%Y}/month={d:%m}/day={d:%d}/",
                    )
                )
        return out
    if log_type is LogType.AWS_WAF:
        acl = selector.web_acl_name
        if not acl:
            raise ValueError("web_acl_name required")
        for region in regions:
            for h in _hours(window):
                out.append(_join(base_prefix, f"AWSLogs/{acct}/WAFLogs/{region}/{acl}/{h:%Y/%m/%d/%H}/"))
        return out
    raise ValueError(log_type)


def aws_region_root(log_type: LogType, base_prefix: str, account_id: str) -> list[str]:
    """Prefixes whose children are region folders (used when regions are 'all')."""
    if log_type is LogType.AWS_VPC_FLOW:
        return [
            _join(base_prefix, f"AWSLogs/{account_id}/vpcflowlogs/"),
            _join(base_prefix, f"AWSLogs/aws-account-id={account_id}/aws-service=vpcflowlogs/"),
        ]
    return [_join(base_prefix, f"AWSLogs/{account_id}/WAFLogs/")]


def region_from_child_prefix(child: str) -> str | None:
    seg = child.rstrip("/").rsplit("/", 1)[-1]
    if seg.startswith("aws-region="):
        seg = seg.split("=", 1)[1]
    return seg if re.fullmatch(r"[A-Za-z0-9-]{2,40}", seg) else None


def azure_listing_prefixes(base_prefix: str, path_id: str, window: SearchWindow) -> list[str]:
    """Hour-level prefixes ``<path_id>/y=../m=../d=../h=../`` for one target."""
    pid = path_id.strip("/")
    return [_join(base_prefix, f"{pid}/y={h:%Y}/m={h:%m}/d={h:%d}/h={h:%H}/") for h in _hours(window)]


def azure_path_id_for_resource(resource_id: str) -> str:
    """resourceId=/SUBSCRIPTIONS/.../NAME (Azure writes the ARM id uppercased)."""
    return "resourceId=/" + resource_id.strip().strip("/").upper()
