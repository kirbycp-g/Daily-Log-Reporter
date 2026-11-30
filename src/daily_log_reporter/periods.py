"""Date-window resolution for Weekly (ISO week), Monthly, and Backfill reporting."""

from __future__ import annotations

import calendar
import datetime
from dataclasses import dataclass
from typing import Iterable, List, Literal, Set, Tuple


PeriodType = Literal["weekly", "monthly"]


@dataclass(frozen=True)
class PeriodSpec:
    period_id: str
    period_type: PeriodType
    label: str
    start_date: datetime.date
    end_date: datetime.date


def _format_short_range(start: datetime.date, end: datetime.date) -> str:
    if start.year == end.year and start.month == end.month:
        return f"{start.strftime('%b')} {start.day}–{end.day}, {end.year}"
    if start.year == end.year:
        return f"{start.strftime('%b')} {start.day} – {end.strftime('%b')} {end.day}, {end.year}"
    return f"{start.strftime('%b %d, %Y')} – {end.strftime('%b %d, %Y')}"


def week_period_for_date(target: datetime.date) -> PeriodSpec:
    """Return the ISO Monday–Sunday week containing `target`."""
    iso = target.isocalendar()
    monday = datetime.date.fromisocalendar(iso.year, iso.week, 1)
    sunday = datetime.date.fromisocalendar(iso.year, iso.week, 7)
    period_id = f"{iso.year:04d}-W{iso.week:02d}"
    label = f"Week {iso.week:02d} · {_format_short_range(monday, sunday)}"
    return PeriodSpec(
        period_id=period_id,
        period_type="weekly",
        label=label,
        start_date=monday,
        end_date=sunday,
    )


def month_period_for_date(target: datetime.date) -> PeriodSpec:
    """Return the calendar month containing `target`."""
    last_day = calendar.monthrange(target.year, target.month)[1]
    start = datetime.date(target.year, target.month, 1)
    end = datetime.date(target.year, target.month, last_day)
    period_id = f"{target.year:04d}-{target.month:02d}"
    label = start.strftime("%B %Y")
    return PeriodSpec(
        period_id=period_id,
        period_type="monthly",
        label=label,
        start_date=start,
        end_date=end,
    )


def previous_month_period(ref_date: datetime.date) -> PeriodSpec:
    """Return the full calendar month immediately preceding `ref_date`."""
    first_of_this_month = datetime.date(ref_date.year, ref_date.month, 1)
    last_of_prev = first_of_this_month - datetime.timedelta(days=1)
    return month_period_for_date(last_of_prev)


def resolve_target_periods(
    mode: str,
    ref_date: datetime.date,
    logged_dates: Iterable[datetime.date] = (),
) -> List[PeriodSpec]:
    """Resolve CLI/workflow report mode into one or more PeriodSpecs.

    Modes:
      - 'weekly': ISO week containing ref_date (if ref_date is Monday and has no logs yet
        but previous week does, still resolves the ISO week of ref_date; scheduled runs run
        Sunday evening so ref_date is Sunday of the completed week).
      - 'monthly': If ref_date.day <= 3 and mode was triggered automatically via 'auto',
        summarize the just-finished previous month; explicit 'monthly' summarizes
        ref_date's month unless ref_date.day == 1 (1st of month -> previous completed month).
      - 'monthly-current': Always ref_date's current month.
      - 'monthly-previous': Always previous calendar month.
      - 'both': Weekly for ref_date + current month (plus previous month if day <= 3).
      - 'auto': Smart scheduler mode:
          * On the 1st of a month: generates previous completed month (+ latest week if Sunday).
          * Otherwise: generates the week containing ref_date + refreshes current month-to-date.
      - 'backfill_all': Every ISO week and every calendar month that contains at least one logged entry.
    """
    normalized = mode.strip().lower()

    if normalized == "weekly":
        return [week_period_for_date(ref_date)]

    if normalized == "monthly":
        if ref_date.day == 1:
            return [previous_month_period(ref_date)]
        return [month_period_for_date(ref_date)]

    if normalized == "monthly-current":
        return [month_period_for_date(ref_date)]

    if normalized == "monthly-previous":
        return [previous_month_period(ref_date)]

    if normalized == "both":
        specs = [week_period_for_date(ref_date), month_period_for_date(ref_date)]
        if ref_date.day <= 3:
            specs.append(previous_month_period(ref_date))
        return _dedupe_specs(specs)

    if normalized == "auto":
        specs: List[PeriodSpec] = []
        if ref_date.day == 1:
            specs.append(previous_month_period(ref_date))
            # Also include the week ending yesterday if it has logs or today is Sunday/Monday
            specs.append(week_period_for_date(ref_date - datetime.timedelta(days=1)))
        else:
            specs.append(week_period_for_date(ref_date))
            specs.append(month_period_for_date(ref_date))
        return _dedupe_specs(specs)

    if normalized == "backfill_all":
        dates = sorted(set(logged_dates))
        if not dates:
            return [week_period_for_date(ref_date), month_period_for_date(ref_date)]
        seen_keys: Set[Tuple[str, str]] = set()
        specs = []
        for d in dates:
            w = week_period_for_date(d)
            if (w.period_type, w.period_id) not in seen_keys:
                seen_keys.add((w.period_type, w.period_id))
                specs.append(w)
            m = month_period_for_date(d)
            if (m.period_type, m.period_id) not in seen_keys:
                seen_keys.add((m.period_type, m.period_id))
                specs.append(m)
        specs.sort(key=lambda s: (s.start_date, 0 if s.period_type == "weekly" else 1))
        return specs

    raise ValueError(
        f"Unsupported report mode '{mode}'. Expected one of: "
        "auto, weekly, monthly, monthly-current, monthly-previous, both, backfill_all."
    )


def _dedupe_specs(specs: List[PeriodSpec]) -> List[PeriodSpec]:
    seen: Set[str] = set()
    result: List[PeriodSpec] = []
    for s in specs:
        if s.period_id not in seen:
            seen.add(s.period_id)
            result.append(s)
    return result
