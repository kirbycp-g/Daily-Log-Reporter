"""Tests for report archive merging, Markdown export, encrypted site assembly, and CLI roundtrip."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import pytest

from daily_log_reporter.builder import (
    build_static_site,
    empty_bundle,
    load_existing_encrypted_bundle,
    merge_reports_into_bundle,
)
from daily_log_reporter.cli import main as cli_main
from daily_log_reporter.parser import parse_log_files_map, slice_period
from daily_log_reporter.periods import month_period_for_date, week_period_for_date
from daily_log_reporter.pipeline import analyze_period
from test_parser import SAMPLE_LOG


SITE_DIR = Path(__file__).resolve().parents[1] / "site"


def test_encrypted_build_archive_merge_and_markdown_export(tmp_path: Path):
    parsed = parse_log_files_map({"2026-11-log.md": SAMPLE_LOG}, ref_date=datetime.date(2026, 11, 22))
    w_rep = analyze_period(slice_period(parsed, week_period_for_date(datetime.date(2026, 11, 22))), mock_llm=True)
    m_rep = analyze_period(slice_period(parsed, month_period_for_date(datetime.date(2026, 11, 22))), mock_llm=True)

    bundle = merge_reports_into_bundle(empty_bundle(), [w_rep])
    out1 = tmp_path / "dist1"
    archive_path = tmp_path / "summaries" / "reports" / "data" / "reports.enc.json"
    md_dir = tmp_path / "summaries" / "reports"

    enc_path = build_static_site(
        bundle,
        SITE_DIR,
        out1,
        passphrase="secret-test-passphrase",
        archive_out=archive_path,
        markdown_dir=md_dir,
    )

    assert enc_path.name == "reports.enc.json"
    assert archive_path.is_file()
    assert (out1 / ".nojekyll").is_file()
    assert (out1 / "index.html").is_file()
    assert not (out1 / "data" / "reports.json").exists()
    assert list(out1.rglob("*.md")) == []

    # Verify Markdown reports were exported to the separate private summaries dir
    weekly_md = md_dir / "2026-W47-weekly-report.md"
    index_md = md_dir / "README.md"
    assert weekly_md.is_file()
    assert index_md.is_file()
    assert "Repeated Tasks & Improvement Insights" in weekly_md.read_text(encoding="utf-8")
    assert "Missed Opportunities & Dropped Threads" in weekly_md.read_text(encoding="utf-8")
    assert "2026-W47-weekly-report.md" in index_md.read_text(encoding="utf-8")

    # Load encrypted archive back from durable archive_path and merge monthly report
    reloaded = load_existing_encrypted_bundle("secret-test-passphrase", file_path=archive_path)
    assert "2026-W47" in reloaded.reports

    merged = merge_reports_into_bundle(reloaded, [m_rep])
    assert set(merged.reports.keys()) == {"2026-W47", "2026-11"}
    assert len(merged.index) == 2


def test_refuses_markdown_dir_inside_pages_output(tmp_path: Path):
    out_dir = tmp_path / "dist"
    with pytest.raises(ValueError, match="Security check failed"):
        build_static_site(
            empty_bundle(),
            SITE_DIR,
            out_dir,
            passphrase="secret",
            markdown_dir=out_dir / "reports",
        )


def test_refuses_build_without_passphrase_by_default(tmp_path: Path):
    with pytest.raises(ValueError):
        build_static_site(empty_bundle(), SITE_DIR, tmp_path / "dist", passphrase=None)


def test_cli_generate_with_archive_reuse_and_markdown_export(tmp_path: Path):
    log_dir = tmp_path / "mock-daily-log"
    log_dir.mkdir()
    (log_dir / "2026-11-log.md").write_text(SAMPLE_LOG, encoding="utf-8")

    out_dir = tmp_path / "site-dist"
    md_dir = log_dir / "summaries" / "reports"
    archive_file = md_dir / "data" / "reports.enc.json"

    # First run: weekly only
    code1 = cli_main(
        [
            "generate",
            "--log-repo",
            str(log_dir),
            "--mode",
            "weekly",
            "--date",
            "2026-11-22",
            "--passphrase",
            "cli-pass-123",
            "--archive-out",
            str(archive_file),
            "--markdown-dir",
            str(md_dir),
            "--output-dir",
            str(out_dir),
            "--mock-llm",
        ]
    )
    assert code1 == 0
    assert archive_file.is_file()
    assert (md_dir / "2026-W47-weekly-report.md").is_file()

    # Second run: monthly only — must auto-load previous weekly from --archive-out!
    code2 = cli_main(
        [
            "generate",
            "--log-repo",
            str(log_dir),
            "--mode",
            "monthly",
            "--date",
            "2026-11-22",
            "--passphrase",
            "cli-pass-123",
            "--archive-out",
            str(archive_file),
            "--markdown-dir",
            str(md_dir),
            "--output-dir",
            str(out_dir),
            "--mock-llm",
        ]
    )
    assert code2 == 0
    assert (md_dir / "2026-11-monthly-report.md").is_file()
    assert not (out_dir / "data" / "reports.json").exists()
    assert list(out_dir.rglob("*.md")) == []

    # Verify CLI decrypt recovers BOTH preserved weekly + new monthly reports
    decrypted_file = tmp_path / "recovered.json"
    dec_code = cli_main(
        [
            "decrypt",
            "--input",
            str(out_dir / "data" / "reports.enc.json"),
            "--passphrase",
            "cli-pass-123",
            "--output",
            str(decrypted_file),
        ]
    )
    assert dec_code == 0
    data = json.loads(decrypted_file.read_text(encoding="utf-8"))
    assert set(data["reports"].keys()) == {"2026-W47", "2026-11"}
