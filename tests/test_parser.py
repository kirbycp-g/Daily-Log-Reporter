"""Unit tests for Daily-Log Markdown parser and deterministic metrics."""

from __future__ import annotations

import datetime

from daily_log_reporter.parser import (
    format_historical_context,
    format_period_dossier,
    parse_hour_24,
    parse_log_files_map,
    slice_period,
)
from daily_log_reporter.periods import month_period_for_date, week_period_for_date


SAMPLE_LOG = """# 🎯 Daily Focus & Monthly Log — 2026-11

## ⚡ Active Projects Pipeline

*Status Legend: `🟢 On Track` · `🏗️ In Progress` · `🟡 Blocked / Delayed`*

| Workstream | Current Focus | Next Step / Blocker | Status | Last Updated |
| :--- | :--- | :--- | :--- | :--- |
| **Platform** | API Gateway modernization | Finalize rate-limit RFC | 🏗️ In Progress | 2026-11-18 |
| **Governance** | Monthly Business Reviews (MBR) | Publish cadence reference | 🟢 On Track | 2026-11-10 |
| **Tech-Skills** | ADK agent automation | Finish multi-agent reporter | 🟢 On Track | 2026-11-22 |

---

## 📅 Daily Logs

### 🗓️ 2026-11-22 — Sunday

**Today's Focus:**
Automate weekly reporting workflow
> *Carryover from 2026-11-19: Confirm security sign-off*

**Goals & Project Tasks:**

- [X] **Tech-Skills:** Build automated log parser script
  - [x] Add rollover age tracking
- [ ] **Platform:** Finalize rate-limit RFC *(day 4)*
- [ ] **Governance:** Publish meeting cadence reference

**Progress & Scratchpad:**

- *09:30* — Refactored parser and tested edge cases:
  - Handled archive logs cleanly
  - Verified 12-hour and 24-hour timestamps
- *14:15* - Reviewed API dashboard with Alex; need Sarah's approval before rollout

**Blockers & Carryover to Tomorrow:**

-

### 🗓️ 2026-11-19 — Thursday

**Today's Focus:** 1-1 meetings and MBR wrap-up

**Goals & Project Tasks:**

- [X] **Governance:** Deliver MBR Final Draft
- [ ] **Platform:** Finalize rate-limit RFC
- [ ] **Governance:** Publish meeting cadence reference

**Progress & Scratchpad:**

- *10:15 AM* — Team Standup
- *4:30 PM* - Inbox triage (got down to 40 messages) and drafted partner collaboration notes

**Blockers & Carryover to Tomorrow:**

- Confirm security sign-off
- Explore building an agent to pull weekly metrics automatically?

### 🗓️ 2026-11-16 — Monday

**Today's Focus:**
Start MBR final edits

**Goals & Project Tasks:**

- [ ] **Governance:** Deliver MBR Final Draft
- [ ] **Platform:** Finalize rate-limit RFC

**Progress & Scratchpad:**

- *09:00* — Drafted MBR slides and reviewed checklist

**Blockers & Carryover to Tomorrow:**

-

---

## 📈 Long-Term Backlog & Ideas

- Build quarterly executive rollup view
"""


def test_parse_hour_24_formats():
    assert parse_hour_24("09:00") == 9
    assert parse_hour_24("15:30") == 15
    assert parse_hour_24("10:15 AM") == 10
    assert parse_hour_24("4:30 PM") == 16
    assert parse_hour_24("12:00 AM") == 0
    assert parse_hour_24("12:30 PM") == 12
    assert parse_hour_24("not a time") is None


def test_parse_log_files_map_and_lifecycle():
    parsed = parse_log_files_map(
        {"2026-11-log.md": SAMPLE_LOG},
        ref_date=datetime.date(2026, 11, 22),
    )

    assert len(parsed.entries) == 3
    assert [e.date for e in parsed.entries] == ["2026-11-22", "2026-11-19", "2026-11-16"]
    assert len(parsed.pipeline) == 3
    assert parsed.pipeline[0].workstream == "Platform"
    assert parsed.pipeline[0].days_since_update == 4
    assert parsed.backlog == ["Build quarterly executive rollup view"]

    # Check inline focus vs multi-line focus + carryover extraction
    e_sun = parsed.entries[0]
    assert e_sun.focus == "Automate weekly reporting workflow"
    assert e_sun.carryover_notes == ["*Carryover from 2026-11-19: Confirm security sign-off*"]
    assert e_sun.blockers == []

    e_thu = parsed.entries[1]
    assert e_thu.focus == "1-1 meetings and MBR wrap-up"
    assert len(e_thu.blockers) == 2

    # Check rollover age & days_to_complete
    rfc_sun = next(t for t in e_sun.tasks if "rate-limit" in t.description)
    assert rfc_sun.completed is False
    assert rfc_sun.rollover_days == 4  # max(computed=3, explicit=4)
    assert rfc_sun.first_seen_date == "2026-11-16"

    mbr_thu = next(t for t in e_thu.tasks if "MBR Final Draft" in t.description)
    assert mbr_thu.completed is True
    assert mbr_thu.days_to_complete == 2  # open on Nov 16, completed on Nov 19

    # Check subtasks & multiline scratchpad preservation
    parser_task = next(t for t in e_sun.tasks if "log parser" in t.description)
    assert parser_task.subtasks == ["[x] Add rollover age tracking"]
    assert "Handl" in e_sun.scratchpad[0].text
    assert e_sun.scratchpad[0].hour_24 == 9


def test_slice_period_metrics_and_dossier():
    parsed = parse_log_files_map(
        {"2026-11-log.md": SAMPLE_LOG},
        ref_date=datetime.date(2026, 11, 22),
    )
    week_spec = week_period_for_date(datetime.date(2026, 11, 22))
    p_slice = slice_period(parsed, week_spec)

    assert p_slice.metrics.logged_days == 3
    assert p_slice.metrics.completed_tasks_count == 2
    assert p_slice.metrics.open_tasks_count == 2
    assert p_slice.metrics.stale_tasks_count == 1
    assert p_slice.metrics.completion_rate_pct == 50.0
    assert p_slice.metrics.scratchpad_entries_count == 5
    assert p_slice.metrics.blockers_count == 2
    assert "09:00" in p_slice.metrics.hourly_activity
    assert "16:00" in p_slice.metrics.hourly_activity

    dossier = format_period_dossier(p_slice)
    assert "2026-W47" in dossier
    assert "Finalize rate-limit RFC" in dossier
    assert "Build quarterly executive rollup view" in dossier

    hist = format_historical_context(p_slice)
    assert "No earlier historical log entries" in hist

    month_spec = month_period_for_date(datetime.date(2026, 11, 22))
    m_slice = slice_period(parsed, month_spec)
    assert m_slice.metrics.logged_days == 3
