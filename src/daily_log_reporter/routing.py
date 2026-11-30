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
from typing import List, Literal, Optional

from google.adk.models.google_llm import Gemini
from google.genai import types
from pydantic import BaseModel, Field

from daily_log_reporter.observability import get_logger
from daily_log_reporter.parser import PeriodSlice

DEFAULT_FAST_MODEL = "gemini-3.5-flash-lite"
DEFAULT_ANALYSIS_MODEL = "gemini-3.8-flash"
DEFAULT_SYNTHESIS_MODEL = "gemini-3.8-flash"
DEFAULT_COMPACTION_MODEL = "gemini-3.5-flash-lite"
DEFAULT_FALLBACK_MODEL = "gemini-3.5-flash-lite"
DEFAULT_RETRY_STATUS_CODES: List[int] = [408, 429, 500, 502, 503, 504]

ThinkingLevelName = Literal["LOW", "MEDIUM", "HIGH"]


class RetryPolicy(BaseModel):
    """Bounded exponential backoff with jitter so transient 429/503s recover quickly
    and persistent saturation fails over to a healthy model tier instead of stalling.
    """

    attempts: int = Field(default=3, ge=1, le=10)
    initial_delay: float = Field(default=1.5, gt=0.0)
    max_delay: float = Field(default=8.0, gt=0.0)
    exp_base: float = Field(default=2.0, ge=1.0)
    jitter: float = Field(default=0.75, ge=0.0)
    http_status_codes: List[int] = Field(default_factory=lambda: list(DEFAULT_RETRY_STATUS_CODES))

    def to_http_retry_options(self) -> types.HttpRetryOptions:
        return types.HttpRetryOptions(
            attempts=self.attempts,
            initial_delay=self.initial_delay,
            max_delay=self.max_delay,
            exp_base=self.exp_base,
            jitter=self.jitter,
            http_status_codes=list(self.http_status_codes),
        )


class ModelRoutingPolicy(BaseModel):
    """Per-role model, thinking budget, retry, timeout, and failover assignments."""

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
        description="Executive reasoning model for synthesis, scoring & prioritization.",
    )
    compaction_model: str = Field(
        default_factory=lambda: os.environ.get("GEMINI_COMPACTION_MODEL", DEFAULT_COMPACTION_MODEL),
        description="Economical model for ADK LlmEventSummarizer event compaction.",
    )
    fallback_model: str = Field(
        default_factory=lambda: os.environ.get("GEMINI_FALLBACK_MODEL", DEFAULT_FALLBACK_MODEL),
        description="Separate lower-contention fallback model if the primary tier hits 503/429 or times out.",
    )
    analysis_thinking_level: ThinkingLevelName = "LOW"
    synthesis_thinking_level: ThinkingLevelName = "LOW"
    temperature: float = 0.2
    period_timeout_seconds: float = Field(
        default=90.0,
        gt=5.0,
        description="Per-attempt timeout (seconds) before tripping automatic cross-model failover.",
    )
    retry: RetryPolicy = Field(default_factory=RetryPolicy)

    def failover_candidates(self) -> List[str]:
        """Ordered deduplicated fallback models (separate serving pools first) on 503/429/timeout."""
        candidates: List[str] = []
        for m in (self.fallback_model, self.fast_model, DEFAULT_FAST_MODEL, "gemini-flash-latest"):
            if m and m not in candidates:
                candidates.append(m)
        return candidates

    def with_failover_model(self, failover_model: str) -> "ModelRoutingPolicy":
        """Create a downgraded policy routing all tiers to an available fallback model."""
        return self.model_copy(
            update={
                "fast_model": failover_model,
                "analysis_model": failover_model,
                "synthesis_model": failover_model,
                "compaction_model": failover_model,
            }
        )

    def describe(self) -> str:
        """Compact summary label persisted in report metadata."""
        return (
            f"routed(fast={self.fast_model}, analysis={self.analysis_model}, "
            f"synthesis={self.synthesis_model}[{self.synthesis_thinking_level.lower()}])"
        )


def build_gemini_model(
    model_name: str,
    retry: Optional[RetryPolicy] = None,
) -> Gemini:
    """Wrap a model ID in an ADK Gemini instance with HTTP exponential-backoff retries."""
    retry_cfg = (retry or RetryPolicy()).to_http_retry_options()
    return Gemini(model=model_name, retry_options=retry_cfg)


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
        policy.analysis_thinking_level = "LOW"
        policy.synthesis_thinking_level = "MEDIUM"
    else:
        policy.analysis_thinking_level = "LOW"
        policy.synthesis_thinking_level = "LOW"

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
