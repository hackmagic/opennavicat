"""Local configuration database (SQLite) — stores connections and settings."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

from open_navicat.config import CONNECTION_DB
from open_navicat.errors import (
    ConfigError,
    PasswordDecryptionError,
    PasswordEncryptionError,
    PasswordMigrationError,
)
from open_navicat.models.connection import ConnectionInfo
from open_navicat.utils.safe_password import (
    decrypt_stored_password,
    encrypt_stored_password,
    is_encrypted,
    is_legacy_encrypted,
    migrate_stored_password,
)


class _SerializedCursor:
    """Cursor facade that keeps every fetch inside the connection lock.

    ``execute()`` hands the cursor back to the caller, which then reads it
    outside the lock; without this the rows of one thread could interleave
    with another thread's statement on the same connection.
    """

    __slots__ = ("_cursor", "_lock")

    def __init__(self, cursor: sqlite3.Cursor, lock: threading.RLock) -> None:
        self._cursor = cursor
        self._lock = lock

    def fetchone(self) -> Any:
        with self._lock:
            return self._cursor.fetchone()

    def fetchmany(self, size: int | None = None) -> list[Any]:
        with self._lock:
            return self._cursor.fetchmany() if size is None else self._cursor.fetchmany(size)

    def fetchall(self) -> list[Any]:
        with self._lock:
            return self._cursor.fetchall()

    def __iter__(self) -> Any:
        with self._lock:
            rows = self._cursor.fetchall()
        return iter(rows)

    @property
    def lastrowid(self) -> int | None:
        with self._lock:
            return self._cursor.lastrowid

    @property
    def rowcount(self) -> int:
        with self._lock:
            return self._cursor.rowcount

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)


class _SerializedConnection:
    """One SQLite connection shared safely between threads.

    ``local_db`` is a module-level singleton created on the importing thread,
    while the MCP server runs its tools on a dedicated worker thread
    (``mcp/runner.py``).  A plain ``sqlite3.Connection`` refuses that outright
    ("SQLite objects created in a thread can only be used in that same
    thread"), so every MCP call that touched local config failed.  The
    connection is therefore opened with ``check_same_thread=False`` and all
    access is serialized through one re-entrant lock.
    """

    __slots__ = ("_conn", "_lock")

    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn
        self._lock = threading.RLock()

    def execute(self, sql: str, params: Any = ()) -> _SerializedCursor:
        with self._lock:
            return _SerializedCursor(self._conn.execute(sql, params), self._lock)

    def executemany(self, sql: str, seq: Any) -> _SerializedCursor:
        with self._lock:
            return _SerializedCursor(self._conn.executemany(sql, seq), self._lock)

    def executescript(self, script: str) -> _SerializedCursor:
        with self._lock:
            return _SerializedCursor(self._conn.executescript(script), self._lock)

    def commit(self) -> None:
        with self._lock:
            self._conn.commit()

    def rollback(self) -> None:
        with self._lock:
            self._conn.rollback()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


#: Schema version stored in ``PRAGMA user_version``.  v1 is the original
#: bundle of tables; v2 adds the connection columns older builds upgraded with
#: blind ``ALTER TABLE`` retries plus a lookup index on query history.
SCHEMA_VERSION = 3


def _migrate_v1(conn: Any) -> None:
    """Original tables, created idempotently for fresh and legacy files."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS connections (
            id          TEXT PRIMARY KEY,
            name        TEXT NOT NULL,
            engine      TEXT NOT NULL DEFAULT 'mysql',
            host        TEXT NOT NULL DEFAULT '127.0.0.1',
            port        INTEGER NOT NULL DEFAULT 3306,
            user        TEXT NOT NULL DEFAULT 'root',
            password    TEXT DEFAULT '',
            database    TEXT DEFAULT '',
            charset     TEXT DEFAULT 'utf8mb4',
            use_ssh     INTEGER DEFAULT 0,
            ssh_host    TEXT DEFAULT '',
            ssh_port    INTEGER DEFAULT 22,
            ssh_user    TEXT DEFAULT '',
            ssh_password TEXT DEFAULT '',
            ssh_key_file TEXT DEFAULT '',
            use_ssl     INTEGER DEFAULT 0,
            ssl_ca      TEXT DEFAULT '',
            ssl_cert    TEXT DEFAULT '',
            ssl_key     TEXT DEFAULT '',
            created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS settings (
            key   TEXT PRIMARY KEY,
            value TEXT
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS snippets (
            id          INTEGER PRIMARY KEY AUTOINCREMENT,
            name        TEXT NOT NULL,
            sql_text    TEXT NOT NULL,
            description TEXT DEFAULT '',
            created_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS saved_queries (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            connection_id TEXT NOT NULL,
            database_name TEXT NOT NULL DEFAULT '',
            name          TEXT NOT NULL,
            sql_text      TEXT NOT NULL,
            description   TEXT DEFAULT '',
            created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            updated_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS automation_jobs (
            id           TEXT PRIMARY KEY,
            name         TEXT NOT NULL,
            job_type     TEXT NOT NULL,
            connection_id TEXT NOT NULL,
            config       TEXT NOT NULL DEFAULT '{}',
            cron_expr    TEXT NOT NULL DEFAULT '0 2 * * *',
            enabled      INTEGER DEFAULT 1,
            notify_email TEXT DEFAULT '',
            created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            last_run     TIMESTAMP,
            last_status  TEXT DEFAULT ''
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS favorites (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            connection_id TEXT NOT NULL,
            database_name TEXT DEFAULT '',
            object_type   TEXT NOT NULL DEFAULT 'connection',
            object_name   TEXT NOT NULL,
            sort_order    INTEGER DEFAULT 0,
            created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS query_history (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            connection_id TEXT NOT NULL,
            database_name TEXT DEFAULT '',
            sql_text      TEXT NOT NULL,
            execution_time_ms INTEGER DEFAULT 0,
            status        TEXT DEFAULT 'success',
            created_at    TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS table_profiles (
            id            INTEGER PRIMARY KEY AUTOINCREMENT,
            name          TEXT NOT NULL,
            conn_id       TEXT NOT NULL,
            database      TEXT NOT NULL,
            table_name    TEXT NOT NULL,
            columns       TEXT DEFAULT '[]',
            sort_col      TEXT DEFAULT '[]',
            filter_sql    TEXT DEFAULT ''
        )
        """
    )


def _migrate_v2(conn: Any) -> None:
    """Connection columns added after the first release + history index."""
    for col, ddl in (
        ("color", "TEXT DEFAULT ''"),
        ("conn_group", "TEXT DEFAULT ''"),
        # Without this column every saved connection read back as the
        # ConnectionInfo default ("mysql"), so postgres/mongo/redis/sqlite
        # profiles silently turned into MySQL ones after a restart.
        ("engine", "TEXT NOT NULL DEFAULT 'mysql'"),
    ):
        try:
            conn.execute(f"ALTER TABLE connections ADD COLUMN {col} {ddl}")
        except sqlite3.OperationalError:
            pass  # column already present on a legacy file
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_query_history_conn "
        "ON query_history(connection_id, created_at)"
    )


def _migrate_v3(conn: Any) -> None:
    """Explicit TLS verification mode."""
    try:
        conn.execute("ALTER TABLE connections ADD COLUMN ssl_mode TEXT DEFAULT ''")
    except sqlite3.OperationalError:
        pass  # column already present on a legacy file


_MIGRATIONS: dict[int, Any] = {1: _migrate_v1, 2: _migrate_v2, 3: _migrate_v3}


class LocalConfigDB:
    """SQLite-backed persistence for connection profiles and user settings."""

    def __init__(self, db_path: Path = CONNECTION_DB) -> None:
        self._db_path = db_path
        self._conn: _SerializedConnection | None = None
        self._init_db()

    def _connect(self) -> _SerializedConnection:
        if self._conn is None:
            raw = sqlite3.connect(str(self._db_path), check_same_thread=False)
            raw.row_factory = sqlite3.Row
            self._conn = _SerializedConnection(raw)
        return self._conn

    def _commit(self) -> None:
        """Commit through the connection accessor.

        Methods used to commit via ``self._conn``, which is ``None`` until the
        first ``_connect()``; going through the accessor keeps that from ever
        mattering and keeps every write under the connection lock.
        """
        self._connect().commit()

    def _init_db(self) -> None:
        self._db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = self._connect()
        current = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if current > SCHEMA_VERSION:
            raise ConfigError(
                f"{self._db_path} has schema v{current}, newer than this build "
                f"supports (v{SCHEMA_VERSION}); upgrade OpenNavicat instead of "
                "downgrading the file"
            )
        if current < SCHEMA_VERSION:
            try:
                conn.execute("BEGIN IMMEDIATE")
                for version in range(current + 1, SCHEMA_VERSION + 1):
                    step = _MIGRATIONS.get(version)
                    if step is None:
                        raise ConfigError(f"no migration from schema v{version - 1} to v{version}")
                    step(conn)
                    conn.execute(f"PRAGMA user_version = {int(version)}")
                conn.commit()
            except Exception as exc:
                conn.rollback()
                if isinstance(exc, ConfigError):
                    raise
                raise ConfigError(f"schema migration of {self._db_path} failed: {exc}") from exc
        # Passwords written by older versions are still plaintext in the file;
        # rewrite them in the encrypted form before anything reads them.
        self._migrate_plaintext_passwords()

    @property
    def schema_version(self) -> int:
        return int(self._connect().execute("PRAGMA user_version").fetchone()[0])

    # ---- password storage ----

    def _migrate_plaintext_passwords(self) -> None:
        """Rewrite legacy plaintext passwords in place, in encrypted form.

        The migration is idempotent: only a value *without* the encrypted
        marker is rewritten, so running it again never encrypts a ciphertext
        twice and never damages an already migrated database.  When a row
        cannot be rewritten the original value is left untouched and the
        failure is reported — a password is never dropped silently.
        """
        conn = self._connect()
        rows = conn.execute("SELECT id, password, ssh_password FROM connections").fetchall()
        updates: list[tuple[str, str, str]] = []
        for row in rows:
            password = row["password"] or ""
            ssh_password = row["ssh_password"] or ""
            if password and (not is_encrypted(password) or is_legacy_encrypted(password)):
                password = self._migrate_password(row["id"], password)
            if ssh_password and (
                not is_encrypted(ssh_password) or is_legacy_encrypted(ssh_password)
            ):
                ssh_password = self._migrate_password(row["id"], ssh_password)
            if password != (row["password"] or "") or ssh_password != (row["ssh_password"] or ""):
                updates.append((password, ssh_password, row["id"]))
        if not updates:
            return
        conn.executemany(
            "UPDATE connections SET password = ?, ssh_password = ? WHERE id = ?",
            updates,
        )
        conn.commit()
        self._scrub_residual_plaintext()

    @staticmethod
    def _migrate_password(connection_id: str, stored: str) -> str:
        """Migrate legacy plaintext or ``enc:v1:`` storage to the current key."""
        try:
            if is_legacy_encrypted(stored):
                return migrate_stored_password(stored)
            return encrypt_stored_password(stored)
        except (PasswordEncryptionError, PasswordDecryptionError) as exc:
            raise PasswordMigrationError(
                f"the stored password of connection '{connection_id}' could not be "
                "migrated to encrypted storage; the local encryption key is unusable",
                from_exc=exc,
            ) from exc

    def _scrub_residual_plaintext(self) -> None:
        """Rebuild the database file so freed pages no longer hold the secret.

        Rewriting a row leaves the old bytes in the free space of the SQLite
        page, so the file is vacuumed once after a migration.  This is a
        best-effort scrub: the stored values are encrypted either way, only
        the leftover bytes would still be readable.
        """
        try:
            self._connect().executescript("VACUUM;")
        except sqlite3.OperationalError:
            pass

    # ---- connection CRUD ----

    def save_connection(self, info: ConnectionInfo) -> None:
        """Insert or update one connection profile.

        The key is the *name*, not just the id.  ``ConnectionInfo.id`` is
        generated randomly per instance, so re-running ``conn add`` with the
        same name produced a brand-new row every time and the profile list
        grew without bound (one local database accumulated 200+ duplicate
        "w" entries).  Updating by name makes "add" mean "save", which is what
        the command reads as.
        """
        conn = self._connect()
        existing = conn.execute(
            "SELECT id FROM connections WHERE name = ?", (info.name,)
        ).fetchone()
        connection_id = existing[0] if existing else info.id
        conn.execute(
            """INSERT OR REPLACE INTO connections
               (id, name, engine, host, port, user, password, database, charset,
                use_ssh, ssh_host, ssh_port, ssh_user, ssh_password, ssh_key_file,
                use_ssl, ssl_mode, ssl_ca, ssl_cert, ssl_key, color, conn_group)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                connection_id,
                info.name,
                info.engine or "mysql",
                info.host,
                info.port,
                info.user,
                encrypt_stored_password(info.password),
                info.database,
                info.charset,
                1 if info.use_ssh else 0,
                info.ssh_host,
                info.ssh_port,
                info.ssh_user,
                encrypt_stored_password(info.ssh_password),
                info.ssh_key_file,
                1 if info.use_ssl else 0,
                info.ssl_mode,
                info.ssl_ca,
                info.ssl_cert,
                info.ssl_key,
                info.color,
                info.group,
            ),
        )
        conn.commit()

    def delete_connection(self, connection_id: str) -> None:
        self._connect().execute("DELETE FROM connections WHERE id = ?", (connection_id,))
        self._commit()

    def list_connections(self, group: str = "") -> list[ConnectionInfo]:
        if group:
            rows = (
                self._connect()
                .execute("SELECT * FROM connections WHERE conn_group = ? ORDER BY name", (group,))
                .fetchall()
            )
        else:
            rows = (
                self._connect()
                .execute("SELECT * FROM connections ORDER BY conn_group, name")
                .fetchall()
            )
        return [self._row_to_connection(r) for r in rows]

    def get_connection(self, connection_id: str) -> ConnectionInfo | None:
        row = (
            self._connect()
            .execute("SELECT * FROM connections WHERE id = ?", (connection_id,))
            .fetchone()
        )
        return self._row_to_connection(row) if row else None

    @staticmethod
    def _read_stored_password(value: str | None) -> str:
        """Read one password column, decrypting it when it is marked.

        A value carrying the encrypted marker is decrypted and a failure is
        reported as an error — never as an empty password.  A value without
        the marker is a legacy plaintext password; the migration rewrites it
        when the database is opened, and until then it is returned unchanged
        so the secret stays available.
        """
        raw = value or ""
        if not raw:
            return ""
        if is_encrypted(raw):
            return decrypt_stored_password(raw)
        return raw

    @staticmethod
    def _row_to_connection(row: sqlite3.Row) -> ConnectionInfo:
        return ConnectionInfo(
            id=row["id"],
            name=row["name"],
            engine=row["engine"] or "mysql",
            host=row["host"],
            port=row["port"],
            user=row["user"],
            password=LocalConfigDB._read_stored_password(row["password"]),
            database=row["database"] or "",
            charset=row["charset"] or "utf8mb4",
            use_ssh=bool(row["use_ssh"]),
            ssh_host=row["ssh_host"] or "",
            ssh_port=row["ssh_port"] or 22,
            ssh_user=row["ssh_user"] or "",
            ssh_password=LocalConfigDB._read_stored_password(row["ssh_password"]),
            ssh_key_file=row["ssh_key_file"] or "",
            use_ssl=bool(row["use_ssl"]),
            ssl_mode=row["ssl_mode"] if "ssl_mode" in row.keys() else "",
            ssl_ca=row["ssl_ca"] or "",
            ssl_cert=row["ssl_cert"] or "",
            ssl_key=row["ssl_key"] or "",
            color=row["color"] or "#4A90D9",
            group=row["conn_group"] or "",
        )

    def list_groups(self) -> list[str]:
        """Return sorted list of all non-empty connection group names."""
        rows = (
            self._connect()
            .execute(
                "SELECT DISTINCT conn_group FROM connections WHERE conn_group != '' ORDER BY conn_group"
            )
            .fetchall()
        )
        return [r["conn_group"] for r in rows]

    def rename_group(self, old_name: str, new_name: str) -> None:
        """Rename a connection group."""
        self._connect().execute(
            "UPDATE connections SET conn_group = ? WHERE conn_group = ?",
            (new_name, old_name),
        )
        self._commit()

    def delete_group(self, name: str) -> None:
        """Delete a connection group (set group to empty for all connections in it)."""
        self._connect().execute(
            "UPDATE connections SET conn_group = '' WHERE conn_group = ?",
            (name,),
        )
        self._commit()

    # ---- settings ----

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self._connect().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        if row:
            try:
                return json.loads(row["value"])
            except (json.JSONDecodeError, TypeError):
                return row["value"]
        return default

    def set_setting(self, key: str, value: Any) -> None:
        self._connect().execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (key, json.dumps(value)),
        )
        self._commit()

    # ---- snippets ----

    def save_snippet(self, name: str, sql_text: str, description: str = "") -> int:
        cur = self._connect().execute(
            "INSERT INTO snippets (name, sql_text, description) VALUES (?, ?, ?)",
            (name, sql_text, description),
        )
        self._commit()
        if cur.lastrowid is None:
            raise RuntimeError("SQLite did not return an id for the new snippet")
        return cur.lastrowid

    def list_snippets(self) -> list[dict]:
        rows = (
            self._connect()
            .execute("SELECT id, name, sql_text, description FROM snippets ORDER BY name")
            .fetchall()
        )
        return [dict(r) for r in rows]

    def update_snippet(
        self, snippet_id: int, name: str, sql_text: str, description: str = ""
    ) -> None:
        self._connect().execute(
            "UPDATE snippets SET name = ?, sql_text = ?, description = ? WHERE id = ?",
            (name, sql_text, description, snippet_id),
        )
        self._commit()

    def delete_snippet(self, snippet_id: int) -> None:
        self._connect().execute("DELETE FROM snippets WHERE id = ?", (snippet_id,))
        self._commit()

    # ---- saved queries ----

    def save_query(self, connection_id: str, database: str, name: str, sql_text: str) -> int:
        """Save a named query for a specific connection/database."""
        conn = self._connect()
        # Check if same name exists for this connection+database
        existing = conn.execute(
            "SELECT id FROM saved_queries WHERE connection_id = ? AND database_name = ? AND name = ?",
            (connection_id, database, name),
        ).fetchone()
        if existing:
            conn.execute(
                "UPDATE saved_queries SET sql_text = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (sql_text, existing["id"]),
            )
            conn.commit()
            return existing["id"]
        cur = conn.execute(
            "INSERT INTO saved_queries (connection_id, database_name, name, sql_text) VALUES (?, ?, ?, ?)",
            (connection_id, database, name, sql_text),
        )
        conn.commit()
        if cur.lastrowid is None:
            raise RuntimeError("SQLite did not return an id for the saved query")
        return cur.lastrowid

    def list_queries(self, connection_id: str, database: str = "") -> list[dict]:
        """List saved queries, optionally filtered by connection/database."""
        if database:
            rows = (
                self._connect()
                .execute(
                    "SELECT id, name, sql_text, description, created_at, updated_at FROM saved_queries "
                    "WHERE connection_id = ? AND database_name = ? ORDER BY name",
                    (connection_id, database),
                )
                .fetchall()
            )
        else:
            rows = (
                self._connect()
                .execute(
                    "SELECT id, name, sql_text, description, created_at, updated_at FROM saved_queries "
                    "WHERE connection_id = ? ORDER BY name",
                    (connection_id,),
                )
                .fetchall()
            )
        return [dict(r) for r in rows]

    def get_query(self, query_id: int) -> dict | None:
        row = (
            self._connect()
            .execute("SELECT * FROM saved_queries WHERE id = ?", (query_id,))
            .fetchone()
        )
        return dict(row) if row else None

    def delete_query(self, query_id: int) -> None:
        self._connect().execute("DELETE FROM saved_queries WHERE id = ?", (query_id,))
        self._commit()

    def rename_query(self, query_id: int, new_name: str) -> None:
        self._connect().execute(
            "UPDATE saved_queries SET name = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (new_name, query_id),
        )
        self._commit()

    # ---- favorites ----

    def add_favorite(self, connection_id: str, database: str, obj_type: str, obj_name: str) -> None:
        self._connect().execute(
            "INSERT INTO favorites (connection_id, database_name, object_type, object_name) VALUES (?, ?, ?, ?)",
            (connection_id, database, obj_type, obj_name),
        )
        self._commit()

    def remove_favorite(
        self, connection_id: str, database: str, obj_type: str, obj_name: str
    ) -> None:
        self._connect().execute(
            "DELETE FROM favorites WHERE connection_id = ? AND database_name = ? AND object_type = ? AND object_name = ?",
            (connection_id, database, obj_type, obj_name),
        )
        self._commit()

    def is_favorite(self, connection_id: str, database: str, obj_type: str, obj_name: str) -> bool:
        row = (
            self._connect()
            .execute(
                "SELECT 1 FROM favorites WHERE connection_id = ? AND database_name = ? AND object_type = ? AND object_name = ?",
                (connection_id, database, obj_type, obj_name),
            )
            .fetchone()
        )
        return row is not None

    def list_favorites(self) -> list[dict]:
        rows = (
            self._connect()
            .execute("SELECT * FROM favorites ORDER BY sort_order, object_name")
            .fetchall()
        )
        return [
            {
                "id": r["id"],
                "connection_id": r["connection_id"],
                "database": r["database_name"],
                "type": r["object_type"],
                "name": r["object_name"],
            }
            for r in rows
        ]

    # ---- automation jobs ----

    def save_job(self, job: dict) -> None:
        """Insert or replace an automation job record."""
        self._connect().execute(
            """INSERT OR REPLACE INTO automation_jobs
               (id, name, job_type, connection_id, config, cron_expr, enabled, notify_email, last_status)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                job.get("id", ""),
                job.get("name", ""),
                job.get("job_type", "backup"),
                job.get("connection_id", ""),
                json.dumps(job.get("config", {})),
                job.get("cron_expr", "0 2 * * *"),
                1 if job.get("enabled", True) else 0,
                job.get("notify_email", ""),
                job.get("last_status", ""),
            ),
        )
        self._commit()

    def delete_job(self, job_id: str) -> None:
        self._connect().execute("DELETE FROM automation_jobs WHERE id = ?", (job_id,))
        self._commit()

    def list_jobs(self) -> list[dict]:
        rows = (
            self._connect()
            .execute("SELECT * FROM automation_jobs ORDER BY created_at DESC")
            .fetchall()
        )
        result = []
        for r in rows:
            d = dict(r)
            try:
                d["config"] = (
                    json.loads(d["config"]) if isinstance(d["config"], str) else d["config"]
                )
            except (json.JSONDecodeError, TypeError):
                d["config"] = {}
            d["enabled"] = bool(d["enabled"])
            result.append(d)
        return result

    def get_job(self, job_id: str) -> dict | None:
        row = (
            self._connect()
            .execute("SELECT * FROM automation_jobs WHERE id = ?", (job_id,))
            .fetchone()
        )
        if not row:
            return None
        d = dict(row)
        try:
            d["config"] = json.loads(d["config"]) if isinstance(d["config"], str) else d["config"]
        except (json.JSONDecodeError, TypeError):
            d["config"] = {}
        d["enabled"] = bool(d["enabled"])
        return d

    def update_job_status(self, job_id: str, status: str) -> None:
        from datetime import datetime

        self._connect().execute(
            "UPDATE automation_jobs SET last_status = ?, last_run = ? WHERE id = ?",
            (status, datetime.now().isoformat(), job_id),
        )
        self._commit()

    # ---- query history ----

    def add_query_history(
        self, connection_id: str, database: str, sql: str, ms: int = 0, status: str = "success"
    ) -> None:
        self._connect().execute(
            "INSERT INTO query_history (connection_id, database_name, sql_text, execution_time_ms, status) VALUES (?,?,?,?,?)",
            (connection_id, database, sql, ms, status),
        )
        self._commit()

    def get_all_query_history(self) -> list[tuple]:
        rows = (
            self._connect()
            .execute(
                "SELECT id, connection_id, database_name, sql_text, execution_time_ms, created_at FROM query_history ORDER BY created_at DESC LIMIT 500"
            )
            .fetchall()
        )
        return [tuple(r) for r in rows]

    def clear_query_history(self) -> None:
        self._connect().execute("DELETE FROM query_history")
        self._commit()

    # ---- table profiles ----

    def save_profile(self, profile: dict) -> None:
        self._connect().execute(
            "INSERT OR REPLACE INTO table_profiles (name, conn_id, database, table_name, columns, sort_col, filter_sql) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                profile["name"],
                profile.get("conn_id", ""),
                profile.get("database", ""),
                profile.get("table", ""),
                json.dumps(profile.get("columns", [])),
                json.dumps(profile.get("sort", [])),
                profile.get("filter", ""),
            ),
        )
        self._commit()

    def list_profiles(self, table_ref: str = "") -> list[dict]:
        if table_ref and "/" in table_ref:
            parts = table_ref.split("/", 2)
            rows = (
                self._connect()
                .execute(
                    "SELECT * FROM table_profiles WHERE conn_id = ? AND database = ? AND table_name = ? ORDER BY name",
                    (parts[0], parts[1], parts[2]),
                )
                .fetchall()
            )
        else:
            rows = self._connect().execute("SELECT * FROM table_profiles ORDER BY name").fetchall()
        result = []
        for r in rows:
            d = dict(r)
            try:
                d["columns"] = (
                    json.loads(d["columns"]) if isinstance(d["columns"], str) else d["columns"]
                )
            except (json.JSONDecodeError, TypeError):
                d["columns"] = []
            try:
                d["sort"] = (
                    json.loads(d["sort_col"])
                    if isinstance(d["sort_col"], str)
                    else d.get("sort", [])
                )
            except (json.JSONDecodeError, TypeError):
                d["sort"] = []
            d["table"] = d.pop("table_name")
            result.append(d)
        return result


# Module-level singleton
local_db = LocalConfigDB()
