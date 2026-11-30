"""Command-line interface for Daily-Log-Reporter with structured JSON logging,
OpenTelemetry tracing, strategic multi-model routing, persistent sessions/memory, and HITL gates.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
import time
from pathlib import Path
from typing import List, Optional

from daily_log_reporter.builder import (
    build_static_site,
    load_existing_encrypted_bundle,
    load_existing_plaintext_bundle,
    merge_reports_into_bundle,
)
from daily_log_reporter.crypto import decrypt_json_payload
from daily_log_reporter.hitl import ReviewGate
from daily_log_reporter.observability import (
    configure_logging,
    configure_tracing,
    get_logger,
    get_tracer,
    sanitize_span_attributes,
)
from daily_log_reporter.parser import (
    load_daily_log_from_dir,
    load_daily_log_from_github,
    slice_period,
)
from daily_log_reporter.periods import resolve_target_periods
from daily_log_reporter.pipeline import analyze_period
from daily_log_reporter.routing import policy_from_overrides


def _default_site_dir() -> Path:
    candidate = Path(__file__).resolve().parents[2] / "site"
    if candidate.is_dir():
        return candidate
    cwd_candidate = Path.cwd() / "site"
    if cwd_candidate.is_dir():
        return cwd_candidate
    return candidate


def _cmd_generate(args: argparse.Namespace) -> int:
    configure_logging(level=args.log_level)
    configure_tracing(
        service_name="daily-log-reporter",
        trace_file=Path(args.trace_file) if args.trace_file else None,
    )
    log = get_logger("cli")
    tracer = get_tracer("daily-log-reporter.cli")

    with tracer.start_as_current_span(
        "daily_log_reporter.generate",
        attributes=sanitize_span_attributes(
            {
                "cli.mode": args.mode,
                "cli.mock_llm": args.mock_llm,
                "cli.approval_policy": args.approval_policy,
            }
        ),
    ):
        try:
            ref_date = (
                datetime.date.fromisoformat(args.date)
                if args.date
                else datetime.date.today()
            )
        except ValueError as exc:
            log.error(
                "Invalid --date format; expected ISO YYYY-MM-DD.",
                extra={"event": "invalid_cli_argument", "details": {"date": args.date, "error": str(exc)}},
            )
            return 2

        if args.log_repo:
            log.info(
                "Loading Daily-Log from local repository.",
                extra={"event": "load_source", "details": {"source": "local", "path": args.log_repo}},
            )
            parsed_repo = load_daily_log_from_dir(Path(args.log_repo), ref_date=ref_date)
            source_label = Path(args.log_repo).resolve().name
        else:
            log.info(
                "Loading Daily-Log from GitHub API.",
                extra={"event": "load_source", "details": {"source": "github", "repo": args.github_repo, "branch": args.branch}},
            )
            parsed_repo = load_daily_log_from_github(
                repo_slug=args.github_repo,
                branch=args.branch,
                ref_date=ref_date,
            )
            source_label = args.github_repo

        log.info(
            "Parsed Daily-Log repository.",
            extra={
                "event": "parse_complete",
                "details": {
                    "daily_entries": len(parsed_repo.entries),
                    "pipeline_rows": len(parsed_repo.pipeline),
                    "monthly_logs": len(parsed_repo.source_files),
                },
            },
        )

        logged_dates = [datetime.date.fromisoformat(e.date) for e in parsed_repo.entries]
        specs = resolve_target_periods(args.mode, ref_date=ref_date, logged_dates=logged_dates)
        log.info(
            "Resolved target reporting periods.",
            extra={"event": "periods_resolved", "details": {"mode": args.mode, "periods": [s.period_id for s in specs]}},
        )

        passphrase = args.passphrase or os.environ.get("REPORT_PASSPHRASE")
        if not args.unencrypted_local_preview and not passphrase:
            log.error(
                "REPORT_PASSPHRASE is required (via --passphrase or REPORT_PASSPHRASE env var). "
                "Use --unencrypted-local-preview only for local offline testing.",
                extra={"event": "missing_passphrase"},
            )
            return 2

        existing_file = Path(args.existing_file) if args.existing_file else (
            Path(args.archive_out) if args.archive_out and Path(args.archive_out).is_file() else None
        )

        if args.unencrypted_local_preview:
            bundle = load_existing_plaintext_bundle(existing_file, source_repo=source_label)
        else:
            assert passphrase is not None
            bundle = load_existing_encrypted_bundle(
                passphrase=passphrase,
                file_path=existing_file,
                remote_url=args.existing_url,
                source_repo=source_label,
            )

        if bundle.reports:
            log.info(
                "Loaded existing archived reports.",
                extra={"event": "archive_loaded", "details": {"archived_count": len(bundle.reports)}},
            )

        routing_policy = policy_from_overrides(
            model=args.model,
            fast_model=args.fast_model,
            analysis_model=args.analysis_model,
            synthesis_model=args.synthesis_model,
        )
        session_db = Path(args.session_db) if args.session_db else None
        memory_db = Path(args.memory_db) if args.memory_db else None

        new_reports = []
        active_routing_policy = routing_policy
        for idx, spec in enumerate(specs):
            is_closed = spec.end_date < ref_date
            if not args.force and is_closed and spec.period_id in bundle.reports:
                log.info(
                    "Skipping already-cached closed period.",
                    extra={"event": "period_cached_skip", "period_id": spec.period_id},
                )
                continue

            if idx > 0 and not args.mock_llm and args.period_delay_seconds > 0:
                time.sleep(args.period_delay_seconds)

            p_slice = slice_period(parsed_repo, spec)
            log.info(
                "Analyzing reporting period via Google ADK pipeline.",
                extra={
                    "event": "period_analysis_start",
                    "period_id": spec.period_id,
                    "details": {
                        "label": spec.label,
                        "logged_days": p_slice.metrics.logged_days,
                        "completed": p_slice.metrics.completed_tasks_count,
                        "open": p_slice.metrics.open_tasks_count,
                        "mock_llm": args.mock_llm,
                    },
                },
            )
            report = analyze_period(
                p_slice,
                routing=active_routing_policy,
                mock_llm=args.mock_llm,
                session_db_path=session_db,
                memory_db_path=memory_db,
            )
            # Sticky circuit-breaker: if this period failed over off a saturated tier,
            # reuse the healthy fallback model for remaining periods in this batch run.
            if not args.mock_llm and active_routing_policy.analysis_model not in report.model_used:
                for cand in active_routing_policy.failover_candidates():
                    if f"analysis={cand}" in report.model_used:
                        log.info(
                            "Applying sticky failover model to remaining periods in this batch.",
                            extra={
                                "event": "sticky_model_failover",
                                "period_id": spec.period_id,
                                "details": {"healthy_model": cand},
                            },
                        )
                        active_routing_policy = active_routing_policy.with_failover_model(cand)
                        break
            new_reports.append(report)

        # Human-in-the-Loop (HITL) review gate prior to encrypting & publishing
        review_gate = ReviewGate(
            policy=args.approval_policy,
            pre_approved=args.approve_hitl,
        )
        hitl_queue_path = Path(args.hitl_queue) if args.hitl_queue else None
        decision = review_gate.evaluate(new_reports, queue_out=hitl_queue_path)
        if not decision.approved:
            log.warning(
                "Publishing halted by Human-in-the-Loop review gate.",
                extra={
                    "event": "hitl_publish_blocked",
                    "details": {
                        "policy": decision.policy,
                        "reason": decision.reason,
                        "triggers": len(decision.triggers),
                        "queue_path": str(hitl_queue_path) if hitl_queue_path else None,
                    },
                },
            )
            return 3

        merged_bundle = merge_reports_into_bundle(bundle, new_reports)

        site_dir = Path(args.site_dir) if args.site_dir else _default_site_dir()
        out_dir = Path(args.output_dir)
        archive_out = Path(args.archive_out) if args.archive_out else None
        markdown_dir = Path(args.markdown_dir) if args.markdown_dir else None

        with tracer.start_as_current_span("site.build_and_encrypt"):
            written_data = build_static_site(
                bundle=merged_bundle,
                site_template_dir=site_dir,
                output_dir=out_dir,
                passphrase=passphrase,
                allow_unencrypted=args.unencrypted_local_preview,
                archive_out=archive_out,
                markdown_dir=markdown_dir,
            )

        log.info(
            "Report generation and static site assembly completed.",
            extra={
                "event": "generate_complete",
                "details": {
                    "total_reports": len(merged_bundle.reports),
                    "new_reports": len(new_reports),
                    "encryption": "UNENCRYPTED_LOCAL_PREVIEW" if args.unencrypted_local_preview else "AES-256-GCM",
                    "output_data": str(written_data),
                    "archive_out": str(archive_out) if archive_out else None,
                    "markdown_dir": str(markdown_dir) if markdown_dir else None,
                    "hitl_attention_items": len(decision.triggers),
                },
            },
        )
        return 0


def _cmd_decrypt(args: argparse.Namespace) -> int:
    configure_logging(level=args.log_level, stream=sys.stderr)
    log = get_logger("cli")
    passphrase = args.passphrase or os.environ.get("REPORT_PASSPHRASE")
    if not passphrase:
        log.error(
            "Pass --passphrase or set REPORT_PASSPHRASE to decrypt.",
            extra={"event": "missing_passphrase"},
        )
        return 2
    envelope = json.loads(Path(args.input).read_text(encoding="utf-8"))
    plaintext = decrypt_json_payload(envelope, passphrase)
    rendered = json.dumps(plaintext, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
        log.info(
            "Decrypted report bundle written.",
            extra={"event": "decrypt_complete", "details": {"output": args.output}},
        )
    else:
        sys.stdout.write(rendered + "\n")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="daily-log-reporter",
        description="Google ADK multi-agent Weekly & Monthly Daily-Log Reporter for GitHub Pages.",
    )
    parser.add_argument(
        "--log-level",
        default=os.environ.get("DAILY_LOG_LOG_LEVEL", "INFO"),
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Structured JSON log level (default: INFO).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Analyze Daily-Log and build the interactive GitHub Pages site.")
    src_group = gen.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--log-repo", help="Path to a local checkout of the Daily-Log repository.")
    src_group.add_argument("--github-repo", help="GitHub repo slug (e.g., 'owner/Daily-Log') to fetch via API.")
    gen.add_argument("--branch", default="main", help="Branch to read when using --github-repo (default: main).")
    gen.add_argument(
        "--mode",
        default="auto",
        choices=["auto", "weekly", "monthly", "monthly-current", "monthly-previous", "both", "backfill_all"],
        help="Reporting window selection mode (default: auto).",
    )
    gen.add_argument("--date", help="Reference ISO date YYYY-MM-DD (defaults to today).")

    # Strategic multi-model routing overrides
    gen.add_argument("--model", default=None, help="Override primary analysis & synthesis model.")
    gen.add_argument("--fast-model", default=None, help="Override fast tier model (WorkSummary & Compaction).")
    gen.add_argument("--analysis-model", default=None, help="Override specialist analysis tier model.")
    gen.add_argument("--synthesis-model", default=None, help="Override executive synthesis tier model.")
    gen.add_argument(
        "--period-delay-seconds",
        type=float,
        default=1.5,
        help="Pacing delay between consecutive multi-period live LLM runs to reduce burst contention (default: 1.5).",
    )

    # Persistence, Observability & HITL
    gen.add_argument("--session-db", default=None, help="Path to persistent SQLite ADK session database.")
    gen.add_argument("--memory-db", default=None, help="Path to persistent SQLite long-term memory database.")
    gen.add_argument("--trace-file", default=None, help="Path to export OpenTelemetry spans as JSONL.")
    gen.add_argument(
        "--approval-policy",
        default="auto",
        choices=["auto", "interactive", "strict"],
        help="Human-in-the-Loop review policy before publishing (default: auto).",
    )
    gen.add_argument("--approve-hitl", action="store_true", help="Explicitly pre-approve HITL triggers.")
    gen.add_argument("--hitl-queue", default=None, help="Optional JSON path to write the HITL review queue.")

    # Output & Encryption
    gen.add_argument("--passphrase", help="Passphrase for AES-256-GCM encryption (or set REPORT_PASSPHRASE).")
    gen.add_argument("--existing-url", help="Live GitHub Pages URL of existing reports.enc.json to preserve history.")
    gen.add_argument("--existing-file", help="Local path to existing reports.enc.json (or reports.json) archive.")
    gen.add_argument("--site-dir", help="Path to static site source directory (defaults to ./site).")
    gen.add_argument("--output-dir", default="dist", help="Output directory for built static site (default: dist).")
    gen.add_argument(
        "--archive-out",
        help="Optional durable path to persist a copy of reports.enc.json (e.g., summaries/reports/data/reports.enc.json).",
    )
    gen.add_argument(
        "--markdown-dir",
        help="Optional directory to export human-readable Weekly/Monthly Markdown reports and README.md index.",
    )
    gen.add_argument("--force", action="store_true", help="Regenerate cached closed periods.")
    gen.add_argument(
        "--mock-llm",
        action="store_true",
        help="Run deterministic offline heuristic mode instead of calling Gemini API (for local testing).",
    )
    gen.add_argument(
        "--unencrypted-local-preview",
        action="store_true",
        help="Write plaintext data/reports.json for local preview ONLY (never use in GitHub Pages CI).",
    )
    gen.set_defaults(func=_cmd_generate)

    dec = sub.add_parser("decrypt", help="Decrypt an AES-256-GCM reports.enc.json bundle locally.")
    dec.add_argument("--input", required=True, help="Path to reports.enc.json.")
    dec.add_argument("--output", help="Optional path to write decrypted JSON (defaults to stdout).")
    dec.add_argument("--passphrase", help="Passphrase (or set REPORT_PASSPHRASE).")
    dec.set_defaults(func=_cmd_decrypt)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
