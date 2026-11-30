"""Persistent ADK session storage (DatabaseSessionService), SQLite long-term memory,
and asynchronous background memory consolidation.
"""

from __future__ import annotations

import asyncio
import datetime
import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from google.adk.events.event import Event
from google.adk.memory.base_memory_service import BaseMemoryService, SearchMemoryResponse
from google.adk.memory.memory_entry import MemoryEntry
from google.adk.sessions import DatabaseSessionService, Session
from google.genai import types

from daily_log_reporter.observability import (
    IntentOutcomeRecord,
    get_logger,
    get_tracer,
    log_intent_outcome,
    sanitize_span_attributes,
)
from daily_log_reporter.pii import DEFAULT_REDACTOR, PIIRedactor
from daily_log_reporter.schemas import PeriodReport

DEFAULT_SESSION_DB_PATH = Path(".adk/sessions.db")
DEFAULT_MEMORY_DB_PATH = Path(".adk/memory.db")


def resolve_session_db_path(explicit: Optional[Path] = None) -> Path:
    if explicit is not None:
        return explicit
    env_val = os.environ.get("DAILY_LOG_SESSION_DB")
    if env_val:
        return Path(env_val)
    return DEFAULT_SESSION_DB_PATH


def resolve_memory_db_path(explicit: Optional[Path] = None) -> Path:
    if explicit is not None:
        return explicit
    env_val = os.environ.get("DAILY_LOG_MEMORY_DB")
    if env_val:
        return Path(env_val)
    return DEFAULT_MEMORY_DB_PATH


def create_persistent_session_service(
    db_path: Optional[Path] = None,
    db_url: Optional[str] = None,
) -> DatabaseSessionService:
    """Create a persistent ADK DatabaseSessionService backed by SQLite (or custom SQLAlchemy URL)."""
    if db_url:
        resolved_url = db_url
    else:
        path = resolve_session_db_path(db_path).resolve()
        path.parent.mkdir(parents=True, exist_ok=True)
        resolved_url = f"sqlite+aiosqlite:///{path}"

    get_logger("memory_store").info(
        "Initialized persistent ADK DatabaseSessionService.",
        extra={
            "event": "session_service_initialized",
            "details": {"backend": "DatabaseSessionService", "url_scheme": resolved_url.split("://")[0]},
        },
    )
    return DatabaseSessionService(db_url=resolved_url)


