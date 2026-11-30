"""Guided-recovery Google ADK tools and native ADK HITL confirmation tool.

Every tool validates inputs and returns structured JSON dicts containing explicit
`status`, `error_code`, `message`, `recovery_hint`, and `valid_examples` instead of
raising unhandled exceptions that crash the agent loop.
"""

from __future__ import annotations

import datetime
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx
from google.adk.tools.tool_context import ToolContext

from daily_log_reporter.memory_store import SqliteMemoryService, resolve_memory_db_path
from daily_log_reporter.parser import (
    ParsedDailyLogRepo,
    format_historical_context,
    format_period_dossier,
    load_daily_log_from_dir,
    load_daily_log_from_github,
    slice_period,
)
from daily_log_reporter.periods import month_period_for_date, week_period_for_date
from daily_log_reporter.pii import DEFAULT_REDACTOR

VALID_PERIOD_TYPES = ("weekly", "monthly")
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _tool_error(
    *,
    error_code: str,
    message: str,
    recovery_hint: str,
    valid_examples: Optional[List[str]] = None,
) -> Dict[str, Any]:
    payload: Dict[str, Any] = {
        "status": "error",
        "error_code": error_code,
        "message": message,
        "recovery_hint": recovery_hint,
    }
    if valid_examples:
        payload["valid_examples"] = valid_examples
    return payload


def _load_repo_with_guidance(
    ref_date: datetime.date,
) -> tuple[Optional[ParsedDailyLogRepo], Optional[Dict[str, Any]]]:
    """Load the Daily-Log repo safely, returning actionable LLM recovery guidance on failure."""
    log_repo_dir = os.environ.get("DAILY_LOG_DIR", "").strip()
    github_repo = os.environ.get("DAILY_LOG_GITHUB_REPO", "").strip()

    if log_repo_dir:
        path = Path(log_repo_dir)
        if not path.is_dir():
            return None, _tool_error(
                error_code="DAILY_LOG_DIR_NOT_FOUND",
                message=f"DAILY_LOG_DIR points to '{log_repo_dir}', which does not exist or is not a directory.",
                recovery_hint=(
                    "Inform the user that DAILY_LOG_DIR is invalid and ask them to export a valid local "
                    "Daily-Log checkout path (for example: DAILY_LOG_DIR=./examples/sample-daily-log) or "
                    "unset DAILY_LOG_DIR and set DAILY_LOG_GITHUB_REPO='owner/Daily-Log'."
                ),
            )
        try:
            return load_daily_log_from_dir(path, ref_date=ref_date), None
        except Exception as exc:
            return None, _tool_error(
                error_code="LOCAL_LOG_READ_FAILED",
                message=f"Failed reading local Daily-Log files from '{log_repo_dir}': {exc}",
                recovery_hint="Verify read permissions and confirm at least one YYYY-MM-log.md file exists.",
            )

    if github_repo:
        if "/" not in github_repo:
            return None, _tool_error(
                error_code="INVALID_GITHUB_REPO_SLUG",
                message=f"DAILY_LOG_GITHUB_REPO '{github_repo}' is not in 'owner/repo' format.",
                recovery_hint="Ask the user to set DAILY_LOG_GITHUB_REPO in 'owner/repo' format (e.g., 'octocat/Daily-Log').",
                valid_examples=["octocat/Daily-Log"],
            )
        try:
            return load_daily_log_from_github(github_repo, ref_date=ref_date), None
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            hint = (
                "Verify DAILY_LOG_PAT / GITHUB_TOKEN has read-only Contents permission on the private Daily-Log repo."
                if status in (401, 403, 404)
                else "Retry after a short delay or fall back to a local checkout via DAILY_LOG_DIR."
            )
            return None, _tool_error(
                error_code=f"GITHUB_HTTP_{status}",
                message=f"GitHub API returned HTTP {status} while reading '{github_repo}'.",
                recovery_hint=hint,
            )
        except Exception as exc:
            return None, _tool_error(
                error_code="GITHUB_LOAD_FAILED",
                message=f"Could not fetch Daily-Log from GitHub '{github_repo}': {exc}",
                recovery_hint=(
                    "Ask the user to authenticate via `gh auth login`, export DAILY_LOG_PAT/GITHUB_TOKEN, "
                    "or set DAILY_LOG_DIR to a local checkout."
                ),
            )

    return None, _tool_error(
        error_code="MISSING_LOG_SOURCE",
        message="Neither DAILY_LOG_DIR nor DAILY_LOG_GITHUB_REPO environment variable is configured.",
        recovery_hint=(
            "Ask the user to set DAILY_LOG_DIR to a local Daily-Log repository path "
            "(e.g., `export DAILY_LOG_DIR=./examples/sample-daily-log`) OR set "
            "`export DAILY_LOG_GITHUB_REPO=owner/Daily-Log` with a read-only token, then retry."
        ),
        valid_examples=["DAILY_LOG_DIR=./examples/sample-daily-log", "DAILY_LOG_GITHUB_REPO=owner/Daily-Log"],
    )


