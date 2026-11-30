"""Validate that checked-in synthetic example logs and generated reports stay schema-valid."""

from __future__ import annotations

import datetime
from pathlib import Path

from daily_log_reporter.parser import load_daily_log_from_dir
from daily_log_reporter.schemas import ReportsBundle

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLES_DIR = REPO_ROOT / "examples"


def test_sample_daily_log_parses_cleanly():
    parsed = load_daily_log_from_dir(
        EXAMPLES_DIR / "sample-daily-log",
        ref_date=datetime.date(2026, 11, 22),
    )
    assert len(parsed.entries) == 9
    assert len(parsed.pipeline) == 5
    assert len(parsed.backlog) == 2


def test_generated_example_bundle_and_markdown_files_valid():
    reports_dir = EXAMPLES_DIR / "reports"
    bundle_path = reports_dir / "sample-bundle.json"
    assert bundle_path.is_file()

    bundle = ReportsBundle.model_validate_json(bundle_path.read_text(encoding="utf-8"))
    assert set(bundle.reports.keys()) == {"2026-11", "2026-W45", "2026-W46", "2026-W47"}
    assert (reports_dir / "README.md").is_file()
    for pid, rep in bundle.reports.items():
        md_file = reports_dir / f"{pid}-{rep.period_type}-report.md"
        assert md_file.is_file(), f"Missing example markdown report: {md_file}"
        text = md_file.read_text(encoding="utf-8")
        assert "## Repeated Tasks & Improvement Insights" in text
        assert "## Missed Opportunities & Dropped Threads" in text


def test_standalone_example_html_is_self_contained():
    html_path = EXAMPLES_DIR / "example-report.html"
    assert html_path.is_file()
    html = html_path.read_text(encoding="utf-8")
    assert "window.__PRELOADED_EXAMPLE_BUNDLE__" in html
    assert "<style>" in html
    assert 'href="./styles.css"' not in html
    assert 'src="./app.js"' not in html
    assert "2026-W47" in html
    assert "2026-11" in html