class SqliteMemoryService(BaseMemoryService):
    """Persistent SQLite-backed implementation of Google ADK's BaseMemoryService.

    Stores consolidated episodic insights (recurring toil patterns, unresolved opportunities,
    and workstream snapshots) across reporting runs so future periods recall cross-month context.
    """

    def __init__(
        self,
        db_path: Optional[Path] = None,
        redactor: PIIRedactor = DEFAULT_REDACTOR,
    ) -> None:
        self.db_path = resolve_memory_db_path(db_path).resolve()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.redactor = redactor
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS memories (
                    id TEXT PRIMARY KEY,
                    app_name TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    author TEXT NOT NULL,
                    content_text TEXT NOT NULL,
                    custom_metadata TEXT NOT NULL,
                    timestamp TEXT NOT NULL
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_memories_app_user ON memories (app_name, user_id)"
            )
            conn.commit()

    def _insert_record(
        self,
        *,
        app_name: str,
        user_id: str,
        text: str,
        author: str = "memory_consolidator",
        metadata: Optional[Dict[str, Any]] = None,
        memory_id: Optional[str] = None,
        timestamp: Optional[str] = None,
    ) -> str:
        clean_res = self.redactor.redact_text(text)
        clean_meta, _, _ = self.redactor.redact_value(metadata or {})
        rec_id = memory_id or uuid.uuid4().hex
        ts = timestamp or datetime.datetime.now(datetime.timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO memories
                    (id, app_name, user_id, author, content_text, custom_metadata, timestamp)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rec_id,
                    app_name,
                    user_id,
                    author,
                    clean_res.text,
                    json.dumps(clean_meta, ensure_ascii=False),
                    ts,
                ),
            )
            conn.commit()
        return rec_id

    async def add_session_to_memory(self, session: Session) -> None:
        """Persist meaningful events and synthesized state summaries from a completed ADK Session."""
        app_name = session.app_name
        user_id = session.user_id

        # 1. Persist non-empty textual events
        for idx, ev in enumerate(getattr(session, "events", []) or []):
            if not ev.content or not ev.content.parts:
                continue
            parts_text = [p.text.strip() for p in ev.content.parts if getattr(p, "text", None)]
            joined = " ".join(t for t in parts_text if t)
            if len(joined) < 20:
                continue
            await asyncio.to_thread(
                self._insert_record,
                app_name=app_name,
                user_id=user_id,
                text=joined[:2000],
                author=ev.author or "agent",
                metadata={"session_id": session.id, "source": "session_event", "event_index": idx},
                memory_id=f"{session.id}:ev:{idx}",
            )

        # 2. Persist compact summaries from structured session state outputs
        state = getattr(session, "state", {}) or {}
        for key in ("work_summary", "pattern_insights", "missed_opportunities", "executive_synthesis"):
            val = state.get(key)
            if val:
                serialized = (
                    json.dumps(val, ensure_ascii=False, default=str)
                    if not isinstance(val, str)
                    else val
                )
                await asyncio.to_thread(
                    self._insert_record,
                    app_name=app_name,
                    user_id=user_id,
                    text=f"[{key}] {serialized[:1800]}",
                    author=key,
                    metadata={"session_id": session.id, "source": "session_state", "state_key": key},
                    memory_id=f"{session.id}:state:{key}",
                )

    async def add_events_to_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        events: Sequence[Event],
        session_id: Optional[str] = None,
        custom_metadata: Optional[Dict[str, Any]] = None,
    ) -> None:
        for idx, ev in enumerate(events):
            if not ev.content or not ev.content.parts:
                continue
            joined = " ".join(
                p.text.strip() for p in ev.content.parts if getattr(p, "text", None) and p.text.strip()
            )
            if not joined:
                continue
            meta = dict(custom_metadata or {})
            if session_id:
                meta["session_id"] = session_id
            await asyncio.to_thread(
                self._insert_record,
                app_name=app_name,
                user_id=user_id,
                text=joined[:2000],
                author=ev.author or "agent",
                metadata=meta,
            )

    async def add_memory_entry(
        self,
        *,
        app_name: str,
        user_id: str,
        text: str,
        author: str = "memory_consolidator",
        metadata: Optional[Dict[str, Any]] = None,
        memory_id: Optional[str] = None,
    ) -> str:
        """Persist a single distilled episodic memory entry asynchronously."""
        return await asyncio.to_thread(
            self._insert_record,
            app_name=app_name,
            user_id=user_id,
            text=text,
            author=author,
            metadata=metadata,
            memory_id=memory_id,
        )

    def search_memory_sync(
        self,
        *,
        app_name: str,
        user_id: str,
        query: str,
    ) -> SearchMemoryResponse:
        """Synchronous persistent SQLite memory search (safe inside running async loops too)."""
        rows = self._fetch_rows(app_name, user_id)
        tokens = [t for t in re.findall(r"[a-z0-9]{3,}", (query or "").lower())]

        scored: List[tuple[int, str, sqlite3.Row]] = []
        for row in rows:
            blob = f"{row['content_text']} {row['custom_metadata']}".lower()
            score = sum(1 for tok in tokens if tok in blob) if tokens else 1
            if score > 0 or not tokens:
                scored.append((score, row["timestamp"], row))

        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        top_rows = [r for _, _, r in scored[:12]]

        memories: List[MemoryEntry] = []
        for row in top_rows:
            meta = json.loads(row["custom_metadata"]) if row["custom_metadata"] else {}
            memories.append(
                MemoryEntry(
                    id=row["id"],
                    author=row["author"],
                    timestamp=row["timestamp"],
                    custom_metadata=meta,
                    content=types.Content(
                        role="model",
                        parts=[types.Part(text=row["content_text"])],
                    ),
                )
            )
        return SearchMemoryResponse(memories=memories)

    async def search_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        query: str,
    ) -> SearchMemoryResponse:
        """Search persistent memories asynchronously using token-overlap + recency ranking."""
        return await asyncio.to_thread(
            self.search_memory_sync,
            app_name=app_name,
            user_id=user_id,
            query=query,
        )

    def _fetch_rows(self, app_name: str, user_id: str) -> List[sqlite3.Row]:
        with self._connect() as conn:
            cur = conn.execute(
                """
                SELECT id, author, content_text, custom_metadata, timestamp
                FROM memories
                WHERE app_name = ? AND user_id = ?
                ORDER BY timestamp DESC
                LIMIT 200
                """,
                (app_name, user_id),
            )
            return cur.fetchall()

    async def delete_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        memory_id: str,
    ) -> None:
        def _del() -> None:
            with self._connect() as conn:
                conn.execute(
                    "DELETE FROM memories WHERE app_name = ? AND user_id = ? AND id = ?",
                    (app_name, user_id, memory_id),
                )
                conn.commit()

        await asyncio.to_thread(_del)


