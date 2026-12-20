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
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from open_navicat.errors import ConfigError

#: One migration step: a callable taking the connection, or one SQL statement,
#: or a sequence of statements run in order inside the same transaction.
Migration = Callable[[sqlite3.Connection], None] | str | Sequence[str]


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

    # ---- schema versioning -------------------------------------------------

    def user_version(self) -> int:
        """The file's ``PRAGMA user_version`` (0 for a fresh/legacy file)."""
        with self._lock:
            row = self._conn.execute("PRAGMA user_version").fetchone()
            return int(row[0]) if row is not None else 0

    def migrate(self, target_version: int, migrations: Mapping[int, Migration]) -> int:
        """Upgrade the file to ``target_version`` atomically, step by step.

        ``migrations[v]`` upgrades schema ``v-1`` to ``v``.  Every step and its
        version bump run in one transaction, so an interrupted upgrade leaves
        the file at the last completed version and can simply be re-run.  A
        file from a *newer* OpenNavicat refuses to open instead of being used
        with columns this build does not understand.
        """
        target = int(target_version)
        current = self.user_version()
        if current > target:
            raise ConfigError(
                f"{self.path} has schema v{current}, newer than this build supports "
                f"(v{target}); upgrade OpenNavicat instead of downgrading the file"
            )
        if current == target:
            return current
        with self._lock:
            conn = self._conn
            try:
                conn.execute("BEGIN IMMEDIATE")
                for version in range(current + 1, target + 1):
                    step = migrations.get(version)
                    if step is None:
                        raise ConfigError(
                            f"no migration from schema v{version - 1} to v{version} for "
                            f"{self.path}"
                        )
                    if callable(step):
                        step(conn)
                    elif isinstance(step, str):
                        conn.execute(step)
                    else:
                        for statement in step:
                            conn.execute(statement)
                    conn.execute(f"PRAGMA user_version = {int(version)}")
                conn.commit()
            except Exception as exc:
                conn.rollback()
                if isinstance(exc, ConfigError):
                    raise
                raise ConfigError(f"schema migration of {self.path} failed: {exc}") from exc
        return target

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __enter__(self) -> "SqliteStore":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


__all__ = ["Migration", "SqliteStore"]