def get_daily_log_dossier(
    period_type: str = "weekly",
    reference_date: str = "",
) -> Dict[str, Any]:
    """Load and parse the Daily-Log repository for a weekly or monthly reporting window.

    Args:
        period_type: Reporting window granularity; must be 'weekly' or 'monthly'.
        reference_date: Optional ISO-8601 date formatted as YYYY-MM-DD (defaults to today).

    Returns:
        Structured dictionary with `status='ok'` plus formatted dossier and historical context,
        or `status='error'` with actionable `recovery_hint` instructions for self-correction.
    """
    normalized_type = (period_type or "").strip().lower()
    if normalized_type not in VALID_PERIOD_TYPES:
        return _tool_error(
            error_code="INVALID_PERIOD_TYPE",
            message=f"Unsupported period_type '{period_type}'.",
            recovery_hint="Retry get_daily_log_dossier with period_type='weekly' or period_type='monthly'.",
            valid_examples=["weekly", "monthly"],
        )

    raw_date = (reference_date or "").strip()
    if raw_date:
        if not ISO_DATE_RE.match(raw_date):
            return _tool_error(
                error_code="INVALID_DATE_FORMAT",
                message=f"Invalid reference_date '{raw_date}'. Expected ISO-8601 YYYY-MM-DD.",
                recovery_hint=(
                    "Convert the requested date to strict YYYY-MM-DD format and retry, "
                    "or pass an empty string '' to default to today."
                ),
                valid_examples=["2026-11-22", "2026-11-01", ""],
            )
        try:
            ref = datetime.date.fromisoformat(raw_date)
        except ValueError as exc:
            return _tool_error(
                error_code="INVALID_CALENDAR_DATE",
                message=f"Calendar date '{raw_date}' is invalid: {exc}.",
                recovery_hint="Verify month (01-12) and day-of-month bounds, then retry with a valid YYYY-MM-DD date.",
                valid_examples=["2026-11-22", "2026-11-30"],
            )
    else:
        ref = datetime.date.today()

    parsed, err = _load_repo_with_guidance(ref)
    if err is not None:
        return err
    assert parsed is not None

    spec = month_period_for_date(ref) if normalized_type == "monthly" else week_period_for_date(ref)
    p_slice = slice_period(parsed, spec)

    dossier_clean = DEFAULT_REDACTOR.redact_text(format_period_dossier(p_slice)).text
    history_clean = DEFAULT_REDACTOR.redact_text(format_historical_context(p_slice)).text

    return {
        "status": "ok",
        "period_id": spec.period_id,
        "period_type": spec.period_type,
        "label": spec.label,
        "logged_days": p_slice.metrics.logged_days,
        "dossier": dossier_clean,
        "historical_context": history_clean,
    }


