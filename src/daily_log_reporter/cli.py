"""Command-line interface for Daily-Log-Reporter."""

from __future__ import annotations

import argparse
import datetime
import json
import os
import sys
from pathlib import Path
from typing import List, Optional

from daily_log_reporter.builder import (
    build_static_site,
    load_existing_encrypted_bundle,
    load_existing_plaintext_bundle,
    merge_reports_into_bundle,
)
from daily_log_reporter.crypto import decrypt_json_payload
from daily_log_reporter.parser import (
    load_daily_log_from_dir,
    load_daily_log_from_github,
    slice_period,
)
from daily_log_reporter.periods import resolve_target_periods
from daily_log_reporter.pipeline import DEFAULT_MODEL, analyze_period


def _default_site_dir() -> Path:
    # Locate repo-root `site/` relative to `src/daily_log_reporter/cli.py` or cwd
    candidate = Path(__file__).resolve().parents[2] / "site"
    if candidate.is_dir():
        return candidate
    cwd_candidate = Path.cwd() / "site"
    if cwd_candidate.is_dir():
        return cwd_candidate
    return candidate


def _cmd_generate(args: argparse.Namespace) -> int:
    ref_date = (
        datetime.date.fromisoformat(args.date)
        if args.date
        else datetime.date.today()
    )

    if args.log_repo:
        print(f"[1/4] Loading Daily-Log from local directory: {args.log_repo}")
        parsed_repo = load_daily_log_from_dir(Path(args.log_repo), ref_date=ref_date)
        source_label = Path(args.log_repo).resolve().name
    else:
        print(f"[1/4] Loading Daily-Log from GitHub repo: {args.github_repo} ({args.branch})")
        parsed_repo = load_daily_log_from_github(
            repo_slug=args.github_repo,
            branch=args.branch,
            ref_date=ref_date,
        )
        source_label = args.github_repo

    print(
        f"      Parsed {len(parsed_repo.entries)} daily entries, "
        f"{len(parsed_repo.pipeline)} pipeline rows across {len(parsed_repo.source_files)} monthly log(s)."
    )

    logged_dates = [datetime.date.fromisoformat(e.date) for e in parsed_repo.entries]
    specs = resolve_target_periods(args.mode, ref_date=ref_date, logged_dates=logged_dates)
    print(f"[2/4] Target periods ({args.mode}): {[s.period_id for s in specs]}")

    passphrase = args.passphrase or os.environ.get("REPORT_PASSPHRASE")
    if not args.unencrypted_local_preview and not passphrase:
        print(
            "Error: REPORT_PASSPHRASE is required (via --passphrase or REPORT_PASSPHRASE env var). "
            "Use --unencrypted-local-preview only for local offline testing.",
            file=sys.stderr,
        )
        return 2

    # Load previously published reports so historical weeks/months stay archived.
    # If --existing-file is omitted, automatically reuse --archive-out when it already exists.
    existing_file = Path(args.existing_file) if args.existing_file else (
        Path(args.archive_out) if args.archive_out and Path(args.archive_out).is_file() else None
    )

    if args.unencrypted_local_preview:
        bundle = load_existing_plaintext_bundle(
            existing_file,
            source_repo=source_label,
        )
    else:
        assert passphrase is not None
        bundle = load_existing_encrypted_bundle(
            passphrase=passphrase,
            file_path=existing_file,
            remote_url=args.existing_url,
            source_repo=source_label,
        )

    existing_count = len(bundle.reports)
    if existing_count:
        print(f"      Loaded {existing_count} existing archived report(s).")

    new_reports = []
    print(f"[3/4] Running Google ADK multi-agent analysis (model={args.model}, mock_llm={args.mock_llm})...")
    for spec in specs:
        # Skip already-cached CLOSED past periods unless --force is passed
        is_closed = spec.end_date < ref_date
        if not args.force and is_closed and spec.period_id in bundle.reports:
            print(f"      - Skipping closed cached period {spec.period_id} (use --force to regenerate).")
            continue

        p_slice = slice_period(parsed_repo, spec)
        print(
            f"      - Analyzing {spec.period_id} ({spec.label}): "
            f"{p_slice.metrics.logged_days} logged day(s), "
            f"{p_slice.metrics.completed_tasks_count} completed, "
            f"{p_slice.metrics.open_tasks_count} open..."
        )
        report = analyze_period(p_slice, model=args.model, mock_llm=args.mock_llm)
        new_reports.append(report)

    merged_bundle = merge_reports_into_bundle(bundle, new_reports)

    site_dir = Path(args.site_dir) if args.site_dir else _default_site_dir()
    out_dir = Path(args.output_dir)
    archive_out = Path(args.archive_out) if args.archive_out else None
    markdown_dir = Path(args.markdown_dir) if args.markdown_dir else None
    print(f"[4/4] Building static GitHub Pages bundle in: {out_dir}")
    written_data = build_static_site(
        bundle=merged_bundle,
        site_template_dir=site_dir,
        output_dir=out_dir,
        passphrase=passphrase,
        allow_unencrypted=args.unencrypted_local_preview,
        archive_out=archive_out,
        markdown_dir=markdown_dir,
    )

    mode_str = "UNENCRYPTED LOCAL PREVIEW" if args.unencrypted_local_preview else "AES-256-GCM ENCRYPTED"
    print(
        f"Done! Built {len(merged_bundle.reports)} total report(s) [{mode_str}] -> {written_data}"
    )
    if archive_out:
        print(f"      Persisted encrypted archive -> {archive_out}")
    if markdown_dir:
        print(f"      Exported Markdown reports   -> {markdown_dir}")
    return 0


def _cmd_decrypt(args: argparse.Namespace) -> int:
    passphrase = args.passphrase or os.environ.get("REPORT_PASSPHRASE")
    if not passphrase:
        print("Error: pass --passphrase or set REPORT_PASSPHRASE.", file=sys.stderr)
        return 2
    envelope = json.loads(Path(args.input).read_text(encoding="utf-8"))
    plaintext = decrypt_json_payload(envelope, passphrase)
    rendered = json.dumps(plaintext, ensure_ascii=False, indent=2)
    if args.output:
        Path(args.output).write_text(rendered, encoding="utf-8")
        print(f"Decrypted bundle written to {args.output}")
    else:
        print(rendered)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="daily-log-reporter",
        description="Google ADK multi-agent Weekly & Monthly Daily-Log Reporter for GitHub Pages.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    gen = sub.add_parser("generate", help="Analyze Daily-Log and build the interactive GitHub Pages site.")
    src_group = gen.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--log-repo", help="Path to a local checkout of the Daily-Log repository.")
    src_group.add_argument("--github-repo", help="GitHub repo slug (e.g., 'kirbycp-g/Daily-Log') to fetch via API.")
    gen.add_argument("--branch", default="main", help="Branch to read when using --github-repo (default: main).")
    gen.add_argument(
        "--mode",
        default="auto",
        choices=["auto", "weekly", "monthly", "monthly-current", "monthly-previous", "both", "backfill_all"],
        help="Reporting window selection mode (default: auto).",
    )
    gen.add_argument("--date", help="Reference ISO date YYYY-MM-DD (defaults to today).")
    gen.add_argument(
        "--model",
        default=os.environ.get("GEMINI_MODEL", DEFAULT_MODEL),
        help=f"Gemini model name for Google ADK agents (default: {DEFAULT_MODEL}).",
    )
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
