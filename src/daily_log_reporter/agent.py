"""Standard Google ADK `root_agent` and `app` entrypoints (compatible with `adk web` and `adk run`).

Features:
  - Guided error-recovery tools (no raw crash exceptions on bad dates or missing env vars)
  - Native ADK Human-in-the-Loop (HITL) confirmation tool (`propose_backlog_promotion`)
  - ADK App wrapping EventsCompactionConfig, ContextCacheConfig, ResumabilityConfig,
    and DailyLogGovernancePlugin (prompt-injection guardrails, PII redaction, OTEL tracing).
"""

from __future__ import annotations

import os

from google.adk.agents import LlmAgent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps.app import App, EventsCompactionConfig, ResumabilityConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer

from daily_log_reporter.pipeline import APP_NAME, ensure_gemini_env
from daily_log_reporter.plugins import DailyLogGovernancePlugin
from daily_log_reporter.routing import (
    DEFAULT_ANALYSIS_MODEL,
    DEFAULT_COMPACTION_MODEL,
    build_gemini_model,
)
from daily_log_reporter.tools import (
    get_daily_log_dossier,
    propose_backlog_promotion,
    recall_long_term_memories,
    search_historical_logs,
)

ensure_gemini_env()

INTERACTIVE_TOOLS = [
    get_daily_log_dossier,
    search_historical_logs,
    recall_long_term_memories,
    propose_backlog_promotion,
]

root_agent = LlmAgent(
    name="DailyLogReporterAssistant",
    model=build_gemini_model(os.environ.get("GEMINI_ANALYSIS_MODEL", DEFAULT_ANALYSIS_MODEL)),
    description=(
        "Interactive Google ADK work-intelligence assistant with guided tool recovery, "
        "long-term memory recall, guardrails, and HITL backlog promotion confirmation."
    ),
    instruction=(
        "You are the Daily-Log Reporter interactive chief-of-staff assistant.\n"
        "Use your tools to answer questions about completed tasks, workstream momentum, "
        "repeated tasks to automate or improve, and missed opportunities:\n"
        "- Call `get_daily_log_dossier` for weekly or monthly windows.\n"
        "- Call `search_historical_logs` to look up specific keywords, projects, or stakeholders.\n"
        "- Call `recall_long_term_memories` to inspect consolidated themes across prior periods.\n"
        "- Call `propose_backlog_promotion` whenever recommending adding a missed opportunity as a "
        "Daily-Log task — this triggers mandatory human-in-the-loop approval.\n\n"
        "ERROR RECOVERY POLICY:\n"
        "- If any tool returns `status='error'`, read `error_code` and `recovery_hint` carefully, "
        "self-correct invalid arguments automatically if possible, or relay clear setup steps to the user.\n"
        "- Always cite exact ISO dates and tasks from the retrieved log data."
    ),
    tools=INTERACTIVE_TOOLS,
)

governance_plugin = DailyLogGovernancePlugin(
    allowed_tools=[fn.__name__ for fn in INTERACTIVE_TOOLS],
)

app = App(
    name=APP_NAME,
    root_agent=root_agent,
    plugins=[governance_plugin],
    events_compaction_config=EventsCompactionConfig(
        compaction_interval=6,
        overlap_size=2,
        summarizer=LlmEventSummarizer(
            llm=build_gemini_model(os.environ.get("GEMINI_COMPACTION_MODEL", DEFAULT_COMPACTION_MODEL))
        ),
    ),
    context_cache_config=ContextCacheConfig(
        min_tokens=2048,
        ttl_seconds=1800,
        cache_intervals=10,
    ),
    resumability_config=ResumabilityConfig(is_resumable=True),
)
