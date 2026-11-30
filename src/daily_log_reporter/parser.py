"""Deterministic Markdown parser and metrics calculator for Daily-Log repositories."""

from __future__ import annotations

import base64
import datetime
import json
import os
import re
import subprocess
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

import httpx

from daily_log_reporter.periods import PeriodSpec
from daily_log_reporter.schemas import (
    DailyEntryRecord,
    PeriodMetrics,
    PipelineItem,
    ProjectNoteSummary,
    ScratchpadEntry,
    TaskItem,
    WorkstreamStats,
)

# File & heading patterns aligned with kirbycp-g/Daily-Log conventions
MONTHLY_FILE_RE = re.compile(r"^(\d{4})-(\d{2})-log\.md$")
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
DAILY_HEADING_RE = re.compile(
    r"^###\s+(?:[^\d\n]*?)(\d{4}-\d{2}-\d{2})(?:\s*[—–-]\s*([A-Za-z]+))?\s*$",
    re.MULTILINE,
)
SECTION_H2_RE = re.compile(r"^##\s+(.+?)\s*$", re.MULTILINE)

# Inside a daily entry, subsections begin with bold headings
SUBSECTION_HEADER_RE = re.compile(
    r"^\*\*(Today's Focus|Goals & Project Tasks|Progress & Scratchpad|Blockers & Carryover(?: to Tomorrow)?):?\*\*:?[ \t]*(.*)$",
    re.MULTILINE | re.IGNORECASE,
)

TASK_LINE_RE = re.compile(r"^([ \t]*)[-*]\s+\[([ xX])\]\s*(.*)$")
SUB_BULLET_RE = re.compile(r"^([ \t]+)[-*]\s+(.*)$")
CATEGORY_RE = re.compile(r"^\*\*([^*\n:]+?)(?::)?\*\*:?\s*(.*)$")
AGE_TAG_RE = re.compile(r"\s*\*\(day\s+(\d+)\)\*\s*$", re.IGNORECASE)

# Timestamped scratchpad line: - *09:00* — ..., - *10:15 AM* - ..., or plain bullet
SCRATCHPAD_BULLET_RE = re.compile(
    r"^[-*]\s+(?:\*([^*]+?)\*\s*(?:[—–-]\s*)?)?(.*)$"
)
TIME_PARSE_RE = re.compile(r"^(\d{1,2})(?::(\d{2}))?\s*(AM|PM)?$", re.IGNORECASE)
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass
class ParsedDailyLogRepo:
    entries: List[DailyEntryRecord] = field(default_factory=list)
    pipeline: List[PipelineItem] = field(default_factory=list)
    backlog: List[str] = field(default_factory=list)
    projects: List[ProjectNoteSummary] = field(default_factory=list)
    source_files: List[str] = field(default_factory=list)


def mask_html_comments(text: str) -> str:
    """Replace HTML comments with same-length spaces to preserve offsets."""
    return HTML_COMMENT_RE.sub(lambda m: " " * len(m.group(0)), text)


def strip_age_tag(text: str) -> Tuple[str, Optional[int]]:
    match = AGE_TAG_RE.search(text.strip())
    if match:
        age = int(match.group(1))
        cleaned = AGE_TAG_RE.sub("", text.strip()).strip()
        return cleaned, age
    return text.strip(), None


def normalize_task_key(workstream: str, description: str) -> str:
    """Canonical lowercase key for tracking a task across rollover days."""
    base = f"{workstream}:{description}".lower()
    base = re.sub(r"[^a-z0-9]+", " ", base).strip()
    return base


def parse_category(task_text: str) -> Tuple[str, str, Optional[int]]:
    """Extract (workstream, cleaned_description, explicit_age_days)."""
    without_age, explicit_age = strip_age_tag(task_text)
    match = CATEGORY_RE.match(without_age)
    if match:
        tag = match.group(1).strip()
        link_match = re.match(r"^\[([^\]]+)\]\([^)]+\)$", tag)
        if link_match:
            tag = link_match.group(1).strip()
        desc = match.group(2).strip()
        return tag or "Other", desc or without_age, explicit_age
    return "Other", without_age, explicit_age


