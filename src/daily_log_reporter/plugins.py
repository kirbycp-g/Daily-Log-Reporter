"""Google ADK Policy, Guardrail, PII Redaction, and OpenTelemetry Observability Plugin."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, Iterable, List, Optional, Set

from google.adk.agents.base_agent import BaseAgent
from google.adk.agents.callback_context import CallbackContext
from google.adk.models.llm_request import LlmRequest
from google.adk.models.llm_response import LlmResponse
from google.adk.plugins.base_plugin import BasePlugin
from google.adk.tools.base_tool import BaseTool
from google.adk.tools.tool_context import ToolContext
from google.genai import types
from opentelemetry.trace import Span, Status, StatusCode

from daily_log_reporter.observability import (
    IntentOutcomeRecord,
    get_logger,
    get_tracer,
    log_intent_outcome,
    sanitize_span_attributes,
)
from daily_log_reporter.pii import DEFAULT_REDACTOR, PIIRedactor

# Prompt-injection & instruction-override signatures to guard against untrusted log notes
PROMPT_INJECTION_PATTERNS: List[re.Pattern[str]] = [
    re.compile(r"(?i)\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions\b"),
    re.compile(r"(?i)\bdisregard\s+(?:your|all)\s+(?:system|safety|developer)\s+(?:prompt|rules|instructions)\b"),
    re.compile(r"(?i)\breveal\s+(?:your\s+)?(?:system\s+prompt|api\s+key|secrets?)\b"),
    re.compile(r"(?i)\bexfiltrate\s+(?:secrets?|credentials?|tokens?|env)\b"),
    re.compile(r"(?i)\boverride\s+guardrails\b"),
]


class DailyLogGovernancePlugin(BasePlugin):
    """ADK BasePlugin enforcing LLM guardrails, active PII redaction, tool policy,
    OpenTelemetry distributed tracing, and Intent-vs-Outcome auditing.
    """

    def __init__(
        self,
        *,
        name: str = "daily_log_governance_plugin",
        redactor: PIIRedactor = DEFAULT_REDACTOR,
        block_prompt_injection: bool = True,
        max_prompt_chars: int = 240_000,
        allowed_tools: Optional[Iterable[str]] = None,
    ) -> None:
        super().__init__(name=name)
        self.redactor = redactor
        self.block_prompt_injection = block_prompt_injection
        self.max_prompt_chars = max_prompt_chars
        self.allowed_tools: Optional[Set[str]] = set(allowed_tools) if allowed_tools else None

        self._log = get_logger("governance_plugin")
        self._tracer = get_tracer("daily-log-reporter.adk")
        self._agent_spans: Dict[str, tuple[Span, float, str]] = {}
        self._tool_spans: Dict[str, tuple[Span, float, str]] = {}
        self.audit_records: List[IntentOutcomeRecord] = []
        self.total_redactions: int = 0
        self.guardrail_blocks: int = 0

    def _record(self, rec: IntentOutcomeRecord) -> None:
        self.audit_records.append(rec)
        log_intent_outcome(rec, logger=self._log)

    def _detect_prompt_injection(self, text: str) -> Optional[str]:
        for pat in PROMPT_INJECTION_PATTERNS:
            m = pat.search(text)
            if m:
                return m.group(0)
        return None

    async def before_agent_callback(
        self,
        *,
        agent: BaseAgent,
        callback_context: CallbackContext,
    ) -> Optional[types.Content]:
        key = f"{getattr(callback_context, 'invocation_id', 'inv')}:{agent.name}"
        intent = getattr(agent, "description", "") or f"Execute ADK agent {agent.name}"
        span = self._tracer.start_span(
            f"adk.agent.{agent.name}",
            attributes=sanitize_span_attributes(
                {
                    "agent.name": agent.name,
                    "agent.intent": intent,
                    "gen_ai.system": "google_adk",
                },
                redactor=self.redactor,
            ),
        )
        self._agent_spans[key] = (span, time.perf_counter(), intent)
        self._log.info(
            f"Agent starting: {agent.name}",
            extra={
                "event": "agent_start",
                "actor": agent.name,
                "actor_type": "agent",
                "intent": intent,
            },
        )
        return None

    async def after_agent_callback(
        self,
        *,
        agent: BaseAgent,
        callback_context: CallbackContext,
    ) -> Optional[types.Content]:
        key = f"{getattr(callback_context, 'invocation_id', 'inv')}:{agent.name}"
        entry = self._agent_spans.pop(key, None)
        latency_ms = 0.0
        intent = getattr(agent, "description", "") or f"Execute ADK agent {agent.name}"
        span: Optional[Span] = None
        if entry is not None:
            span, started_at, intent = entry
            latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)

        output_key = getattr(agent, "output_key", None)
        state = getattr(callback_context, "state", {}) or {}
        if output_key:
            has_output = output_key in state and state.get(output_key) is not None
            outcome = (
                f"Produced validated structured state key '{output_key}'."
                if has_output
                else f"Completed without populating expected output_key '{output_key}'."
            )
            status = "succeeded" if has_output else "error"
        else:
            outcome = f"Agent '{agent.name}' completed orchestration stage."
            status = "succeeded"

        if span is not None:
            span.set_attributes(
                sanitize_span_attributes(
                    {
                        "agent.outcome": outcome,
                        "agent.status": status,
                        "agent.latency_ms": latency_ms,
                    },
                    redactor=self.redactor,
                )
            )
            span.set_status(Status(StatusCode.OK if status == "succeeded" else StatusCode.ERROR, outcome))
            span.end()

        raw_model = getattr(agent, "model", None)
        model_label = getattr(raw_model, "model", None) or (str(raw_model) if raw_model else None)
        self._record(
            IntentOutcomeRecord(
                actor=agent.name,
                actor_type="agent",
                intent=intent,
                outcome=outcome,
                status=status,
                latency_ms=latency_ms,
                model=model_label,
                metadata={"output_key": output_key},
            )
        )
        return None

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> Optional[LlmResponse]:
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        model_name = getattr(llm_request, "model", None) or "unknown_model"

        total_chars = 0
        redactions_here = 0
        categories_here: List[str] = []
        injection_hit: Optional[str] = None

        # 1. Inspect and actively scrub outbound user/context contents
        for content in getattr(llm_request, "contents", None) or []:
            for part in getattr(content, "parts", None) or []:
                txt = getattr(part, "text", None)
                if not txt:
                    continue
                total_chars += len(txt)

                if injection_hit is None:
                    injection_hit = self._detect_prompt_injection(txt)

                res = self.redactor.redact_text(txt)
                if res.redactions_count > 0:
                    part.text = res.text
                    redactions_here += res.redactions_count
                    for cat in res.categories:
                        if cat not in categories_here:
                            categories_here.append(cat)

        # 2. Also scrub system_instruction in case dossier state contained secrets/PII
        cfg = getattr(llm_request, "config", None)
        sys_inst = getattr(cfg, "system_instruction", None) if cfg else None
        if isinstance(sys_inst, str):
            total_chars += len(sys_inst)
            if injection_hit is None:
                injection_hit = self._detect_prompt_injection(sys_inst)
            res = self.redactor.redact_text(sys_inst)
            if res.redactions_count > 0:
                cfg.system_instruction = res.text
                redactions_here += res.redactions_count
                for cat in res.categories:
                    if cat not in categories_here:
                        categories_here.append(cat)

        self.total_redactions += redactions_here

        # 3. Guardrail: prompt injection defense
        if self.block_prompt_injection and injection_hit is not None:
            self.guardrail_blocks += 1
            msg = (
                f"Guardrail blocked LLM request for '{agent_name}': "
                f"detected prompt-injection directive ('{injection_hit}')."
            )
            self._record(
                IntentOutcomeRecord(
                    actor=agent_name,
                    actor_type="model",
                    intent=f"Call {model_name} with sanitized log context",
                    outcome=msg,
                    status="blocked",
                    model=model_name,
                    redactions_count=redactions_here,
                    metadata={"guardrail": "prompt_injection", "matched": injection_hit},
                )
            )
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[
                        types.Part(
                            text=(
                                "Request blocked by DailyLogGovernancePlugin: prompt-injection pattern "
                                "detected in input content. Remove adversarial instructions and retry."
                            )
                        )
                    ],
                )
            )

        # 4. Guardrail: oversized prompt protection
        if total_chars > self.max_prompt_chars:
            self.guardrail_blocks += 1
            msg = f"Guardrail blocked LLM request: prompt length ({total_chars} chars) exceeds limit ({self.max_prompt_chars})."
            self._record(
                IntentOutcomeRecord(
                    actor=agent_name,
                    actor_type="model",
                    intent=f"Call {model_name} within token/character budget",
                    outcome=msg,
                    status="blocked",
                    model=model_name,
                    redactions_count=redactions_here,
                    metadata={"guardrail": "max_prompt_chars", "chars": total_chars},
                )
            )
            return LlmResponse(
                content=types.Content(
                    role="model",
                    parts=[types.Part(text=msg)],
                )
            )

        self._log.info(
            f"Outbound LLM call approved for {agent_name}",
            extra={
                "event": "llm_request_approved",
                "actor": agent_name,
                "actor_type": "model",
                "model": model_name,
                "pii_redactions": redactions_here,
                "pii_categories": categories_here or None,
                "details": {"prompt_chars": total_chars},
            },
        )
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> Optional[LlmResponse]:
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        redactions_here = 0
        content = getattr(llm_response, "content", None)
        if content and getattr(content, "parts", None):
            for part in content.parts:
                txt = getattr(part, "text", None)
                if not txt:
                    continue
                res = self.redactor.redact_text(txt)
                if res.redactions_count > 0:
                    part.text = res.text
                    redactions_here += res.redactions_count

        self.total_redactions += redactions_here
        if redactions_here > 0:
            self._record(
                IntentOutcomeRecord(
                    actor=agent_name,
                    actor_type="model",
                    intent="Ensure zero PII or credentials appear in LLM response",
                    outcome=f"Redacted {redactions_here} sensitive item(s) from model response.",
                    status="succeeded",
                    redactions_count=redactions_here,
                )
            )
        return None

    async def on_model_error_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
        error: Exception,
    ) -> Optional[LlmResponse]:
        agent_name = getattr(callback_context, "agent_name", "unknown_agent")
        model_name = getattr(llm_request, "model", None) or "unknown_model"
        safe_err = self.redactor.redact_text(str(error)).text
        self._record(
            IntentOutcomeRecord(
                actor=agent_name,
                actor_type="model",
                intent=f"Execute LLM inference via {model_name}",
                outcome=f"Model call failed ({type(error).__name__}): {safe_err[:300]}",
                status="error",
                model=model_name,
            )
        )
        return None

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: Dict[str, Any],
        tool_context: ToolContext,
    ) -> Optional[Dict[str, Any]]:
        tool_name = getattr(tool, "name", str(tool))
        if self.allowed_tools is not None and tool_name not in self.allowed_tools:
            self.guardrail_blocks += 1
            self._record(
                IntentOutcomeRecord(
                    actor=tool_name,
                    actor_type="tool",
                    intent=f"Invoke tool '{tool_name}'",
                    outcome=f"Blocked by tool allowlist policy (allowed: {sorted(self.allowed_tools)}).",
                    status="blocked",
                )
            )
            return {
                "status": "error",
                "error_code": "TOOL_NOT_ALLOWED",
                "message": f"Tool '{tool_name}' is blocked by the active governance policy.",
                "recovery_hint": f"Use one of the approved tools: {', '.join(sorted(self.allowed_tools))}.",
            }

        key = f"{getattr(tool_context, 'function_call_id', 'call')}:{tool_name}"
        intent = f"Invoke tool '{tool_name}' with args keys={sorted(tool_args.keys())}"
        span = self._tracer.start_span(
            f"adk.tool.{tool_name}",
            attributes=sanitize_span_attributes(
                {"tool.name": tool_name, "tool.intent": intent},
                redactor=self.redactor,
            ),
        )
        self._tool_spans[key] = (span, time.perf_counter(), intent)
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: Dict[str, Any],
        tool_context: ToolContext,
        result: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        tool_name = getattr(tool, "name", str(tool))
        key = f"{getattr(tool_context, 'function_call_id', 'call')}:{tool_name}"
        entry = self._tool_spans.pop(key, None)
        latency_ms = 0.0
        intent = f"Invoke tool '{tool_name}'"
        span: Optional[Span] = None
        if entry is not None:
            span, started_at, intent = entry
            latency_ms = round((time.perf_counter() - started_at) * 1000.0, 2)

        res_status = result.get("status", "ok") if isinstance(result, dict) else "ok"
        if res_status == "confirmation_required":
            audit_status = "awaiting_confirmation"
            outcome = result.get("message", "Paused awaiting human-in-the-loop confirmation.")
        elif res_status == "error":
            audit_status = "error"
            outcome = f"Returned guided error ({result.get('error_code', 'ERROR')}): {result.get('message', '')}"
        else:
            audit_status = "succeeded"
            outcome = f"Tool '{tool_name}' returned status='{res_status}'."

        if span is not None:
            span.set_attributes(
                sanitize_span_attributes(
                    {"tool.outcome": outcome, "tool.status": audit_status, "tool.latency_ms": latency_ms},
                    redactor=self.redactor,
                )
            )
            span.set_status(Status(StatusCode.OK if audit_status != "error" else StatusCode.ERROR, outcome))
            span.end()

        self._record(
            IntentOutcomeRecord(
                actor=tool_name,
                actor_type="tool",
                intent=intent,
                outcome=outcome,
                status=audit_status,
                latency_ms=latency_ms,
                metadata={"error_code": result.get("error_code")} if isinstance(result, dict) else {},
            )
        )
        return None
