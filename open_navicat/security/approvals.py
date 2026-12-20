"""Out-of-band approval for machine-issued database changes.

The rule this module exists to enforce: **the model cannot approve itself.**
A ``confirm: true`` argument proves nothing — the same model that wrote the
``DROP TABLE`` also writes the flag.  So a dangerous operation creates a
*pending request* here, a human approves it with a different process (the CLI,
and later the desktop app), and the model retries with the returned id.

An approval is bound to the things that make the change specific:

* the connection it was requested for,
* a hash of the exact statement,
* an expiry, and
* single use — consuming it is one conditional ``UPDATE``, so two concurrent
  retries cannot both win.

The store is SQLite in the per-user data directory, because the MCP server and
the CLI are separate processes and must see the same rows.  Nothing about the
database is stored: only the statement preview (redacted) and its metadata.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from open_navicat.config import DATA_DIR
from open_navicat.errors import ApprovalError, redact
from open_navicat.security.store import SqliteStore

#: Where the shared approval queue lives.
APPROVALS_DB = DATA_DIR / "approvals.sqlite"

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_DENIED = "denied"
STATUS_EXPIRED = "expired"
STATUS_CONSUMED = "consumed"

STATUSES: tuple[str, ...] = (
    STATUS_PENDING,
    STATUS_APPROVED,
    STATUS_DENIED,
    STATUS_EXPIRED,
    STATUS_CONSUMED,
)

#: Default lifetime of a request: long enough for a human to read it, short
#: enough that a forgotten approval cannot be replayed next week.
DEFAULT_TTL_S = 900.0

#: Statement text is a preview for the approver; it is redacted and trimmed.
MAX_SQL_CHARS = 4000

#: Schema version stored in ``PRAGMA user_version``.
SCHEMA_VERSION = 1


def _migrate_v1(conn: Any) -> None:
    """Initial approvals table (idempotent: legacy files start at v0)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS approvals (
            id            TEXT PRIMARY KEY,
            status        TEXT NOT NULL,
            created_at    REAL NOT NULL,
            expires_at    REAL NOT NULL,
            connection_id TEXT NOT NULL DEFAULT '',
            engine        TEXT NOT NULL DEFAULT '',
            database_name TEXT NOT NULL DEFAULT '',
            sql_text      TEXT NOT NULL DEFAULT '',
            sql_hash      TEXT NOT NULL,
            risk          TEXT NOT NULL DEFAULT '',
            tier          TEXT NOT NULL DEFAULT '',
            reasons       TEXT NOT NULL DEFAULT '[]',
            requested_by  TEXT NOT NULL DEFAULT 'mcp',
            decided_at    REAL,
            decided_by    TEXT NOT NULL DEFAULT '',
            note          TEXT NOT NULL DEFAULT '',
            consumed_at   REAL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS approvals_status ON approvals(status, created_at)"
    )


_MIGRATIONS: dict[int, Any] = {1: _migrate_v1}


def sql_fingerprint(sql: str) -> str:
    """A stable hash of ``sql``, insensitive to whitespace and a trailing ``;``.

    The agent re-sends the statement after approval; formatting differences
    between the two calls must not defeat an approval the human granted for the
    same operation, while any change to the tokens must.
    """
    normalized = " ".join(str(sql or "").split()).strip().rstrip(";").strip()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class Approval:
    """One request in the queue."""

    id: str
    status: str
    connection_id: str
    engine: str
    database: str
    sql_hash: str
    risk: str
    tier: str
    created_at: float
    expires_at: float
    sql_text: str = ""
    reasons: tuple[str, ...] = ()
    requested_by: str = "mcp"
    decided_at: float | None = None
    decided_by: str = ""
    note: str = ""
    consumed_at: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def is_expired(self, now: float | None = None) -> bool:
        return (time.time() if now is None else now) >= self.expires_at

    def to_dict(self, *, now: float | None = None) -> dict[str, Any]:
        moment = time.time() if now is None else now
        return {
            "id": self.id,
            "status": self.status,
            "connectionId": self.connection_id,
            "engine": self.engine,
            "database": self.database,
            "risk": self.risk,
            "tier": self.tier,
            "reasons": list(self.reasons),
            "sql": self.sql_text,
            "sqlHash": self.sql_hash,
            "requestedBy": self.requested_by,
            "createdAt": _iso(self.created_at),
            "expiresAt": _iso(self.expires_at),
            "expiresInSeconds": max(0, round(self.expires_at - moment)),
            "decidedAt": _iso(self.decided_at),
            "decidedBy": self.decided_by,
            "consumedAt": _iso(self.consumed_at),
            "note": self.note,
            **self.extra,
        }


