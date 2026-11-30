"""Tests for Google ADK multi-agent pipeline topology, strategic routing, App config, and offline execution."""

from __future__ import annotations

import datetime
from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent
from google.adk.apps.app import App
from google.adk.models.google_llm import Gemini

from daily_log_reporter.agent import app as interactive_app
from daily_log_reporter.agent import root_agent
from daily_log_reporter.parser import parse_log_files_map, slice_period
from daily_log_reporter.periods import month_period_for_date, week_period_for_date
from daily_log_reporter.pipeline import (
    _is_failover_eligible_error,
    analyze_period,
    build_adk_reporting_app,
    build_adk_reporting_pipeline,
)
from daily_log_reporter.plugins import DailyLogGovernancePlugin
from daily_log_reporter.routing import ModelRoutingPolicy, select_routing_for_period
from daily_log_reporter.schemas import (
    ExecutiveSynthesisOutput,
    MissedOpportunitiesOutput,
    PatternInsightsOutput,
    WorkSummaryOutput,
)
from test_parser import SAMPLE_LOG


def test_adk_pipeline_topology_and_strategic_model_routing():
    policy = ModelRoutingPolicy(
        fast_model="gemini-3.5-flash-lite",
        analysis_model="gemini-3.8-flash",
        synthesis_model="gemini-3.1-pro",
        compaction_model="gemini-3.5-flash-lite",
    )
    pipeline = build_adk_reporting_pipeline(routing=policy)
    assert isinstance(pipeline, SequentialAgent)
    assert len(pipeline.sub_agents) == 2

    parallel_squad, synthesizer = pipeline.sub_agents
    assert isinstance(parallel_squad, ParallelAgent)
    assert isinstance(synthesizer, LlmAgent)
    assert synthesizer.output_schema is ExecutiveSynthesisOutput
    assert synthesizer.output_key == "executive_synthesis"
    assert isinstance(synthesizer.model, Gemini)
    assert synthesizer.model.model == "gemini-3.1-pro"
    assert synthesizer.model.retry_options is not None
    assert synthesizer.model.retry_options.attempts == 3
    assert 503 in synthesizer.model.retry_options.http_status_codes
    assert 429 in synthesizer.model.retry_options.http_status_codes

    assert len(parallel_squad.sub_agents) == 3
    names = [a.name for a in parallel_squad.sub_agents]
    assert names == [
        "WorkSummaryAgent",
        "PatternAndImprovementAgent",
        "MissedOpportunitiesAgent",
    ]
    # Strategic routing assigns fast tier to WorkSummaryAgent and analysis tier to specialist forensics
    for agent in parallel_squad.sub_agents:
        assert isinstance(agent.model, Gemini)
        assert agent.model.retry_options is not None
        assert 503 in agent.model.retry_options.http_status_codes
    models = [a.model.model for a in parallel_squad.sub_agents]
    assert models == ["gemini-3.5-flash-lite", "gemini-3.8-flash", "gemini-3.8-flash"]

    schemas = [a.output_schema for a in parallel_squad.sub_agents]
    assert schemas == [
        WorkSummaryOutput,
        PatternInsightsOutput,
        MissedOpportunitiesOutput,
    ]
    keys = [a.output_key for a in parallel_squad.sub_agents]
    assert keys == ["work_summary", "pattern_insights", "missed_opportunities"]


def test_adk_app_wraps_compaction_caching_resumability_and_governance_plugin():
    app, plugin = build_adk_reporting_app()
    assert isinstance(app, App)
    assert isinstance(plugin, DailyLogGovernancePlugin)
    assert app.events_compaction_config is not None
    assert app.context_cache_config is not None
    assert app.resumability_config is not None
    assert app.resumability_config.is_resumable is True
    assert len(app.plugins) == 1


def test_dynamic_routing_escalates_on_monthly_window():
    parsed = parse_log_files_map({"2026-11-log.md": SAMPLE_LOG}, ref_date=datetime.date(2026, 11, 22))
    w_slice = slice_period(parsed, week_period_for_date(datetime.date(2026, 11, 22)))
    m_slice = slice_period(parsed, month_period_for_date(datetime.date(2026, 11, 22)))

    w_route = select_routing_for_period(w_slice)
    m_route = select_routing_for_period(m_slice)
    assert w_route.synthesis_thinking_level == "LOW"
    assert m_route.synthesis_thinking_level == "MEDIUM"


def test_adk_root_agent_and_interactive_app_exposed():
    assert isinstance(root_agent, LlmAgent)
    assert root_agent.name == "DailyLogReporterAssistant"
    assert len(root_agent.tools) == 4
    assert isinstance(interactive_app, App)
    assert interactive_app.events_compaction_config is not None
    assert interactive_app.context_cache_config is not None
    assert interactive_app.resumability_config.is_resumable is True
    assert len(interactive_app.plugins) == 1


def test_mock_pipeline_end_to_end(tmp_path):
    parsed = parse_log_files_map(
        {"2026-11-log.md": SAMPLE_LOG},
        ref_date=datetime.date(2026, 11, 22),
    )
    spec = week_period_for_date(datetime.date(2026, 11, 22))
    p_slice = slice_period(parsed, spec)

    report = analyze_period(p_slice, mock_llm=True, memory_db_path=tmp_path / "memory.db")
    assert report.period_id == "2026-W47"
    assert report.metrics.completed_tasks_count == 2
    assert report.metrics.stale_tasks_count == 1
    assert len(report.work_summary.workstream_highlights) >= 2
    assert len(report.pattern_insights.repeated_tasks) >= 1
    assert len(report.missed_opportunities.opportunities) >= 1
    assert 0 <= report.executive_synthesis.health_score.overall <= 100
    assert len(report.executive_synthesis.standup_talking_points) >= 1


def test_empty_period_handled_cleanly():
    parsed = parse_log_files_map({"2026-11-log.md": SAMPLE_LOG})
    empty_spec = week_period_for_date(datetime.date(2026, 10, 1))
    p_slice = slice_period(parsed, empty_spec)

    report = analyze_period(p_slice, mock_llm=True)
    assert report.metrics.logged_days == 0
    assert report.executive_synthesis.health_score.overall == 0


def test_retry_and_cross_model_failover_detection():
    policy = ModelRoutingPolicy(
        fast_model="gemini-3.5-flash-lite",
        analysis_model="gemini-3.8-flash",
        synthesis_model="gemini-3.8-flash",
        fallback_model="gemini-3.5-flash-lite",
    )
    candidates = policy.failover_candidates()
    assert candidates == ["gemini-3.5-flash-lite", "gemini-flash-latest"]

    downgraded = policy.with_failover_model("gemini-3.5-flash-lite")
    assert downgraded.analysis_model == "gemini-3.5-flash-lite"
    assert downgraded.synthesis_model == "gemini-3.5-flash-lite"

    assert _is_failover_eligible_error(TimeoutError("period attempt exceeded 90s")) is True
    assert _is_failover_eligible_error(RuntimeError("503 UNAVAILABLE: This model is currently experiencing high demand.")) is True
    assert _is_failover_eligible_error(RuntimeError("429 RESOURCE_EXHAUSTED")) is True
    assert _is_failover_eligible_error(ExceptionGroup("parallel", [RuntimeError("503 UNAVAILABLE")])) is True
    assert _is_failover_eligible_error(ValueError("malformed pydantic schema")) is False
