"""T11 time boundaries."""

from datetime import datetime

import pytest

from cloudlogpicker.domain.errors import ValidationError
from cloudlogpicker.domain.models import LogType, Period
from cloudlogpicker.domain.timeutil import (
    JST,
    epoch_in_period,
    interval_overlaps,
    jst_to_utc,
    parse_iso8601,
    period_from_jst,
    search_window,
)
from tests.conftest import utc


def test_jst_to_utc_crosses_day_month_year():
    assert jst_to_utc(datetime(2027, 1, 1, 8, 59)) == utc(2026, 12, 31, 23, 59)


def test_azure_buffer_example_from_design():
    p = period_from_jst(datetime(2026, 12, 1, 10), datetime(2026, 12, 1, 11))
    w = search_window(p, LogType.AZURE_NSG_FLOW)
    assert w.start_utc.astimezone(JST).hour == 9 and w.end_utc.astimezone(JST).hour == 12
    assert len(w.unit_starts()) == 3


def test_aws_buffer_example_from_design():
    p = period_from_jst(datetime(2026, 12, 1, 10), datetime(2026, 12, 1, 11))
    w = search_window(p, LogType.AWS_VPC_FLOW)
    assert w.start_utc.astimezone(JST).strftime("%H:%M") == "09:55"
    assert w.end_utc.astimezone(JST).strftime("%H:%M") == "11:05"


def test_unaligned_period_floor_ceil_plus_one_unit():
    p = Period(utc(2026, 12, 1, 1, 7), utc(2026, 12, 1, 1, 8))
    w = search_window(p, LogType.AWS_WAF)
    assert w.start_utc == utc(2026, 12, 1, 1, 0) and w.end_utc == utc(2026, 12, 1, 1, 15)


def test_half_open_point():
    p = Period(utc(2026, 12, 1, 1), utc(2026, 12, 1, 2))
    assert epoch_in_period(p.start_utc.timestamp(), p)
    assert not epoch_in_period(p.end_utc.timestamp(), p)


def test_vpc_interval_overlap_rule():
    p = Period(utc(2026, 12, 1, 1), utc(2026, 12, 1, 2))
    s, e = int(p.start_utc.timestamp()), int(p.end_utc.timestamp())
    assert interval_overlaps(s - 60, s, p)  # end == S included
    assert not interval_overlaps(s - 60, s - 1, p)
    assert not interval_overlaps(e, e + 60, p)  # start == E excluded
    assert interval_overlaps(e - 1, e + 60, p)


def test_period_validation():
    with pytest.raises(ValidationError):
        Period(utc(2026, 1, 1, 1), utc(2026, 1, 1, 1))
    with pytest.raises(ValidationError):
        Period(datetime(2026, 1, 1), datetime(2026, 1, 2))


def test_parse_azure_7_digit_fraction():
    assert parse_iso8601("2026-12-01T01:00:00.1234567Z") == utc(2026, 12, 1, 1, 0, 0, 123456)