def _row_to_approval(row: Any) -> Approval:
    try:
        reasons = tuple(json.loads(row["reasons"] or "[]"))
    except (TypeError, ValueError):
        reasons = ()
    return Approval(
        id=row["id"],
        status=row["status"],
        connection_id=row["connection_id"],
        engine=row["engine"],
        database=row["database_name"],
        sql_hash=row["sql_hash"],
        risk=row["risk"],
        tier=row["tier"],
        created_at=row["created_at"],
        expires_at=row["expires_at"],
        sql_text=row["sql_text"],
        reasons=reasons,
        requested_by=row["requested_by"],
        decided_at=row["decided_at"],
        decided_by=row["decided_by"] or "",
        note=row["note"] or "",
        consumed_at=row["consumed_at"],
    )


class ApprovalStore:
    """SQLite-backed approval queue shared by every local process."""

    def __init__(
        self,
        db_path: Path | str = APPROVALS_DB,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock = clock
        self._db = SqliteStore(db_path)
        self._db.migrate(SCHEMA_VERSION, _MIGRATIONS)

    @property
    def schema_version(self) -> int:
        return self._db.user_version()

    # ---- internals ---------------------------------------------------------

    def _now(self) -> float:
        return self._clock()

    def _row(self, approval_id: str) -> Any:
        return self._db.one("SELECT * FROM approvals WHERE id = ?", (approval_id,))

    def _require(self, approval_id: str) -> Approval:
        row = self._row(approval_id)
        if row is None:
            raise ApprovalError(
                f"unknown approval id '{approval_id}'; the request may have been made on "
                "another machine or in another data directory",
                recoverable=True,
            )
        return _row_to_approval(row)

    def _mark(self, approval_id: str, status: str, column: str) -> None:
        self._db.execute(
            f"UPDATE approvals SET status = ?, {column} = ? WHERE id = ?",
            (status, self._now(), approval_id),
        )

    # ---- queue -------------------------------------------------------------

    def create(
        self,
        *,
        connection_id: str,
        engine: str,
        database: str,
        sql: str,
        risk: str,
        tier: str,
        reasons: tuple[str, ...] | list[str] = (),
        requested_by: str = "mcp",
        ttl_s: float | None = None,
    ) -> Approval:
        """Queue a request, reusing an identical one that is still pending."""
        self.expire()
        fingerprint = sql_fingerprint(sql)
        existing = self.find_pending(connection_id, fingerprint)
        if existing is not None:
            return existing

        now = self._now()
        approval_id = "apr_" + secrets.token_hex(8)
        self._db.execute(
            """
            INSERT INTO approvals (
                id, status, created_at, expires_at, connection_id, engine,
                database_name, sql_text, sql_hash, risk, tier, reasons, requested_by
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                approval_id,
                STATUS_PENDING,
                now,
                now + float(ttl_s if ttl_s is not None else DEFAULT_TTL_S),
                connection_id,
                engine,
                database,
                redact(str(sql or ""))[:MAX_SQL_CHARS],
                fingerprint,
                risk,
                tier,
                json.dumps(list(reasons)),
                requested_by,
            ),
        )
        return self._require(approval_id)

    def get(self, approval_id: str) -> Approval | None:
        self.expire()
        row = self._row(approval_id)
        return _row_to_approval(row) if row is not None else None

    def find_pending(self, connection_id: str, sql_hash: str) -> Approval | None:
        row = self._db.one(
            """
            SELECT * FROM approvals
            WHERE status = ? AND connection_id = ? AND sql_hash = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (STATUS_PENDING, connection_id, sql_hash),
        )
        return _row_to_approval(row) if row is not None else None

    def list(self, *, status: str | None = None, limit: int = 50) -> list[Approval]:
        self.expire()
        if status:
            rows = self._db.query(
                "SELECT * FROM approvals WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                (status, int(limit)),
            )
        else:
            rows = self._db.query(
                "SELECT * FROM approvals ORDER BY created_at DESC LIMIT ?", (int(limit),)
            )
        return [_row_to_approval(row) for row in rows]

    def pending_count(self) -> int:
        self.expire()
        return int(
            self._db.scalar(
                "SELECT COUNT(*) FROM approvals WHERE status = ?", (STATUS_PENDING,)
            )
            or 0
        )

    def expire(self) -> int:
        """Mark overdue pending requests expired; returns how many changed."""
        return self._db.execute(
            "UPDATE approvals SET status = ? WHERE status = ? AND expires_at <= ?",
            (STATUS_EXPIRED, STATUS_PENDING, self._now()),
        )

    # ---- decisions ---------------------------------------------------------

    def approve(self, approval_id: str, *, by: str = "human", note: str = "") -> Approval:
        """Approve a pending request.  Only a human process should call this."""
        self.expire()
        approval = self._require(approval_id)
        if approval.status == STATUS_EXPIRED or approval.is_expired(self._now()):
            self._mark(approval_id, STATUS_EXPIRED, "decided_at")
            raise ApprovalError(
                f"approval {approval_id} expired at {_iso(approval.expires_at)}; "
                "ask the agent to request it again",
                recoverable=True,
            )
        if approval.status != STATUS_PENDING:
            raise ApprovalError(
                f"approval {approval_id} is {approval.status}; only a pending request can "
                "be approved",
                recoverable=True,
            )
        changed = self._db.execute(
            """
            UPDATE approvals SET status = ?, decided_at = ?, decided_by = ?, note = ?
            WHERE id = ? AND status = ?
            """,
            (STATUS_APPROVED, self._now(), by, note, approval_id, STATUS_PENDING),
        )
        if changed != 1:
            raise ApprovalError(
                f"approval {approval_id} changed while it was being approved; re-read it",
                recoverable=True,
            )
        return self._require(approval_id)

    def deny(self, approval_id: str, *, by: str = "human", note: str = "") -> Approval:
        """Refuse a pending request."""
        self.expire()
        approval = self._require(approval_id)
        if approval.status != STATUS_PENDING:
            raise ApprovalError(
                f"approval {approval_id} is {approval.status}; only a pending request can "
                "be denied",
                recoverable=True,
            )
        changed = self._db.execute(
            """
            UPDATE approvals SET status = ?, decided_at = ?, decided_by = ?, note = ?
            WHERE id = ? AND status = ?
            """,
            (STATUS_DENIED, self._now(), by, note, approval_id, STATUS_PENDING),
        )
        if changed != 1:
            raise ApprovalError(
                f"approval {approval_id} changed while it was being denied; re-read it",
                recoverable=True,
            )
        return self._require(approval_id)

    def consume(self, approval_id: str, *, connection_id: str, sql_hash: str) -> Approval:
        """Spend an approved request, exactly once.

        Every mismatch is refused *before* the status changes, so a failed
        attempt does not burn an approval the human granted for a different
        statement.
        """
        self.expire()
        approval = self._require(approval_id)

        if approval.status == STATUS_PENDING:
            raise ApprovalError(
                f"approval {approval_id} is still pending; a human must approve it with "
                f"'opennavicat mcp approvals approve {approval_id}'",
                recoverable=True,
            )
        if approval.status == STATUS_DENIED:
            raise ApprovalError(
                f"approval {approval_id} was denied by {approval.decided_by or 'a human'}"
                + (f": {approval.note}" if approval.note else ""),
                recoverable=True,
            )
        if approval.status == STATUS_CONSUMED:
            raise ApprovalError(
                f"approval {approval_id} was already used at {_iso(approval.consumed_at)}; "
                "request a new one",
                recoverable=True,
            )
        if approval.status == STATUS_EXPIRED or approval.is_expired(self._now()):
            raise ApprovalError(
                f"approval {approval_id} expired at {_iso(approval.expires_at)}; "
                "request a new one",
                recoverable=True,
            )
        if approval.connection_id != connection_id:
            raise ApprovalError(
                f"approval {approval_id} was granted for connection "
                f"'{approval.connection_id}', not '{connection_id}'",
                recoverable=True,
            )
        if approval.sql_hash != sql_hash:
            raise ApprovalError(
                f"approval {approval_id} was granted for a different statement; "
                "request approval for this one",
                recoverable=True,
            )

        changed = self._db.execute(
            "UPDATE approvals SET status = ?, consumed_at = ? WHERE id = ? AND status = ?",
            (STATUS_CONSUMED, self._now(), approval_id, STATUS_APPROVED),
        )
        if changed != 1:
            raise ApprovalError(
                f"approval {approval_id} was consumed by another request; request a new one",
                recoverable=True,
            )
        return self._require(approval_id)

    def close(self) -> None:
        self._db.close()


__all__ = [
    "APPROVALS_DB",
    "Approval",
    "ApprovalStore",
    "DEFAULT_TTL_S",
    "MAX_SQL_CHARS",
    "STATUSES",
    "STATUS_APPROVED",
    "STATUS_CONSUMED",
    "STATUS_DENIED",
    "STATUS_EXPIRED",
    "STATUS_PENDING",
    "sql_fingerprint",
]
