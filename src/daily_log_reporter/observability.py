"""Structured JSON logging, OpenTelemetry distributed tracing, and Intent-vs-Outcome auditing."""

from __future__ import annotations

import datetime
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import (
    BatchSpanProcessor,
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.trace import Status, StatusCode
from pydantic import BaseModel, Field

from daily_log_reporter.pii import DEFAULT_REDACTOR, PIIRedactor

LOGGER_ROOT_NAME = "daily_log_reporter"
_TRACING_CONFIGURED = False
_ACTIVE_EXPORTERS: List[SpanExporter] = []


class IntentOutcomeRecord(BaseModel):
    """Structured audit record comparing stated agent/tool intent against observed outcome."""

    timestamp: str = Field(
        default_factory=lambda: datetime.datetime.now(datetime.timezone.utc).isoformat()
    )
    trace_id: str = ""
    span_id: str = ""
    actor: str
    actor_type: str  # "pipeline" | "agent" | "tool" | "model" | "memory"
    intent: str
    outcome: str
    status: str  # "succeeded" | "blocked" | "error" | "awaiting_confirmation"
    latency_ms: float = 0.0
    model: Optional[str] = None
    redactions_count: int = 0
    metadata: Dict[str, Any] = Field(default_factory=dict)


class JsonlSpanExporter(SpanExporter):
    """Exports OpenTelemetry spans as sanitized JSON Lines for local inspection & CI artifacts."""

    def __init__(self, output_path: Path, redactor: PIIRedactor = DEFAULT_REDACTOR) -> None:
        self.output_path = output_path
        self.redactor = redactor

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        try:
            self.output_path.parent.mkdir(parents=True, exist_ok=True)
            with self.output_path.open("a", encoding="utf-8") as fh:
                for span in spans:
                    ctx = span.get_span_context()
                    attrs_clean, _, _ = self.redactor.redact_value(dict(span.attributes or {}))
                    record = {
                        "trace_id": format(ctx.trace_id, "032x") if ctx else "",
                        "span_id": format(ctx.span_id, "016x") if ctx else "",
                        "parent_span_id": (
                            format(span.parent.span_id, "016x") if span.parent else None
                        ),
                        "name": span.name,
                        "start_time_ns": span.start_time,
                        "end_time_ns": span.end_time,
                        "duration_ms": round(
                            ((span.end_time or 0) - (span.start_time or 0)) / 1_000_000.0, 2
                        ),
                        "status": span.status.status_code.name if span.status else "UNSET",
                        "status_description": span.status.description if span.status else None,
                        "attributes": attrs_clean,
                    }
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
            return SpanExportResult.SUCCESS
        except Exception:
            return SpanExportResult.FAILURE

    def shutdown(self) -> None:
        return None


class InMemorySpanCollector(SpanExporter):
    """Lightweight in-memory span collector for deterministic unit tests and evals."""

    def __init__(self) -> None:
        self.spans: List[ReadableSpan] = []

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        self.spans.extend(spans)
        return SpanExportResult.SUCCESS

    def clear(self) -> None:
        self.spans.clear()

    def shutdown(self) -> None:
        return None


class PIIRedactingLogFilter(logging.Filter):
    """Actively redacts PII & credentials from all log records prior to emission."""

    def __init__(self, redactor: PIIRedactor = DEFAULT_REDACTOR) -> None:
        super().__init__()
        self.redactor = redactor

    def filter(self, record: logging.LogRecord) -> bool:
        total_redactions = getattr(record, "pii_redactions", 0) or 0
        categories: List[str] = list(getattr(record, "pii_categories", None) or [])

        if isinstance(record.msg, str):
            res = self.redactor.redact_text(record.msg)
            record.msg = res.text
            total_redactions += res.redactions_count
            for c in res.categories:
                if c not in categories:
                    categories.append(c)

        for field_name in ("intent", "outcome", "actor", "details"):
            val = getattr(record, field_name, None)
            if val is not None:
                cleaned, cnt, cats = self.redactor.redact_value(val)
                setattr(record, field_name, cleaned)
                total_redactions += cnt
                for c in cats:
                    if c not in categories:
                        categories.append(c)

        if total_redactions > 0:
            record.pii_redactions = total_redactions
            record.pii_categories = categories
        return True


class JsonLogFormatter(logging.Formatter):
    """Formats log records as single-line structured JSON with OpenTelemetry trace correlation."""

    def format(self, record: logging.LogRecord) -> str:
        span = trace.get_current_span()
        ctx = span.get_span_context() if span else None
        trace_id = format(ctx.trace_id, "032x") if ctx and ctx.is_valid else ""
        span_id = format(ctx.span_id, "016x") if ctx and ctx.is_valid else ""

        payload: Dict[str, Any] = {
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "event": getattr(record, "event", "log"),
            "message": record.getMessage(),
            "trace_id": trace_id,
            "span_id": span_id,
        }

        for opt_field in (
            "actor",
            "actor_type",
            "intent",
            "outcome",
            "status",
            "latency_ms",
            "model",
            "period_id",
            "pii_redactions",
            "pii_categories",
            "details",
        ):
            val = getattr(record, opt_field, None)
            if val is not None:
                payload[opt_field] = val

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)

        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(
    level: str = "INFO",
    redactor: PIIRedactor = DEFAULT_REDACTOR,
    stream: Any = None,
) -> logging.Logger:
    """Configure structured JSON logging with active PII redaction for daily_log_reporter."""
    logger = logging.getLogger(LOGGER_ROOT_NAME)
    logger.setLevel(getattr(logging, level.upper(), logging.INFO))
    logger.propagate = False

    # Replace existing handlers cleanly so repeated calls never duplicate lines
    logger.handlers.clear()
    handler = logging.StreamHandler(stream or sys.stdout)
    handler.setFormatter(JsonLogFormatter())
    handler.addFilter(PIIRedactingLogFilter(redactor=redactor))
    logger.addHandler(handler)
    return logger


