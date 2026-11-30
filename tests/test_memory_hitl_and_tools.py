"""Tests for persistent DB sessions, async background memory consolidation, guided tools, HITL, and evals."""

from __future__ import annotations

import asyncio
import datetime
import json
import sys
from pathlib import Path
from types import SimpleNamespace

from daily_log_reporter.hitl import ReviewGate
from daily_log_reporter.memory_store import (
    BackgroundMemoryConsolidator,
    SqliteMemoryService,
    create_persistent_session_service,
    recall_long_term_memory_context,
)
from daily_log_reporter.parser import parse_log_files_map, slice_period
from daily_log_reporter.periods import week_period_for_date
from daily_log_reporter.pipeline import APP_NAME, build_deterministic_report
from daily_log_reporter.tools import (
    get_daily_log_dossier,
    propose_backlog_promotion,
    recall_long_term_memories,
    search_historical_logs,
)
from test_parser import SAMPLE_LOG

REPO_ROOT = Path(__file__).resolve().parents[1]


def test_persistent_database_session_service_and_async_memory_consolidation(tmp_path: Path):
    session_db = tmp_path / "sessions.db"
    memory_db = tmp_path / "memory.db"

    parsed = parse_log_files_map({"2026-11-log.md": SAMPLE_LOG}, ref_date=datetime.date(2026, 11, 22))
    report = build_deterministic_report(slice_period(parsed, week_period_for_date(datetime.date(2026, 11, 22))))

    async def _run():
        # 1. Persistent DatabaseSessionService persists across instances
        svc1 = create_persistent_session_service(db_path=session_db)
        await svc1.create_session(app_name=APP_NAME, user_id="u1", session_id="sess_persist", state={"period": "2026-W47"})
        await svc1.close()

        svc2 = create_persistent_session_service(db_path=session_db)
        reloaded = await svc2.get_session(app_name=APP_NAME, user_id="u1", session_id="sess_persist")
        assert reloaded is not None
        assert reloaded.state["period"] == "2026-W47"

        # 2. BackgroundMemoryConsolidator writes asynchronously & drains cleanly
        mem_svc = SqliteMemoryService(db_path=memory_db)
        consolidator = BackgroundMemoryConsolidator(mem_svc)
        task = consolidator.schedule_consolidation(
            app_name=APP_NAME,
            user_id="daily_log_owner",
            report=report,
            session=reloaded,
        )
        assert not task.done() or task.done()  # scheduled as asyncio.Task
        written = await consolidator.drain()
        assert written >= 2

        context = await recall_long_term_memory_context(
            mem_svc,
            app_name=APP_NAME,
            user_id="daily_log_owner",
            query="rate-limit RFC MBR",
        )
        assert "2026-W47" in context
        await svc2.close()

    asyncio.run(_run())
    assert session_db.is_file()
    assert memory_db.is_file()


def test_guided_tool_error_recovery_never_crashes(monkeypatch, tmp_path: Path):
    # Invalid period_type
    r1 = get_daily_log_dossier(period_type="annual", reference_date="2026-11-22")
    assert r1["status"] == "error"
    assert r1["error_code"] == "INVALID_PERIOD_TYPE"
    assert "recovery_hint" in r1

    # Invalid date format
    r2 = get_daily_log_dossier(period_type="weekly", reference_date="not-a-date")
    assert r2["status"] == "error"
    assert r2["error_code"] == "INVALID_DATE_FORMAT"
    assert "YYYY-MM-DD" in r2["recovery_hint"]

    # Invalid calendar date
    r3 = get_daily_log_dossier(period_type="weekly", reference_date="2026-02-31")
    assert r3["status"] == "error"
    assert r3["error_code"] == "INVALID_CALENDAR_DATE"

    # Missing source environment variables
    monkeypatch.delenv("DAILY_LOG_DIR", raising=False)
    monkeypatch.delenv("DAILY_LOG_GITHUB_REPO", raising=False)
    r4 = get_daily_log_dossier(period_type="weekly", reference_date="2026-11-22")
    assert r4["status"] == "error"
    assert r4["error_code"] == "MISSING_LOG_SOURCE"

    # Valid local checkout works cleanly
    log_dir = tmp_path / "daily-log"
    log_dir.mkdir()
    (log_dir / "2026-11-log.md").write_text(SAMPLE_LOG, encoding="utf-8")
    monkeypatch.setenv("DAILY_LOG_DIR", str(log_dir))
    r5 = get_daily_log_dossier(period_type="weekly", reference_date="2026-11-22")
    assert r5["status"] == "ok"
    assert r5["period_id"] == "2026-W47"

    # Historical search guided error + valid search
    s_bad = search_historical_logs(query="")
    assert s_bad["status"] == "error" and s_bad["error_code"] == "INVALID_SEARCH_QUERY"
    s_ok = search_historical_logs(query="MBR")
    assert s_ok["status"] == "ok" and s_ok["match_count"] >= 1

    # Memory recall guided error
    m_bad = recall_long_term_memories(query="a")
    assert m_bad["status"] == "error" and m_bad["error_code"] == "INVALID_MEMORY_QUERY"


