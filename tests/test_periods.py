"""Unit tests for Weekly, Monthly, Auto, and Backfill period resolution."""

from __future__ import annotations

import datetime
import pytest

from daily_log_reporter.periods import (
    month_period_for_date,
    previous_month_period,
    resolve_target_periods,
    week_period_for_date,
)


def test_week_period_iso_bounds():
    # 2026-11-22 is Sunday of ISO Week 47 (Nov 16 - Nov 22)
    w = week_period_for_date(datetime.date(2026, 11, 22))
    assert w.period_id == "2026-W47"
    assert w.start_date == datetime.date(2026, 11, 16)
    assert w.end_date == datetime.date(2026, 11, 22)
    assert w.period_type == "weekly"


def test_month_and_previous_month_year_rollover():
    jan1 = datetime.date(2027, 1, 1)
    prev = previous_month_period(jan1)
    assert prev.period_id == "2026-12"
    assert prev.start_date == datetime.date(2026, 12, 1)
    assert prev.end_date == datetime.date(2026, 12, 31)

    feb_leap = month_period_for_date(datetime.date(2028, 2, 10))
    assert feb_leap.end_date == datetime.date(2028, 2, 29)


def test_resolve_target_periods_modes():
    # On 1st of month, 'monthly' and 'auto' target the completed previous month
    dec1 = datetime.date(2026, 12, 1)
    m_specs = resolve_target_periods("monthly", dec1)
    assert [s.period_id for s in m_specs] == ["2026-11"]

    auto_dec1 = resolve_target_periods("auto", dec1)
    assert "2026-11" in [s.period_id for s in auto_dec1]

    # Mid-month 'both' returns week + current month
    nov22 = datetime.date(2026, 11, 22)
    both = resolve_target_periods("both", nov22)
    assert [s.period_id for s in both] == ["2026-W47", "2026-11"]

    # Backfill creates every unique week and month containing logged entries
    logged = [
        datetime.date(2026, 11, 5),
        datetime.date(2026, 11, 6),
        datetime.date(2026, 11, 16),
        datetime.date(2026, 11, 22),
    ]
    bf = resolve_target_periods("backfill_all", nov22, logged_dates=logged)
    ids = [s.period_id for s in bf]
    assert ids == ["2026-11", "2026-W45", "2026-W47"]


def test_invalid_mode_raises():
    with pytest.raises(ValueError):
        resolve_target_periods("quarterly", datetime.date(2026, 11, 22))
