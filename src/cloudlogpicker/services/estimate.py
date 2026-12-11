"""Processing time estimate (design proposal; low confidence until measured)."""

from __future__ import annotations

from dataclasses import dataclass

from cloudlogpicker.domain.models import OutputMode

DEFAULT_DOWNLOAD_BPS = 10_000_000  # 10 MB/s conservative initial assumption
DEFAULT_PER_FILE_S = 0.15
DEFAULT_PROCESS_BPS = 30_000_000
DEFAULT_EXCEL_BPS = 600_000  # merged bytes/s; measured ~660 kB/s on 270k VPC rows (2026-12-11)


@dataclass(frozen=True, slots=True)
class TimeEstimate:
    seconds: float
    low_confidence: bool


def _rate(samples: list[tuple[int, int, int]], default: float) -> tuple[float, bool]:
    total_b = sum(b for b, _, _ in samples)
    total_ms = sum(ms for _, _, ms in samples)
    if total_b <= 0 or total_ms <= 0:
        return default, True
    return total_b / (total_ms / 1000.0), len(samples) < 3


def estimate_time(
    total_bytes: int,
    file_count: int,
    output_mode: OutputMode,
    download_samples: list[tuple[int, int, int]] | None = None,
    process_samples: list[tuple[int, int, int]] | None = None,
    parallelism: int = 5,
    excel_merged_bytes: int = 0,
) -> TimeEstimate:
    dl_bps, low1 = _rate(download_samples or [], DEFAULT_DOWNLOAD_BPS)
    pr_bps, low2 = _rate(process_samples or [], DEFAULT_PROCESS_BPS)
    per_file = DEFAULT_PER_FILE_S / max(1, parallelism)
    secs = total_bytes / dl_bps + file_count * per_file
    # processing (zip or merge) + verify (hash pass)
    factor = 1.0 if output_mode is OutputMode.RAW_ZIP else 2.0
    secs += factor * total_bytes / pr_bps
    secs += excel_merged_bytes / DEFAULT_EXCEL_BPS  # optional Excel view (not yet sampled per job)
    return TimeEstimate(seconds=secs, low_confidence=low1 or low2 or excel_merged_bytes > 0)
