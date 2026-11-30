"""Standard Google ADK `root_agent` entrypoint (compatible with `adk web` and `adk run`)."""

from __future__ import annotations

import datetime
import os
from pathlib import Path
from typing import Dict

from google.adk.agents import LlmAgent

from daily_log_reporter.parser import (
    format_historical_context,
    format_period_dossier,
    load_daily_log_from_dir,
    load_daily_log_from_github,
    slice_period,
)
from daily_log_reporter.periods import month_period_for_date, week_period_for_date
from daily_log_reporter.pipeline import DEFAULT_MODEL, ensure_gemini_env

ensure_gemini_env()


def get_daily_log_dossier(period_type: str = "weekly", reference_date: str = "") -> Dict[str, str]:
    """Load and parse the Daily-Log repository for a weekly or monthly reporting window.

    Args:
        period_type: Either 'weekly' or 'monthly'.
        reference_date: Optional ISO date YYYY-MM-DD (defaults to today).

    Returns:
        Dictionary containing the formatted period dossier and recent historical context.
    """
    ref = datetime.date.fromisoformat(reference_date) if reference_date else datetime.date.today()
    log_repo_dir = os.environ.get("DAILY_LOG_DIR")
    github_repo = os.environ.get("DAILY_LOG_GITHUB_REPO")

    if log_repo_dir and Path(log_repo_dir).is_dir():
        parsed = load_daily_log_from_dir(Path(log_repo_dir), ref_date=ref)
    elif github_repo:
        parsed = load_daily_log_from_github(github_repo, ref_date=ref)
    else:
        raise RuntimeError(
            "Configure DAILY_LOG_DIR (path to a local Daily-Log checkout) or "
            "DAILY_LOG_GITHUB_REPO (e.g. 'owner/Daily-Log') before querying the agent."
        )

    spec = month_period_for_date(ref) if period_type.lower() == "monthly" else week_period_for_date(ref)
    p_slice = slice_period(parsed, spec)
    return {
        "period_id": spec.period_id,
        "label": spec.label,
        "dossier": format_period_dossier(p_slice),
        "historical_context": format_historical_context(p_slice),
    }


root_agent = LlmAgent(
    name="DailyLogReporterAssistant",
    model=os.environ.get("GEMINI_MODEL", DEFAULT_MODEL),
    description="Interactive Google ADK agent for querying Daily-Log summaries, repeated patterns, and missed opportunities.",
    instruction=(
        "You are the Daily-Log Reporter interactive assistant. Use `get_daily_log_dossier` to load the "
        "user's weekly or monthly Daily-Log data, then answer questions about completed tasks, workstream "
        "momentum, repeated tasks to automate or improve, and missed opportunities or dropped follow-ups. "
        "Always cite specific dates and task items from the log."
    ),
    tools=[get_daily_log_dossier],
)
