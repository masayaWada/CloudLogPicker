"""Detailed manifest (schema_version 1). Streams the objects array to bound memory.

The manifest records what was attempted and observed. It is NOT a tamper-proof
audit trail and does not prove cloud-side completeness.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import IO, Any

from cloudlogpicker import __version__
from cloudlogpicker.domain.models import JobSpec
from cloudlogpicker.domain.timeutil import SearchWindow, utc_to_jst

SCHEMA_VERSION = 1
DISCLAIMER = (
    "SHA-256 values identify the bytes retrieved by this tool. They do not prove tamper-resistance "
    "or completeness of cloud-side logs (delivery delay, retention, filters and unrecorded traffic)."
)


def _iso_z(dt: Any) -> str | None:
    if dt is None:
        return None
    return str(dt.isoformat()).replace("+00:00", "Z")


@dataclass(slots=True)
class ManifestData:
    job_id: str
    status: str
    spec: JobSpec
    window: SearchWindow
    started_at: str | None
    ended_at: str | None
    summary: dict[str, Any]
    outputs: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    record_unit: str | None = None
    path_mapping_note: str | None = None


def request_block(spec: JobSpec) -> dict[str, Any]:
    d: dict[str, Any] = {
        "provider": spec.provider.value,
        "log_type": spec.log_type.value,
        "mode": spec.mode.value,
        "output_mode": spec.output_mode.value,
        "source": spec.destination.display(),
    }
    sel = spec.selector
    for k in ("aws_account_id", "flow_log_id", "web_acl_name", "azure_resource_id", "azure_flow_log_path_id"):
        v = getattr(sel, k)
        if v:
            d[k] = v
    if sel.regions:
        d["regions"] = list(sel.regions)
    if spec.azure_subscription_id:
        d["subscription_id"] = spec.azure_subscription_id
    return d


def write_manifest(fp: IO[str], data: ManifestData, objects: Iterable[dict[str, Any]]) -> None:
    p = data.spec.period
    head = {
        "schema_version": SCHEMA_VERSION,
        "job_id": data.job_id,
        "app_version": __version__,
        "status": data.status,
        "request": request_block(data.spec),
        "period": {
            "timezone": "Asia/Tokyo",
            "boundary": "[start, end)",
            "start_jst": utc_to_jst(p.start_utc).isoformat(),
            "end_jst": utc_to_jst(p.end_utc).isoformat(),
            "start_utc": _iso_z(p.start_utc),
            "end_utc": _iso_z(p.end_utc),
            "search_start_utc": _iso_z(data.window.start_utc),
            "search_end_utc": _iso_z(data.window.end_utc),
            "buffer_units": 1,
            "storage_unit_seconds": data.window.unit_seconds,
        },
        "execution": {"started_at": data.started_at, "ended_at": data.ended_at},
        "summary": {**data.summary, **({"record_unit": data.record_unit} if data.record_unit else {})},
    }
    fp.write("{\n")
    for k, v in head.items():
        fp.write(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)},\n")
    fp.write('  "objects": [')
    first = True
    for obj in objects:
        fp.write("\n    " if first else ",\n    ")
        fp.write(json.dumps(obj, ensure_ascii=False))
        first = False
    fp.write("\n  ],\n" if not first else "],\n")
    tail = {
        "outputs": data.outputs,
        "errors": data.errors,
        "warnings": data.warnings,
        "notes": [DISCLAIMER] + ([data.path_mapping_note] if data.path_mapping_note else []),
    }
    items = list(tail.items())
    for i, (k, v) in enumerate(items):
        sep = "," if i < len(items) - 1 else ""
        fp.write(f"  {json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}{sep}\n")
    fp.write("}\n")
