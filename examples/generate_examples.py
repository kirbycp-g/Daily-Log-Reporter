#!/usr/bin/env python3
"""Generate realistic, 100% synthetic example reports from examples/sample-daily-log/.

Uses the real deterministic parser (`load_daily_log_from_dir` + `slice_period`) for all
metrics, tasks, pipeline items, and daily timelines, paired with representative Google ADK
specialist-agent outputs so readers can inspect full-fidelity Weekly & Monthly examples
offline without requiring a live GEMINI_API_KEY.

Usage:
    python examples/generate_examples.py
    python examples/generate_examples.py --build-preview-site dist-demo
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
from pathlib import Path

from daily_log_reporter.builder import build_static_site, empty_bundle, merge_reports_into_bundle
from daily_log_reporter.markdown_export import export_markdown_reports
from daily_log_reporter.parser import load_daily_log_from_dir, slice_period
from daily_log_reporter.periods import resolve_target_periods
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

EXAMPLES_DIR = Path(__file__).resolve().parent
SAMPLE_LOG_DIR = EXAMPLES_DIR / "sample-daily-log"
REPORTS_DIR = EXAMPLES_DIR / "reports"
REPO_ROOT = EXAMPLES_DIR.parent
GENERATED_AT = "2026-11-30T18:00:00+00:00"
REF_DATE = datetime.date(2026, 11, 22)


def _example_agent_outputs(period_id: str):
    """Return representative Google ADK structured outputs grounded strictly in sample-daily-log."""
    if period_id == "2026-W45":
        return (
            WorkSummaryOutput(
                executive_summary=(
                    "Strong post-PTO ramp across 2 logged days: you initialized the November Daily-Log system, "
                    "delivered the November account newsletter on schedule, and submitted the quarterly security "
                    "compliance questionnaire ahead of deadline while carrying forward the API Gateway v2 RFC."
                ),
                top_accomplishments=[
                    "[Governance] Submitted quarterly security compliance questionnaire ahead of Friday EOD deadline (2026-11-06).",
                    "[GTM] Published and distributed the November account newsletter (2026-11-06).",
                    "[Tech-Skills] Initialized Daily-Log templates and Active Projects Pipeline (2026-11-05).",
                ],
                workstream_highlights=[
                    WorkstreamHighlight(
                        workstream="Governance",
                        status_signal="strong",
                        summary="Closed the high-stakes quarterly compliance questionnaire within 24 hours of returning from PTO.",
                        key_accomplishments=["Submit quarterly security compliance questionnaire"],
                        unlogged_wins=[],
                        carryover_risks=[],
                    ),
                    WorkstreamHighlight(
                        workstream="GTM",
                        status_signal="strong",
                        summary="Drafted and published the November account newsletter on time.",
                        key_accomplishments=["Publish November account newsletter"],
                        unlogged_wins=[],
                        carryover_risks=[],
                    ),
                    WorkstreamHighlight(
                        workstream="Platform",
                        status_signal="steady",
                        summary="API Gateway v2 security & rate-limit RFC remained open as compliance and newsletter took priority.",
                        key_accomplishments=[],
                        unlogged_wins=[],
                        carryover_risks=["Complete API Gateway v2 security & rate-limit RFC (carried into W46)"],
                    ),
                    WorkstreamHighlight(
                        workstream="Tech-Skills",
                        status_signal="strong",
                        summary="Stood up the structured monthly log template and Active Projects Pipeline.",
                        key_accomplishments=["Set up Daily-Log templates and Active Projects Pipeline"],
                        unlogged_wins=["Cleared post-PTO inbox down to under 60 messages on Nov 5."],
                        carryover_risks=[],
                    ),
                ],
                pipeline_drift=[],
            ),
            PatternInsightsOutput(
                repeated_tasks=[
                    RepeatedTaskInsight(
                        title="Back-to-Back Manual Inbox Triage Sessions",
                        workstream="Cross-Workstream",
                        improvement_type="batching",
                        impact="medium",
                        frequency_observation="Logged manual inbox cleanup on both logged days in Week 45.",
                        evidence_dates=["2026-11-05", "2026-11-06"],
                        root_cause="Post-PTO volume plus reactive email sorting without automated priority filters.",
                        recommendation="Create automated Gmail/mail routing rules for newsletters & automated alerts, and cap inbox triage to two 20-minute daily windows.",
                    ),
                    RepeatedTaskInsight(
                        title="Manual Monthly Newsletter Drafting",
                        workstream="GTM",
                        improvement_type="template",
                        impact="medium",
                        frequency_observation="Required dedicated drafting blocks across Nov 5 and Nov 6.",
                        evidence_dates=["2026-11-05", "2026-11-06"],
                        root_cause="Assembling monthly highlights manually rather than pulling from weekly summaries.",
                        recommendation="Feed the monthly Daily-Log summary directly into a reusable newsletter template.",
                    ),
                ],
                workflow_observations=[
                    WorkflowObservation(
                        theme="High Deadline Discipline Post-PTO",
                        observation="Both explicit blockers recorded on Nov 5 (newsletter and compliance questionnaire) were completed the very next day.",
                        suggestion="Keep listing 1–2 hard next-day commitments in Blockers & Carryover to anchor morning focus.",
                    )
                ],
            ),
            MissedOpportunitiesOutput(
                opportunities=[
                    MissedOpportunity(
                        id_slug="w45-api-rfc-timeblock",
                        title="API Gateway v2 RFC Had No Dedicated Deep-Work Block",
                        workstream="Platform",
                        category="stale_commitment",
                        severity="medium",
                        evidence_date="2026-11-06",
                        evidence_quote="- [ ] **Platform:** Complete API Gateway v2 security & rate-limit RFC",
                        why_it_matters="Deep architecture writing rarely finishes without a protected calendar block once operational work fills the day.",
                        recommended_action="Block 90 minutes early Monday to finalize the API Gateway v2 security & rate-limit RFC.",
                    )
                ],
                follow_through_note="Strong follow-through on both deadline-driven deliverables; only the deep-work RFC slipped into Week 46.",
            ),
            ExecutiveSynthesisOutput(
                headline="Fast Post-PTO Execution: Compliance & Newsletter Shipped Ahead of Deadline",
                health_score=HealthScoreBreakdown(
                    overall=86,
                    execution=75,
                    focus=95,
                    pipeline_hygiene=90,
                    follow_through=88,
                    rationale="75% task completion across 2 ramp days with zero stale items and crisp focus-to-execution alignment.",
                ),
                priority_actions=[
                    NextPeriodAction(
                        priority="P0",
                        workstream="Platform",
                        action="Finalize API Gateway v2 security & rate-limit RFC for architecture review",
                        rationale="Only open task carrying into Week 46 and prerequisite for Phase 1 rollout.",
                    ),
                    NextPeriodAction(
                        priority="P1",
                        workstream="Governance",
                        action="Start November MBR draft outline early in Week 46",
                        rationale="Avoids last-minute slide assembly crunch before executive review.",
                    ),
                ],
                standup_talking_points=[
                    "Submitted quarterly security compliance questionnaire ahead of Friday EOD deadline.",
                    "Published and distributed the November Northwind account newsletter.",
                    "Next focus: closing the API Gateway v2 security & rate-limit RFC and kicking off the November MBR draft.",
                ],
            ),
        )

    if period_id == "2026-W46":
        return (
            WorkSummaryOutput(
                executive_summary=(
                    "High technical and operational output across 3 logged days: you secured security approval on "
                    "the API Gateway v2 RFC, published the October cloud spend variance summary, kicked off the "
                    "November MBR deck, and configured your Python 3.12 + Google ADK environment. However, two "
                    "high-value Q1 opportunities from meeting scratchpads were never converted into tracked tasks."
                ),
                top_accomplishments=[
                    "[Platform] Secured security architecture approval on API Gateway v2 security & rate-limit RFC (2026-11-11).",
                    "[FinOps] Published October cloud spend variance summary across four projects (2026-11-13).",
                    "[Governance] Built November MBR draft deck structure and collected updates from five owners (2026-11-09–11).",
                    "[Tech-Skills] Configured Python 3.12 virtual environment and Google ADK starter repository (2026-11-09).",
                ],
                workstream_highlights=[
                    WorkstreamHighlight(
                        workstream="Platform",
                        status_signal="steady",
                        summary="Closed the API Gateway v2 RFC with security approval, though Cloud Reference Architecture updates started slipping.",
                        key_accomplishments=["Complete API Gateway v2 security & rate-limit RFC"],
                        unlogged_wins=["Paired with Priya on customer demo scripts (2026-11-11)."],
                        carryover_risks=["Update Cloud Reference Architecture matrix remained untouched across Nov 11–13."],
                    ),
                    WorkstreamHighlight(
                        workstream="FinOps",
                        status_signal="strong",
                        summary="Delivered October cloud spend variance report and flagged Q1 sandbox budget renewal early.",
                        key_accomplishments=["Publish October cloud spend variance summary"],
                        unlogged_wins=["Reviewed Q4 cost optimization wins in FinOps kickoff (2026-11-09)."],
                        carryover_risks=["Q1 sandbox budget renewal flagged in kickoff without a tracked owner/task."],
                    ),
                    WorkstreamHighlight(
                        workstream="Governance",
                        status_signal="steady",
                        summary="Structured the November MBR deck and gathered status across five workstreams; final draft carries into W47.",
                        key_accomplishments=["Create November MBR draft deck structure"],
                        unlogged_wins=[],
                        carryover_risks=["Complete November MBR final draft open entering delivery week."],
                    ),
                    WorkstreamHighlight(
                        workstream="Tech-Skills",
                        status_signal="strong",
                        summary="Prepared local Python 3.12 + Google ADK foundation for upcoming automation labs.",
                        key_accomplishments=["Configure Python 3.12 virtual environment and ADK starter repo"],
                        unlogged_wins=["Cut inbox backlog from 140 down to 38 messages (2026-11-13)."],
                        carryover_risks=[],
                    ),
                ],
                pipeline_drift=[
                    PipelineDriftItem(
                        workstream="Governance",
                        issue="Pipeline Last Updated date (2026-11-10) predates the Nov 11 status gathering across five workstreams.",
                        suggested_update="Refresh Governance Last Updated date once MBR final draft is locked.",
                    )
                ],
            ),
            PatternInsightsOutput(
                repeated_tasks=[
                    RepeatedTaskInsight(
                        title="Manual Cross-Team Status Gathering & Slide Copying for MBR",
                        workstream="Governance",
                        improvement_type="automation",
                        impact="high",
                        frequency_observation="Spent multiple blocks on Nov 9 and Nov 11 copying prior templates and chasing 5 owners manually.",
                        evidence_dates=["2026-11-09", "2026-11-11"],
                        root_cause="No standardized async Markdown status intake or automated deck generation pipeline.",
                        recommendation="Create a lightweight Markdown status form or script that compiles workstream updates directly into MBR slide notes.",
                    ),
                    RepeatedTaskInsight(
                        title="Manual Multi-Project FinOps Spreadsheet Reconciliation",
                        workstream="FinOps",
                        improvement_type="automation",
                        impact="high",
                        frequency_observation="Reconciled four project billing exports manually on Nov 13 after flagging variance work on Nov 9.",
                        evidence_dates=["2026-11-09", "2026-11-13"],
                        root_cause="Billing exports live in separate CSVs with no automated aggregation script.",
                        recommendation="Automate billing variance aggregation with a scheduled Python/BigQuery export script.",
                    ),
                ],
                workflow_observations=[
                    WorkflowObservation(
                        theme="Strong Strategic Signal Buried in Scratchpad Notes",
                        observation="Both the Q1 co-hosted GenAI workshop discussion and the slide-automation question lived only in scratchpad/blocker bullets.",
                        suggestion="Add a 5-minute Friday afternoon triage step to promote high-value scratchpad threads into tracked tasks or Long-Term Backlog.",
                    )
                ],
            ),
            MissedOpportunitiesOutput(
                opportunities=[
                    MissedOpportunity(
                        id_slug="w46-northwind-genai-workshop",
                        title="Co-Hosted Q1 GenAI Architecture Workshop with Northwind Platform Team",
                        workstream="GTM",
                        category="strategic_opening",
                        severity="high",
                        evidence_date="2026-11-13",
                        evidence_quote="discussed co-hosting a hands-on GenAI architecture workshop in Q1; strong executive appetite if we propose dates before December.",
                        why_it_matters="High-visibility executive engagement with a strict pre-December date window; never captured as a GTM task.",
                        recommended_action="Propose 2–3 Q1 workshop date options and draft agenda to Northwind platform leadership before Dec 1.",
                    ),
                    MissedOpportunity(
                        id_slug="w46-markdown-to-slides-automation",
                        title="Automate Slide-Deck Generation from Markdown Status Tables",
                        workstream="Tech-Skills",
                        category="untracked_idea",
                        severity="medium",
                        evidence_date="2026-11-13",
                        evidence_quote="Can we automate slide-deck generation directly from Markdown status tables?",
                        why_it_matters="Directly eliminates the recurring MBR and leadership status deck toil logged throughout the month.",
                        recommended_action="Add Markdown-to-Slides prototype to Long-Term Backlog and timebox a 1-hour spike.",
                    ),
                    MissedOpportunity(
                        id_slug="w46-q1-sandbox-budget-renewal",
                        title="Q1 Sandbox Budget Renewal Flagged Without Assigned Follow-Up",
                        workstream="FinOps",
                        category="dropped_followup",
                        severity="high",
                        evidence_date="2026-11-09",
                        evidence_quote="FinOps kickoff meeting: reviewed Q4 cost optimization wins and flagged Q1 sandbox budget renewal.",
                        why_it_matters="Budget approvals often stall over year-end holidays if not explicitly tracked with an approver and due date.",
                        recommended_action="Create a tracked FinOps task identifying the exact approver and deadline for Q1 sandbox budget renewal.",
                    ),
                ],
                follow_through_note="Solid delivery on planned tasks, but three strategic/financial threads from meeting notes lacked tracked follow-ups.",
            ),
            ExecutiveSynthesisOutput(
                headline="API Gateway RFC Approved & FinOps Published; Two Q1 Opportunities Need Capture",
                health_score=HealthScoreBreakdown(
                    overall=79,
                    execution=82,
                    focus=88,
                    pipeline_hygiene=78,
                    follow_through=68,
                    rationale="Strong technical delivery across Platform and FinOps, offset by untracked Q1 workshop and budget follow-ups.",
                ),
                priority_actions=[
                    NextPeriodAction(
                        priority="P0",
                        workstream="Governance",
                        action="Finalize and rehearse November MBR deck ahead of leadership delivery",
                        rationale="Immediate executive deliverable scheduled for Week 47.",
                    ),
                    NextPeriodAction(
                        priority="P0",
                        workstream="GTM",
                        action="Send Q1 co-hosted GenAI workshop date proposals to Northwind platform leads",
                        rationale="Pre-December decision window is closing quickly.",
                    ),
                    NextPeriodAction(
                        priority="P1",
                        workstream="FinOps",
                        action="Track Q1 sandbox budget approval owner and target sign-off date",
                        rationale="Prevents year-end approval bottlenecks.",
                    ),
                ],
                standup_talking_points=[
                    "API Gateway v2 security & rate-limit RFC passed security architecture review.",
                    "Published October cloud spend variance summary across four projects.",
                    "Strong Northwind appetite for a co-hosted Q1 GenAI workshop if we propose dates before December.",
                ],
            ),
        )

    if period_id == "2026-W47":
        return (
            WorkSummaryOutput(
                executive_summary=(
                    "High-impact delivery week across 4 logged days: you finalized and delivered the November MBR "
                    "to Northwind leadership, completed the quarterly architecture leadership slides, aligned the "
                    "Northwind training curriculum with Priya, and finished the Google ADK multi-agent lab. "
                    "Behind the scenes, you also reclaimed ~$1,800/mo in idle staging spend and fixed a staging "
                    "timeout—both unlogged as tasks—while one Platform task aged to day 6."
                ),
                top_accomplishments=[
                    "[Governance] Completed final draft and delivered November MBR to Northwind leadership with strong executive reception (2026-11-16 & 2026-11-18).",
                    "[Platform] Delivered architecture slides for quarterly leadership sync (2026-11-20).",
                    "[GTM] Reviewed and aligned Northwind training curriculum outline with Priya (2026-11-20).",
                    "[Tech-Skills] Completed Google ADK structured-output multi-agent lab with ParallelAgent & SequentialAgent (2026-11-22).",
                ],
                workstream_highlights=[
                    WorkstreamHighlight(
                        workstream="Governance",
                        status_signal="strong",
                        summary="Closed the November MBR cycle end-to-end with positive leadership feedback.",
                        key_accomplishments=[
                            "Complete November MBR final draft",
                            "Deliver November MBR presentation to Northwind leadership",
                        ],
                        unlogged_wins=["Completed dry-run MBR review with Alex to sharpen API Gateway v2 milestones (2026-11-16)."],
                        carryover_risks=["Leadership requested a persistent meeting-cadence reference slide not yet added as a task."],
                    ),
                    WorkstreamHighlight(
                        workstream="Platform",
                        status_signal="at_risk",
                        summary="Shipped quarterly architecture slides and fixed cluster issues, but Reference Architecture matrix stalled at day 6.",
                        key_accomplishments=["Prep architecture slides for quarterly leadership sync"],
                        unlogged_wins=[
                            "Resolved lingering staging timeout in the demo cluster (2026-11-20).",
                            "Mentored Sam on Terraform remote-state locking (2026-11-16).",
                        ],
                        carryover_risks=["Update Cloud Reference Architecture matrix (day 6 rollover with zero scratchpad progress)."],
                    ),
                    WorkstreamHighlight(
                        workstream="FinOps",
                        status_signal="at_risk",
                        summary="Delivered tangible unlogged cost savings, but Q1 sandbox budget sign-off remains blocked on Jordan.",
                        key_accomplishments=[],
                        unlogged_wins=["Identified and reconciled three idle staging clusters saving ~$1,800/mo (2026-11-18)."],
                        carryover_risks=["Jordan's sign-off on Q1 sandbox budget needed before Dec 5 to avoid RI renewal slip."],
                    ),
                    WorkstreamHighlight(
                        workstream="GTM",
                        status_signal="steady",
                        summary="Reviewed curriculum with Priya; sending the Q1 Workshop SOW draft to Elena carries over.",
                        key_accomplishments=["Review Northwind training curriculum outline with Priya"],
                        unlogged_wins=[],
                        carryover_risks=["Send Q1 Workshop SOW draft to Elena remains open."],
                    ),
                    WorkstreamHighlight(
                        workstream="Tech-Skills",
                        status_signal="strong",
                        summary="Finished the Google ADK structured-output lab and documented reusable multi-agent templates.",
                        key_accomplishments=["Complete Google ADK structured-output multi-agent lab"],
                        unlogged_wins=["Refined local VS Code snippets and tasks for faster logging (2026-11-22)."],
                        carryover_risks=[],
                    ),
                ],
                pipeline_drift=[
                    PipelineDriftItem(
                        workstream="Governance",
                        issue="Pipeline Next Step still reads 'Finalize November MBR deck & cadence slide' (Last Updated 2026-11-10), even though the November MBR was delivered on Nov 18.",
                        suggested_update="Update Governance to 'Prepare December MBR & add persistent meeting-cadence reference slide' with Last Updated 2026-11-22.",
                    ),
                    PipelineDriftItem(
                        workstream="FinOps",
                        issue="Pipeline row has not been updated since 2026-11-12 (10 days stale) and omits both the ~$1,800/mo idle cluster savings and the Dec 5 sign-off deadline.",
                        suggested_update="Update FinOps Next Step to 'Secure Jordan sign-off on Q1 sandbox budget before Dec 5' and record $1.8k/mo savings.",
                    ),
                ],
            ),
            PatternInsightsOutput(
                repeated_tasks=[
                    RepeatedTaskInsight(
                        title="Chronic Rollover: Update Cloud Reference Architecture Matrix",
                        workstream="Platform",
                        improvement_type="process",
                        impact="high",
                        frequency_observation="Rolled over 6 consecutive logged entries from Nov 11 through Nov 22 without a single scratchpad note.",
                        evidence_dates=["2026-11-16", "2026-11-18", "2026-11-20", "2026-11-22"],
                        root_cause="Scope is broad and unscheduled, making it easy to defer behind urgent meetings and MBR deliverables.",
                        recommendation="Split into 2 concrete sub-tasks (1. Draft API Gateway v2 row in 30 mins; 2. Peer-review with Priya) and protect a Tuesday 9 AM block.",
                    ),
                    RepeatedTaskInsight(
                        title="Manual Status Slide Updates Across Multiple Decks",
                        workstream="Cross-Workstream",
                        improvement_type="template",
                        impact="high",
                        frequency_observation="Logged 90 minutes updating three decks on Nov 20 plus earlier MBR slide edits on Nov 16 and Nov 18.",
                        evidence_dates=["2026-11-16", "2026-11-18", "2026-11-20"],
                        root_cause="Parallel slide decks (MBR, quarterly leadership, weekly sync) duplicate the same workstream status content.",
                        recommendation="Adopt a single canonical Markdown status table (or auto-generated weekly report) as the single source for all three decks, aligning with your Nov 20 1-1 agreement with Alex.",
                    ),
                    RepeatedTaskInsight(
                        title="Manual Billing CSV Exports for FinOps Anomaly Checks",
                        workstream="FinOps",
                        improvement_type="automation",
                        impact="high",
                        frequency_observation="Performed manually on Nov 13 (four projects) and again on Nov 18 (idle staging clusters).",
                        evidence_dates=["2026-11-18"],
                        root_cause="No automated anomaly alert or scheduled query pulling weekly cost deltas.",
                        recommendation="Use your new Google ADK template from Nov 22 to build the weekly FinOps cost-anomaly agent you sketched on Nov 18.",
                    ),
                ],
                workflow_observations=[
                    WorkflowObservation(
                        theme="High-Value Operational Wins Go Uncredited in Task Lists",
                        observation="Reclaiming ~$1,800/mo in idle staging spend, resolving a demo cluster timeout, and mentoring Sam appeared only in scratchpad notes—missing from standard checkbox rollups.",
                        suggestion="Continue reviewing agent-extracted unlogged wins before 1-1s so invisible impact shows up in leadership updates.",
                    )
                ],
            ),
            MissedOpportunitiesOutput(
                opportunities=[
                    MissedOpportunity(
                        id_slug="w47-jordan-q1-sandbox-deadline",
                        title="Jordan's Q1 Sandbox Budget Sign-Off Due Dec 5 (RI Renewal At Risk)",
                        workstream="FinOps",
                        category="dropped_followup",
                        severity="high",
                        evidence_date="2026-11-20",
                        evidence_quote="still need Jordan's sign-off on Q1 sandbox budget before Dec 5 or reserved instance renewal slips.",
                        why_it_matters="Appeared in Friday's blockers and Sunday's carryover banner, but is still NOT in Goals & Project Tasks—putting RI savings at risk.",
                        recommended_action="Send Jordan a 3-bullet approval request with Dec 5 RI deadline and schedule a 15-min escalation check-in if unsigned by Dec 1.",
                    ),
                    MissedOpportunity(
                        id_slug="w47-finops-adk-anomaly-agent",
                        title="Build Lightweight ADK Agent for Weekly FinOps Cost Anomalies",
                        workstream="FinOps",
                        category="untracked_idea",
                        severity="medium",
                        evidence_date="2026-11-18",
                        evidence_quote="Idea: build a small ADK agent to pull weekly FinOps cost anomalies automatically.",
                        why_it_matters="You just completed the Google ADK structured-output lab on Nov 22—perfect moment to convert this idea into a real time-saver.",
                        recommended_action="Scope a v1 FinOps cost-anomaly ADK agent using the ParallelAgent pattern from the Nov 22 lab.",
                    ),
                    MissedOpportunity(
                        id_slug="w47-mbr-cadence-reference-slide",
                        title="Add Persistent Meeting-Cadence Reference Slide Requested by Northwind Leadership",
                        workstream="Governance",
                        category="dropped_followup",
                        severity="medium",
                        evidence_date="2026-11-18",
                        evidence_quote="leadership loved the milestone view and requested a persistent meeting-cadence reference slide going forward.",
                        why_it_matters="Direct executive request from the MBR that was never added to Goals or the December MBR checklist.",
                        recommended_action="Add the persistent meeting-cadence reference slide to the master MBR template deck.",
                    ),
                    MissedOpportunity(
                        id_slug="w47-stale-ref-arch-matrix",
                        title="Aging Commitment (Day 6): Cloud Reference Architecture Matrix",
                        workstream="Platform",
                        category="stale_commitment",
                        severity="high",
                        evidence_date="2026-11-22",
                        evidence_quote="- [ ] **Platform:** Update Cloud Reference Architecture matrix *(day 6)*",
                        why_it_matters="Longest-aging task in the log; either needs a protected deep-work slot or explicit rescoping/delegation.",
                        recommended_action="Timebox 45 minutes Monday morning to complete Section 1 of the Cloud Reference Architecture matrix.",
                    ),
                ],
                follow_through_note="Strong delivery on MBR and slides, but 2 executive/financial follow-ups (Dec 5 budget sign-off and cadence slide) need immediate task promotion.",
            ),
            ExecutiveSynthesisOutput(
                headline="November MBR Delivered & $1.8k/mo Saved; Budget Sign-Off & Day-6 Matrix Need Action",
                health_score=HealthScoreBreakdown(
                    overall=78,
                    execution=84,
                    focus=88,
                    pipeline_hygiene=66,
                    follow_through=74,
                    rationale="Strong 71% completion rate plus major unlogged FinOps/Platform wins, pulled down by a 6-day stale rollover and 10-day stale pipeline rows.",
                ),
                priority_actions=[
                    NextPeriodAction(
                        priority="P0",
                        workstream="FinOps",
                        action="Secure Jordan's sign-off on Q1 sandbox budget ahead of Dec 5 RI renewal deadline",
                        rationale="Hard external financial deadline currently tracked only in carryover notes.",
                    ),
                    NextPeriodAction(
                        priority="P0",
                        workstream="Platform",
                        action="Split and complete first milestone of Cloud Reference Architecture matrix (day 6)",
                        rationale="Breaks the 6-day rollover streak and aligns with completed API Gateway v2 RFC.",
                    ),
                    NextPeriodAction(
                        priority="P1",
                        workstream="GTM",
                        action="Send Q1 Workshop SOW draft to Elena and propose Northwind co-hosted workshop dates",
                        rationale="Converts strong executive interest before December scheduling lock.",
                    ),
                    NextPeriodAction(
                        priority="P1",
                        workstream="Governance",
                        action="Add requested meeting-cadence reference slide to master MBR template and refresh Pipeline table",
                        rationale="Closes leadership feedback immediately while context is fresh.",
                    ),
                ],
                standup_talking_points=[
                    "Delivered November MBR to Northwind leadership; positive reception on milestone view (adding requested cadence reference slide next).",
                    "Reclaimed ~$1,800/mo in idle staging clusters during FinOps anomaly review and resolved staging demo cluster timeout.",
                    "Completed quarterly architecture slides, Northwind curriculum review with Priya, and Google ADK multi-agent lab.",
                    "Top risks next week: securing Jordan's Q1 sandbox budget sign-off before Dec 5 and closing the day-6 Reference Architecture matrix.",
                ],
            ),
        )

    # Monthly 2026-11 synthesis
    return (
        WorkSummaryOutput(
            executive_summary=(
                "Productive November across 9 logged days and 5 workstreams: you completed 12 tracked tasks "
                "(85.7% completion rate across the month), including the quarterly compliance submission, "
                "API Gateway v2 RFC approval, October FinOps variance report, November MBR delivery, and the "
                "Google ADK multi-agent lab. Scratchpad logs reveal significant extra operational value "
                "(~$1,800/mo idle cluster savings, staging cluster fix, Terraform mentoring), while exposing "
                "recurring manual slide/spreadsheet toil ripe for automation in December."
            ),
            top_accomplishments=[
                "[Governance] Completed quarterly compliance questionnaire (Nov 6) and delivered November MBR to Northwind leadership (Nov 18).",
                "[Platform] Secured security approval on API Gateway v2 RFC (Nov 11) and delivered quarterly architecture slides (Nov 20).",
                "[FinOps] Published October spend variance summary (Nov 13) and reclaimed ~$1,800/mo from three idle staging clusters (Nov 18).",
                "[GTM] Published November account newsletter (Nov 6) and aligned Northwind training curriculum outline with Priya (Nov 20).",
                "[Tech-Skills] Built Daily-Log templates (Nov 5) and completed Google ADK structured-output multi-agent lab (Nov 22).",
            ],
            workstream_highlights=[
                WorkstreamHighlight(
                    workstream="Governance",
                    status_signal="strong",
                    summary="100% completion across compliance submission and full November MBR lifecycle.",
                    key_accomplishments=[
                        "Submit quarterly security compliance questionnaire",
                        "Create, finalize, and deliver November MBR presentation",
                    ],
                    unlogged_wins=["Conducted MBR dry-run with Alex to tighten API Gateway v2 narrative (Nov 16)."],
                    carryover_risks=["Add requested meeting-cadence reference slide before December MBR."],
                ),
                WorkstreamHighlight(
                    workstream="Platform",
                    status_signal="steady",
                    summary="Strong architecture milestones shipped, but Cloud Reference Architecture matrix stalled for 6 consecutive logged days.",
                    key_accomplishments=[
                        "Complete API Gateway v2 security & rate-limit RFC",
                        "Prep architecture slides for quarterly leadership sync",
                    ],
                    unlogged_wins=[
                        "Resolved staging timeout in demo cluster (Nov 20).",
                        "Mentored Sam on Terraform remote-state locking (Nov 16).",
                        "Paired with Priya on customer demo scripts (Nov 11).",
                    ],
                    carryover_risks=["Update Cloud Reference Architecture matrix (day 6 rollover)."],
                ),
                WorkstreamHighlight(
                    workstream="FinOps",
                    status_signal="at_risk",
                    summary="Delivered monthly variance summary and $1.8k/mo savings, but Q1 sandbox budget approval faces a Dec 5 cliff.",
                    key_accomplishments=["Publish October cloud spend variance summary"],
                    unlogged_wins=["Reconciled and retired three idle staging clusters saving ~$1,800/mo (Nov 18)."],
                    carryover_risks=["Q1 sandbox budget sign-off from Jordan still untracked in task list ahead of Dec 5."],
                ),
                WorkstreamHighlight(
                    workstream="GTM",
                    status_signal="steady",
                    summary="Newsletter shipped and curriculum aligned; SOW draft to Elena and Q1 co-hosted GenAI workshop dates remain open.",
                    key_accomplishments=[
                        "Publish November account newsletter",
                        "Review Northwind training curriculum outline with Priya",
                    ],
                    unlogged_wins=[],
                    carryover_risks=[
                        "Send Q1 Workshop SOW draft to Elena.",
                        "Propose Q1 co-hosted GenAI workshop dates before December.",
                    ],
                ),
                WorkstreamHighlight(
                    workstream="Tech-Skills",
                    status_signal="strong",
                    summary="Completed full progression from Daily-Log setup to Python 3.12 + Google ADK multi-agent lab.",
                    key_accomplishments=[
                        "Set up Daily-Log templates and Active Projects Pipeline",
                        "Configure Python 3.12 venv and ADK starter repo",
                        "Complete Google ADK structured-output multi-agent lab",
                    ],
                    unlogged_wins=["Tuned VS Code snippets and tasks for zero-friction daily logging (Nov 22)."],
                    carryover_risks=[],
                ),
            ],
            pipeline_drift=[
                PipelineDriftItem(
                    workstream="Governance",
                    issue="Pipeline still lists November MBR finalization (Last Updated 2026-11-10) despite delivery on Nov 18.",
                    suggested_update="Roll forward to December MBR prep & master cadence slide.",
                ),
                PipelineDriftItem(
                    workstream="FinOps",
                    issue="Pipeline has not been updated since 2026-11-12 and lacks the Dec 5 RI renewal deadline.",
                    suggested_update="Add Dec 5 deadline for Jordan's Q1 sandbox sign-off and note $1,800/mo cluster savings.",
                ),
            ],
        ),
        PatternInsightsOutput(
            repeated_tasks=[
                RepeatedTaskInsight(
                    title="Recurring Manual Slide Assembly Across MBR, Leadership & Weekly Decks",
                    workstream="Cross-Workstream",
                    improvement_type="automation",
                    impact="high",
                    frequency_observation="Consumed dedicated blocks across 5 days in November (Nov 9, 11, 16, 18, 20).",
                    evidence_dates=["2026-11-09", "2026-11-11", "2026-11-16", "2026-11-18", "2026-11-20"],
                    root_cause="Status updates are manually copied between Markdown logs and three separate slide decks.",
                    recommendation="Standardize a single monthly Markdown status table (aligning with Alex's Nov 20 1-1) and script Markdown-to-slide bullet generation.",
                ),
                RepeatedTaskInsight(
                    title="Manual FinOps CSV Billing Reconciliation",
                    workstream="FinOps",
                    improvement_type="automation",
                    impact="high",
                    frequency_observation="Repeated across both October variance reporting (Nov 13) and idle cluster audit (Nov 18).",
                    evidence_dates=["2026-11-13", "2026-11-18"],
                    root_cause="Manual multi-project CSV downloads instead of automated anomaly detection.",
                    recommendation="Build a scheduled Google ADK FinOps anomaly agent using your Nov 22 structured-output pattern.",
                ),
                RepeatedTaskInsight(
                    title="Frequent Reactive Inbox Triage Blocks",
                    workstream="Cross-Workstream",
                    improvement_type="batching",
                    impact="medium",
                    frequency_observation="Logged major inbox cleanup sessions in all three weeks (Nov 5, 6, 13, 20).",
                    evidence_dates=["2026-11-05", "2026-11-06", "2026-11-13", "2026-11-20"],
                    root_cause="Automated notifications and newsletters accumulate between deep-work days, forcing 60–90 min batch cleanups.",
                    recommendation="Add inbox auto-labeling rules for automated notifications and reserve two fixed 15-minute daily triage windows.",
                ),
                RepeatedTaskInsight(
                    title="Chronic Rollover on Broad Architecture Documentation",
                    workstream="Platform",
                    improvement_type="process",
                    impact="high",
                    frequency_observation="'Update Cloud Reference Architecture matrix' rolled over 6 consecutive entries (Nov 11–22).",
                    evidence_dates=["2026-11-11", "2026-11-13", "2026-11-16", "2026-11-18", "2026-11-20", "2026-11-22"],
                    root_cause="Unbounded documentation task competing against deadline-driven deliverables without a protected morning block.",
                    recommendation="Enforce a rule: any task hitting *(day 3)* must be decomposed into a 30-minute first slice on the next morning's calendar.",
                ),
            ],
            workflow_observations=[
                WorkflowObservation(
                    theme="Morning Execution Window Produces Highest Leverage",
                    observation="Over half of timestamped deep-work milestones occurred between 09:00 and 11:30, while afternoons skew toward meetings and inbox triage.",
                    suggestion="Guard 09:00–11:00 Tue/Thu exclusively for chronic rollover or architecture tasks.",
                ),
                WorkflowObservation(
                    theme="Gap Between Scratchpad Ideas and Tracked Goals",
                    observation="Three high-value ideas/requests captured in scratchpad or blockers never migrated into Goals or Long-Term Backlog.",
                    suggestion="Run a 5-minute Friday log review to convert scratchpad action items into checkboxes before closing the week.",
                ),
            ],
        ),
        MissedOpportunitiesOutput(
            opportunities=[
                MissedOpportunity(
                    id_slug="m11-jordan-q1-sandbox-signoff",
                    title="Q1 Sandbox Budget Sign-Off Due Dec 5 (RI Renewal At Risk)",
                    workstream="FinOps",
                    category="dropped_followup",
                    severity="high",
                    evidence_date="2026-11-20",
                    evidence_quote="still need Jordan's sign-off on Q1 sandbox budget before Dec 5 or reserved instance renewal slips.",
                    why_it_matters="First flagged Nov 9 and escalated Nov 20, yet still untracked in Goals & Project Tasks with less than two weeks left.",
                    recommended_action="Send Jordan a crisp sign-off request highlighting the Dec 5 RI renewal impact and track it as a P0 FinOps task.",
                ),
                MissedOpportunity(
                    id_slug="m11-northwind-q1-genai-workshop",
                    title="Co-Hosted Q1 GenAI Architecture Workshop Window Closing Before December",
                    workstream="GTM",
                    category="strategic_opening",
                    severity="high",
                    evidence_date="2026-11-13",
                    evidence_quote="discussed co-hosting a hands-on GenAI architecture workshop in Q1; strong executive appetite if we propose dates before December.",
                    why_it_matters="High-impact account expansion opportunity mentioned once on Nov 13 with no follow-up logged in Week 47.",
                    recommended_action="Email Northwind platform leads with 3 proposed Q1 workshop dates and link to the Workshop SOW draft.",
                ),
                MissedOpportunity(
                    id_slug="m11-ref-arch-matrix-stale",
                    title="Aging Commitment (Day 6): Cloud Reference Architecture Matrix",
                    workstream="Platform",
                    category="stale_commitment",
                    severity="high",
                    evidence_date="2026-11-22",
                    evidence_quote="- [ ] **Platform:** Update Cloud Reference Architecture matrix *(day 6)*",
                    why_it_matters="Carried through two full weeks without logged progress; risks becoming outdated relative to API Gateway v2.",
                    recommended_action="Block 60 minutes early Monday to update the API Gateway v2 & FinOps sections of the matrix.",
                ),
                MissedOpportunity(
                    id_slug="m11-finops-anomaly-agent",
                    title="Untracked Automation Idea: Weekly FinOps Cost Anomaly ADK Agent",
                    workstream="FinOps",
                    category="untracked_idea",
                    severity="medium",
                    evidence_date="2026-11-18",
                    evidence_quote="Idea: build a small ADK agent to pull weekly FinOps cost anomalies automatically.",
                    why_it_matters="Directly pairs your Nov 22 Google ADK skills with recurring monthly FinOps reconciliation toil.",
                    recommended_action="Add 'Prototype weekly FinOps cost-anomaly ADK agent' to Tech-Skills / FinOps backlog.",
                ),
                MissedOpportunity(
                    id_slug="m11-mbr-cadence-reference-slide",
                    title="Executive Request: Persistent Meeting-Cadence Reference Slide for MBR",
                    workstream="Governance",
                    category="dropped_followup",
                    severity="medium",
                    evidence_date="2026-11-18",
                    evidence_quote="leadership loved the milestone view and requested a persistent meeting-cadence reference slide going forward.",
                    why_it_matters="Quick win requested directly by Northwind leadership during the Nov 18 MBR.",
                    recommended_action="Create the reusable meeting-cadence reference slide in the master MBR template deck.",
                ),
                MissedOpportunity(
                    id_slug="m11-markdown-to-slides-idea",
                    title="Untracked Idea: Generate Status Slides Directly from Markdown Tables",
                    workstream="Tech-Skills",
                    category="untracked_idea",
                    severity="low",
                    evidence_date="2026-11-13",
                    evidence_quote="Can we automate slide-deck generation directly from Markdown status tables?",
                    why_it_matters="Could reclaim 2–3 hours per month across MBR, weekly, and quarterly decks.",
                    recommended_action="Capture in Long-Term Backlog & Ideas and evaluate Google Slides API / Marp prototype in December.",
                ),
            ],
            follow_through_note="Strong 85.7% task execution across November, with clear upside from capturing strategic meeting threads and automation ideas before they cool off.",
        ),
        ExecutiveSynthesisOutput(
            headline="86% Monthly Execution Across 5 Workstreams; Automate Slide & FinOps Toil Next",
            health_score=HealthScoreBreakdown(
                overall=80,
                execution=86,
                focus=89,
                pipeline_hygiene=70,
                follow_through=74,
                rationale="High delivery volume (12 completed tasks + $1.8k/mo unlogged FinOps savings), moderated by one 6-day stale rollover, stale pipeline rows, and two urgent Q1 follow-ups.",
            ),
            priority_actions=[
                NextPeriodAction(
                    priority="P0",
                    workstream="FinOps",
                    action="Secure Jordan's Q1 sandbox budget sign-off before Dec 5 RI renewal deadline",
                    rationale="Immediate financial deadline currently missing from tracked Goals.",
                ),
                NextPeriodAction(
                    priority="P0",
                    workstream="GTM",
                    action="Send Q1 Workshop SOW draft to Elena and propose Northwind co-hosted GenAI workshop dates",
                    rationale="Closes two high-value Q1 account expansion threads before December lock.",
                ),
                NextPeriodAction(
                    priority="P1",
                    workstream="Platform",
                    action="Timebox and complete Cloud Reference Architecture matrix (day 6 rollover)",
                    rationale="Eliminates the only chronic rollover item in the monthly log.",
                ),
                NextPeriodAction(
                    priority="P1",
                    workstream="Governance",
                    action="Add persistent meeting-cadence reference slide to MBR template and refresh Pipeline dates",
                    rationale="Fulfills Nov 18 executive feedback and restores pipeline hygiene.",
                ),
                NextPeriodAction(
                    priority="P2",
                    workstream="Tech-Skills",
                    action="Prototype weekly FinOps cost-anomaly ADK agent using Nov 22 multi-agent pattern",
                    rationale="Turns newly acquired ADK skills into recurring monthly time savings.",
                ),
            ],
            standup_talking_points=[
                "Closed 12/14 tracked November work items (86%), including compliance submission, API Gateway v2 RFC approval, and November MBR delivery.",
                "Delivered ~$1,800/mo in additional cloud savings by retiring idle staging clusters and resolved demo cluster staging latency.",
                "Completed Google ADK multi-agent lab and identified two high-ROI December automations (FinOps anomaly agent & standardized status slides).",
                "Immediate December priorities: Jordan's Dec 5 Q1 sandbox sign-off, Northwind Q1 workshop dates/SOW, and closing the Reference Architecture matrix.",
            ],
        ),
    )


def _strip_esm_syntax(js_source: str) -> str:
    """Remove top-level ES module import/export keywords for IIFE standalone bundling."""
    without_imports = re.sub(
        r"^\s*import\s+(?:[\s\S]*?)\s+from\s+['\"][^'\"]+['\"];?\s*$",
        "",
        js_source,
        flags=re.MULTILINE,
    )
    return re.sub(r"^(\s*)export\s+(?=(?:async\s+)?(?:function|const|let|var|class)\b)", r"\1", without_imports, flags=re.MULTILINE)


def build_standalone_example_html(bundle_dict: dict, site_dir: Path, out_html: Path) -> Path:
    """Compile site/ assets + synthetic bundle into a single double-clickable HTML file."""
    index_html = (site_dir / "index.html").read_text(encoding="utf-8")
    styles_css = (site_dir / "styles.css").read_text(encoding="utf-8")
    crypto_js = _strip_esm_syntax((site_dir / "crypto.js").read_text(encoding="utf-8"))
    charts_js = _strip_esm_syntax((site_dir / "charts.js").read_text(encoding="utf-8"))
    app_js = _strip_esm_syntax((site_dir / "app.js").read_text(encoding="utf-8"))

    # Escape </script sequences safely for inline HTML embedding
    safe_json = json.dumps(bundle_dict, ensure_ascii=False).replace("</", "<\\/")

    inline_script = f"""<script>
