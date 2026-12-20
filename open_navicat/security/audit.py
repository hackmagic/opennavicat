"""Tamper-evident audit log for every database action an agent takes.

The question this answers is not "what did the model say?" but "what ran, on
which connection, in whose name, and who approved it?".  Each row keeps the
provenance the MCP layer already returns to the client, plus the outcome the
model does not see: rows returned, rows affected, duration, failure code.

Rows are linked: every event stores the hash of the previous event and a hash
over its own fields, so deleting or editing one row breaks the chain and
:meth:`AuditLog.verify` points at the first bad sequence number.  That is not a
signature — someone who can rewrite the whole file can also rewrite the chain —
but it makes silent tampering detectable, which is what an audit trail is for.

Nothing sensitive is stored: statements pass through :func:`redact`, are
trimmed, and result rows are never written.  The log stays on this machine.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from open_navicat.config import DATA_DIR
from open_navicat.errors import redact
from open_navicat.security.store import SqliteStore

#: Where the audit trail lives.
AUDIT_DB = DATA_DIR / "audit.sqlite"

#: The hash before the first event.
GENESIS = "0" * 64

#: Statements are previews, not archives.
MAX_SQL_CHARS = 4000
MAX_DETAIL_CHARS = 2000

DEFAULT_ACTOR = "mcp"


def _digest(prev_hash: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(f"{prev_hash}\n{canonical}".encode("utf-8")).hexdigest()


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="milliseconds")


@dataclass(frozen=True)
class AuditEvent:
    """One recorded action."""

    seq: int
    id: str
    ts: float
    actor: str
    action: str
    decision: str
    connection_id: str = ""
    engine: str = ""
    database: str = ""
    sql_text: str = ""
    sql_hash: str = ""
    risk: str = ""
    tier: str = ""
    approval_id: str = ""
    approver: str = ""
    row_count: int | None = None
    affected_rows: int | None = None
    duration_ms: float | None = None
    outcome: str = "ok"
    error_code: str = ""
    detail: str = ""
    prev_hash: str = GENESIS
    hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "seq": self.seq,
            "id": self.id,
            "timestamp": _iso(self.ts),
            "actor": self.actor,
            "action": self.action,
            "decision": self.decision,
            "connectionId": self.connection_id,
            "engine": self.engine,
            "database": self.database,
            "sql": self.sql_text,
            "sqlHash": self.sql_hash,
            "risk": self.risk,
            "tier": self.tier,
            "approvalId": self.approval_id,
            "approver": self.approver,
            "rowCount": self.row_count,
            "affectedRows": self.affected_rows,
            "durationMs": self.duration_ms,
            "outcome": self.outcome,
            "errorCode": self.error_code,
            "detail": self.detail,
            "prevHash": self.prev_hash,
            "hash": self.hash,
        }


@dataclass(frozen=True)
class AuditVerification:
    """Result of walking the chain."""

    ok: bool
    checked: int
    first_bad_seq: int | None = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"ok": self.ok, "checked": self.checked}
        if not self.ok:
            payload["firstBadSeq"] = self.first_bad_seq
            payload["reason"] = self.reason
        return payload


#: Columns whose values form the hashed payload, in a fixed order.
_HASHED = (
    "seq",
    "id",
    "ts",
    "actor",
    "action",
    "decision",
    "connection_id",
    "engine",
    "database_name",
    "sql_text",
    "sql_hash",
    "risk",
    "tier",
    "approval_id",
    "approver",
    "row_count",
    "affected_rows",
    "duration_ms",
    "outcome",
    "error_code",
    "detail",
)


def _hash_payload(row: Any) -> dict[str, Any]:
    return {name: row[name] for name in _HASHED}


def _row_to_event(row: Any) -> AuditEvent:
    return AuditEvent(
        seq=row["seq"],
        id=row["id"],
        ts=row["ts"],
        actor=row["actor"],
        action=row["action"],
        decision=row["decision"],
        connection_id=row["connection_id"],
        engine=row["engine"],
        database=row["database_name"],
        sql_text=row["sql_text"],
        sql_hash=row["sql_hash"],
        risk=row["risk"],
        tier=row["tier"],
        approval_id=row["approval_id"],
        approver=row["approver"],
        row_count=row["row_count"],
        affected_rows=row["affected_rows"],
        duration_ms=row["duration_ms"],
        outcome=row["outcome"],
        error_code=row["error_code"],
        detail=row["detail"],
        prev_hash=row["prev_hash"],
        hash=row["hash"],
    )


#: Schema version stored in ``PRAGMA user_version``.
SCHEMA_VERSION = 1


def _migrate_v1(conn: Any) -> None:
    """Initial audit table (idempotent: legacy files start at v0)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_events (
            seq           INTEGER PRIMARY KEY,
            id            TEXT NOT NULL UNIQUE,
            ts            REAL NOT NULL,
            actor         TEXT NOT NULL DEFAULT '',
            action        TEXT NOT NULL,
            decision      TEXT NOT NULL DEFAULT '',
            connection_id TEXT NOT NULL DEFAULT '',
            engine        TEXT NOT NULL DEFAULT '',
            database_name TEXT NOT NULL DEFAULT '',
            sql_text      TEXT NOT NULL DEFAULT '',
            sql_hash      TEXT NOT NULL DEFAULT '',
            risk          TEXT NOT NULL DEFAULT '',
            tier          TEXT NOT NULL DEFAULT '',
            approval_id   TEXT NOT NULL DEFAULT '',
            approver      TEXT NOT NULL DEFAULT '',
            row_count     INTEGER,
            affected_rows INTEGER,
            duration_ms   REAL,
            outcome       TEXT NOT NULL DEFAULT 'ok',
            error_code    TEXT NOT NULL DEFAULT '',
            detail        TEXT NOT NULL DEFAULT '',
            prev_hash     TEXT NOT NULL,
            hash          TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS audit_action ON audit_events(action, ts)")


_MIGRATIONS: dict[int, Any] = {1: _migrate_v1}


class AuditLog:
    """Append-only, hash-linked event log."""

    def __init__(
        self,
        db_path: Path | str = AUDIT_DB,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock = clock
        self._db = SqliteStore(db_path)
        self._db.migrate(SCHEMA_VERSION, _MIGRATIONS)

    @property
    def schema_version(self) -> int:
        return self._db.user_version()

    # ---- writing -----------------------------------------------------------

    def record(
        self,
        *,
        action: str,
        decision: str,
        actor: str = DEFAULT_ACTOR,
        connection_id: str = "",
        engine: str = "",
        database: str = "",
        sql: str = "",
        risk: str = "",
        tier: str = "",
        approval_id: str = "",
        approver: str = "",
        row_count: int | None = None,
        affected_rows: int | None = None,
        duration_ms: float | None = None,
        outcome: str = "ok",
        error_code: str = "",
        detail: str = "",
    ) -> AuditEvent:
        """Append one event, linking it to the previous hash."""
        now = self._clock()
        previous = self._db.one(
            "SELECT seq, hash FROM audit_events ORDER BY seq DESC LIMIT 1"
        )
        seq = int(previous["seq"]) + 1 if previous is not None else 1
        prev_hash = str(previous["hash"]) if previous is not None else GENESIS
        event_id = "evt_" + secrets.token_hex(8)

        row: dict[str, Any] = {
            "seq": seq,
            "id": event_id,
            "ts": now,
            "actor": str(actor),
            "action": str(action),
            "decision": str(decision),
            "connection_id": str(connection_id),
            "engine": str(engine),
            "database_name": str(database),
            "sql_text": redact(str(sql or ""))[:MAX_SQL_CHARS],
            "sql_hash": str(sql_hash_of(sql)),
            "risk": str(risk),
            "tier": str(tier),
            "approval_id": str(approval_id),
            "approver": str(approver),
            "row_count": row_count,
            "affected_rows": affected_rows,
            "duration_ms": None if duration_ms is None else round(float(duration_ms), 3),
            "outcome": str(outcome),
            "error_code": str(error_code),
            "detail": redact(str(detail or ""))[:MAX_DETAIL_CHARS],
        }
        row["hash"] = _digest(prev_hash, row)

        self._db.execute(
            f"""
            INSERT INTO audit_events ({", ".join(_HASHED)}, prev_hash, hash)
            VALUES ({", ".join("?" for _ in _HASHED)}, ?, ?)
            """,
            tuple(row[name] for name in _HASHED) + (prev_hash, row["hash"]),
        )
        return AuditEvent(
            **{k: row[k] for k in _HASHED if k != "database_name"},
            database=row["database_name"],
            prev_hash=prev_hash,
            hash=row["hash"],
        )

    # ---- reading -----------------------------------------------------------

    def get(self, event_id: str) -> AuditEvent | None:
        row = self._db.one("SELECT * FROM audit_events WHERE id = ?", (event_id,))
        return _row_to_event(row) if row is not None else None

    def list_events(
        self,
        *,
        action: str | None = None,
        decision: str | None = None,
        outcome: str | None = None,
        limit: int = 50,
    ) -> list[AuditEvent]:
        clauses: list[str] = []
        params: list[Any] = []
        for column, value in (
            ("action", action),
            ("decision", decision),
            ("outcome", outcome),
        ):
            if value:
                clauses.append(f"{column} = ?")
                params.append(value)
        where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(int(limit))
        rows = self._db.query(
            f"SELECT * FROM audit_events{where} ORDER BY seq DESC LIMIT ?", params
        )
        return [_row_to_event(row) for row in rows]

    def count(self) -> int:
        return int(self._db.scalar("SELECT COUNT(*) FROM audit_events") or 0)

    def verify(self) -> AuditVerification:
        """Recompute the chain; report the first event that does not match."""
        rows = self._db.query("SELECT * FROM audit_events ORDER BY seq ASC")
        previous = GENESIS
        for row in rows:
            expected_prev = row["prev_hash"]
            if expected_prev != previous:
                return AuditVerification(
                    ok=False,
                    checked=int(row["seq"]) - 1,
                    first_bad_seq=int(row["seq"]),
                    reason="previous-event hash does not match the chain",
                )
            recomputed = _digest(previous, _hash_payload(row))
            if recomputed != row["hash"]:
                return AuditVerification(
                    ok=False,
                    checked=int(row["seq"]) - 1,
                    first_bad_seq=int(row["seq"]),
                    reason="event contents do not match its recorded hash",
                )
            previous = row["hash"]
        return AuditVerification(ok=True, checked=len(rows))

    def export(self, path: Path | str, *, fmt: str = "jsonl", limit: int | None = None) -> int:
        """Write events to ``path`` (``jsonl`` or ``json``); returns the count."""
        target = Path(path)
        sql = "SELECT * FROM audit_events ORDER BY seq ASC"
        params: tuple[Any, ...] = ()
        if limit is not None:
            sql += " LIMIT ?"
            params = (int(limit),)
        events = [_row_to_event(row).to_dict() for row in self._db.query(sql, params)]
        target.parent.mkdir(parents=True, exist_ok=True)
        if fmt == "json":
            target.write_text(json.dumps(events, indent=2) + "\n", encoding="utf-8")
        elif fmt == "jsonl":
            target.write_text(
                "\n".join(json.dumps(event, ensure_ascii=False) for event in events) + "\n",
                encoding="utf-8",
            )
        else:
            raise ValueError(f"unsupported export format {fmt!r}; use jsonl or json")
        return len(events)

    def close(self) -> None:
        self._db.close()


def sql_hash_of(sql: str) -> str:
    """The hash recorded next to a statement, matching the approval fingerprint."""
    from open_navicat.security.approvals import sql_fingerprint

    return sql_fingerprint(sql) if sql else ""


__all__ = [
    "AUDIT_DB",
    "AuditEvent",
    "AuditLog",
    "AuditVerification",
    "DEFAULT_ACTOR",
    "GENESIS",
    "sql_hash_of",
]