def parse_hour_24(timestamp_str: Optional[str]) -> Optional[int]:
    """Convert '09:00', '10:15 AM', '4:30 PM', '15:30' into 24-hour integer (0-23)."""
    if not timestamp_str:
        return None
    m = TIME_PARSE_RE.match(timestamp_str.strip())
    if not m:
        return None
    hour = int(m.group(1))
    ampm = (m.group(3) or "").upper()
    if ampm == "PM" and hour < 12:
        hour += 12
    elif ampm == "AM" and hour == 12:
        hour = 0
    if 0 <= hour <= 23:
        return hour
    return None


def _extract_h2_section(text: str, keyword: str) -> str:
    """Extract the body of the first H2 section whose heading contains `keyword`."""
    masked = mask_html_comments(text)
    matches = list(SECTION_H2_RE.finditer(masked))
    for idx, m in enumerate(matches):
        if keyword.lower() in m.group(1).lower():
            start = m.end()
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            return text[start:end].strip()
    return ""


def parse_pipeline_table(markdown_text: str, ref_date: Optional[datetime.date] = None) -> List[PipelineItem]:
    """Parse the '## Active Projects Pipeline' Markdown table."""
    section = _extract_h2_section(markdown_text, "Active Projects Pipeline")
    if not section:
        return []

    items: List[PipelineItem] = []
    for raw_line in section.splitlines():
        line = raw_line.strip()
        if not line.startswith("|") or not line.endswith("|"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        if len(cells) < 4:
            continue
        # Skip header and separator rows
        if cells[0].lower().replace("*", "") == "workstream":
            continue
        if all(set(c.replace(":", "").replace("-", "").strip()) == set() for c in cells):
            continue

        workstream = re.sub(r"^\*\*|\*\*$", "", cells[0]).strip()
        if not workstream:
            continue
        current_focus = cells[1]
        next_step = cells[2]
        status = cells[3]
        last_updated = cells[4] if len(cells) >= 5 else ""

        days_since: Optional[int] = None
        if ref_date and ISO_DATE_RE.match(last_updated):
            try:
                updated_dt = datetime.date.fromisoformat(last_updated)
                days_since = (ref_date - updated_dt).days
            except ValueError:
                pass

        items.append(
            PipelineItem(
                workstream=workstream,
                current_focus=current_focus,
                next_step=next_step,
                status=status,
                last_updated=last_updated,
                days_since_update=days_since,
            )
        )
    return items


def parse_backlog(markdown_text: str) -> List[str]:
    """Parse non-empty items from '## Long-Term Backlog & Ideas'."""
    section = _extract_h2_section(markdown_text, "Long-Term Backlog")
    if not section:
        return []
    cleaned = mask_html_comments(section)
    items: List[str] = []
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line or line in ("-", "*", "---"):
            continue
        line = re.sub(r"^[-*]\s+(?:\[[ xX]\]\s*)?", "", line).strip()
        if line:
            items.append(line)
    return items


def _parse_daily_body(
    date_str: str,
    weekday: str,
    body: str,
    source_file: str,
) -> DailyEntryRecord:
    """Parse all subsections inside a single ### YYYY-MM-DD entry."""
    # Remove HTML comments while keeping line structure
    clean_body = HTML_COMMENT_RE.sub("", body)

    # Stop at horizontal rule or next H2 if present
    stop_match = re.search(r"^(?:##\s+|---\s*$)", clean_body, re.MULTILINE)
    if stop_match:
        clean_body = clean_body[: stop_match.start()]

    matches = list(SUBSECTION_HEADER_RE.finditer(clean_body))
    sections: Dict[str, str] = {}
    for idx, m in enumerate(matches):
        name = m.group(1).lower()
        inline_rest = m.group(2).strip()
        start = m.end()
        end = matches[idx + 1].start() if idx + 1 < len(matches) else len(clean_body)
        chunk = clean_body[start:end].strip()
        combined = f"{inline_rest}\n{chunk}".strip() if inline_rest else chunk
        if "focus" in name:
            sections["focus"] = combined
        elif "goals" in name:
            sections["goals"] = combined
        elif "progress" in name or "scratchpad" in name:
            sections["scratchpad"] = combined
        elif "blocker" in name or "carryover" in name:
            sections["blockers"] = combined

    # 1. Focus & carryover notes
    focus_lines: List[str] = []
    carryover_notes: List[str] = []
    for raw_line in sections.get("focus", "").splitlines():
        s = raw_line.strip()
        if not s:
            continue
        if s.startswith(">"):
            note = s.lstrip(">").strip()
            if note:
                carryover_notes.append(note)
        else:
            focus_lines.append(s)
    focus = " ".join(focus_lines).strip()

    # 2. Goals & Project Tasks
    tasks: List[TaskItem] = []
    for raw_line in sections.get("goals", "").splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        t_match = TASK_LINE_RE.match(line)
        if t_match:
            indent, state_char, raw_text = t_match.group(1), t_match.group(2), t_match.group(3).strip()
            if not raw_text:
                continue
            if indent and tasks:
                sub_prefix = "[x] " if state_char in ("x", "X") else "[ ] "
                tasks[-1].subtasks.append(f"{sub_prefix}{raw_text}")
            else:
                ws, desc, exp_age = parse_category(raw_text)
                tasks.append(
                    TaskItem(
                        workstream=ws,
                        description=desc,
                        completed=state_char in ("x", "X"),
                        explicit_age_days=exp_age,
                        completed_date=date_str if state_char in ("x", "X") else None,
                        normalized_key=normalize_task_key(ws, desc),
                    )
                )
        elif tasks:
            sub_match = SUB_BULLET_RE.match(line)
            if sub_match and sub_match.group(2).strip():
                tasks[-1].subtasks.append(sub_match.group(2).strip())

    # 3. Progress & Scratchpad
    scratchpad: List[ScratchpadEntry] = []
    for raw_line in sections.get("scratchpad", "").splitlines():
        if not raw_line.strip():
            continue
        # Top-level bullet starts at column 0
        if not raw_line.startswith((" ", "\t")) and raw_line.lstrip().startswith(("-", "*")):
            m = SCRATCHPAD_BULLET_RE.match(raw_line.strip())
            if m:
                ts_raw = m.group(1).strip() if m.group(1) else None
                txt = m.group(2).strip()
                # Ignore empty placeholder bullets like "-" or "- *09:00* —"
                if txt or ts_raw:
                    # Only keep timestamp if it looks like a time or short marker
                    hour_24 = parse_hour_24(ts_raw)
                    if ts_raw and hour_24 is None and not re.search(r"\d", ts_raw):
                        # Italicized text that isn't a timestamp (e.g. *note*)
                        txt = f"*{ts_raw}* {txt}".strip()
                        ts_raw = None
                    if txt:
                        scratchpad.append(
                            ScratchpadEntry(
                                timestamp=ts_raw,
                                hour_24=hour_24,
                                text=txt,
                            )
                        )
        elif scratchpad:
            # Indented detail or continuation line belongs to previous scratchpad entry
            detail = raw_line.strip()
            if detail:
                scratchpad[-1].text = f"{scratchpad[-1].text}\n  {detail}"
        else:
            # Plain unbulleted paragraph line
            scratchpad.append(ScratchpadEntry(text=raw_line.strip()))

    # 4. Blockers & Carryover
    blockers: List[str] = []
    for raw_line in sections.get("blockers", "").splitlines():
        s = raw_line.strip()
        if not s or s in ("-", "*", "•"):
            continue
        cleaned = re.sub(r"^[-*•]\s+", "", s).strip()
        if cleaned and cleaned not in ("-", "—", "None", "N/A"):
            blockers.append(cleaned)

    return DailyEntryRecord(
        date=date_str,
        weekday=weekday,
        focus=focus,
        carryover_notes=carryover_notes,
        tasks=tasks,
        scratchpad=scratchpad,
        blockers=blockers,
        source_file=source_file,
    )


def parse_monthly_log_entries(markdown_text: str, source_file: str = "") -> List[DailyEntryRecord]:
    """Parse all daily entries from a single YYYY-MM-log.md file."""
    masked = mask_html_comments(markdown_text)
    matches = list(DAILY_HEADING_RE.finditer(masked))
    entries: List[DailyEntryRecord] = []
    for idx, m in enumerate(matches):
        date_str = m.group(1)
        try:
            dt = datetime.date.fromisoformat(date_str)
        except ValueError:
            continue
        weekday = m.group(2) or dt.strftime("%A")
        body_start = m.end()
        body_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(markdown_text)
        body = markdown_text[body_start:body_end]
        entries.append(_parse_daily_body(date_str, weekday, body, source_file))
    return entries


def parse_project_note(filename: str, markdown_text: str) -> ProjectNoteSummary:
    """Extract lightweight metadata from a projects/*.md file."""
    title_match = re.search(r"^#\s+(.+)$", markdown_text, re.MULTILINE)
    title = title_match.group(1).strip() if title_match else Path(filename).stem
    status_match = re.search(r"\*\*Status:\*\*\s*(.+)", markdown_text)
    updated_match = re.search(r"\*\*Last Updated:\*\*\s*(\d{4}-\d{2}-\d{2})", markdown_text)
    excerpt_lines = [
        ln.strip()
        for ln in markdown_text.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ][:12]
    return ProjectNoteSummary(
        filename=filename,
        title=title,
        status=status_match.group(1).strip() if status_match else "",
        last_updated=updated_match.group(1).strip() if updated_match else "",
        excerpt="\n".join(excerpt_lines),
    )


def _enrich_task_lifecycle(entries: List[DailyEntryRecord]) -> None:
    """Chronologically enrich tasks with first_seen_date, rollover_days, and days_to_complete."""
    chrono = sorted(entries, key=lambda e: e.date)
    # Track active open streak per normalized_key: (first_seen_date, consecutive_entries_open)
    active_streaks: Dict[str, Tuple[str, int]] = {}

    for entry in chrono:
        seen_open_today: Set[str] = set()
        for task in entry.tasks:
            key = task.normalized_key
            if not task.completed:
                if key in active_streaks:
                    first_date, count = active_streaks[key]
                    new_count = count + 1
                else:
                    first_date, new_count = entry.date, 1
                active_streaks[key] = (first_date, new_count)
                seen_open_today.add(key)
                task.first_seen_date = first_date
                task.rollover_days = max(new_count, task.explicit_age_days or 1)
            else:
                if key in active_streaks:
                    first_date, prev_open_count = active_streaks.pop(key)
                    task.first_seen_date = first_date
                    task.days_to_complete = prev_open_count + 1
                    task.rollover_days = prev_open_count + 1
                else:
                    task.first_seen_date = entry.date
                    task.days_to_complete = 1
                    task.rollover_days = 1
                task.completed_date = entry.date

        # Drop streaks for tasks removed without completing (not present open today)
        for stale_key in list(active_streaks.keys()):
            if stale_key not in seen_open_today:
                active_streaks.pop(stale_key, None)


def parse_log_files_map(
    files: Dict[str, str],
    ref_date: Optional[datetime.date] = None,
) -> ParsedDailyLogRepo:
    """Parse an in-memory map of `{relative_path: markdown_content}`."""
    monthly_files: List[Tuple[Tuple[int, int], str, str]] = []
    project_files: List[Tuple[str, str]] = []

    for rel_path, content in files.items():
        norm = rel_path.replace("\\", "/").lstrip("./")
        name = Path(norm).name
        m = MONTHLY_FILE_RE.match(name)
        if m and (norm == name or norm.startswith("archive/")):
            ym = (int(m.group(1)), int(m.group(2)))
            monthly_files.append((ym, norm, content))
        elif norm.startswith("projects/") and norm.endswith(".md"):
            project_files.append((norm, content))

    monthly_files.sort(key=lambda item: item[0], reverse=True)

    all_entries_by_date: Dict[str, DailyEntryRecord] = {}
    pipeline: List[PipelineItem] = []
    backlog: List[str] = []
    source_files: List[str] = []

    for idx, (_, rel_path, content) in enumerate(monthly_files):
        source_files.append(rel_path)
        for entry in parse_monthly_log_entries(content, source_file=rel_path):
            # Prefer root file over archive if duplicate date exists
            if entry.date not in all_entries_by_date:
                all_entries_by_date[entry.date] = entry
        # Use the newest monthly log as source of truth for Active Projects Pipeline & Backlog
        if idx == 0:
            pipeline = parse_pipeline_table(content, ref_date=ref_date)
            backlog = parse_backlog(content)

    entries = sorted(all_entries_by_date.values(), key=lambda e: e.date, reverse=True)
    _enrich_task_lifecycle(entries)

    projects = [parse_project_note(rel, text) for rel, text in sorted(project_files)]

    return ParsedDailyLogRepo(
        entries=entries,
        pipeline=pipeline,
        backlog=backlog,
        projects=projects,
        source_files=source_files,
    )


def load_daily_log_from_dir(
    repo_dir: Path,
    ref_date: Optional[datetime.date] = None,
) -> ParsedDailyLogRepo:
    """Load and parse all monthly logs and project notes from a local Daily-Log checkout."""
    repo_root = repo_dir.resolve()
    if not repo_root.is_dir():
        raise FileNotFoundError(f"Daily-Log directory not found: {repo_root}")

    files: Dict[str, str] = {}
    for search_dir, prefix in ((repo_root, ""), (repo_root / "archive", "archive/")):
        if not search_dir.is_dir():
            continue
        for path in sorted(search_dir.iterdir()):
            if path.is_file() and MONTHLY_FILE_RE.match(path.name):
                files[f"{prefix}{path.name}"] = path.read_text(encoding="utf-8")

    projects_dir = repo_root / "projects"
    if projects_dir.is_dir():
        for path in sorted(projects_dir.glob("*.md")):
            files[f"projects/{path.name}"] = path.read_text(encoding="utf-8")

    return parse_log_files_map(files, ref_date=ref_date)


def _resolve_github_token(explicit_token: Optional[str] = None) -> str:
    for candidate in (
        explicit_token,
        os.environ.get("DAILY_LOG_PAT"),
        os.environ.get("GITHUB_TOKEN"),
    ):
        if candidate:
            return candidate
    # Local convenience fallback via authenticated `gh` CLI
    try:
        res = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        )
        token = res.stdout.strip()
        if token:
            return token
    except Exception:
        pass
    raise RuntimeError(
        "No GitHub token found to fetch private Daily-Log repo. "
        "Set DAILY_LOG_PAT / GITHUB_TOKEN, pass --log-repo, or authenticate via `gh auth login`."
    )