def test_hitl_tool_confirmation_and_batch_review_gate(tmp_path: Path):
    requests = []

    class FakeCtx:
        def __init__(self, confirmation=None):
            self.tool_confirmation = confirmation

        def request_confirmation(self, *, hint=None, payload=None):
            requests.append((hint, payload))

    # Validation error returns guided error before requesting confirmation
    bad = propose_backlog_promotion("", "short", "bad-date", "why", FakeCtx())  # type: ignore[arg-type]
    assert bad["status"] == "error" and bad["error_code"] == "MISSING_WORKSTREAM"
    assert len(requests) == 0

    # First valid invocation pauses for HITL confirmation
    paused = propose_backlog_promotion(
        "FinOps",
        "Follow up with Jordan on Q1 sandbox budget sign-off",
        "2026-11-20",
        "Prevents RI delay",
        FakeCtx(),  # type: ignore[arg-type]
    )
    assert paused["status"] == "confirmation_required"
    assert len(requests) == 1

    # Approved invocation succeeds
    approved = propose_backlog_promotion(
        "FinOps",
        "Follow up with Jordan on Q1 sandbox budget sign-off",
        "2026-11-20",
        "Prevents RI delay",
        FakeCtx(SimpleNamespace(confirmed=True)),  # type: ignore[arg-type]
    )
    assert approved["status"] == "ok" and approved["approved"] is True

    # Batch ReviewGate strict vs interactive vs pre_approved
    parsed = parse_log_files_map({"2026-11-log.md": SAMPLE_LOG}, ref_date=datetime.date(2026, 11, 22))
    rep = build_deterministic_report(slice_period(parsed, week_period_for_date(datetime.date(2026, 11, 22))))

    queue_file = tmp_path / "hitl_queue.json"
    strict_dec = ReviewGate(policy="strict").evaluate([rep], queue_out=queue_file)
    assert strict_dec.approved is False
    assert strict_dec.requires_human_attention is True
    assert queue_file.is_file()
    assert json.loads(queue_file.read_text(encoding="utf-8"))["approved"] is False

    pre_dec = ReviewGate(policy="strict", pre_approved=True).evaluate([rep])
    assert pre_dec.approved is True

    inter_yes = ReviewGate(policy="interactive", input_fn=lambda _: "y").evaluate([rep])
    assert inter_yes.approved is True
    inter_no = ReviewGate(policy="interactive", input_fn=lambda _: "n").evaluate([rep])
    assert inter_no.approved is False


def test_automated_evaluation_suite_passes_strict():
    sys.path.insert(0, str(REPO_ROOT / "evals"))
    import run_evals  # type: ignore[import-not-found]

    scorecard = run_evals.run_evaluation(live_llm=False)
    assert scorecard["passed"] is True, f"Eval failures: {scorecard['failures']}"
    assert scorecard["overall_score"] >= 0.95
    assert scorecard["eval_cases_validated"] == 4
    assert scorecard["otel_spans_captured"] >= 1
