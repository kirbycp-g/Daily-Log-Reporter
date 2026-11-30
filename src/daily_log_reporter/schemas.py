"""Pydantic schemas for Daily-Log parsing, ADK agent structured outputs, and web bundle."""

from __future__ import annotations

from typing import Dict, List, Literal, Optional
from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# 1. Deterministic Parsed Log Models
# ---------------------------------------------------------------------------

class TaskItem(BaseModel):
    workstream: str = Field(description="Workstream tag such as GCC, GTM, Governance, PSO, Tech-Skills, Other.")
    description: str = Field(description="Cleaned task description without workstream prefix or age tag.")
    completed: bool = Field(description="Whether the task checkbox is marked completed.")
    subtasks: List[str] = Field(default_factory=list, description="Nested child bullets or subtasks.")
    explicit_age_days: Optional[int] = Field(default=None, description="Explicit *(day N)* marker if present.")
    rollover_days: int = Field(default=1, description="Consecutive logged entries this task appeared open.")
    completed_date: Optional[str] = Field(default=None, description="ISO date when task was completed.")
    first_seen_date: Optional[str] = Field(default=None, description="ISO date when task was first seen in logs.")
    days_to_complete: Optional[int] = Field(default=None, description="Logged days from first appearance to completion.")
    normalized_key: str = Field(default="", description="Normalized deduplication key.")


class ScratchpadEntry(BaseModel):
    timestamp: Optional[str] = Field(default=None, description="Raw timestamp text such as '09:00' or '10:15 AM'.")
    hour_24: Optional[int] = Field(default=None, description="Parsed 24-hour clock hour (0-23) if available.")
    text: str = Field(description="Full scratchpad entry text including nested detail lines.")


class DailyEntryRecord(BaseModel):
    date: str = Field(description="ISO date YYYY-MM-DD.")
    weekday: str = Field(description="Weekday name, e.g., Monday.")
    focus: str = Field(default="", description="Today's Focus text excluding carryover blockquotes.")
    carryover_notes: List[str] = Field(default_factory=list, description="Carryover callout lines under Today's Focus.")
    tasks: List[TaskItem] = Field(default_factory=list, description="Top-level tasks recorded on this day.")
    scratchpad: List[ScratchpadEntry] = Field(default_factory=list, description="Timestamped progress & scratchpad entries.")
    blockers: List[str] = Field(default_factory=list, description="Non-empty items under Blockers & Carryover.")
    source_file: str = Field(default="", description="Relative path of source monthly log file.")


class PipelineItem(BaseModel):
    workstream: str
    current_focus: str
    next_step: str
    status: str
    last_updated: str = ""
    days_since_update: Optional[int] = None


class ProjectNoteSummary(BaseModel):
    filename: str
    title: str
    status: str = ""
    last_updated: str = ""
    excerpt: str = ""


class WorkstreamStats(BaseModel):
    workstream: str
    completed_count: int = 0
    open_count: int = 0
    stale_count: int = 0
    scratchpad_mentions: int = 0


class PeriodMetrics(BaseModel):
    logged_days: int = 0
    calendar_days: int = 0
    completed_tasks_count: int = 0
    open_tasks_count: int = 0
    stale_tasks_count: int = 0
    completion_rate_pct: float = 0.0
    scratchpad_entries_count: int = 0
    blockers_count: int = 0
    avg_days_to_complete: Optional[float] = None
    max_open_streak_days: int = 0
    workstream_breakdown: List[WorkstreamStats] = Field(default_factory=list)
    hourly_activity: Dict[str, int] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# 2. Google ADK Specialist Agent Structured Output Schemas
# ---------------------------------------------------------------------------

