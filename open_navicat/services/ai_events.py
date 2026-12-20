"""Recoverable AI event store (agent runs, steps and chat history).

Agent runs are written to SQLite as an append-only event stream while they
happen, instead of living only in a Python list.  That buys three things:

* an interrupted run is still inspectable (and resumable) after a crash —
  :meth:`AgentEventStore.recover_interrupted` marks runs that were ``running``
  at process start as ``interrupted``;
* every tool call and observation has an audit-able trail independent of the
  provider transcript;
* chat history no longer abuses the generic ``settings`` key/value table.
"""

from __future__ import annotations

import json
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from open_navicat.config import DATA_DIR
from open_navicat.security.store import SqliteStore

#: Where agent runs and chat messages live.
AI_DB = DATA_DIR / "ai.sqlite"

SCHEMA_VERSION = 1
STATUS_RUNNING = "running"
STATUS_COMPLETED = "completed"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"
STATUS_INTERRUPTED = "interrupted"


def _migrate_v1(conn: Any) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_agent_runs (
            id            TEXT PRIMARY KEY,
            request       TEXT NOT NULL,
            connection_id TEXT NOT NULL DEFAULT '',
            database_name TEXT NOT NULL DEFAULT '',
            status        TEXT NOT NULL DEFAULT 'running',
            answer        TEXT NOT NULL DEFAULT '',
            error         TEXT NOT NULL DEFAULT '',
            created_at    REAL NOT NULL,
            updated_at    REAL NOT NULL,
            finished_at   REAL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_agent_events (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id  TEXT NOT NULL,
            seq     INTEGER NOT NULL,
            kind    TEXT NOT NULL,
            payload TEXT NOT NULL DEFAULT '{}',
            ts      REAL NOT NULL,
            UNIQUE(run_id, seq)
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_ai_agent_events_run "
        "ON ai_agent_events(run_id, seq)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS ai_chat_messages (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            seq        INTEGER NOT NULL,
            role       TEXT NOT NULL,
            content    TEXT NOT NULL,
            created_at REAL NOT NULL,
            UNIQUE(session_id, seq)
        )
        """
    )


_MIGRATIONS: dict[int, Any] = {1: _migrate_v1}


@dataclass(frozen=True)
class AgentRun:
    id: str
    request: str
    connection_id: str
    database: str
    status: str
    answer: str
    error: str
    created_at: float
    updated_at: float
    finished_at: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "request": self.request,
            "connectionId": self.connection_id,
            "database": self.database,
            "status": self.status,
            "answer": self.answer,
            "error": self.error,
            "createdAt": self.created_at,
            "updatedAt": self.updated_at,
            "finishedAt": self.finished_at,
        }


@dataclass(frozen=True)
class AgentEvent:
    run_id: str
    seq: int
    kind: str
    payload: dict[str, Any]
    ts: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "runId": self.run_id,
            "seq": self.seq,
            "kind": self.kind,
            "payload": self.payload,
            "ts": self.ts,
        }


def _run_from_row(row: Any) -> AgentRun:
    return AgentRun(
        id=row["id"],
        request=row["request"],
        connection_id=row["connection_id"],
        database=row["database_name"],
        status=row["status"],
        answer=row["answer"],
        error=row["error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        finished_at=row["finished_at"],
    )


class AgentEventStore:
    """SQLite-backed run journal + chat message store."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock = clock
        self._db = SqliteStore(AI_DB if db_path is None else db_path)
        self._db.migrate(SCHEMA_VERSION, _MIGRATIONS)

    @property
    def schema_version(self) -> int:
        return self._db.user_version()

    # ---- agent runs --------------------------------------------------------

    def create_run(
        self,
        request: str,
        *,
        connection_id: str = "",
        database: str = "",
    ) -> str:
        run_id = "run_" + secrets.token_hex(8)
        now = self._clock()
        self._db.execute(
            """
            INSERT INTO ai_agent_runs
                (id, request, connection_id, database_name, status, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, request, connection_id, database, STATUS_RUNNING, now, now),
        )
        return run_id

    def append_event(self, run_id: str, kind: str, payload: dict[str, Any]) -> int:
        now = self._clock()
        last = self._db.scalar(
            "SELECT MAX(seq) FROM ai_agent_events WHERE run_id = ?", (run_id,)
        )
        seq = int(last or 0) + 1
        self._db.execute(
            "INSERT INTO ai_agent_events (run_id, seq, kind, payload, ts) VALUES (?, ?, ?, ?, ?)",
            (run_id, seq, kind, json.dumps(payload, ensure_ascii=False, default=str), now),
        )
        self._db.execute(
            "UPDATE ai_agent_runs SET updated_at = ? WHERE id = ?", (now, run_id)
        )
        return seq

    def finish_run(
        self,
        run_id: str,
        *,
        status: str = STATUS_COMPLETED,
        answer: str = "",
        error: str = "",
    ) -> None:
        now = self._clock()
        self._db.execute(
            """
            UPDATE ai_agent_runs
               SET status = ?, answer = ?, error = ?, updated_at = ?, finished_at = ?
             WHERE id = ?
            """,
            (status, answer, error, now, now, run_id),
        )

    def get_run(self, run_id: str) -> AgentRun | None:
        row = self._db.one("SELECT * FROM ai_agent_runs WHERE id = ?", (run_id,))
        return _run_from_row(row) if row is not None else None

    def list_runs(self, limit: int = 20) -> list[AgentRun]:
        rows = self._db.query(
            "SELECT * FROM ai_agent_runs ORDER BY created_at DESC LIMIT ?", (int(limit),)
        )
        return [_run_from_row(row) for row in rows]

    def events(self, run_id: str) -> list[AgentEvent]:
        rows = self._db.query(
            "SELECT * FROM ai_agent_events WHERE run_id = ? ORDER BY seq ASC", (run_id,)
        )
        out: list[AgentEvent] = []
        for row in rows:
            try:
                payload = json.loads(row["payload"] or "{}")
            except (TypeError, ValueError):
                payload = {}
            out.append(
                AgentEvent(
                    run_id=row["run_id"],
                    seq=row["seq"],
                    kind=row["kind"],
                    payload=payload if isinstance(payload, dict) else {"value": payload},
                    ts=row["ts"],
                )
            )
        return out

    def recover_interrupted(self) -> int:
        """Mark runs left ``running`` by a previous process as interrupted."""
        return self._db.execute(
            """
            UPDATE ai_agent_runs
               SET status = ?, updated_at = ?, finished_at = ?
             WHERE status = ?
            """,
            (STATUS_INTERRUPTED, self._clock(), self._clock(), STATUS_RUNNING),
        )

    def latest_incomplete_run(self) -> AgentRun | None:
        row = self._db.one(
            "SELECT * FROM ai_agent_runs WHERE status = ? ORDER BY created_at DESC LIMIT 1",
            (STATUS_INTERRUPTED,),
        )
        return _run_from_row(row) if row is not None else None

    # ---- chat history ------------------------------------------------------

    def save_chat(self, session_id: str, messages: list[dict[str, str]]) -> None:
        """Replace the stored transcript for one session atomically."""
        now = self._clock()
        with self._db._lock:  # noqa: SLF001 - one transaction across statements
            conn = self._db._conn  # noqa: SLF001
            try:
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DELETE FROM ai_chat_messages WHERE session_id = ?", (session_id,))
                for seq, message in enumerate(messages, start=1):
                    conn.execute(
                        """
                        INSERT INTO ai_chat_messages
                            (session_id, seq, role, content, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            session_id,
                            seq,
                            str(message.get("role", "user")),
                            str(message.get("content", "")),
                            now,
                        ),
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def load_chat(self, session_id: str, limit: int = 40) -> list[dict[str, str]]:
        rows = self._db.query(
            """
            SELECT role, content FROM ai_chat_messages
             WHERE session_id = ?
             ORDER BY seq DESC LIMIT ?
            """,
            (session_id, int(limit)),
        )
        return [{"role": row["role"], "content": row["content"]} for row in reversed(rows)]

    def clear_chat(self, session_id: str) -> None:
        self._db.execute("DELETE FROM ai_chat_messages WHERE session_id = ?", (session_id,))

    def close(self) -> None:
        self._db.close()


__all__ = [
    "AI_DB",
    "STATUS_CANCELLED",
    "STATUS_COMPLETED",
    "STATUS_FAILED",
    "STATUS_INTERRUPTED",
    "STATUS_RUNNING",
    "AgentEvent",
    "AgentEventStore",
    "AgentRun",
]
