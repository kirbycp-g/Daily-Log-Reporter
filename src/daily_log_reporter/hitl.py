"""Human-in-the-Loop (HITL) review gates for batch CLI and CI/CD report publishing."""

from __future__ import annotations

import datetime
import json
import sys
from pathlib import Path
from typing import Callable, List, Literal, Optional

from pydantic import BaseModel, Field

from daily_log_reporter.observability import (
    IntentOutcomeRecord,
    get_logger,
    log_intent_outcome,
)
from daily_log_reporter.schemas import PeriodReport

ApprovalPolicy = Literal["auto", "interactive", "strict"]


class ReviewTrigger(BaseModel):
    period_id: str
    severity: Literal["high", "medium"]
    trigger_type: Literal["high_severity_opportunity", "low_health_score", "guardrail_alert"]
    summary: str
    recommended_action: str


class ApprovalDecision(BaseModel):
    policy: ApprovalPolicy
    approved: bool
    requires_human_attention: bool
    decided_by: str
    decided_at: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )
    reason: str
    triggers: List[ReviewTrigger] = Field(default_factory=list)


class ReviewGate:
    """Evaluates generated reports for high-impact conditions requiring human oversight."""

    def __init__(
        self,
        *,
        policy: ApprovalPolicy = "auto",
        low_health_threshold: int = 60,
        pre_approved: bool = False,
        input_fn: Callable[[str], str] = input,
    ) -> None:
        self.policy = policy
        self.low_health_threshold = low_health_threshold
        self.pre_approved = pre_approved
        self._input_fn = input_fn
        self._log = get_logger("hitl")

    def inspect(
        self,
        reports: List[PeriodReport],
        guardrail_blocks: int = 0,
    ) -> List[ReviewTrigger]:
        triggers: List[ReviewTrigger] = []
        for rep in reports:
            hs = rep.executive_synthesis.health_score.overall
            if rep.metrics.logged_days > 0 and hs < self.low_health_threshold:
                triggers.append(
                    ReviewTrigger(
                        period_id=rep.period_id,
                        severity="high",
                        trigger_type="low_health_score",
                        summary=f"Period {rep.period_id} scored {hs}/100 (below threshold {self.low_health_threshold}).",
                        recommended_action="Review stale rollovers and missed opportunities before publishing.",
                    )
                )
            for opp in rep.missed_opportunities.opportunities:
                if opp.severity == "high":
                    triggers.append(
                        ReviewTrigger(
                            period_id=rep.period_id,
                            severity="high",
                            trigger_type="high_severity_opportunity",
                            summary=f"[{opp.workstream}] {opp.title} ({opp.evidence_date})",
                            recommended_action=opp.recommended_action,
                        )
                    )
        if guardrail_blocks > 0:
            triggers.append(
                ReviewTrigger(
                    period_id="pipeline",
                    severity="high",
                    trigger_type="guardrail_alert",
                    summary=f"{guardrail_blocks} guardrail block(s) occurred during report generation.",
                    recommended_action="Audit Daily-Log entries for suspicious prompt-injection text.",
                )
            )
        return triggers

    def evaluate(
        self,
        reports: List[PeriodReport],
        *,
        guardrail_blocks: int = 0,
        queue_out: Optional[Path] = None,
    ) -> ApprovalDecision:
        triggers = self.inspect(reports, guardrail_blocks=guardrail_blocks)
        needs_attention = len(triggers) > 0

        if not needs_attention:
            decision = ApprovalDecision(
                policy=self.policy,
                approved=True,
                requires_human_attention=False,
                decided_by="policy_engine",
                reason="No HITL escalation triggers fired.",
                triggers=[],
            )
        elif self.pre_approved:
            decision = ApprovalDecision(
                policy=self.policy,
                approved=True,
                requires_human_attention=True,
                decided_by="human_pre_approved",
                reason=f"Operator explicitly pre-approved publishing with {len(triggers)} review item(s).",
                triggers=triggers,
            )
        elif self.policy == "auto":
            decision = ApprovalDecision(
                policy=self.policy,
                approved=True,
                requires_human_attention=True,
                decided_by="auto_with_review_queue",
                reason=f"Published under 'auto' policy; queued {len(triggers)} high-priority item(s) for human review.",
                triggers=triggers,
            )
        elif self.policy == "strict":
            decision = ApprovalDecision(
                policy=self.policy,
                approved=False,
                requires_human_attention=True,
                decided_by="strict_hitl_gate",
                reason=(
                    f"Blocked publishing under 'strict' HITL policy due to {len(triggers)} trigger(s). "
                    "Review the HITL queue and re-run with --approve-hitl to publish."
                ),
                triggers=triggers,
            )
        else:
            # Interactive terminal HITL confirmation
            decision = self._prompt_operator(triggers)

        if queue_out is not None:
            queue_out.parent.mkdir(parents=True, exist_ok=True)
            queue_out.write_text(
                json.dumps(decision.model_dump(mode="json"), ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )

        log_intent_outcome(
            IntentOutcomeRecord(
                actor="HITLReviewGate",
                actor_type="pipeline",
                intent=f"Enforce '{self.policy}' human-in-the-loop approval policy prior to publishing",
                outcome=decision.reason,
                status="succeeded" if decision.approved else "awaiting_confirmation",
                metadata={"trigger_count": len(triggers), "approved": decision.approved},
            ),
            logger=self._log,
        )
        return decision

    def _prompt_operator(self, triggers: List[ReviewTrigger]) -> ApprovalDecision:
        if not sys.stdin.isatty() and self._input_fn is input:
            return ApprovalDecision(
                policy=self.policy,
                approved=False,
                requires_human_attention=True,
                decided_by="non_interactive_tty_guard",
                reason=(
                    "Interactive HITL approval requested in a non-interactive terminal. "
                    "Re-run interactively, pass --approve-hitl, or use --approval-policy auto."
                ),
                triggers=triggers,
            )

        summary_lines = [f"  - [{t.period_id}] ({t.trigger_type}) {t.summary}" for t in triggers[:8]]
        prompt_text = (
            f"\nHITL Review Required ({len(triggers)} item(s)):\n"
            + "\n".join(summary_lines)
            + "\nApprove publishing these reports? [y/N]: "
        )
        answer = self._input_fn(prompt_text).strip().lower()
        approved = answer in ("y", "yes", "approve")
        return ApprovalDecision(
            policy=self.policy,
            approved=approved,
            requires_human_attention=True,
            decided_by="interactive_human_operator",
            reason="Approved by human operator." if approved else "Rejected by human operator.",
            triggers=triggers,
        )