class BackgroundMemoryConsolidator:
    """Asynchronous background worker that consolidates completed reports into long-term memory.

    Launches non-blocking `asyncio.Task` jobs after period analysis completes so report
    generation remains responsive, while providing `drain()` for graceful flush before exit.
    """

    def __init__(self, memory_service: SqliteMemoryService) -> None:
        self.memory_service = memory_service
        self._tasks: List[asyncio.Task[int]] = []
        self._log = get_logger("memory_consolidator")

    def schedule_consolidation(
        self,
        *,
        app_name: str,
        user_id: str,
        report: PeriodReport,
        session: Optional[Session] = None,
    ) -> asyncio.Task[int]:
        """Schedule non-blocking background consolidation of a PeriodReport (+ optional ADK session)."""
        task = asyncio.create_task(
            self._consolidate_worker(
                app_name=app_name,
                user_id=user_id,
                report=report,
                session=session,
            ),
            name=f"memory-consolidate-{report.period_id}",
        )
        self._tasks.append(task)
        return task

    async def _consolidate_worker(
        self,
        *,
        app_name: str,
        user_id: str,
        report: PeriodReport,
        session: Optional[Session] = None,
    ) -> int:
        tracer = get_tracer("daily-log-reporter.memory")
        start = time.perf_counter()
        written = 0
        with tracer.start_as_current_span(
            "memory.consolidate_background",
            attributes=sanitize_span_attributes(
                {"period.id": report.period_id, "period.type": report.period_type}
            ),
        ):
            try:
                if session is not None:
                    await self.memory_service.add_session_to_memory(session)

                # 1. Distill executive period summary memory
                await self.memory_service.add_memory_entry(
                    app_name=app_name,
                    user_id=user_id,
                    memory_id=f"period:{report.period_id}:headline",
                    author="ExecutiveSynthesizerAgent",
                    text=(
                        f"{report.period_id} ({report.label}) — {report.executive_synthesis.headline}. "
                        f"Health: {report.executive_synthesis.health_score.overall}/100. "
                        f"{report.work_summary.executive_summary}"
                    ),
                    metadata={
                        "period_id": report.period_id,
                        "period_type": report.period_type,
                        "category": "period_summary",
                        "health_score": report.executive_synthesis.health_score.overall,
                    },
                )
                written += 1

                # 2. Distill recurring task / toil signatures
                for idx, pat in enumerate(report.pattern_insights.repeated_tasks):
                    await self.memory_service.add_memory_entry(
                        app_name=app_name,
                        user_id=user_id,
                        memory_id=f"period:{report.period_id}:pattern:{idx}",
                        author="PatternAndImprovementAgent",
                        text=(
                            f"Recurring pattern ({pat.workstream}, {pat.impact} impact, {pat.improvement_type}): "
                            f"{pat.title}. Root cause: {pat.root_cause}. Recommendation: {pat.recommendation}"
                        ),
                        metadata={
                            "period_id": report.period_id,
                            "workstream": pat.workstream,
                            "category": "repeated_pattern",
                            "impact": pat.impact,
                        },
                    )
                    written += 1

                # 3. Distill unresolved missed opportunities for longitudinal tracking
                for opp in report.missed_opportunities.opportunities:
                    await self.memory_service.add_memory_entry(
                        app_name=app_name,
                        user_id=user_id,
                        memory_id=f"period:{report.period_id}:opp:{opp.id_slug}",
                        author="MissedOpportunitiesAgent",
                        text=(
                            f"Opportunity [{opp.severity.upper()}] ({opp.workstream}, {opp.category}, {opp.evidence_date}): "
                            f"{opp.title}. Action: {opp.recommended_action}"
                        ),
                        metadata={
                            "period_id": report.period_id,
                            "workstream": opp.workstream,
                            "category": "missed_opportunity",
                            "severity": opp.severity,
                            "evidence_date": opp.evidence_date,
                        },
                    )
                    written += 1

                latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                log_intent_outcome(
                    IntentOutcomeRecord(
                        actor="BackgroundMemoryConsolidator",
                        actor_type="memory",
                        intent=f"Consolidate episodic patterns & opportunities from {report.period_id} into persistent SQLite memory",
                        outcome=f"Persisted {written} consolidated memory entries asynchronously.",
                        status="succeeded",
                        latency_ms=latency_ms,
                        metadata={"period_id": report.period_id, "entries_written": written},
                    ),
                    logger=self._log,
                )
                return written
            except Exception as exc:
                latency_ms = round((time.perf_counter() - start) * 1000.0, 2)
                log_intent_outcome(
                    IntentOutcomeRecord(
                        actor="BackgroundMemoryConsolidator",
                        actor_type="memory",
                        intent=f"Consolidate episodic memories for {report.period_id}",
                        outcome=f"Background memory consolidation failed: {exc}",
                        status="error",
                        latency_ms=latency_ms,
                    ),
                    logger=self._log,
                )
                return written

    async def drain(self, timeout: float = 15.0) -> int:
        """Await all pending background consolidation tasks cleanly before process shutdown."""
        if not self._tasks:
            return 0
        pending = list(self._tasks)
        self._tasks.clear()
        results = await asyncio.wait_for(asyncio.gather(*pending, return_exceptions=True), timeout=timeout)
        return sum(r for r in results if isinstance(r, int))


async def recall_long_term_memory_context(
    memory_service: SqliteMemoryService,
    *,
    app_name: str,
    user_id: str,
    query: str,
    max_entries: int = 8,
) -> str:
    """Format persistent long-term memories into a concise context block for specialist agents."""
    resp = await memory_service.search_memory(app_name=app_name, user_id=user_id, query=query)
    if not resp.memories:
        return "No consolidated long-term memories stored from earlier reporting runs yet."

    lines = [f"Recalled {min(len(resp.memories), max_entries)} consolidated long-term memory item(s):"]
    for entry in resp.memories[:max_entries]:
        txt = ""
        if entry.content and entry.content.parts:
            txt = " ".join(p.text for p in entry.content.parts if getattr(p, "text", None))
        meta = entry.custom_metadata or {}
        tag = meta.get("period_id", entry.author or "memory")
        lines.append(f"- [{tag}] {txt[:320]}")
    return "\n".join(lines)