def load_daily_log_from_github(
    repo_slug: str,
    branch: str = "main",
    token: Optional[str] = None,
    ref_date: Optional[datetime.date] = None,
) -> ParsedDailyLogRepo:
    """Fetch Daily-Log Markdown files directly from GitHub REST API (read-only)."""
    auth_token = _resolve_github_token(token)
    headers = {
        "Authorization": f"Bearer {auth_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    base_url = f"https://api.github.com/repos/{repo_slug}"
    files: Dict[str, str] = {}

    with httpx.Client(headers=headers, timeout=30.0) as client:
        tree_resp = client.get(f"{base_url}/git/trees/{branch}", params={"recursive": "1"})
        tree_resp.raise_for_status()
        tree_data = tree_resp.json()

        target_paths: List[str] = []
        for item in tree_data.get("tree", []):
            if item.get("type") != "blob":
                continue
            path = item.get("path", "")
            name = Path(path).name
            if (MONTHLY_FILE_RE.match(name) and (path == name or path.startswith("archive/"))) or (
                path.startswith("projects/") and path.endswith(".md")
            ):
                target_paths.append(path)

        for path in target_paths:
            resp = client.get(f"{base_url}/contents/{path}", params={"ref": branch})
            resp.raise_for_status()
            payload = resp.json()
            encoded = payload.get("content", "")
            files[path] = base64.b64decode(encoded).decode("utf-8")

    return parse_log_files_map(files, ref_date=ref_date)


@dataclass
class PeriodSlice:
    spec: PeriodSpec
    entries: List[DailyEntryRecord]
    historical_entries: List[DailyEntryRecord]
    completed_tasks: List[TaskItem]
    open_tasks: List[TaskItem]
    metrics: PeriodMetrics
    pipeline: List[PipelineItem]
    backlog: List[str]
    projects: List[ProjectNoteSummary]


def slice_period(repo: ParsedDailyLogRepo, spec: PeriodSpec, history_days: int = 45) -> PeriodSlice:
    """Extract period entries, deterministic completed/open tasks, metrics, and historical context."""
    start_iso = spec.start_date.isoformat()
    end_iso = spec.end_date.isoformat()
    hist_start_iso = (spec.start_date - datetime.timedelta(days=history_days)).isoformat()

    period_entries = [
        e for e in repo.entries if start_iso <= e.date <= end_iso
    ]
    period_entries.sort(key=lambda e: e.date, reverse=True)

    historical_entries = [
        e for e in repo.entries if hist_start_iso <= e.date < start_iso
    ]
    historical_entries.sort(key=lambda e: e.date, reverse=True)

    # Deduplicated completed tasks across the period (chronological order)
    completed_tasks: List[TaskItem] = []
    seen_completed: Set[str] = set()
    for entry in sorted(period_entries, key=lambda e: e.date):
        for task in entry.tasks:
            if task.completed and task.normalized_key not in seen_completed:
                seen_completed.add(task.normalized_key)
                completed_tasks.append(task)

    # Open tasks as of the latest entry in the window
    open_tasks: List[TaskItem] = []
    if period_entries:
        latest = period_entries[0]
        seen_open: Set[str] = set()
        for task in latest.tasks:
            if not task.completed and task.normalized_key not in seen_open:
                seen_open.add(task.normalized_key)
                open_tasks.append(task)
    open_tasks.sort(key=lambda t: (-t.rollover_days, t.workstream, t.description))

    # Workstream breakdown & hourly scratchpad distribution
    ws_stats_map: Dict[str, WorkstreamStats] = {}

    def _ws(name: str) -> WorkstreamStats:
        if name not in ws_stats_map:
            ws_stats_map[name] = WorkstreamStats(workstream=name)
        return ws_stats_map[name]

    for t in completed_tasks:
        _ws(t.workstream).completed_count += 1
    for t in open_tasks:
        st = _ws(t.workstream)
        st.open_count += 1
        if t.rollover_days >= 3:
            st.stale_count += 1

    known_ws = list({p.workstream for p in repo.pipeline} | set(ws_stats_map.keys()))
    hourly_counts: Dict[str, int] = defaultdict(int)
    scratchpad_total = 0
    blockers_total = 0

    for entry in period_entries:
        blockers_total += len(entry.blockers)
        for sp in entry.scratchpad:
            scratchpad_total += 1
            if sp.hour_24 is not None:
                hourly_counts[f"{sp.hour_24:02d}:00"] += 1
            lowered = sp.text.lower()
            for ws_name in known_ws:
                if ws_name.lower() in lowered:
                    _ws(ws_name).scratchpad_mentions += 1

    total_tracked = len(completed_tasks) + len(open_tasks)
    completion_pct = round((len(completed_tasks) / total_tracked) * 100.0, 1) if total_tracked else 0.0
    stale_count = sum(1 for t in open_tasks if t.rollover_days >= 3)
    ttc_vals = [t.days_to_complete for t in completed_tasks if t.days_to_complete is not None]
    avg_ttc = round(sum(ttc_vals) / len(ttc_vals), 2) if ttc_vals else None
    max_streak = max((t.rollover_days for t in open_tasks), default=0)

    # Refresh pipeline days_since_update relative to period end_date (or today if earlier)
    ref_for_pipeline = min(spec.end_date, datetime.date.today())
    refreshed_pipeline: List[PipelineItem] = []
    for p in repo.pipeline:
        days_since = p.days_since_update
        if ISO_DATE_RE.match(p.last_updated):
            try:
                days_since = (ref_for_pipeline - datetime.date.fromisoformat(p.last_updated)).days
            except ValueError:
                pass
        refreshed_pipeline.append(p.model_copy(update={"days_since_update": days_since}))

    metrics = PeriodMetrics(
        logged_days=len(period_entries),
        calendar_days=(spec.end_date - spec.start_date).days + 1,
        completed_tasks_count=len(completed_tasks),
        open_tasks_count=len(open_tasks),
        stale_tasks_count=stale_count,
        completion_rate_pct=completion_pct,
        scratchpad_entries_count=scratchpad_total,
        blockers_count=blockers_total,
        avg_days_to_complete=avg_ttc,
        max_open_streak_days=max_streak,
        workstream_breakdown=sorted(
            ws_stats_map.values(),
            key=lambda w: (-(w.completed_count + w.open_count), w.workstream),
        ),
        hourly_activity=dict(sorted(hourly_counts.items())),
    )

    return PeriodSlice(
        spec=spec,
        entries=period_entries,
        historical_entries=historical_entries,
        completed_tasks=completed_tasks,
        open_tasks=open_tasks,
        metrics=metrics,
        pipeline=refreshed_pipeline,
        backlog=repo.backlog,
        projects=repo.projects,
    )


def format_period_dossier(period_slice: PeriodSlice) -> str:
    """Render a clean, information-dense Markdown dossier for Google ADK agents."""
    spec = period_slice.spec
    lines: List[str] = [
        f"# Target Reporting Period: {spec.label} ({spec.period_id}, {spec.period_type.upper()})",
        f"Date Window: {spec.start_date.isoformat()} to {spec.end_date.isoformat()}",
        "",
        "## Deterministic Metrics",
        json.dumps(period_slice.metrics.model_dump(), indent=2),
        "",
        "## Completed Tasks (Deduplicated)",
    ]
    if period_slice.completed_tasks:
        for t in period_slice.completed_tasks:
            ttc = f", took {t.days_to_complete} logged day(s)" if t.days_to_complete else ""
            lines.append(f"- [{t.workstream}] {t.description} (completed {t.completed_date}{ttc})")
    else:
        lines.append("- None")

    lines.append("")
    lines.append("## Still Open Tasks (as of latest entry in window)")
    if period_slice.open_tasks:
        for t in period_slice.open_tasks:
            stale = " [STALE]" if t.rollover_days >= 3 else ""
            lines.append(
                f"- [{t.workstream}] {t.description} (open {t.rollover_days} logged day(s), first seen {t.first_seen_date}){stale}"
            )
    else:
        lines.append("- None")

    lines.append("")
    lines.append("## Active Projects Pipeline Snapshot")
    if period_slice.pipeline:
        for p in period_slice.pipeline:
            age = f" ({p.days_since_update}d since update)" if p.days_since_update is not None else ""
            lines.append(
                f"- **{p.workstream}** | Status: {p.status} | Focus: {p.current_focus} | Next: {p.next_step} | Updated: {p.last_updated}{age}"
            )
    else:
        lines.append("- No pipeline table found.")

    if period_slice.backlog:
        lines.append("")
        lines.append("## Long-Term Backlog & Ideas")
        for b in period_slice.backlog:
            lines.append(f"- {b}")

    if period_slice.projects:
        lines.append("")
        lines.append("## Dedicated Project Notes")
        for proj in period_slice.projects:
            lines.append(f"- {proj.title} ({proj.filename}) — Status: {proj.status}, Updated: {proj.last_updated}")

    lines.append("")
    lines.append("## Full Daily Log Entries in Target Period (Chronological)")
    for entry in sorted(period_slice.entries, key=lambda e: e.date):
        lines.append(f"\n### {entry.date} ({entry.weekday})")
        lines.append(f"Focus: {entry.focus or '(blank)'}")
        if entry.carryover_notes:
            lines.append("Carryover Notes: " + " | ".join(entry.carryover_notes))
        if entry.tasks:
            lines.append("Tasks:")
            for t in entry.tasks:
                mark = "x" if t.completed else " "
                age = f" (day {t.rollover_days})" if not t.completed and t.rollover_days >= 2 else ""
                lines.append(f"  - [{mark}] [{t.workstream}] {t.description}{age}")
                for sub in t.subtasks:
                    lines.append(f"      * {sub}")
        if entry.scratchpad:
            lines.append("Progress & Scratchpad:")
            for sp in entry.scratchpad:
                ts = f"[{sp.timestamp}] " if sp.timestamp else ""
                lines.append(f"  - {ts}{sp.text}")
        if entry.blockers:
            lines.append("Blockers & Carryover:")
            for bl in entry.blockers:
                lines.append(f"  - {bl}")

    return "\n".join(lines)


def format_historical_context(period_slice: PeriodSlice, max_entries: int = 20) -> str:
    """Render concise prior-period context so agents detect cross-week recurring patterns & dropped threads."""
    hist = period_slice.historical_entries[:max_entries]
    if not hist:
        return "No earlier historical log entries exist prior to this period."

    lines: List[str] = [
        f"Prior {len(hist)} logged day(s) immediately preceding {period_slice.spec.start_date.isoformat()}:"
    ]
    for entry in sorted(hist, key=lambda e: e.date):
        done = [f"[{t.workstream}] {t.description}" for t in entry.tasks if t.completed]
        still_open = [f"[{t.workstream}] {t.description}" for t in entry.tasks if not t.completed]
        sp_snippets = [
            f"{(sp.timestamp + ': ') if sp.timestamp else ''}{sp.text.splitlines()[0][:180]}"
            for sp in entry.scratchpad[:6]
        ]
        lines.append(f"\n### {entry.date} ({entry.weekday}) — Focus: {entry.focus or '(none)'}")
        if done:
            lines.append("  Completed: " + "; ".join(done))
        if still_open:
            lines.append("  Open: " + "; ".join(still_open))
        if sp_snippets:
            lines.append("  Scratchpad: " + " | ".join(sp_snippets))
        if entry.blockers:
            lines.append("  Blockers/Notes: " + " | ".join(entry.blockers))
    return "\n".join(lines)