def search_historical_logs(
    query: str,
    workstream: str = "",
    max_results: int = 10,
) -> Dict[str, Any]:
    """Search across all Daily-Log entries (focus, tasks, scratchpad, blockers) for a keyword or phrase.

    Args:
        query: Non-empty keyword or phrase to search for across daily logs.
        workstream: Optional workstream tag filter (e.g., 'Platform', 'GTM', 'Governance').
        max_results: Maximum matching snippets to return (between 1 and 25).

    Returns:
        Structured dictionary with `status='ok'` and `matches`, or `status='error'` with recovery hints.
    """
    q = (query or "").strip()
    if len(q) < 2:
        return _tool_error(
            error_code="INVALID_SEARCH_QUERY",
            message="Search query must contain at least 2 non-whitespace characters.",
            recovery_hint="Retry search_historical_logs with a specific keyword (e.g., 'MBR', 'FinOps', 'RFC').",
            valid_examples=["MBR", "FinOps", "workshop"],
        )

    if not isinstance(max_results, int) or not (1 <= max_results <= 25):
        return _tool_error(
            error_code="INVALID_MAX_RESULTS",
            message=f"max_results={max_results!r} is out of bounds.",
            recovery_hint="Pass an integer max_results between 1 and 25 (default 10).",
            valid_examples=["5", "10", "20"],
        )

    parsed, err = _load_repo_with_guidance(datetime.date.today())
    if err is not None:
        return err
    assert parsed is not None

    q_lower = q.lower()
    ws_lower = (workstream or "").strip().lower()
    matches: List[Dict[str, str]] = []

    for entry in parsed.entries:
        for t in entry.tasks:
            if ws_lower and t.workstream.lower() != ws_lower:
                continue
            if q_lower in t.description.lower() or q_lower in t.workstream.lower():
                matches.append(
                    {
                        "date": entry.date,
                        "section": "task",
                        "workstream": t.workstream,
                        "completed": str(t.completed).lower(),
                        "snippet": DEFAULT_REDACTOR.redact_text(t.description).text,
                    }
                )
        for sp in entry.scratchpad:
            if q_lower in sp.text.lower():
                if ws_lower and ws_lower not in sp.text.lower():
                    continue
                matches.append(
                    {
                        "date": entry.date,
                        "section": "scratchpad",
                        "workstream": workstream or "General",
                        "timestamp": sp.timestamp or "",
                        "snippet": DEFAULT_REDACTOR.redact_text(sp.text[:280]).text,
                    }
                )
        for bl in entry.blockers:
            if q_lower in bl.lower():
                matches.append(
                    {
                        "date": entry.date,
                        "section": "blocker",
                        "workstream": workstream or "General",
                        "snippet": DEFAULT_REDACTOR.redact_text(bl).text,
                    }
                )
        if len(matches) >= max_results:
            break

    return {
        "status": "ok",
        "query": q,
        "workstream_filter": workstream or "ALL",
        "match_count": len(matches[:max_results]),
        "matches": matches[:max_results],
    }


def recall_long_term_memories(
    query: str,
    max_results: int = 5,
) -> Dict[str, Any]:
    """Query persistent SQLite long-term episodic memories consolidated from earlier reporting periods.

    Args:
        query: Topic, workstream, or recurring theme to recall across prior weeks and months.
        max_results: Maximum memory entries to return (1 to 15).

    Returns:
        Structured dictionary with `status='ok'` and recalled memories, or guided error payload.
    """
    q = (query or "").strip()
    if len(q) < 2:
        return _tool_error(
            error_code="INVALID_MEMORY_QUERY",
            message="Memory recall query must be at least 2 characters.",
            recovery_hint="Pass a workstream or topic name such as 'FinOps', 'slides', or 'rollover'.",
        )
    if not isinstance(max_results, int) or not (1 <= max_results <= 15):
        return _tool_error(
            error_code="INVALID_MAX_RESULTS",
            message=f"max_results={max_results!r} must be between 1 and 15.",
            recovery_hint="Retry with max_results between 1 and 15.",
        )

    try:
        mem_service = SqliteMemoryService(db_path=resolve_memory_db_path())
        resp = mem_service.search_memory_sync(
            app_name="daily_log_reporter",
            user_id="daily_log_owner",
            query=q,
        )
        items = []
        for entry in resp.memories[:max_results]:
            text = ""
            if entry.content and entry.content.parts:
                text = " ".join(p.text for p in entry.content.parts if getattr(p, "text", None))
            items.append(
                {
                    "id": entry.id,
                    "author": entry.author,
                    "timestamp": entry.timestamp,
                    "metadata": entry.custom_metadata or {},
                    "text": text,
                }
            )
        return {"status": "ok", "count": len(items), "memories": items}
    except Exception as exc:
        return _tool_error(
            error_code="MEMORY_RECALL_FAILED",
            message=f"Failed querying persistent SQLite memory store: {exc}",
            recovery_hint="Verify DAILY_LOG_MEMORY_DB path is writable or proceed using current-period dossier only.",
        )


