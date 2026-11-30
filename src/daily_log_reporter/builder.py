"""Report archive manager, AES-256-GCM bundler, and static GitHub Pages site builder."""

from __future__ import annotations

import datetime
import json
import shutil
from pathlib import Path
from typing import Iterable, Optional

import httpx

from daily_log_reporter.crypto import decrypt_json_payload, encrypt_json_payload
from daily_log_reporter.markdown_export import export_markdown_reports
from daily_log_reporter.observability import get_logger
from daily_log_reporter.schemas import PeriodIndexEntry, PeriodReport, ReportsBundle

_log = get_logger("builder")


def empty_bundle(source_repo: str = "Daily-Log") -> ReportsBundle:
    return ReportsBundle(
        schema_version="1.0",
        generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        source_repo=source_repo,
        index=[],
        reports={},
    )


def load_existing_encrypted_bundle(
    passphrase: str,
    file_path: Optional[Path] = None,
    remote_url: Optional[str] = None,
    source_repo: str = "Daily-Log",
) -> ReportsBundle:
    """Load and decrypt a previously published ReportsBundle if available.

    Gracefully returns an empty bundle if neither file nor remote archive exists yet
    (e.g., on the very first GitHub Actions deployment).
    """
    envelope = None

    if file_path and file_path.is_file():
        envelope = json.loads(file_path.read_text(encoding="utf-8"))
    elif remote_url:
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True) as client:
                resp = client.get(remote_url)
                if resp.status_code == 200:
                    envelope = resp.json()
                elif resp.status_code == 404:
                    return empty_bundle(source_repo=source_repo)
                else:
                    _log.warning(
                        "Remote encrypted archive unavailable; starting fresh.",
                        extra={
                            "event": "archive_fetch_skipped",
                            "details": {"status_code": resp.status_code},
                        },
                    )
                    return empty_bundle(source_repo=source_repo)
        except Exception as exc:
            _log.warning(
                "Skipping remote archive fetch due to transport error; starting fresh.",
                extra={"event": "archive_fetch_error", "details": {"error": str(exc)}},
            )
            return empty_bundle(source_repo=source_repo)

    if not envelope:
        return empty_bundle(source_repo=source_repo)

    raw_bundle = decrypt_json_payload(envelope, passphrase)
    return ReportsBundle.model_validate(raw_bundle)


def load_existing_plaintext_bundle(
    file_path: Optional[Path],
    source_repo: str = "Daily-Log",
) -> ReportsBundle:
    if file_path and file_path.is_file():
        return ReportsBundle.model_validate_json(file_path.read_text(encoding="utf-8"))
    return empty_bundle(source_repo=source_repo)


def _index_entry_from_report(report: PeriodReport) -> PeriodIndexEntry:
    return PeriodIndexEntry(
        period_id=report.period_id,
        period_type=report.period_type,
        label=report.label,
        start_date=report.start_date,
        end_date=report.end_date,
        logged_days=report.metrics.logged_days,
        completed_tasks_count=report.metrics.completed_tasks_count,
        open_tasks_count=report.metrics.open_tasks_count,
        stale_tasks_count=report.metrics.stale_tasks_count,
        opportunities_count=len(report.missed_opportunities.opportunities),
        patterns_count=len(report.pattern_insights.repeated_tasks),
        health_score=report.executive_synthesis.health_score.overall,
        headline=report.executive_synthesis.headline,
        generated_at=report.generated_at,
    )


def merge_reports_into_bundle(
    bundle: ReportsBundle,
    new_reports: Iterable[PeriodReport],
) -> ReportsBundle:
    """Insert or update reports inside a ReportsBundle and rebuild its sorted index."""
    reports_map = dict(bundle.reports)
    for rep in new_reports:
        reports_map[rep.period_id] = rep

    index_entries = [_index_entry_from_report(rep) for rep in reports_map.values()]
    # Newest period first; if same start_date, monthly then weekly
    index_entries.sort(key=lambda item: (item.start_date, item.period_id), reverse=True)

    return ReportsBundle(
        schema_version="1.0",
        generated_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        source_repo=bundle.source_repo,
        index=index_entries,
        reports=reports_map,
    )


