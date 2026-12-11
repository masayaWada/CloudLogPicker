"""Disk capacity preflight and long-running warning thresholds.

Units (design proposal, docs/07): 1 GB = 10**9 bytes; 30 minutes = 1800 seconds.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from cloudlogpicker.domain.models import LogType, OutputMode

WARN_BYTES = 1_000_000_000
WARN_SECONDS = 1800

# Conservative merged-output expansion factors (compressed source -> merged plaintext).
# Design proposal; to be replaced by measured values (performance_samples).
MERGED_EXPANSION: dict[LogType, float] = {
    LogType.AWS_VPC_FLOW: 12.0,
    LogType.AWS_WAF: 12.0,
    LogType.AZURE_NSG_FLOW: 1.2,  # PT1H.json is not compressed
    LogType.AZURE_VNET_FLOW: 1.2,
    LogType.AZURE_APPGW_WAF: 1.2,
    LogType.AZURE_FRONTDOOR_WAF: 1.2,
}
ZIP_OVERHEAD_PER_FILE = 512  # local+central headers, zip64 extra, generous
# Optional Excel view (2026-12-11, measured on 270k VPC rows: scratch peak 15.8x, xlsx 0.78x of merged).
# Scratch = XlsxWriter constant_memory temp XML in the workspace; the .xlsx is built in the output dir.
EXCEL_SCRATCH_RATIO = 16.0
XLSX_RATIO = 1.0


def needs_warning(total_bytes: int, estimated_seconds: float) -> bool:
    """1GB OR 30 minutes (inclusive thresholds)."""
    return total_bytes >= WARN_BYTES or estimated_seconds >= WARN_SECONDS


def volume_id(path: Path) -> int:
    """Physical volume identity (st_dev) of the nearest existing ancestor."""
    p = path
    while not p.exists():
        if p.parent == p:
            break
        p = p.parent
    return os.stat(p).st_dev


def existing_ancestor(path: Path) -> Path:
    p = path
    while not p.exists() and p.parent != p:
        p = p.parent
    return p


@dataclass(frozen=True, slots=True)
class VolumeRequirement:
    volume: int
    path: str
    required: int
    free: int

    @property
    def shortfall(self) -> int:
        return max(0, self.required - self.free)

    @property
    def ok(self) -> bool:
        return self.shortfall == 0


@dataclass(frozen=True, slots=True)
class CapacityPlan:
    source_bytes: int
    workspace_bytes: int
    output_bytes: int
    temp_bytes: int
    margin_bytes: int
    volumes: list[VolumeRequirement] = field(default_factory=list)
    uncertain: bool = False

    @property
    def ok(self) -> bool:
        return all(v.ok for v in self.volumes)

    @property
    def total_required(self) -> int:
        return sum(v.required for v in self.volumes)


def estimate_capacity(
    *,
    log_type: LogType,
    output_mode: OutputMode,
    remaining_source_bytes: int,
    total_source_bytes: int,
    file_count: int,
    workspace: Path,
    output_dir: Path,
    margin_bytes: int,
    margin_ratio: float,
    free_space: Callable[[Path], int] | None = None,
    vol_id: Callable[[Path], int] = volume_id,
    excel: bool = False,
) -> CapacityPlan:
    """Compute per-volume requirements.

    W = bytes still to download into the workspace (already downloaded data is
    reflected in current free space). O = final output. T = temporary output being
    built (written next to the final output, then atomically renamed => same volume as O).
    """
    fs = free_space or (lambda p: shutil.disk_usage(existing_ancestor(p)).free)
    w = remaining_source_bytes
    uncertain = False
    if output_mode is OutputMode.RAW_ZIP:
        o = total_source_bytes + file_count * ZIP_OVERHEAD_PER_FILE + 65_536
        t = 0  # zip written once as temp name in output dir, then renamed
    else:
        merged = int(total_source_bytes * MERGED_EXPANSION[log_type])
        o = merged
        t = 0
        uncertain = True  # expansion factor not yet measured
        if excel:
            w += int(merged * EXCEL_SCRATCH_RATIO)
            o += int(merged * XLSX_RATIO)
    m_out = margin_bytes + int(o * margin_ratio)
    m_work = margin_bytes + int(w * margin_ratio)
    ws_vol = vol_id(workspace)
    out_vol = vol_id(output_dir)
    reqs: list[VolumeRequirement]
    if ws_vol == out_vol:
        req = w + o + t + max(m_out, m_work)
        reqs = [VolumeRequirement(ws_vol, str(existing_ancestor(output_dir)), req, fs(output_dir))]
    else:
        reqs = [
            VolumeRequirement(ws_vol, str(existing_ancestor(workspace)), w + m_work, fs(workspace)),
            VolumeRequirement(out_vol, str(existing_ancestor(output_dir)), o + t + m_out, fs(output_dir)),
        ]
    return CapacityPlan(
        source_bytes=total_source_bytes,
        workspace_bytes=w,
        output_bytes=o,
        temp_bytes=t,
        margin_bytes=max(m_out, m_work),
        volumes=reqs,
        uncertain=uncertain,
    )


def has_room(path: Path, needed: int, reserve: int, free_space: Callable[[Path], int] | None = None) -> bool:
    """Runtime re-check before writing: stop before free space falls below reserve."""
    fs = free_space or (lambda p: shutil.disk_usage(existing_ancestor(p)).free)
    return fs(path) - needed >= reserve
