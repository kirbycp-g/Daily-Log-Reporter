"""Strategic multi-model routing policy for Google ADK agents.

Routes each specialist agent to the right cost/latency/reasoning tier instead of
running a single homogeneous model across every task:
  - Fast / Low-Cost Tier (`fast_model`):
      WorkSummaryAgent (structured extraction) & ADK EventsCompactionConfig summarizer.
  - Analytical Specialist Tier (`analysis_model`):
      PatternAndImprovementAgent & MissedOpportunitiesAgent (forensic log analysis).
  - Executive Reasoning Tier (`synthesis_model`):
      ExecutiveSynthesizerAgent (cross-agent conflict resolution, scoring & prioritization),
      dynamically escalating thinking depth for dense monthly windows.
"""

from __future__ import annotations

import os
from typing import Literal, Optional

from google.genai import types
from pydantic import BaseModel, Field

from daily_log_reporter.observability import get_logger
from daily_log_reporter.parser import PeriodSlice

DEFAULT_FAST_MODEL = "gemini-3.5-flash-lite"
DEFAULT_ANALYSIS_MODEL = "gemini-3.8-flash"
DEFAULT_SYNTHESIS_MODEL = "gemini-3.8-flash"
DEFAULT_COMPACTION_MODEL = "gemini-3.5-flash-lite"
DEFAULT_FALLBACK_MODEL = "gemini-flash-latest"

ThinkingLevelName = Literal["LOW", "MEDIUM", "HIGH"]


class ModelRoutingPolicy(BaseModel):
    """Per-role model and reasoning budget assignments across the multi-agent pipeline."""

    fast_model: str = Field(
        default_factory=lambda: os.environ.get("GEMINI_FAST_MODEL", DEFAULT_FAST_MODEL),
        description="High-speed, low-cost model for extraction, summary, and compaction.",
    )
    analysis_model: str = Field(
        default_factory=lambda: os.environ.get("GEMINI_ANALYSIS_MODEL", DEFAULT_ANALYSIS_MODEL),
        description="Balanced specialist model for pattern detection & missed-opportunity forensics.",
    )
    synthesis_model: str = Field(
        default_factory=lambda: os.environ.get("GEMINI_SYNTHESIS_MODEL", DEFAULT_SYNTHESIS_MODEL),
        description="High-reasoning model for executive synthesis, scoring & prioritization.",
    )
    compaction_model: str = Field(
        default_factory=lambda: os.environ.get("GEMINI_COMPACTION_MODEL", DEFAULT_COMPACTION_MODEL),
        description="Economical model for ADK LlmEventSummarizer event compaction.",
    )
    fallback_model: str = Field(
        default_factory=lambda: os.environ.get("GEMINI_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL),
        description="Fallback model alias if a pinned model tier is unavailable.",
    )
    analysis_thinking_level: ThinkingLevelName = "LOW"
    synthesis_thinking_level: ThinkingLevelName = "MEDIUM"
    temperature: float = 0.2

    def describe(self) -> str:
        """Compact summary label persisted in report metadata."""
        return (
            f"routed(fast={self.fast_model}, analysis={self.analysis_model}, "
            f"synthesis={self.synthesis_model}[{self.synthesis_thinking_level.lower()}])"
        )


def build_generate_config(
    temperature: float = 0.2,
    thinking_level: Optional[ThinkingLevelName] = None,
) -> types.GenerateContentConfig:
    """Create a GenerateContentConfig with optional Gemini ThinkingConfig when supported."""
    kwargs = {"temperature": temperature}
    if thinking_level and hasattr(types, "ThinkingConfig"):
        try:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=thinking_level)  # type: ignore[arg-type]
        except Exception:
            # Older google-genai versions or models without thinking_level stay cleanly compatible
            pass
    return types.GenerateContentConfig(**kwargs)


def select_routing_for_period(
    period_slice: PeriodSlice,
    base_policy: Optional[ModelRoutingPolicy] = None,
) -> ModelRoutingPolicy:
    """Dynamically adapt reasoning tiers based on period type and log density."""
    policy = (base_policy or ModelRoutingPolicy()).model_copy(deep=True)
    m = period_slice.metrics

    is_high_complexity = (
        period_slice.spec.period_type == "monthly"
        or m.logged_days >= 8
        or m.scratchpad_entries_count >= 25
    )

    if is_high_complexity:
        policy.analysis_thinking_level = "MEDIUM"
        policy.synthesis_thinking_level = "HIGH"
    else:
        policy.analysis_thinking_level = "LOW"
        policy.synthesis_thinking_level = "MEDIUM"

    get_logger("routing").info(
        "Selected strategic model routing policy for period.",
        extra={
            "event": "model_routing_selected",
            "period_id": period_slice.spec.period_id,
            "details": {
                "period_type": period_slice.spec.period_type,
                "high_complexity": is_high_complexity,
                "logged_days": m.logged_days,
                "scratchpad_entries": m.scratchpad_entries_count,
                "fast_model": policy.fast_model,
                "analysis_model": policy.analysis_model,
                "analysis_thinking_level": policy.analysis_thinking_level,
                "synthesis_model": policy.synthesis_model,
                "synthesis_thinking_level": policy.synthesis_thinking_level,
                "compaction_model": policy.compaction_model,
            },
        },
    )
    return policy


def policy_from_overrides(
    model: Optional[str] = None,
    fast_model: Optional[str] = None,
    analysis_model: Optional[str] = None,
    synthesis_model: Optional[str] = None,
) -> ModelRoutingPolicy:
    """Build a ModelRoutingPolicy honoring optional CLI/workflow overrides."""
    base = ModelRoutingPolicy()
    if model:
        # Explicit --model sets the primary analytical/synthesis baseline while keeping fast tier efficient
        base.analysis_model = model
        base.synthesis_model = model
    if fast_model:
        base.fast_model = fast_model
        base.compaction_model = fast_model
    if analysis_model:
        base.analysis_model = analysis_model
    if synthesis_model:
        base.synthesis_model = synthesis_model
    return base
