"""Period handling: JST input, UTC internal, fixed one-storage-unit buffer.

Design choice (docs/03 §7): requested period is half-open [S, E). Search window is
floor(S) - unit .. ceil(E) + unit. The buffer is fixed and not configurable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

from cloudlogpicker.domain.errors import ValidationError
from cloudlogpicker.domain.models import LogType, Period

JST = timezone(timedelta(hours=9), name="JST")


def jst_to_utc(dt: datetime) -> datetime:
    """Interpret naive datetimes as JST; convert to aware UTC."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=JST)
    return dt.astimezone(UTC)


def utc_to_jst(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        raise ValidationError("naive datetime")
    return dt.astimezone(JST)


def period_from_jst(start: datetime, end: datetime) -> Period:
    return Period(jst_to_utc(start), jst_to_utc(end))


def _floor(dt: datetime, unit: int) -> datetime:
    epoch = int(dt.timestamp())
    return datetime.fromtimestamp(epoch - (epoch % unit), tz=UTC)


def _ceil(dt: datetime, unit: int) -> datetime:
    ts = dt.timestamp()
    epoch = int(ts)
    if epoch == ts and epoch % unit == 0:
        return datetime.fromtimestamp(epoch, tz=UTC)
    base = epoch - (epoch % unit)
    return datetime.fromtimestamp(base + unit, tz=UTC)


@dataclass(frozen=True, slots=True)
class SearchWindow:
    """Half-open window of storage-unit start times [start, end)."""

    start_utc: datetime
    end_utc: datetime
    unit_seconds: int

    def unit_starts(self) -> list[datetime]:
        out: list[datetime] = []
        cur = self.start_utc
        step = timedelta(seconds=self.unit_seconds)
        while cur < self.end_utc:
            out.append(cur)
            cur += step
        return out

    def contains_unit(self, unit_start: datetime) -> bool:
        return self.start_utc <= unit_start < self.end_utc


def search_window(period: Period, log_type: LogType) -> SearchWindow:
    """Fixed buffer of exactly one storage unit on both ends.

    Example (docs/03): Azure 10:00-11:00 JST => 09:00-12:00 JST.
    AWS 10:00-11:00 => 09:55-11:05.
    """
    unit = log_type.storage_unit_seconds
    s = _floor(period.start_utc, unit) - timedelta(seconds=unit)
    e = _ceil(period.end_utc, unit) + timedelta(seconds=unit)
    return SearchWindow(s, e, unit)


def in_period(t: datetime, period: Period) -> bool:
    """Point-in-time inclusion: S <= t < E."""
    return period.start_utc <= t < period.end_utc


def epoch_in_period(epoch_seconds: float, period: Period) -> bool:
    return period.start_utc.timestamp() <= epoch_seconds < period.end_utc.timestamp()


def interval_overlaps(start_epoch: float, end_epoch: float, period: Period) -> bool:
    """VPC record overlap rule: start < E and end >= S (design proposal, docs/03 §7)."""
    return start_epoch < period.end_utc.timestamp() and end_epoch >= period.start_utc.timestamp()


def parse_iso8601(value: str) -> datetime:
    """Parse ISO 8601 including 'Z' and 7-digit fractional seconds used by Azure."""
    v = value.strip()
    if v.endswith(("Z", "z")):
        v = v[:-1] + "+00:00"
    # Python accepts up to 6 fractional digits; Azure emits 7.
    if "." in v:
        head, _, rest = v.partition(".")
        frac = ""
        i = 0
        while i < len(rest) and rest[i].isdigit():
            frac += rest[i]
            i += 1
        tz = rest[i:]
        v = f"{head}.{(frac + '000000')[:6]}{tz}"
    dt = datetime.fromisoformat(v)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)
