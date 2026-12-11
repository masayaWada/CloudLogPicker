"""Immutable domain types (DTOs). DTOs never carry credentials or tokens."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any

from cloudlogpicker.domain.errors import ValidationError


class Provider(StrEnum):
    AWS = "aws"
    AZURE = "azure"


class LogType(StrEnum):
    AWS_VPC_FLOW = "aws_vpc_flow"  # L01
    AWS_WAF = "aws_waf"  # L02
    AZURE_NSG_FLOW = "azure_nsg_flow"  # L03
    AZURE_VNET_FLOW = "azure_vnet_flow"  # L04
    AZURE_APPGW_WAF = "azure_appgw_waf"  # L05
    AZURE_FRONTDOOR_WAF = "azure_frontdoor_waf"  # L06

    @property
    def provider(self) -> Provider:
        return Provider.AWS if self.value.startswith("aws_") else Provider.AZURE

    @property
    def storage_unit_seconds(self) -> int:
        """Storage unit: AWS delivers 5-minute files, Azure hourly PT1H.json blobs."""
        return 300 if self.provider is Provider.AWS else 3600

    @property
    def short_name(self) -> str:
        return _SHORT_NAMES[self]


_SHORT_NAMES = {
    LogType.AWS_VPC_FLOW: "VPCFlow",
    LogType.AWS_WAF: "WAF",
    LogType.AZURE_NSG_FLOW: "NSGFlow",
    LogType.AZURE_VNET_FLOW: "VNetFlow",
    LogType.AZURE_APPGW_WAF: "AppGWWAF",
    LogType.AZURE_FRONTDOOR_WAF: "FrontDoorWAF",
}


class DestinationMode(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"


class OutputMode(StrEnum):
    RAW_ZIP = "raw_zip"
    MERGED = "merged"


class WafScope(StrEnum):
    REGIONAL = "REGIONAL"
    CLOUDFRONT = "CLOUDFRONT"


class JobState(StrEnum):
    QUEUED = "QUEUED"
    DISCOVERING = "DISCOVERING"
    PREFLIGHT = "PREFLIGHT"
    AWAIT_CONFIRM = "AWAIT_CONFIRM"
    DOWNLOADING = "DOWNLOADING"
    RETRYING = "RETRYING"
    RECONCILING = "RECONCILING"
    PROCESSING = "PROCESSING"
    EXPORTING = "EXPORTING"  # optional Excel view of merged output
    VERIFYING = "VERIFYING"
    PAUSED = "PAUSED"
    PARTIAL_FAILED = "PARTIAL_FAILED"
    FAILED = "FAILED"
    PARSE_ERROR = "PARSE_ERROR"
    NO_OBJECTS = "NO_OBJECTS"
    NO_RECORDS = "NO_RECORDS"
    CANCELED = "CANCELED"
    COMPLETED = "COMPLETED"

    @property
    def is_active(self) -> bool:
        return self in ACTIVE_STATES

    @property
    def is_terminal(self) -> bool:
        return self in TERMINAL_STATES

    @property
    def is_resumable(self) -> bool:
        return self in RESUMABLE_STATES


ACTIVE_STATES = frozenset(
    {
        JobState.DISCOVERING,
        JobState.PREFLIGHT,
        JobState.DOWNLOADING,
        JobState.RETRYING,
        JobState.RECONCILING,
        JobState.PROCESSING,
        JobState.EXPORTING,
        JobState.VERIFYING,
    }
)
TERMINAL_STATES = frozenset({JobState.COMPLETED, JobState.CANCELED, JobState.NO_OBJECTS, JobState.NO_RECORDS})
RESUMABLE_STATES = frozenset({JobState.PAUSED, JobState.PARTIAL_FAILED, JobState.FAILED, JobState.PARSE_ERROR})


class PauseReason(StrEnum):
    USER = "user"
    AUTH = "auth"
    DISK = "disk"
    SHUTDOWN = "shutdown"
    RECOVERED = "recovered"  # crashed while active; recovered on startup


class ObjectState(StrEnum):
    PENDING = "pending"
    DOWNLOADING = "downloading"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CHANGED = "changed"  # source changed after listing; must be re-fetched


# Allowed transitions (docs/02 §3). Any state may move to PAUSED/CANCELED/FAILED
# through explicit control paths handled by the job manager.
TRANSITIONS: dict[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset({JobState.DISCOVERING}),
    JobState.DISCOVERING: frozenset({JobState.PREFLIGHT, JobState.NO_OBJECTS, JobState.FAILED}),
    JobState.PREFLIGHT: frozenset({JobState.AWAIT_CONFIRM, JobState.DOWNLOADING, JobState.PAUSED}),
    JobState.AWAIT_CONFIRM: frozenset({JobState.QUEUED, JobState.DOWNLOADING, JobState.CANCELED}),
    JobState.DOWNLOADING: frozenset(
        {JobState.RETRYING, JobState.RECONCILING, JobState.PAUSED, JobState.PARTIAL_FAILED}
    ),
    JobState.RETRYING: frozenset({JobState.DOWNLOADING, JobState.PARTIAL_FAILED}),
    JobState.RECONCILING: frozenset(
        {JobState.DOWNLOADING, JobState.PROCESSING, JobState.PARTIAL_FAILED, JobState.PREFLIGHT}
    ),
    JobState.PROCESSING: frozenset(
        {JobState.EXPORTING, JobState.VERIFYING, JobState.PARSE_ERROR, JobState.PAUSED, JobState.NO_RECORDS}
    ),
    JobState.EXPORTING: frozenset({JobState.VERIFYING, JobState.PARSE_ERROR, JobState.PAUSED}),
    JobState.VERIFYING: frozenset({JobState.COMPLETED, JobState.FAILED}),
    JobState.PAUSED: frozenset({JobState.QUEUED}),
    JobState.PARTIAL_FAILED: frozenset({JobState.QUEUED}),
    JobState.FAILED: frozenset({JobState.QUEUED}),
    JobState.PARSE_ERROR: frozenset({JobState.QUEUED}),
    JobState.NO_OBJECTS: frozenset(),
    JobState.NO_RECORDS: frozenset(),
    JobState.CANCELED: frozenset(),
    JobState.COMPLETED: frozenset(),
}

_ALWAYS_ALLOWED_FROM_NON_TERMINAL = frozenset({JobState.PAUSED, JobState.CANCELED, JobState.FAILED})


def can_transition(src: JobState, dst: JobState) -> bool:
    if src.is_terminal:
        return False
    if dst in _ALWAYS_ALLOWED_FROM_NON_TERMINAL and src != dst:
        # explicit control: pause/cancel/fail is always possible from non-terminal states
        return not (dst is JobState.PAUSED and src in RESUMABLE_STATES and src is not JobState.PAUSED)
    return dst in TRANSITIONS[src]


_ACCOUNT_RE = re.compile(r"^\d{12}$")
_ROLE_RE = re.compile(r"^[\w+=,.@-]{1,64}$")
_PROFILE_RE = re.compile(r"^[A-Za-z0-9_.@+=:-]{1,128}$")
_REGION_RE = re.compile(r"^[a-z]{2}(-[a-z]+)+-\d$")
_GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-([0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}$")


def validate_account_id(value: str) -> str:
    v = value.strip()
    if not _ACCOUNT_RE.fullmatch(v):
        raise ValidationError("AWS account id must be exactly 12 digits")
    return v


def validate_role_name(value: str) -> str:
    v = value.strip()
    if not _ROLE_RE.fullmatch(v):
        raise ValidationError("invalid IAM role name")
    return v


def validate_profile_name(value: str) -> str:
    v = value.strip()
    if not _PROFILE_RE.fullmatch(v):
        raise ValidationError("invalid AWS profile name")
    return v


def validate_region(value: str) -> str:
    v = value.strip()
    if not _REGION_RE.fullmatch(v):
        raise ValidationError("invalid region")
    return v


def validate_guid(value: str) -> str:
    v = value.strip()
    if not _GUID_RE.fullmatch(v):
        raise ValidationError("invalid GUID")
    return v.lower()


@dataclass(frozen=True, slots=True)
class Period:
    """Requested period [start, end) in UTC (aware datetimes)."""

    start_utc: datetime
    end_utc: datetime

    def __post_init__(self) -> None:
        if self.start_utc.tzinfo is None or self.end_utc.tzinfo is None:
            raise ValidationError("period datetimes must be timezone-aware")
        if self.end_utc <= self.start_utc:
            raise ValidationError("end must be after start")


@dataclass(frozen=True, slots=True)
class Destination:
    """A single storage location for one job (one destination per job).

    ``container`` is the S3 bucket or Azure storage container; ``prefix`` is the
    key prefix under which the provider-standard hierarchy lives.
    """

    provider: Provider
    account: str  # S3: bucket name; Azure: storage account name
    container: str  # S3: "" ; Azure: blob container
    prefix: str = ""
    region: str | None = None  # S3 bucket region
    storage_resource_id: str | None = None  # Azure storage account ARM id

    def display(self) -> str:
        if self.provider is Provider.AWS:
            return f"s3://{self.account}/{self.prefix}"
        return f"https://{self.account}.blob.core.windows.net/{self.container}/{self.prefix}"


@dataclass(frozen=True, slots=True)
class SourceSelector:
    """Identifies which log source inside the destination belongs to this job.

    All fields are optional filters on the provider-standard path; None means
    "not constrained". In manual mode the user picks these from discovered paths.
    """

    aws_account_id: str | None = None
    regions: tuple[str, ...] = ()  # empty = all regions found under the prefix
    flow_log_id: str | None = None
    web_acl_name: str | None = None
    azure_resource_id: str | None = None  # NSG / AppGW / FrontDoor ARM id, or VNet flow log id
    azure_flow_log_path_id: str | None = None  # VNet flowLogResourceID path segment


@dataclass(frozen=True, slots=True)
class JobSpec:
    """Frozen job specification, snapshot taken at queue time."""

    log_type: LogType
    mode: DestinationMode
    output_mode: OutputMode
    period: Period
    destination: Destination
    selector: SourceSelector
    output_dir: str
    output_basename: str
    workspace_root: str
    parallelism: int = 5
    max_retries: int = 3
    aws_profile: str | None = None
    aws_role_name: str | None = None
    azure_tenant_id: str | None = None
    azure_subscription_id: str | None = None
    target_label: str = ""  # human readable target (resource name) for naming/history
    excel_output: bool = False  # MERGED only: also write a formatted .xlsx view (2026-12-11)
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def provider(self) -> Provider:
        return self.log_type.provider

    def to_json_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["period"] = {
            "start_utc": self.period.start_utc.isoformat(),
            "end_utc": self.period.end_utc.isoformat(),
        }
        d["selector"]["regions"] = list(self.selector.regions)
        return d

    @classmethod
    def from_json_dict(cls, d: dict[str, Any]) -> JobSpec:
        p = d["period"]
        dest = d["destination"]
        sel = dict(d["selector"])
        sel["regions"] = tuple(sel.get("regions") or ())
        return cls(
            log_type=LogType(d["log_type"]),
            mode=DestinationMode(d["mode"]),
            output_mode=OutputMode(d["output_mode"]),
            period=Period(datetime.fromisoformat(p["start_utc"]), datetime.fromisoformat(p["end_utc"])),
            destination=Destination(
                provider=Provider(dest["provider"]),
                account=dest["account"],
                container=dest["container"],
                prefix=dest.get("prefix", ""),
                region=dest.get("region"),
                storage_resource_id=dest.get("storage_resource_id"),
            ),
            selector=SourceSelector(**sel),
            output_dir=d["output_dir"],
            output_basename=d["output_basename"],
            workspace_root=d["workspace_root"],
            parallelism=int(d.get("parallelism", 5)),
            max_retries=int(d.get("max_retries", 3)),
            aws_profile=d.get("aws_profile"),
            aws_role_name=d.get("aws_role_name"),
            azure_tenant_id=d.get("azure_tenant_id"),
            azure_subscription_id=d.get("azure_subscription_id"),
            target_label=d.get("target_label", ""),
            excel_output=bool(d.get("excel_output", False)),
            extra=dict(d.get("extra") or {}),
        )


@dataclass(frozen=True, slots=True)
class RemoteObject:
    """Listing entry for one cloud object. ``key`` is untrusted input."""

    key: str
    size: int
    etag: str | None
    last_modified: datetime | None
    version_id: str | None = None
    source_id: str = ""  # destination display/source identifier


@dataclass(frozen=True, slots=True)
class DiscoveredDestination:
    """Candidate produced by automatic discovery."""

    label: str
    destination: Destination | None
    selector: SourceSelector
    supported: bool
    reason: str = ""  # why unsupported (e.g. CloudWatch Logs destination)
    details: dict[str, str] = field(default_factory=dict)