def propose_backlog_promotion(
    workstream: str,
    task_description: str,
    evidence_date: str,
    rationale: str,
    tool_context: ToolContext,
) -> Dict[str, Any]:
    """Propose promoting a missed opportunity or untracked idea into a Daily-Log checklist task.

    Implements a native Google ADK Human-in-the-Loop (HITL) approval gate via
    `tool_context.request_confirmation(...)` before finalizing any task promotion.

    Args:
        workstream: Target Daily-Log workstream tag (e.g., 'Platform', 'FinOps', 'GTM').
        task_description: Actionable task text to add as `- [ ] **<Workstream>:** <description>`.
        evidence_date: ISO-8601 date (YYYY-MM-DD) where the clue originated.
        rationale: Brief explanation of why promoting this item creates value.
        tool_context: Injected Google ADK ToolContext supporting HITL confirmation.

    Returns:
        Structured dict indicating `confirmation_required`, `approved`, `rejected`, or guided `error`.
    """
    ws = (workstream or "").strip()
    desc = (task_description or "").strip()
    dt = (evidence_date or "").strip()

    if not ws:
        return _tool_error(
            error_code="MISSING_WORKSTREAM",
            message="workstream cannot be empty.",
            recovery_hint="Provide a workstream tag such as 'Platform', 'GTM', 'Governance', 'FinOps', or 'Tech-Skills'.",
        )
    if len(desc) < 5:
        return _tool_error(
            error_code="INVALID_TASK_DESCRIPTION",
            message="task_description must be a clear action phrase of at least 5 characters.",
            recovery_hint="Rewrite task_description as an actionable checklist item (e.g., 'Send Q1 workshop dates to Elena').",
        )
    if not ISO_DATE_RE.match(dt):
        return _tool_error(
            error_code="INVALID_EVIDENCE_DATE",
            message=f"evidence_date '{dt}' must follow ISO-8601 YYYY-MM-DD format.",
            recovery_hint="Retry with an ISO date like '2026-11-20' taken directly from the log entry.",
            valid_examples=["2026-11-20"],
        )

    markdown_task = f"- [ ] **{ws}:** {DEFAULT_REDACTOR.redact_text(desc).text}"
    confirmation = getattr(tool_context, "tool_confirmation", None)

    if confirmation is None:
        tool_context.request_confirmation(
            hint=f"Approve promoting this missed opportunity into Daily-Log?\n{markdown_task}",
            payload={
                "workstream": ws,
                "markdown_task": markdown_task,
                "evidence_date": dt,
                "rationale": DEFAULT_REDACTOR.redact_text(rationale).text,
            },
        )
        return {
            "status": "confirmation_required",
            "message": "Paused for human-in-the-loop approval before finalizing task promotion.",
            "proposed_markdown": markdown_task,
            "evidence_date": dt,
        }

    if not getattr(confirmation, "confirmed", False):
        return {
            "status": "rejected",
            "message": "Human reviewer declined promoting this item into Daily-Log.",
            "proposed_markdown": markdown_task,
        }

    return {
        "status": "ok",
        "approved": True,
        "message": "Human reviewer approved task promotion.",
        "approved_markdown": markdown_task,
        "evidence_date": dt,
    }
