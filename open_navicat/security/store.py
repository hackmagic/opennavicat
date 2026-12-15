"""Thread-safe SQLite plumbing shared by the approval and audit stores.

The MCP server runs tools on a dedicated worker thread (``mcp/runner.py``)
while the CLI and the GUI open their own process, and every one of them may
touch the same local file.  A plain ``sqlite3.Connection`` refuses to cross a
thread boundary, so each store owns one connection opened with
``check_same_thread=False`` and serializes every statement through a re-entrant
lock.  Commits happen per statement: the stores are low-volume, and
commit-on-write is what makes the "consume an approval exactly once" update
atomic across processes.

This is deliberately smaller than :class:`open_navicat.dal.local_config`'s
serialized connection — the security stores need plain rows, not a cursor
facade — but it follows the same pattern for the same reason.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable, Sequence


class SqliteStore:
    """One SQLite file, one connection, one lock."""

    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()

    def executescript(self, script: str) -> None:
        with self._lock:
            self._conn.executescript(script)
            self._conn.commit()

    def execute(self, sql: str, params: Sequence[Any] = ()) -> int:
        """Run one statement and commit; returns the affected row count."""
        with self._lock:
            cursor = self._conn.execute(sql, tuple(params))
            self._conn.commit()
            return cursor.rowcount

    def query(self, sql: str, params: Sequence[Any] = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, tuple(params)).fetchall())

    def one(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(sql, tuple(params)).fetchone()

    def scalar(self, sql: str, params: Sequence[Any] = ()) -> Any:
        row = self.one(sql, params)
        return row[0] if row is not None else None

    def executemany(self, sql: str, rows: Iterable[Sequence[Any]]) -> None:
        with self._lock:
            self._conn.executemany(sql, [tuple(r) for r in rows])
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "SqliteStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


__all__ = ["SqliteStore"]