def get_logger(name: Optional[str] = None) -> logging.Logger:
    full_name = f"{LOGGER_ROOT_NAME}.{name}" if name else LOGGER_ROOT_NAME
    root = logging.getLogger(LOGGER_ROOT_NAME)
    if not root.handlers:
        configure_logging(level=os.environ.get("DAILY_LOG_LOG_LEVEL", "INFO"))
    return logging.getLogger(full_name)


def configure_tracing(
    service_name: str = "daily-log-reporter",
    trace_file: Optional[Path] = None,
    extra_exporter: Optional[SpanExporter] = None,
) -> trace.Tracer:
    """Initialize OpenTelemetry TracerProvider with JSONL/optional custom span exporters."""
    global _TRACING_CONFIGURED

    provider = trace.get_tracer_provider()
    if not isinstance(provider, TracerProvider):
        resource = Resource.create(
            {
                "service.name": service_name,
                "service.namespace": "daily_log_reporter",
                "gen_ai.system": "google_adk",
            }
        )
        provider = TracerProvider(resource=resource)
        trace.set_tracer_provider(provider)
        _TRACING_CONFIGURED = True

    resolved_trace_file = trace_file
    if resolved_trace_file is None:
        env_path = os.environ.get("DAILY_LOG_TRACE_FILE")
        if env_path:
            resolved_trace_file = Path(env_path)

    if resolved_trace_file is not None:
        jsonl_exporter = JsonlSpanExporter(resolved_trace_file)
        provider.add_span_processor(SimpleSpanProcessor(jsonl_exporter))
        _ACTIVE_EXPORTERS.append(jsonl_exporter)

    if extra_exporter is not None:
        provider.add_span_processor(SimpleSpanProcessor(extra_exporter))
        _ACTIVE_EXPORTERS.append(extra_exporter)

    # Optional OTLP HTTP export when user connects Cloud Trace / Grafana / Jaeger
    otlp_endpoint = os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT")
    if otlp_endpoint:
        try:
            from opentelemetry.exporter.otlp.proto.http.trace_exporter import (  # type: ignore[import-not-found]
                OTLPSpanExporter,
            )

            otlp_exp = OTLPSpanExporter(endpoint=otlp_endpoint)
            provider.add_span_processor(BatchSpanProcessor(otlp_exp))
            _ACTIVE_EXPORTERS.append(otlp_exp)
        except Exception:
            get_logger("observability").warning(
                "OTEL_EXPORTER_OTLP_ENDPOINT is set but opentelemetry-exporter-otlp is not installed.",
                extra={"event": "otel_exporter_unavailable"},
            )

    return trace.get_tracer(service_name)


def get_tracer(name: str = "daily-log-reporter") -> trace.Tracer:
    return trace.get_tracer(name)


def sanitize_span_attributes(
    attrs: Dict[str, Any],
    redactor: PIIRedactor = DEFAULT_REDACTOR,
) -> Dict[str, Any]:
    """Sanitize and coerce span attributes into OpenTelemetry-safe primitives."""
    cleaned, _, _ = redactor.redact_value(attrs)
    safe: Dict[str, Any] = {}
    for key, val in cleaned.items():
        if isinstance(val, (bool, int, float, str)):
            safe[key] = val
        elif val is not None:
            safe[key] = json.dumps(val, ensure_ascii=False, default=str)[:500]
    return safe


def log_intent_outcome(
    record: IntentOutcomeRecord,
    logger: Optional[logging.Logger] = None,
) -> None:
    """Emit a structured JSON Intent-vs-Outcome record and annotate the active OTEL span."""
    log = logger or get_logger("audit")
    span = trace.get_current_span()
    if span and span.get_span_context().is_valid:
        ctx = span.get_span_context()
        record.trace_id = format(ctx.trace_id, "032x")
        record.span_id = format(ctx.span_id, "016x")
        span.set_attributes(
            sanitize_span_attributes(
                {
                    "agent.actor": record.actor,
                    "agent.actor_type": record.actor_type,
                    "agent.intent": record.intent,
                    "agent.outcome": record.outcome,
                    "agent.status": record.status,
                    "agent.latency_ms": record.latency_ms,
                    "pii.redactions_count": record.redactions_count,
                }
            )
        )
        if record.status in ("error", "blocked"):
            span.set_status(Status(StatusCode.ERROR, record.outcome[:200]))
        else:
            span.set_status(Status(StatusCode.OK))

    level = logging.WARNING if record.status in ("blocked", "error") else logging.INFO
    log.log(
        level,
        f"[{record.actor}] {record.status}: {record.outcome}",
        extra={
            "event": "intent_vs_outcome",
            "actor": record.actor,
            "actor_type": record.actor_type,
            "intent": record.intent,
            "outcome": record.outcome,
            "status": record.status,
            "latency_ms": record.latency_ms,
            "model": record.model,
            "pii_redactions": record.redactions_count,
            "details": record.metadata,
        },
    )