class WorkstreamHighlight(BaseModel):
    workstream: str = Field(description="Workstream name (e.g., GCC, GTM, Governance, PSO, Tech-Skills).")
    status_signal: Literal["strong", "steady", "at_risk", "stalled"] = Field(
        description="Health signal for this workstream during the period."
    )
    summary: str = Field(description="Concise 1-2 sentence synthesis of actual progress and momentum.")
    key_accomplishments: List[str] = Field(
        default_factory=list,
        description="Concrete wins from both completed checkboxes and scratchpad logs.",
    )
    unlogged_wins: List[str] = Field(
        default_factory=list,
        description="Real accomplishments mentioned in Progress & Scratchpad that were never tracked as checkboxes.",
    )
    carryover_risks: List[str] = Field(
        default_factory=list,
        description="Open or aging items threatening momentum in this workstream.",
    )


class PipelineDriftItem(BaseModel):
    workstream: str = Field(description="Workstream from Active Projects Pipeline.")
    issue: str = Field(description="Mismatch or staleness between pipeline table and actual daily logs.")
    suggested_update: str = Field(description="Recommended update to keep the Active Projects Pipeline accurate.")


class WorkSummaryOutput(BaseModel):
    executive_summary: str = Field(
        description="2-4 sentence executive overview of what was achieved, primary themes, and momentum."
    )
    top_accomplishments: List[str] = Field(
        default_factory=list,
        description="Top 3-6 highest-impact completed tasks or delivered milestones.",
    )
    workstream_highlights: List[WorkstreamHighlight] = Field(
        default_factory=list,
        description="Structured highlights grouped by workstream.",
    )
    pipeline_drift: List[PipelineDriftItem] = Field(
        default_factory=list,
        description="Detected staleness or misalignment in Active Projects Pipeline vs actual work.",
    )


class RepeatedTaskInsight(BaseModel):
    title: str = Field(description="Short, specific name of the repeated task or recurring workflow friction.")
    workstream: str = Field(default="General", description="Primary workstream or 'Cross-Workstream'.")
    improvement_type: Literal["automation", "template", "process", "batching", "delegation", "focus"] = Field(
        description="Primary lever for improvement."
    )
    impact: Literal["high", "medium", "low"] = Field(description="Expected leverage/time-savings impact.")
    frequency_observation: str = Field(
        description="How often or across how many days/entries this repeated pattern appeared."
    )
    evidence_dates: List[str] = Field(
        default_factory=list,
        description="Specific ISO dates (YYYY-MM-DD) from the logs supporting this pattern.",
    )
    root_cause: str = Field(description="Why this task keeps repeating, rolling over, or creating friction.")
    recommendation: str = Field(
        description="Concrete, actionable improvement (e.g., script, agent, reusable template, calendar block)."
    )


class WorkflowObservation(BaseModel):
    theme: str = Field(description="Short title of the work-pattern insight (e.g., Focus Alignment, Meeting Load).")
    observation: str = Field(description="Data-backed observation drawn directly from the work logs.")
    suggestion: str = Field(description="Practical adjustment to test in the next period.")


class PatternInsightsOutput(BaseModel):
    repeated_tasks: List[RepeatedTaskInsight] = Field(
        default_factory=list,
        description="Repeated tasks, chronic rollovers, and manual toil candidates for improvement or automation.",
    )
    workflow_observations: List[WorkflowObservation] = Field(
        default_factory=list,
        description="Broader behavioral, focus, energy, and workstream balance insights.",
    )


class MissedOpportunity(BaseModel):
    id_slug: str = Field(description="Short stable kebab-case identifier (e.g., 'vector-workload-agent').")
    title: str = Field(description="Clear, action-oriented headline for the missed or at-risk opportunity.")
    workstream: str = Field(default="General", description="Relevant workstream tag.")
    category: Literal[
        "untracked_idea",
        "dropped_followup",
        "strategic_opening",
        "stale_commitment",
        "pipeline_drift",
    ] = Field(description="Classification of the missed opportunity.")
    severity: Literal["high", "medium", "low"] = Field(description="Urgency / potential cost of leaving this unaddressed.")
    evidence_date: str = Field(description="ISO date (YYYY-MM-DD) where the clue appeared in the logs.")
    evidence_quote: str = Field(description="Brief verbatim or near-verbatim snippet from the log.")
    why_it_matters: str = Field(description="Strategic, relationship, or productivity impact of acting on this.")
    recommended_action: str = Field(description="Specific next step that can be pasted directly into Daily-Log.")


