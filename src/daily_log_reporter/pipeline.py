"""Google ADK multi-agent analysis pipeline with strategic multi-model routing,
ADK App context compaction & caching, persistent DatabaseSessionService,
SQLite long-term memory with background async consolidation, guardrails, and OTEL tracing.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import re
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, List, Optional, Tuple, Type, TypeVar

from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps.app import App, EventsCompactionConfig, ResumabilityConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.runners import Runner
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import BaseModel

from daily_log_reporter.memory_store import (
    BackgroundMemoryConsolidator,
    SqliteMemoryService,
    create_persistent_session_service,
    recall_long_term_memory_context,
)
from daily_log_reporter.observability import (
    IntentOutcomeRecord,
    get_logger,
    get_tracer,
    log_intent_outcome,
    sanitize_span_attributes,
)
from daily_log_reporter.parser import (
    PeriodSlice,
    format_historical_context,
    format_period_dossier,
)
from daily_log_reporter.pii import DEFAULT_REDACTOR, PIIRedactor
from daily_log_reporter.plugins import DailyLogGovernancePlugin
from daily_log_reporter.routing import (
    DEFAULT_ANALYSIS_MODEL,
    ModelRoutingPolicy,
    build_gemini_model,
    build_generate_config,
    select_routing_for_period,
)
from daily_log_reporter.schemas import (
    ExecutiveSynthesisOutput,
    HealthScoreBreakdown,
    MissedOpportunitiesOutput,
    MissedOpportunity,
    NextPeriodAction,
    PatternInsightsOutput,
    PeriodReport,
    PipelineDriftItem,
    RepeatedTaskInsight,
    WorkSummaryOutput,
    WorkflowObservation,
    WorkstreamHighlight,
)

DEFAULT_MODEL = DEFAULT_ANALYSIS_MODEL
APP_NAME = "daily_log_reporter"
TModel = TypeVar("TModel", bound=BaseModel)


def ensure_gemini_env() -> None:
    """Bridge GEMINI_API_KEY and GOOGLE_API_KEY so google-adk / google-genai always finds credentials."""
    gemini_key = os.environ.get("GEMINI_API_KEY")
    google_key = os.environ.get("GOOGLE_API_KEY")
    if gemini_key and not google_key:
        os.environ["GOOGLE_API_KEY"] = gemini_key
    elif google_key and not gemini_key:
        os.environ["GEMINI_API_KEY"] = google_key


def build_adk_reporting_pipeline(
    model: Optional[str] = None,
    routing: Optional[ModelRoutingPolicy] = None,
) -> SequentialAgent:
    """Construct the Google ADK multi-agent pipeline with strategic per-role model routing."""
    policy = routing.model_copy(deep=True) if routing else ModelRoutingPolicy()
    if model and routing is None:
        policy.analysis_model = model
        policy.synthesis_model = model

    fast_cfg = build_generate_config(temperature=policy.temperature)
    analysis_cfg = build_generate_config(
        temperature=policy.temperature,
        thinking_level=policy.analysis_thinking_level,
    )
    synthesis_cfg = build_generate_config(
        temperature=policy.temperature,
        thinking_level=policy.synthesis_thinking_level,
    )

    work_summary_agent = LlmAgent(
        name="WorkSummaryAgent",
        model=build_gemini_model(policy.fast_model, retry=policy.retry),
        description="Synthesizes completed tasks, unlogged scratchpad wins, workstream progress, and pipeline drift.",
        instruction=(
            "You are an executive chief-of-staff analyst reviewing a structured Daily-Log dossier.\n"
            "Produce an accurate, grounded summary of completed work, workstream momentum, "
            "unlogged accomplishments hidden in Progress & Scratchpad notes, and Active Projects Pipeline drift.\n\n"
            "STRICT RULES:\n"
            "- Ground every statement in the provided log dossier; never invent tasks, people, or dates.\n"
            "- Distinguish clearly between tasks checked off in Goals & Project Tasks and real accomplishments "
            "mentioned only in Progress & Scratchpad (put the latter in unlogged_wins).\n"
            "- Compare the Active Projects Pipeline table against actual daily logs to detect stale dates, "
            "already-completed next steps, or workstreams receiving heavy effort not reflected in the pipeline.\n"
            "- Keep prose crisp, scannable, and executive-ready.\n\n"
            "TARGET PERIOD DOSSIER:\n{period_dossier}\n\n"
            "RECENT HISTORICAL CONTEXT:\n{historical_context}\n\n"
            "CONSOLIDATED LONG-TERM MEMORY:\n{long_term_memory}"
        ),
        output_schema=WorkSummaryOutput,
        output_key="work_summary",
        generate_content_config=fast_cfg,
    )

    pattern_agent = LlmAgent(
        name="PatternAndImprovementAgent",
        model=build_gemini_model(policy.analysis_model, retry=policy.retry),
        description="Detects repeated tasks, chronic rollover toil, workflow friction, and automation opportunities.",
        instruction=(
            "You are an operations & developer-productivity specialist auditing a work log for repeatable toil "
            "and high-leverage process or automation improvements.\n\n"
            "WHAT TO HUNT FOR:\n"
            "1. Repeated manual tasks across days or weeks (e.g., recurring slide updates, inbox triage, "
            "newsletter drafting, manual status gathering, recurring meeting prep).\n"
            "2. Chronic task rollovers (tasks sitting open 3+ days) — diagnose WHY they keep rolling over "
            "(too vague/large, waiting on external dependency, unblocked but never scheduled, missing template).\n"
            "3. Workflow & focus patterns: alignment between Today's Focus and actual timestamped scratchpad work, "
            "meeting density vs deep-work blocks, context-switching across workstreams.\n\n"
            "STRICT RULES:\n"
            "- Cite exact ISO dates (YYYY-MM-DD) from the logs in evidence_dates.\n"
            "- Propose concrete, practical improvements (specific script, AI agent, template, checklist, time-block, "
            "or task decomposition) rather than generic advice.\n"
            "- Use the target period dossier, historical context, and consolidated long-term memory to spot "
            "cross-week and cross-month repetition.\n\n"
            "TARGET PERIOD DOSSIER:\n{period_dossier}\n\n"
            "RECENT HISTORICAL CONTEXT:\n{historical_context}\n\n"
            "CONSOLIDATED LONG-TERM MEMORY:\n{long_term_memory}"
        ),
        output_schema=PatternInsightsOutput,
        output_key="pattern_insights",
        generate_content_config=analysis_cfg,
    )

    opportunities_agent = LlmAgent(
        name="MissedOpportunitiesAgent",
        model=build_gemini_model(policy.analysis_model, retry=policy.retry),
        description="Forensically audits scratchpad notes, blockers, and pipeline to catch missed opportunities and dropped threads.",
        instruction=(
            "You are a sharp strategic advisor performing a forensic audit of daily work logs to catch "
            "missed opportunities, dropped follow-ups, and forgotten ideas before they go cold.\n\n"
            "WHAT TO CATCH:\n"
            "1. untracked_idea: Automation ideas, tools, research questions, or improvements jotted in "
            "Progress & Scratchpad or Blockers & Carryover that were never turned into tracked tasks or backlog items.\n"
            "2. dropped_followup: Stakeholder dependencies, approvals needed, unanswered questions, or meeting "
            "commitments mentioned in scratchpad notes with no subsequent follow-through logged.\n"
            "3. strategic_opening: Partnership discussions, collaboration openings, reusable deliverables, or "
            "high-visibility executive requests mentioned in passing that could unlock disproportionate value.\n"
            "4. stale_commitment: Tracked tasks rolling over multiple days without visible scratchpad progress.\n"
            "5. pipeline_drift: Active Projects Pipeline items missing action or stale relative to current work.\n\n"
            "STRICT RULES:\n"
            "- Every opportunity MUST include an exact evidence_date (YYYY-MM-DD) and a short evidence_quote "
            "grounded in the logs.\n"
            "- Phrase recommended_action as a crisp, immediate next step ready to paste into Daily-Log.\n"
            "- Prioritize quality over quantity (typically 3-8 high-signal opportunities, ordered highest severity first).\n\n"
            "TARGET PERIOD DOSSIER:\n{period_dossier}\n\n"
            "RECENT HISTORICAL CONTEXT:\n{historical_context}\n\n"
            "CONSOLIDATED LONG-TERM MEMORY:\n{long_term_memory}"
        ),
        output_schema=MissedOpportunitiesOutput,
        output_key="missed_opportunities",
        generate_content_config=analysis_cfg,
    )

    parallel_squad = ParallelAgent(
        name="LogAnalysisSquad",
        description="Runs WorkSummaryAgent, PatternAndImprovementAgent, and MissedOpportunitiesAgent in parallel.",
        sub_agents=[work_summary_agent, pattern_agent, opportunities_agent],
    )

    synthesizer_agent = LlmAgent(
        name="ExecutiveSynthesizerAgent",
        model=build_gemini_model(policy.synthesis_model, retry=policy.retry),
        description="Synthesizes specialist agent analyses into a headline, transparent health score, priority actions, and standup points.",
        instruction=(
            "You are a senior executive coach synthesizing three specialist agent reports into a cohesive "
            "period scorecard and action plan.\n\n"
            "INPUTS FROM SPECIALIST AGENTS:\n"
            "--- WORK SUMMARY ---\n{work_summary}\n\n"
            "--- PATTERN & IMPROVEMENT INSIGHTS ---\n{pattern_insights}\n\n"
            "--- MISSED OPPORTUNITIES ---\n{missed_opportunities}\n\n"
            "--- CONSOLIDATED LONG-TERM MEMORY ---\n{long_term_memory}\n\n"
            "--- DETERMINISTIC PERIOD METRICS ---\n{period_metrics_summary}\n\n"
            "REQUIREMENTS:\n"
            "1. headline: Write a sharp, editorial 8-14 word headline capturing the real story of the period.\n"
            "2. health_score: Score 0-100 honestly across execution, focus, pipeline_hygiene, follow_through, "
            "and overall. Base scores on actual completion rate, stale rollovers, pipeline freshness, and dropped threads.\n"
            "3. priority_actions: Produce 3-5 deduplicated, highest-leverage next actions (P0/P1/P2) combining "
            "the most urgent missed opportunities and highest-ROI workflow improvements.\n"
            "4. standup_talking_points: Produce 3-6 concise, ready-to-share bullet points for 1-1s or leadership updates."
        ),
        output_schema=ExecutiveSynthesisOutput,
        output_key="executive_synthesis",
        generate_content_config=synthesis_cfg,
    )

    return SequentialAgent(
        name="DailyLogReportingPipeline",
        description="End-to-end Google ADK multi-agent pipeline for Weekly and Monthly Daily-Log intelligence.",
        sub_agents=[parallel_squad, synthesizer_agent],
    )


def build_adk_reporting_app(
    *,
    routing: Optional[ModelRoutingPolicy] = None,
    governance_plugin: Optional[DailyLogGovernancePlugin] = None,
    enable_compaction: bool = True,
    enable_context_cache: bool = True,
) -> Tuple[App, DailyLogGovernancePlugin]:
    """Wrap the multi-agent pipeline in a full ADK App with plugins, compaction, caching & resumability."""
    policy = routing or ModelRoutingPolicy()
    pipeline = build_adk_reporting_pipeline(routing=policy)
    plugin = governance_plugin or DailyLogGovernancePlugin()

    compaction_cfg = (
        EventsCompactionConfig(
            compaction_interval=4,
            overlap_size=1,
            summarizer=LlmEventSummarizer(
                llm=build_gemini_model(policy.compaction_model, retry=policy.retry)
            ),
        )
        if enable_compaction
        else None
    )

    cache_cfg = (
        ContextCacheConfig(
            min_tokens=2048,
            ttl_seconds=1800,
            cache_intervals=10,
        )
        if enable_context_cache
        else None
    )

    app = App(
        name=APP_NAME,
        root_agent=pipeline,
        plugins=[plugin],
        events_compaction_config=compaction_cfg,
        context_cache_config=cache_cfg,
        resumability_config=ResumabilityConfig(is_resumable=True),
    )
    return app, plugin


def _coerce_model(raw: Any, model_cls: Type[TModel], key_name: str) -> TModel:
    """Safely coerce ADK session state output (BaseModel, dict, or JSON string) into a Pydantic model."""
    if isinstance(raw, model_cls):
        return raw
    if isinstance(raw, BaseModel):
        return model_cls.model_validate(raw.model_dump())
    if isinstance(raw, dict):
        return model_cls.model_validate(raw)
    if isinstance(raw, str):
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.DOTALL).strip()
        return model_cls.model_validate_json(cleaned)
    raise ValueError(f"Missing or invalid ADK output in session state for key '{key_name}': {type(raw)!r}")


def _is_failover_eligible_error(exc: BaseException) -> bool:
    """Return True if `exc` (or a nested ExceptionGroup sub-exception) is a 429/503/5xx/404/timeout outage."""
    if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
        return True
    if isinstance(exc, BaseExceptionGroup):
        return any(_is_failover_eligible_error(sub) for sub in exc.exceptions)
    if isinstance(exc, genai_errors.APIError):
        code = getattr(exc, "code", None)
        if code in (404, 408, 429, 500, 502, 503, 504):
            return True
    msg = str(exc).upper()
    return any(
        token in msg
        for token in (
            "503",
            "UNAVAILABLE",
            "HIGH DEMAND",
            "429",
            "RESOURCE_EXHAUSTED",
            "404",
            "NOT_FOUND",
            "DEADLINE_EXCEEDED",
            "TIMED OUT",
        )
    )


async def run_adk_analysis_async(
    period_slice: PeriodSlice,
    *,
    routing: Optional[ModelRoutingPolicy] = None,
    session_db_path: Optional[Path] = None,
    memory_db_path: Optional[Path] = None,
    redactor: PIIRedactor = DEFAULT_REDACTOR,
) -> Tuple[PeriodReport, DailyLogGovernancePlugin]:
    """Execute the live Google ADK App with HTTP backoff retries, cross-model failover,
    persistent sessions, memory recall, guardrails, OTEL tracing, and background consolidation.
    """
    ensure_gemini_env()
    if not (os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")):
        raise RuntimeError(
            "GEMINI_API_KEY (or GOOGLE_API_KEY) is not set. "
            "Set it in the environment or pass --mock-llm for deterministic offline generation."
        )

    effective_routing = select_routing_for_period(period_slice, base_policy=routing)
    plugin = DailyLogGovernancePlugin(redactor=redactor)

    if not period_slice.entries:
        empty_report = build_deterministic_report(
            period_slice, model_label=f"{effective_routing.describe()} (empty-period)"
        )
        return empty_report, plugin

    tracer = get_tracer("daily-log-reporter.pipeline")
    log = get_logger("pipeline")
    started_at = time.perf_counter()

    dossier = redactor.redact_text(format_period_dossier(period_slice)).text
    history = redactor.redact_text(format_historical_context(period_slice)).text
    metrics_summary = json.dumps(
        {
            "period_id": period_slice.spec.period_id,
            "period_type": period_slice.spec.period_type,
            "label": period_slice.spec.label,
            "start_date": period_slice.spec.start_date.isoformat(),
            "end_date": period_slice.spec.end_date.isoformat(),
            "metrics": period_slice.metrics.model_dump(),
        },
        indent=2,
    )

    session_service = create_persistent_session_service(db_path=session_db_path)
    memory_service = SqliteMemoryService(db_path=memory_db_path, redactor=redactor)
    consolidator = BackgroundMemoryConsolidator(memory_service)

    user_id = "daily_log_owner"

    # Build ordered routing chain: primary strategic routing -> failover candidates on 503/429/404
    attempt_policies: List[ModelRoutingPolicy] = [effective_routing]
    for fb_model in effective_routing.failover_candidates():
        fb_policy = effective_routing.with_failover_model(fb_model)
        if fb_policy.describe() != effective_routing.describe():
            attempt_policies.append(fb_policy)

    with tracer.start_as_current_span(
        "period.analyze_adk",
        attributes=sanitize_span_attributes(
            {
                "period.id": period_slice.spec.period_id,
                "period.type": period_slice.spec.period_type,
                "routing.fast_model": effective_routing.fast_model,
                "routing.analysis_model": effective_routing.analysis_model,
                "routing.synthesis_model": effective_routing.synthesis_model,
                "routing.retry_attempts": effective_routing.retry.attempts,
            },
            redactor=redactor,
        ),
    ):
        try:
            long_term_memory = await recall_long_term_memory_context(
                memory_service,
                app_name=APP_NAME,
                user_id=user_id,
                query=f"{period_slice.spec.period_type} {' '.join(w.workstream for w in period_slice.metrics.workstream_breakdown)}",
            )

            trigger_msg = types.Content(
                role="user",
                parts=[
                    types.Part(
                        text=(
                            f"Analyze the {period_slice.spec.period_type} Daily-Log dossier for "
                            f"{period_slice.spec.label} ({period_slice.spec.period_id}) and produce all structured outputs."
                        )
                    )
                ],
            )

            final_session = None
            succeeded_policy = effective_routing
            last_error: Optional[BaseException] = None

            for attempt_idx, active_policy in enumerate(attempt_policies):
                attempt_session_id = f"report_{period_slice.spec.period_id}_a{attempt_idx}_{uuid.uuid4().hex[:6]}"
                attempt_plugin = DailyLogGovernancePlugin(redactor=redactor)
                app, plugin = build_adk_reporting_app(
                    routing=active_policy,
                    governance_plugin=attempt_plugin,
                )

                await session_service.create_session(
                    app_name=APP_NAME,
                    user_id=user_id,
                    session_id=attempt_session_id,
                    state={
                        "period_dossier": dossier,
                        "historical_context": history,
                        "long_term_memory": long_term_memory,
                        "period_metrics_summary": metrics_summary,
                    },
                )

                runner = Runner(
                    app=app,
                    session_service=session_service,
                    memory_service=memory_service,
                )

                async def _drain_runner() -> None:
                    async for _event in runner.run_async(
                        user_id=user_id,
                        session_id=attempt_session_id,
                        new_message=trigger_msg,
                    ):
                        pass

                try:
                    await asyncio.wait_for(
                        _drain_runner(),
                        timeout=active_policy.period_timeout_seconds,
                    )

                    final_session = await session_service.get_session(
                        app_name=APP_NAME,
                        user_id=user_id,
                        session_id=attempt_session_id,
                    )
                    succeeded_policy = active_policy
                    break
                except BaseException as exc:
                    if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                        raise
                    last_error = exc
                    has_next = attempt_idx + 1 < len(attempt_policies)
                    if has_next and _is_failover_eligible_error(exc):
                        next_policy = attempt_policies[attempt_idx + 1]
                        backoff = min(2.0 * (attempt_idx + 1), 6.0)
                        log.warning(
                            "Primary model tier saturated/unavailable after HTTP retries; failing over to fallback tier.",
                            extra={
                                "event": "model_failover",
                                "period_id": period_slice.spec.period_id,
                                "details": {
                                    "failed_routing": active_policy.describe(),
                                    "next_routing": next_policy.describe(),
                                    "backoff_seconds": backoff,
                                    "error": redactor.redact_text(str(exc)).text[:300],
                                },
                            },
                        )
                        await asyncio.sleep(backoff)
                        continue
                    raise

            if final_session is None:
                if last_error is not None:
                    raise last_error
                raise RuntimeError("Persistent ADK session could not be reloaded after pipeline execution.")

            state = final_session.state
            work_summary = _coerce_model(state.get("work_summary"), WorkSummaryOutput, "work_summary")
            pattern_insights = _coerce_model(state.get("pattern_insights"), PatternInsightsOutput, "pattern_insights")
            missed_opps = _coerce_model(state.get("missed_opportunities"), MissedOpportunitiesOutput, "missed_opportunities")
            synthesis = _coerce_model(state.get("executive_synthesis"), ExecutiveSynthesisOutput, "executive_synthesis")

            report = PeriodReport(
                period_id=period_slice.spec.period_id,
                period_type=period_slice.spec.period_type,
                label=period_slice.spec.label,
                start_date=period_slice.spec.start_date.isoformat(),
                end_date=period_slice.spec.end_date.isoformat(),
                generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
                model_used=succeeded_policy.describe(),
                agent_framework="Google ADK (App + Persistent DB + Memory + Guardrails)",
                metrics=period_slice.metrics,
                completed_tasks=period_slice.completed_tasks,
                open_tasks=period_slice.open_tasks,
                pipeline=period_slice.pipeline,
                daily_entries=period_slice.entries,
                work_summary=work_summary,
                pattern_insights=pattern_insights,
                missed_opportunities=missed_opps,
                executive_synthesis=synthesis,
            )

            consolidator.schedule_consolidation(
                app_name=APP_NAME,
                user_id=user_id,
                report=report,
                session=final_session,
            )
            await consolidator.drain()

            latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)
            log_intent_outcome(
                IntentOutcomeRecord(
                    actor="DailyLogReportingPipeline",
                    actor_type="pipeline",
                    intent=f"Generate multi-agent {period_slice.spec.period_type} report for {period_slice.spec.period_id}",
                    outcome=(
                        f"Completed with health={report.executive_synthesis.health_score.overall}/100, "
                        f"{len(report.pattern_insights.repeated_tasks)} pattern(s), "
                        f"{len(report.missed_opportunities.opportunities)} opportunity(s)."
                    ),
                    status="succeeded",
                    latency_ms=latency_ms,
                    model=succeeded_policy.describe(),
                    redactions_count=plugin.total_redactions,
                    metadata={"period_id": period_slice.spec.period_id, "guardrail_blocks": plugin.guardrail_blocks},
                ),
                logger=log,
            )
            return report, plugin
        finally:
            await session_service.close()


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:48] or "item"


def build_deterministic_report(
    period_slice: PeriodSlice,
    model_label: str = "deterministic-offline",
) -> PeriodReport:
    """Offline heuristic analyzer for --mock-llm testing, previews, and empty periods."""
    spec = period_slice.spec
    m = period_slice.metrics

    if not period_slice.entries:
        return PeriodReport(
            period_id=spec.period_id,
            period_type=spec.period_type,
            label=spec.label,
            start_date=spec.start_date.isoformat(),
            end_date=spec.end_date.isoformat(),
            generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
            model_used=model_label,
            agent_framework="Google ADK (offline fallback)",
            metrics=m,
            completed_tasks=[],
            open_tasks=[],
            pipeline=period_slice.pipeline,
            daily_entries=[],
            work_summary=WorkSummaryOutput(
                executive_summary=f"No daily log entries were recorded during {spec.label}.",
                top_accomplishments=[],
                workstream_highlights=[],
                pipeline_drift=[],
            ),
            pattern_insights=PatternInsightsOutput(repeated_tasks=[], workflow_observations=[]),
            missed_opportunities=MissedOpportunitiesOutput(
                opportunities=[],
                follow_through_note="No entries logged in this window to audit.",
            ),
            executive_synthesis=ExecutiveSynthesisOutput(
                headline=f"No Daily-Log entries captured during {spec.label}",
                health_score=HealthScoreBreakdown(
                    overall=0,
                    execution=0,
                    focus=0,
                    pipeline_hygiene=0,
                    follow_through=0,
                    rationale="No daily log entries were present in the selected date window.",
                ),
                priority_actions=[],
                standup_talking_points=[f"No daily logs captured for {spec.label}."],
            ),
        )

    comp_by_ws = defaultdict(list)
    open_by_ws = defaultdict(list)
    for t in period_slice.completed_tasks:
        comp_by_ws[t.workstream].append(t)
    for t in period_slice.open_tasks:
        open_by_ws[t.workstream].append(t)

    all_ws = sorted(set(comp_by_ws.keys()) | set(open_by_ws.keys()))
    highlights: List[WorkstreamHighlight] = []
    for ws in all_ws:
        c_list = comp_by_ws[ws]
        o_list = open_by_ws[ws]
        stale = [t for t in o_list if t.rollover_days >= 3]
        if c_list and not stale:
            signal = "strong"
        elif c_list and stale:
            signal = "steady"
        elif stale:
            signal = "stalled"
        else:
            signal = "at_risk"

        highlights.append(
            WorkstreamHighlight(
                workstream=ws,
                status_signal=signal,
                summary=(
                    f"Completed {len(c_list)} task(s) with {len(o_list)} still open"
                    + (f" ({len(stale)} aging 3+ days)." if stale else ".")
                ),
                key_accomplishments=[t.description for t in c_list[:4]],
                unlogged_wins=[],
                carryover_risks=[f"{t.description} (day {t.rollover_days})" for t in stale],
            )
        )

    drift_items: List[PipelineDriftItem] = []
    for p in period_slice.pipeline:
        if p.days_since_update is not None and p.days_since_update >= 4:
            drift_items.append(
                PipelineDriftItem(
                    workstream=p.workstream,
                    issue=f"Pipeline row has not been updated in {p.days_since_update} day(s) (last updated {p.last_updated}).",
                    suggested_update=f"Review '{p.next_step}' and refresh Last Updated date in Active Projects Pipeline.",
                )
            )

    repeated: List[RepeatedTaskInsight] = []
    for t in period_slice.open_tasks:
        if t.rollover_days >= 3:
            dates = [
                e.date
                for e in sorted(period_slice.entries, key=lambda x: x.date)
                if any(et.normalized_key == t.normalized_key for et in e.tasks)
            ]
            repeated.append(
                RepeatedTaskInsight(
                    title=f"Chronic Rollover: {t.description}",
                    workstream=t.workstream,
                    improvement_type="process",
                    impact="high" if t.rollover_days >= 5 else "medium",
                    frequency_observation=f"Rolled over across {t.rollover_days} consecutive logged entries.",
                    evidence_dates=dates or [period_slice.entries[0].date],
                    root_cause="Task stayed broad or unscheduled across multiple daily cycles without dedicated calendar time.",
                    recommendation=f"Split '{t.description}' into a 25-minute first milestone or block a dedicated morning slot.",
                )
            )

    theme_keywords = {
        "Inbox Cleanup & Triage": ("inbox", "batching"),
        "Slide Deck & Presentation Prep": ("slide", "template"),
        "MBR & Governance Reporting": ("mbr", "automation"),
        "Newsletter Drafting & Distribution": ("newsletter", "template"),
        "FinOps Billing Reconciliation": ("finops", "automation"),
    }
    for label, (kw, imp_type) in theme_keywords.items():
        matched_dates = sorted(
            {
                e.date
                for e in (period_slice.entries + period_slice.historical_entries)
                if any(kw in sp.text.lower() for sp in e.scratchpad)
                or any(kw in t.description.lower() for t in e.tasks)
            }
        )
        period_dates = [d for d in matched_dates if spec.start_date.isoformat() <= d <= spec.end_date.isoformat()]
        if len(matched_dates) >= 2 and period_dates:
            repeated.append(
                RepeatedTaskInsight(
                    title=label,
                    workstream="Cross-Workstream",
                    improvement_type=imp_type,  # type: ignore[arg-type]
                    impact="medium",
                    frequency_observation=f"Appeared across {len(matched_dates)} logged day(s) including {len(period_dates)} in this period.",
                    evidence_dates=period_dates,
                    root_cause="Recurring operational work performed manually across multiple cycles.",
                    recommendation=f"Create a reusable checklist, starter template, or lightweight automation for {label.lower()}.",
                )
            )

    opportunities: List[MissedOpportunity] = []
    clue_patterns = [
        (r"\b(create agent|build a small adk agent|automate|reverse engineer|\?)\b", "untracked_idea", "medium"),
        (r"\b(collaborate|co-hosting|partner|opportunities|need .* sign-off|need .* approval|awaiting)\b", "dropped_followup", "high"),
        (r"\b(going forward|reference|template)\b", "strategic_opening", "medium"),
    ]
    seen_slugs = set()
    for entry in sorted(period_slice.entries, key=lambda e: e.date, reverse=True):
        candidates = [(sp.text, entry.date) for sp in entry.scratchpad] + [(b, entry.date) for b in entry.blockers]
        for text, dt in candidates:
            first_line = DEFAULT_REDACTOR.redact_text(text.splitlines()[0].strip()).text
            for pat, cat, sev in clue_patterns:
                if re.search(pat, first_line, re.IGNORECASE):
                    slug = _slugify(f"{dt}-{first_line[:35]}")
                    if slug in seen_slugs:
                        continue
                    seen_slugs.add(slug)
                    opportunities.append(
                        MissedOpportunity(
                            id_slug=slug,
                            title=first_line[:90] + ("…" if len(first_line) > 90 else ""),
                            workstream="General",
                            category=cat,  # type: ignore[arg-type]
                            severity=sev,  # type: ignore[arg-type]
                            evidence_date=dt,
                            evidence_quote=first_line[:180],
                            why_it_matters="Captured in notes/blockers without a matching tracked goal or confirmed closure.",
                            recommended_action=f"Follow up or promote to a tracked task: {first_line[:110]}",
                        )
                    )
                    break

    for t in period_slice.open_tasks:
        if t.rollover_days >= 3:
            slug = _slugify(f"stale-{t.workstream}-{t.description}")
            if slug not in seen_slugs:
                seen_slugs.add(slug)
                opportunities.append(
                    MissedOpportunity(
                        id_slug=slug,
                        title=f"Aging Commitment ({t.rollover_days}d): {t.description}",
                        workstream=t.workstream,
                        category="stale_commitment",
                        severity="high" if t.rollover_days >= 5 else "medium",
                        evidence_date=period_slice.entries[0].date,
                        evidence_quote=f"- [ ] **{t.workstream}:** {t.description} *(day {t.rollover_days})*",
                        why_it_matters="Multi-day rollovers erode execution velocity and risk missing stakeholder expectations.",
                        recommended_action=f"Complete, delegate, or rescope '{t.description}' in the next work session.",
                    )
                )

    sev_rank = {"high": 0, "medium": 1, "low": 2}
    opportunities.sort(key=lambda o: (sev_rank[o.severity], o.evidence_date))
    opportunities = opportunities[:8]

    exec_score = min(100, int(round(m.completion_rate_pct)))
    focus_days = sum(1 for e in period_slice.entries if e.focus.strip())
    focus_score = int(round((focus_days / max(len(period_slice.entries), 1)) * 100))
    hygiene_penalty = min(60, m.stale_tasks_count * 18 + len(drift_items) * 8)
    hygiene_score = max(25, 100 - hygiene_penalty)
    follow_penalty = min(55, sum(12 if o.severity == "high" else 6 for o in opportunities))
    follow_score = max(30, 100 - follow_penalty)
    overall = int(round(exec_score * 0.35 + focus_score * 0.2 + hygiene_score * 0.25 + follow_score * 0.2))

    priority_actions: List[NextPeriodAction] = []
    for idx, opp in enumerate(opportunities[:3]):
        priority_actions.append(
            NextPeriodAction(
                priority="P0" if idx == 0 and opp.severity == "high" else "P1",
                workstream=opp.workstream,
                action=opp.recommended_action,
                rationale=opp.why_it_matters,
            )
        )
    for rep in repeated[:2]:
        priority_actions.append(
            NextPeriodAction(
                priority="P2",
                workstream=rep.workstream,
                action=rep.recommendation,
                rationale=rep.frequency_observation,
            )
        )

    top_wins = [f"[{t.workstream}] {t.description}" for t in period_slice.completed_tasks[:5]]
    top_ws = Counter(t.workstream for t in period_slice.completed_tasks).most_common(2)
    ws_phrase = " & ".join(w for w, _ in top_ws) if top_ws else "active workstreams"

    return PeriodReport(
        period_id=spec.period_id,
        period_type=spec.period_type,
        label=spec.label,
        start_date=spec.start_date.isoformat(),
        end_date=spec.end_date.isoformat(),
        generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        model_used=model_label,
        agent_framework="Google ADK (offline deterministic mode)",
        metrics=m,
        completed_tasks=period_slice.completed_tasks,
        open_tasks=period_slice.open_tasks,
        pipeline=period_slice.pipeline,
        daily_entries=period_slice.entries,
        work_summary=WorkSummaryOutput(
            executive_summary=(
                f"Across {m.logged_days} logged day(s) in {spec.label}, you completed {m.completed_tasks_count} "
                f"tracked task(s) ({m.completion_rate_pct:.0f}% completion rate) with primary delivery in {ws_phrase}, "
                f"while carrying {m.open_tasks_count} open item(s) ({m.stale_tasks_count} aging 3+ days)."
            ),
            top_accomplishments=top_wins,
            workstream_highlights=highlights,
            pipeline_drift=drift_items,
        ),
        pattern_insights=PatternInsightsOutput(
            repeated_tasks=repeated[:6],
            workflow_observations=[
                WorkflowObservation(
                    theme="Logging Cadence & Scratchpad Depth",
                    observation=(
                        f"Captured {m.scratchpad_entries_count} timestamped scratchpad entries across "
                        f"{m.logged_days} logged day(s)."
                    ),
                    suggestion="Spend 3 minutes at end of day converting scratchpad follow-ups into tracked checkboxes.",
                )
            ],
        ),
        missed_opportunities=MissedOpportunitiesOutput(
            opportunities=opportunities,
            follow_through_note=(
                f"Flagged {len(opportunities)} candidate follow-up(s) or aging commitment(s) worth triaging."
            ),
        ),
        executive_synthesis=ExecutiveSynthesisOutput(
            headline=f"{m.completed_tasks_count} Tasks Delivered Across {ws_phrase}; {m.stale_tasks_count} Aging Item(s) Need Triage",
            health_score=HealthScoreBreakdown(
                overall=overall,
                execution=exec_score,
                focus=focus_score,
                pipeline_hygiene=hygiene_score,
                follow_through=follow_score,
                rationale=(
                    f"Completion rate at {m.completion_rate_pct:.0f}% across {m.logged_days} logged days; "
                    f"{m.stale_tasks_count} stale rollover(s) and {len(drift_items)} stale pipeline row(s) impacted hygiene."
                ),
            ),
            priority_actions=priority_actions[:5],
            standup_talking_points=(
                top_wins[:4]
                + (
                    [f"Carryover focus: {period_slice.open_tasks[0].description} (day {period_slice.open_tasks[0].rollover_days})"]
                    if period_slice.open_tasks
                    else []
                )
            ),
        ),
    )


async def _run_mock_with_memory_async(
    period_slice: PeriodSlice,
    memory_db_path: Optional[Path] = None,
) -> PeriodReport:
    tracer = get_tracer("daily-log-reporter.pipeline")
    log = get_logger("pipeline")
    start = time.perf_counter()
    with tracer.start_as_current_span(
        "period.analyze_deterministic",
        attributes=sanitize_span_attributes(
            {"period.id": period_slice.spec.period_id, "period.type": period_slice.spec.period_type}
        ),
    ):
        report = build_deterministic_report(period_slice)
        if period_slice.entries and memory_db_path is not None:
            memory_service = SqliteMemoryService(db_path=memory_db_path)
            consolidator = BackgroundMemoryConsolidator(memory_service)
            consolidator.schedule_consolidation(
                app_name=APP_NAME,
                user_id="daily_log_owner",
                report=report,
            )
            await consolidator.drain()
        latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
        log_intent_outcome(
            IntentOutcomeRecord(
                actor="DailyLogReportingPipeline",
                actor_type="pipeline",
                intent=f"Generate deterministic offline {period_slice.spec.period_type} report for {period_slice.spec.period_id}",
                outcome=f"Completed offline report with health={report.executive_synthesis.health_score.overall}/100.",
                status="succeeded",
                latency_ms=latency_ms,
                model="deterministic-offline",
                metadata={"period_id": period_slice.spec.period_id},
            ),
            logger=log,
        )
        return report


async def analyze_period_async(
    period_slice: PeriodSlice,
    model: Optional[str] = None,
    routing: Optional[ModelRoutingPolicy] = None,
    mock_llm: bool = False,
    session_db_path: Optional[Path] = None,
    memory_db_path: Optional[Path] = None,
) -> PeriodReport:
    """Async entry point for running either the Google ADK App or deterministic offline mode."""
    if mock_llm:
        return await _run_mock_with_memory_async(period_slice, memory_db_path=memory_db_path)

    effective_policy = routing or ModelRoutingPolicy()
    if model and routing is None:
        effective_policy = effective_policy.model_copy(
            update={"analysis_model": model, "synthesis_model": model}
        )
    report, _ = await run_adk_analysis_async(
        period_slice,
        routing=effective_policy,
        session_db_path=session_db_path,
        memory_db_path=memory_db_path,
    )
    return report


def analyze_period(
    period_slice: PeriodSlice,
    model: Optional[str] = None,
    routing: Optional[ModelRoutingPolicy] = None,
    mock_llm: bool = False,
    session_db_path: Optional[Path] = None,
    memory_db_path: Optional[Path] = None,
) -> PeriodReport:
    """Synchronous entry point for running either the Google ADK App or deterministic offline mode."""
    return asyncio.run(
        analyze_period_async(
            period_slice,
            model=model,
            routing=routing,
            mock_llm=mock_llm,
            session_db_path=session_db_path,
            memory_db_path=memory_db_path,
        )
    )
