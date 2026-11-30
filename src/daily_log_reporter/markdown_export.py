"""Markdown report renderer for committing human-readable agent reports into Daily-Log."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Dict, List

from daily_log_reporter.schemas import PeriodReport, ReportsBundle


def report_filename(report: PeriodReport) -> str:
    """Return a stable, sortable filename such as '2026-W47-weekly-report.md' or '2026-11-monthly-report.md'."""
    return f"{report.period_id}-{report.period_type}-report.md"


def render_period_markdown(report: PeriodReport) -> str:
    """Render a full, VS Code-friendly Markdown intelligence report for a single period."""
    m = report.metrics
    syn = report.executive_synthesis
    hs = syn.health_score
    ws_summary = report.work_summary

    lines: List[str] = [
        f"# {report.label} — Agent Intelligence Report",
        "",
        f"> **{syn.headline}**",
        "",
        f"**Period:** `{report.period_id}` ({report.start_date} to {report.end_date}) · "
        f"**Health Score:** `{hs.overall}/100` · "
        f"**Model:** `{report.model_used}` · "
        f"**Generated:** `{report.generated_at[:19]}Z`",
        "",
        "## Executive Summary",
        "",
        ws_summary.executive_summary,
        "",
        "### Period Metrics & Health Scorecard",
        "",
        "| Metric | Value | Dimension | Score |",
        "| :--- | :--- | :--- | :--- |",
        f"| Logged Days | `{m.logged_days}/{m.calendar_days}` | Execution | `{hs.execution}/100` |",
        f"| Completed Tasks | `{m.completed_tasks_count}` (`{m.completion_rate_pct}%`) | Focus | `{hs.focus}/100` |",
        f"| Still Open (Aging 3+d) | `{m.open_tasks_count}` (`{m.stale_tasks_count}` stale) | Pipeline Hygiene | `{hs.pipeline_hygiene}/100` |",
        f"| Scratchpad Notes | `{m.scratchpad_entries_count}` | Follow-Through | `{hs.follow_through}/100` |",
        "",
        f"*{hs.rationale}*",
        "",
    ]

    # Top accomplishments
    if ws_summary.top_accomplishments:
        lines.append("## Top Accomplishments")
        lines.append("")
        for item in ws_summary.top_accomplishments:
            lines.append(f"- {item}")
        lines.append("")

    # Completed Tasks grouped by workstream
    lines.append("## Completed Tasks")
    lines.append("")
    if report.completed_tasks:
        by_ws: Dict[str, List] = defaultdict(list)
        for t in report.completed_tasks:
            by_ws[t.workstream].append(t)
        for ws in sorted(by_ws.keys()):
            lines.append(f"### {ws}")
            for t in by_ws[ws]:
                ttc = f" · {t.days_to_complete}d" if t.days_to_complete else ""
                lines.append(f"- [x] {t.description} *({t.completed_date}{ttc})*")
            lines.append("")
    else:
        lines.append("- _No completed tasks logged in this window._")
        lines.append("")

    # Still Open Tasks
    lines.append(f"## Still Open (as of {report.end_date})")
    lines.append("")
    if report.open_tasks:
        open_by_ws: Dict[str, List] = defaultdict(list)
        for t in report.open_tasks:
            open_by_ws[t.workstream].append(t)
        for ws in sorted(open_by_ws.keys()):
            lines.append(f"### {ws}")
            for t in open_by_ws[ws]:
                age = f" *(day {t.rollover_days})*" if t.rollover_days >= 3 else ""
                lines.append(f"- [ ] **{ws}:** {t.description}{age}")
            lines.append("")
    else:
        lines.append("- _All tracked tasks completed._")
        lines.append("")

    # Workstream Momentum & Unlogged Scratchpad Wins
    if ws_summary.workstream_highlights:
        lines.append("## Workstream Momentum & Unlogged Wins")
        lines.append("")
        for h in ws_summary.workstream_highlights:
            lines.append(f"### {h.workstream} (`{h.status_signal}`)")
            lines.append(h.summary)
            if h.unlogged_wins:
                lines.append("")
                lines.append("**Unlogged Scratchpad Wins:**")
                for w in h.unlogged_wins:
                    lines.append(f"- {w}")
            if h.carryover_risks:
                lines.append("")
                lines.append("**Carryover Risks:**")
                for r in h.carryover_risks:
                    lines.append(f"- {r}")
            lines.append("")

    # Pipeline Drift
    if ws_summary.pipeline_drift:
        lines.append("## Active Projects Pipeline Drift")
        lines.append("")
        for d in ws_summary.pipeline_drift:
            lines.append(f"- **{d.workstream}:** {d.issue} *Suggested update:* {d.suggested_update}")
        lines.append("")

    # Repeated Tasks & Improvement Insights
    lines.append("## Repeated Tasks & Improvement Insights")
    lines.append("")
    if report.pattern_insights.repeated_tasks:
        for r in report.pattern_insights.repeated_tasks:
            ev = ", ".join(r.evidence_dates) if r.evidence_dates else "n/a"
            lines.append(
                f"### {r.title} (`{r.workstream}` · `{r.improvement_type}` · `{r.impact}` impact)"
            )
            lines.append(f"- **Pattern:** {r.frequency_observation} *(Evidence: {ev})*")
            lines.append(f"- **Root Cause:** {r.root_cause}")
            lines.append(f"- **Recommendation:** {r.recommendation}")
            lines.append("")
    else:
        lines.append("- _No recurring friction patterns flagged in this window._")
        lines.append("")

    if report.pattern_insights.workflow_observations:
        lines.append("### Workflow & Focus Observations")
        lines.append("")
        for obs in report.pattern_insights.workflow_observations:
            lines.append(f"- **{obs.theme}:** {obs.observation} *Next experiment:* {obs.suggestion}")
        lines.append("")

    # Missed Opportunities
    lines.append("## Missed Opportunities & Dropped Threads")
    lines.append("")
    lines.append(f"*{report.missed_opportunities.follow_through_note}*")
    lines.append("")
    if report.missed_opportunities.opportunities:
        for opp in report.missed_opportunities.opportunities:
            lines.append(
                f"### [{opp.severity.upper()}] {opp.title} (`{opp.workstream}` · `{opp.category}` · {opp.evidence_date})"
            )
            lines.append(f"> {opp.evidence_quote}")
            lines.append("")
            lines.append(f"- **Why it matters:** {opp.why_it_matters}")
            lines.append(f"- **Suggested Daily-Log Task:**")
            lines.append(f"  - [ ] **{opp.workstream}:** {opp.recommended_action}")
            lines.append("")
    else:
        lines.append("- _No missed opportunities detected in this period._")
        lines.append("")

    # Next Actions & 1-on-1 Prep
    lines.append("## Prioritized Next Actions")
    lines.append("")
    if syn.priority_actions:
        for act in syn.priority_actions:
            lines.append(f"- [ ] **{act.workstream}:** [{act.priority}] {act.action} — *{act.rationale}*")
    else:
        lines.append("- _No follow-up actions queued._")
    lines.append("")

    lines.append("## 1-on-1 & Standup Talking Points")
    lines.append("")
    if syn.standup_talking_points:
        for pt in syn.standup_talking_points:
            lines.append(f"- {pt}")
    else:
        lines.append("- _None generated._")
    lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def render_index_markdown(
    bundle: ReportsBundle,
    archive_note: str | None = None,
) -> str:
    """Render a summary index README.md linking all generated weekly & monthly reports."""
    weekly = [i for i in bundle.index if i.period_type == "weekly"]
    monthly = [i for i in bundle.index if i.period_type == "monthly"]

    note = archive_note or (
        "Interactive dashboard data is stored encrypted in [`data/reports.enc.json`](./data/reports.enc.json) "
        "and published to GitHub Pages (AES-256-GCM locked)."
    )

    lines: List[str] = [
        "# Daily-Log Agent Reports",
        "",
        f"*Last updated: `{bundle.generated_at[:19]}Z` · Generated by `Daily-Log-Reporter` (Google ADK)*",
        "",
        f"> {note}",
        "",
    ]

    def _table(title: str, entries: list) -> None:
        lines.append(f"## {title}")
        lines.append("")
        if not entries:
            lines.append("_No reports generated yet._")
            lines.append("")
            return
        lines.append("| Period | Window | Health | Completed | Open (Stale) | Opportunities | Headline |")
        lines.append("| :--- | :--- | :---: | :---: | :---: | :---: | :--- |")
        for item in entries:
            fname = f"{item.period_id}-{item.period_type}-report.md"
            lines.append(
                f"| [{item.label}](./{fname}) | `{item.start_date}` → `{item.end_date}` | "
                f"`{item.health_score}/100` | {item.completed_tasks_count} | "
                f"{item.open_tasks_count} ({item.stale_tasks_count}) | {item.opportunities_count} | "
                f"{item.headline} |"
            )
        lines.append("")

    _table("Monthly Reports", monthly)
    _table("Weekly Reports", weekly)
    return "\n".join(lines).rstrip() + "\n"


def export_markdown_reports(
    bundle: ReportsBundle,
    markdown_dir: Path,
    archive_note: str | None = None,
) -> List[Path]:
    """Write individual Markdown reports and a README.md index into `markdown_dir`."""
    markdown_dir.mkdir(parents=True, exist_ok=True)
    written: List[Path] = []

    for report in bundle.reports.values():
        out_path = markdown_dir / report_filename(report)
        out_path.write_text(render_period_markdown(report), encoding="utf-8")
        written.append(out_path)

    index_path = markdown_dir / "README.md"
    index_path.write_text(render_index_markdown(bundle, archive_note=archive_note), encoding="utf-8")
    written.append(index_path)
    return written