def build_static_site(
    bundle: ReportsBundle,
    site_template_dir: Path,
    output_dir: Path,
    passphrase: Optional[str] = None,
    allow_unencrypted: bool = False,
    archive_out: Optional[Path] = None,
    markdown_dir: Optional[Path] = None,
) -> Path:
    """Assemble the static GitHub Pages output directory with encrypted report data.

    Optionally also persists:
      - `archive_out`: a durable copy of the encrypted `reports.enc.json` inside the
        consuming Daily-Log repo (so multi-period history is git-versioned cleanly).
      - `markdown_dir`: human-readable per-period Markdown reports + README.md index
        for direct reading inside the private Daily-Log repository / VS Code.

    Security invariant:
      Unless `allow_unencrypted=True` is explicitly requested (strictly for local previews),
      `passphrase` MUST be provided, ONLY `data/reports.enc.json` is written inside
      `output_dir`, and an explicit post-build check guarantees no plaintext report or
      Markdown file exists in `output_dir`.
    """
    if not allow_unencrypted and not passphrase:
        raise ValueError(
            "REPORT_PASSPHRASE is required to build encrypted GitHub Pages output. "
            "Pass --unencrypted-local-preview ONLY for local offline viewing."
        )

    if not site_template_dir.is_dir():
        raise FileNotFoundError(f"Static site template directory not found: {site_template_dir}")

    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    # Copy frontend assets (never copy any stray local data/ folder from site/)
    for item in site_template_dir.iterdir():
        if item.name in ("data", ".DS_Store"):
            continue
        dest = output_dir / item.name
        if item.is_dir():
            shutil.copytree(item, dest)
        else:
            shutil.copy2(item, dest)

    # Ensure GitHub Pages serves files cleanly without Jekyll interference
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")

    data_dir = output_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    payload_dict = bundle.model_dump(mode="json")

    if markdown_dir is not None:
        # Ensure markdown_dir is never placed inside the public GitHub Pages output_dir
        try:
            markdown_dir.resolve().relative_to(output_dir.resolve())
            raise ValueError(
                f"Security check failed: markdown_dir ({markdown_dir}) must not be inside output_dir ({output_dir})."
            )
        except ValueError as exc:
            if "Security check failed" in str(exc):
                raise
        export_markdown_reports(bundle, markdown_dir)

    if passphrase and not allow_unencrypted:
        encrypted_envelope = encrypt_json_payload(payload_dict, passphrase)
        encoded = json.dumps(encrypted_envelope, ensure_ascii=False, separators=(",", ":"))
        target_path = data_dir / "reports.enc.json"
        target_path.write_text(encoded, encoding="utf-8")

        if archive_out is not None:
            archive_out.parent.mkdir(parents=True, exist_ok=True)
            archive_out.write_text(encoded, encoding="utf-8")

        verify_no_plaintext_leak(output_dir)
        return target_path

    # Explicit local unencrypted preview mode
    rendered = json.dumps(payload_dict, ensure_ascii=False, indent=2)
    target_path = data_dir / "reports.json"
    target_path.write_text(rendered, encoding="utf-8")
    if archive_out is not None:
        archive_out.parent.mkdir(parents=True, exist_ok=True)
        archive_out.write_text(rendered, encoding="utf-8")
    return target_path


def verify_no_plaintext_leak(output_dir: Path) -> None:
    """Assert that encrypted builds contain zero plaintext report JSON or Markdown artifacts."""
    plaintext_file = output_dir / "data" / "reports.json"
    if plaintext_file.exists():
        raise RuntimeError(f"Security check failed: plaintext report file found at {plaintext_file}")
    md_files = list(output_dir.rglob("*.md"))
    if md_files:
        raise RuntimeError(f"Security check failed: plaintext Markdown file(s) found in Pages output: {md_files}")
    enc_file = output_dir / "data" / "reports.enc.json"
    if not enc_file.is_file():
        raise RuntimeError(f"Security check failed: encrypted bundle missing at {enc_file}")
    parsed = json.loads(enc_file.read_text(encoding="utf-8"))
    if parsed.get("encrypted") is not True or "ciphertext" not in parsed:
        raise RuntimeError("Security check failed: reports.enc.json is not a valid encrypted envelope.")
    if "reports" in parsed or "daily_entries" in parsed:
        raise RuntimeError("Security check failed: unexpected plaintext fields detected in reports.enc.json.")