window.__PRELOADED_EXAMPLE_BUNDLE__ = {safe_json};

const {{ decryptReportEnvelope }} = (() => {{
{crypto_js}
return {{ decryptReportEnvelope }};
}})();

const {{
  renderHourlyActivityChart,
  renderScoreRing,
  renderTrendChart,
  renderWorkstreamChart,
}} = (() => {{
{charts_js}
return {{
  renderHourlyActivityChart,
  renderScoreRing,
  renderTrendChart,
  renderWorkstreamChart,
}};
}})();

(() => {{
{app_js}
}})();
</script>"""

    rendered = index_html.replace(
        '<link rel="stylesheet" href="./styles.css" />',
        f"<style>\n{styles_css}\n</style>",
    ).replace(
        '<script type="module" src="./app.js"></script>',
        inline_script,
    ).replace(
        "<title>Daily-Log Reporter — Weekly &amp; Monthly Intelligence</title>",
        "<title>Daily-Log Reporter — Interactive Example Report (GitHub Pages Preview)</title>",
    )

    out_html.parent.mkdir(parents=True, exist_ok=True)
    out_html.write_text(rendered, encoding="utf-8")
    return out_html


def build_examples(preview_site_dir: Path | None = None) -> None:
    parsed = load_daily_log_from_dir(SAMPLE_LOG_DIR, ref_date=REF_DATE)
    logged_dates = [datetime.date.fromisoformat(e.date) for e in parsed.entries]
    specs = resolve_target_periods("backfill_all", ref_date=REF_DATE, logged_dates=logged_dates)

    reports = []
    for spec in specs:
        p_slice = slice_period(parsed, spec)
        work_summary, pattern_insights, missed_opps, synthesis = _example_agent_outputs(spec.period_id)
        reports.append(
            PeriodReport(
                period_id=spec.period_id,
                period_type=spec.period_type,
                label=spec.label,
                start_date=spec.start_date.isoformat(),
                end_date=spec.end_date.isoformat(),
                generated_at=GENERATED_AT,
                model_used="gemini-2.5-flash (example)",
                agent_framework="Google ADK",
                metrics=p_slice.metrics,
                completed_tasks=p_slice.completed_tasks,
                open_tasks=p_slice.open_tasks,
                pipeline=p_slice.pipeline,
                daily_entries=p_slice.entries,
                work_summary=work_summary,
                pattern_insights=pattern_insights,
                missed_opportunities=missed_opps,
                executive_synthesis=synthesis,
            )
        )

    bundle = merge_reports_into_bundle(empty_bundle(source_repo="examples/sample-daily-log"), reports)
    # Use deterministic timestamp for clean diffs
    bundle = bundle.model_copy(update={"generated_at": GENERATED_AT})

    written = export_markdown_reports(
        bundle,
        REPORTS_DIR,
        archive_note=(
            "These are synthetic example reports generated from [`../sample-daily-log/2026-11-log.md`](../sample-daily-log/2026-11-log.md). "
            "Open [`../example-report.html`](../example-report.html) in any browser to explore the standalone interactive GitHub Pages preview, "
            "or inspect [`sample-bundle.json`](./sample-bundle.json)."
        ),
    )
    bundle_dict = bundle.model_dump(mode="json")
    sample_json = REPORTS_DIR / "sample-bundle.json"
    sample_json.write_text(
        json.dumps(bundle_dict, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    example_html = build_standalone_example_html(
        bundle_dict=bundle_dict,
        site_dir=REPO_ROOT / "site",
        out_html=EXAMPLES_DIR / "example-report.html",
    )
    print(
        f"Wrote {len(written)} Markdown file(s), {sample_json.relative_to(REPO_ROOT)}, "
        f"and {example_html.relative_to(REPO_ROOT)}"
    )

    if preview_site_dir is not None:
        build_static_site(
            bundle=bundle,
            site_template_dir=REPO_ROOT / "site",
            output_dir=preview_site_dir,
            allow_unencrypted=True,
        )
        print(f"Built local unencrypted demo site in {preview_site_dir}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate synthetic example reports in examples/reports/.")
    parser.add_argument(
        "--build-preview-site",
        type=Path,
        default=None,
        help="Optional directory (e.g. .local-preview/demo) to also build a runnable local demo dashboard.",
    )
    args = parser.parse_args()
    build_examples(preview_site_dir=args.build_preview_site)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