class MissedOpportunitiesOutput(BaseModel):
    opportunities: List[MissedOpportunity] = Field(
        default_factory=list,
        description="Missed opportunities, untracked ideas, dropped stakeholder follow-ups, and stale commitments.",
    )
    follow_through_note: str = Field(
        description="Concise 1-2 sentence assessment of follow-through quality during this period."
    )


class HealthScoreBreakdown(BaseModel):
    overall: int = Field(ge=0, le=100, description="Overall period health score (0-100).")
    execution: int = Field(ge=0, le=100, description="Task completion and delivery momentum (0-100).")
    focus: int = Field(ge=0, le=100, description="Alignment between Today's Focus and actual work (0-100).")
    pipeline_hygiene: int = Field(ge=0, le=100, description="Freshness of Active Projects Pipeline and low stale rollover (0-100).")
    follow_through: int = Field(ge=0, le=100, description="Capturing scratchpad commitments/ideas into tracked action (0-100).")
    rationale: str = Field(description="1-2 sentence transparent explanation of the score.")


class NextPeriodAction(BaseModel):
    priority: Literal["P0", "P1", "P2"] = Field(description="Priority tier.")
    workstream: str = Field(description="Target workstream tag.")
    action: str = Field(description="Concrete task phrasing ready to add to Daily-Log.")
    rationale: str = Field(description="Why doing this next creates the highest leverage.")


class ExecutiveSynthesisOutput(BaseModel):
    headline: str = Field(description="Punchy 8-14 word editorial headline capturing the essence of this period.")
    health_score: HealthScoreBreakdown
    priority_actions: List[NextPeriodAction] = Field(
        default_factory=list,
        description="Top 3-5 deduplicated, highest-leverage actions for the upcoming week/month.",
    )
    standup_talking_points: List[str] = Field(
        default_factory=list,
        description="3-6 concise bullet points ready for 1-1s, standups, or manager updates.",
    )


# ---------------------------------------------------------------------------
# 3. Published Report & Multi-Period Bundle Models
# ---------------------------------------------------------------------------

class PeriodReport(BaseModel):
    period_id: str = Field(description="Unique period ID such as '2026-W47' or '2026-11'.")
    period_type: Literal["weekly", "monthly"]
    label: str = Field(description="Human-readable label such as 'Week 47 · Nov 16–22, 2026' or 'November 2026'.")
    start_date: str
    end_date: str
    generated_at: str
    model_used: str
    agent_framework: str = "Google ADK"
    metrics: PeriodMetrics
    completed_tasks: List[TaskItem] = Field(default_factory=list)
    open_tasks: List[TaskItem] = Field(default_factory=list)
    pipeline: List[PipelineItem] = Field(default_factory=list)
    daily_entries: List[DailyEntryRecord] = Field(default_factory=list)
    work_summary: WorkSummaryOutput
    pattern_insights: PatternInsightsOutput
    missed_opportunities: MissedOpportunitiesOutput
    executive_synthesis: ExecutiveSynthesisOutput


class PeriodIndexEntry(BaseModel):
    period_id: str
    period_type: Literal["weekly", "monthly"]
    label: str
    start_date: str
    end_date: str
    logged_days: int
    completed_tasks_count: int
    open_tasks_count: int
    stale_tasks_count: int
    opportunities_count: int
    patterns_count: int
    health_score: int
    headline: str
    generated_at: str


class ReportsBundle(BaseModel):
    schema_version: str = "1.0"
    generated_at: str
    source_repo: str = "Daily-Log"
    index: List[PeriodIndexEntry] = Field(default_factory=list)
    reports: Dict[str, PeriodReport] = Field(default_factory=dict)
