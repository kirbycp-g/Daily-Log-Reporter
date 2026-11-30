"""Tests for Google ADK multi-agent pipeline structure and deterministic execution."""

from __future__ import annotations

import datetime
from google.adk.agents import LlmAgent, ParallelAgent, SequentialAgent

from daily_log_reporter.agent import root_agent
from daily_log_reporter.parser import parse_log_files_map, slice_period
from daily_log_reporter.periods import week_period_for_date
from daily_log_reporter.pipeline import analyze_period, build_adk_reporting_pipeline
from daily_log_reporter.schemas import (
    ExecutiveSynthesisOutput,
    MissedOpportunitiesOutput,
    PatternInsightsOutput,
    WorkSummaryOutput,
)
from test_parser import SAMPLE_LOG


def test_adk_pipeline_topology():
    pipeline = build_adk_reporting_pipeline(model="gemini-2.5-flash")
    assert isinstance(pipeline, SequentialAgent)
    assert len(pipeline.sub_agents) == 2

    parallel_squad, synthesizer = pipeline.sub_agents
    assert isinstance(parallel_squad, ParallelAgent)
    assert isinstance(synthesizer, LlmAgent)
    assert synthesizer.output_schema is ExecutiveSynthesisOutput
    assert synthesizer.output_key == "executive_synthesis"

    assert len(parallel_squad.sub_agents) == 3
    names = [a.name for a in parallel_squad.sub_agents]
    assert names == [
        "WorkSummaryAgent",
        "PatternAndImprovementAgent",
        "MissedOpportunitiesAgent",
    ]
    schemas = [a.output_schema for a in parallel_squad.sub_agents]
    assert schemas == [
        WorkSummaryOutput,
        PatternInsightsOutput,
        MissedOpportunitiesOutput,
    ]
    keys = [a.output_key for a in parallel_squad.sub_agents]
    assert keys == ["work_summary", "pattern_insights", "missed_opportunities"]


def test_adk_root_agent_exposed():
    assert isinstance(root_agent, LlmAgent)
    assert root_agent.name == "DailyLogReporterAssistant"
    assert len(root_agent.tools) == 1


def test_mock_pipeline_end_to_end():
    parsed = parse_log_files_map(
        {"2026-11-log.md": SAMPLE_LOG},
        ref_date=datetime.date(2026, 11, 22),
    )
    spec = week_period_for_date(datetime.date(2026, 11, 22))
    p_slice = slice_period(parsed, spec)

    report = analyze_period(p_slice, mock_llm=True)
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
