"""Schema versioning and migration tests for the local SQLite stores.

Every local SQLite file is stamped with ``PRAGMA user_version`` and upgraded
step by step in a transaction.  These tests cover the three failure modes that
matter in the field: a legacy file created before versioning, a file touched by
a newer OpenNavicat, and a migration that fails halfway through.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from open_navicat.errors import ConfigError
from open_navicat.security.store import SqliteStore


class TestSqliteStoreMigrate:
    def test_steps_run_in_order_and_stamp_the_version(self, tmp_path) -> None:
        order: list[int] = []
        store = SqliteStore(tmp_path / "m.sqlite")
        version = store.migrate(
            2,
            {
                1: lambda conn: (
                    conn.execute("CREATE TABLE a (id INTEGER)"),
                    order.append(1),
                ),
                2: [
                    "CREATE TABLE b (id INTEGER)",
                    "CREATE INDEX ix_b ON b(id)",
                ],
            },
        )
        assert version == 2
        assert store.user_version() == 2
        assert order == [1]
        tables = {r[0] for r in store.query("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"a", "b"} <= tables

    def test_rerunning_is_a_noop(self, tmp_path) -> None:
        calls: list[int] = []
        store = SqliteStore(tmp_path / "m.sqlite")
        migrations = {1: lambda conn: calls.append(1)}
        store.migrate(1, migrations)
        store.migrate(1, migrations)
        assert calls == [1]

    def test_single_statement_migration(self, tmp_path) -> None:
        store = SqliteStore(tmp_path / "m.sqlite")
        store.migrate(1, {1: "CREATE TABLE t (id INTEGER)"})
        assert store.user_version() == 1
        store.execute("INSERT INTO t VALUES (7)")
        assert store.scalar("SELECT id FROM t") == 7

    def test_missing_migration_rolls_back(self, tmp_path) -> None:
        store = SqliteStore(tmp_path / "m.sqlite")
        with pytest.raises(ConfigError, match="no migration"):
            store.migrate(2, {1: "CREATE TABLE t (id INTEGER)"})
        assert store.user_version() == 0
        assert store.query("SELECT name FROM sqlite_master WHERE name='t'") == []

    def test_failing_step_rolls_back_earlier_steps(self, tmp_path) -> None:
        store = SqliteStore(tmp_path / "m.sqlite")

        def boom(conn: sqlite3.Connection) -> None:
            conn.execute("CREATE TABLE half_done (id INTEGER)")
            raise RuntimeError("boom")

        with pytest.raises(ConfigError, match="boom"):
            store.migrate(2, {1: "CREATE TABLE first (id INTEGER)", 2: boom})
        assert store.user_version() == 0
        assert store.query("SELECT name FROM sqlite_master WHERE name='first'") == []
        assert store.query("SELECT name FROM sqlite_master WHERE name='half_done'") == []

    def test_newer_file_is_refused(self, tmp_path) -> None:
        store = SqliteStore(tmp_path / "m.sqlite")
        store.migrate(
            3,
            {
                1: "CREATE TABLE t1 (id INTEGER)",
                2: "CREATE TABLE t2 (id INTEGER)",
                3: "CREATE TABLE t3 (id INTEGER)",
            },
        )
        with pytest.raises(ConfigError, match="newer than this build"):
            store.migrate(1, {1: "CREATE TABLE t (id INTEGER)"})

    def test_context_manager_closes(self, tmp_path) -> None:
        path = tmp_path / "m.sqlite"
        with SqliteStore(path) as store:
            store.migrate(1, {1: "CREATE TABLE t (id INTEGER)"})
        # SQLite persists on disk once committed.
        raw = sqlite3.connect(path)
        try:
            assert raw.execute("PRAGMA user_version").fetchone()[0] == 1
        finally:
            raw.close()


class TestApprovalStoreMigration:
    def test_legacy_file_is_upgraded_and_rows_preserved(self, tmp_path) -> None:
        from open_navicat.security.approvals import ApprovalStore

        path = tmp_path / "approvals.sqlite"
        raw = sqlite3.connect(path)
        raw.executescript(
            """
            CREATE TABLE approvals (
                id TEXT PRIMARY KEY, status TEXT NOT NULL, created_at REAL NOT NULL,
                expires_at REAL NOT NULL, connection_id TEXT NOT NULL DEFAULT '',
                engine TEXT NOT NULL DEFAULT '', database_name TEXT NOT NULL DEFAULT '',
                sql_text TEXT NOT NULL DEFAULT '', sql_hash TEXT NOT NULL,
                risk TEXT NOT NULL DEFAULT '', tier TEXT NOT NULL DEFAULT '',
                reasons TEXT NOT NULL DEFAULT '[]', requested_by TEXT NOT NULL DEFAULT 'mcp',
                decided_at REAL, decided_by TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '', consumed_at REAL
            );
            INSERT INTO approvals (id, status, created_at, expires_at, sql_hash)
            VALUES ('old1', 'pending', 1.0, 9999999999.0, 'abc');
            """
        )
        raw.commit()
        raw.close()

        store = ApprovalStore(path)
        assert store.schema_version == 1
        pending = store.list(status="pending")
        assert [a.id for a in pending] == ["old1"]

    def test_future_version_is_refused(self, tmp_path) -> None:
        from open_navicat.security.approvals import ApprovalStore

        path = tmp_path / "approvals.sqlite"
        store = ApprovalStore(path)
        store._db.execute("PRAGMA user_version = 99")
        with pytest.raises(ConfigError, match="newer than this build"):
            ApprovalStore(path)


class TestAuditLogMigration:
    def test_legacy_file_is_upgraded_and_chain_stays_valid(self, tmp_path) -> None:
        from open_navicat.security.audit import AuditLog

        path = tmp_path / "audit.sqlite"
        log = AuditLog(path)
        assert log.schema_version == 1
        first = log.record(action="a", decision="allowed")
        second = log.record(action="b", decision="denied")
        assert log.verify().ok

        # Simulate a file from before schema versioning: same tables, v0 stamp.
        raw = sqlite3.connect(path)
        raw.execute("PRAGMA user_version = 0")
        raw.commit()
        raw.close()

        reopened = AuditLog(path)
        assert reopened.schema_version == 1
        events = list(reversed(reopened.list_events()))
        assert [e.id for e in events] == [first.id, second.id]
        assert reopened.verify().ok
        third = reopened.record(action="c", decision="allowed")
        assert reopened.verify().ok
        assert reopened.list_events()[0].id == third.id

    def test_future_version_is_refused(self, tmp_path) -> None:
        from open_navicat.security.audit import AuditLog

        path = tmp_path / "audit.sqlite"
        log = AuditLog(path)
        log._db.execute("PRAGMA user_version = 99")
        with pytest.raises(ConfigError, match="newer than this build"):
            AuditLog(path)


class TestLocalConfigMigration:
    def _legacy_file(self, path: Path) -> None:
        raw = sqlite3.connect(path)
        raw.executescript(
            """
            CREATE TABLE connections (
                id TEXT PRIMARY KEY, name TEXT NOT NULL,
                engine TEXT NOT NULL DEFAULT 'mysql',
                host TEXT NOT NULL DEFAULT '127.0.0.1',
                port INTEGER NOT NULL DEFAULT 3306,
                user TEXT NOT NULL DEFAULT 'root',
                password TEXT DEFAULT '', database TEXT DEFAULT '',
                charset TEXT DEFAULT 'utf8mb4', use_ssh INTEGER DEFAULT 0,
                ssh_host TEXT DEFAULT '', ssh_port INTEGER DEFAULT 22,
                ssh_user TEXT DEFAULT '', ssh_password TEXT DEFAULT '',
                ssh_key_file TEXT DEFAULT '', use_ssl INTEGER DEFAULT 0,
                ssl_ca TEXT DEFAULT '', ssl_cert TEXT DEFAULT '',
                ssl_key TEXT DEFAULT '', created_at TIMESTAMP, updated_at TIMESTAMP
            );
            INSERT INTO connections (id, name, engine, password) VALUES
                ('c1', 'Legacy', 'postgresql', '');
            CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT);
            INSERT INTO settings (key, value) VALUES ('language', '"zh_CN"');
            CREATE TABLE query_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT, connection_id TEXT NOT NULL,
                database_name TEXT DEFAULT '', sql_text TEXT NOT NULL,
                execution_time_ms INTEGER DEFAULT 0, status TEXT DEFAULT 'success',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        raw.commit()
        raw.close()

    def test_v0_file_migrates_to_latest_preserving_data(self, tmp_path) -> None:
        from open_navicat.dal.local_config import SCHEMA_VERSION, LocalConfigDB

        path = tmp_path / "connections.sqlite"
        self._legacy_file(path)
        db = LocalConfigDB(path)
        assert db.schema_version == SCHEMA_VERSION == 3
        conn = db.get_connection("c1")
        assert conn is not None
        assert conn.name == "Legacy"
        assert conn.engine == "postgresql"
        assert db.get_setting("language") == "zh_CN"
        cols = {r[1] for r in db._connect().execute("PRAGMA table_info(connections)").fetchall()}
        assert {"color", "conn_group", "engine", "ssl_mode"} <= cols
        indexes = {
            r[1] for r in db._connect().execute("PRAGMA index_list(query_history)").fetchall()
        }
        assert "idx_query_history_conn" in indexes
        # Re-opening an up-to-date file is a no-op.
        again = LocalConfigDB(path)
        assert again.schema_version == SCHEMA_VERSION

    def test_fresh_file_migrates_to_latest(self, tmp_path) -> None:
        from open_navicat.dal.local_config import LocalConfigDB

        db = LocalConfigDB(tmp_path / "fresh.sqlite")
        assert db.schema_version == 3
        assert db.list_connections() == []
        db.set_setting("k", {"v": 1})
        assert db.get_setting("k") == {"v": 1}

    def test_future_version_is_refused(self, tmp_path) -> None:
        from open_navicat.dal.local_config import LocalConfigDB

        path = tmp_path / "future.sqlite"
        raw = sqlite3.connect(path)
        raw.execute("PRAGMA user_version = 99")
        raw.commit()
        raw.close()
        with pytest.raises(ConfigError, match="newer than this build"):
            LocalConfigDB(path)

    def test_failed_migration_rolls_back_partial_schema(self, tmp_path, monkeypatch) -> None:
        from open_navicat.dal import local_config

        path = tmp_path / "broken.sqlite"
        raw = sqlite3.connect(path)
        raw.execute("PRAGMA user_version = 0")
        raw.commit()
        raw.close()

        def boom(conn) -> None:
            raise RuntimeError("interrupted")

        monkeypatch.setitem(local_config._MIGRATIONS, 2, boom)
        with pytest.raises(ConfigError, match="interrupted"):
            local_config.LocalConfigDB(path)

        raw = sqlite3.connect(path)
        try:
            assert raw.execute("PRAGMA user_version").fetchone()[0] == 0
            names = {r[0] for r in raw.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            assert "connections" not in names
        finally:
            raw.close()


class TestAgentEventStoreMigration:
    def test_fresh_store_is_stamped_and_future_refused(self, tmp_path) -> None:
        from open_navicat.services.ai_events import SCHEMA_VERSION, AgentEventStore

        path = tmp_path / "ai.sqlite"
        AgentEventStore(path)
        raw = sqlite3.connect(path)
        try:
            assert raw.execute("PRAGMA user_version").fetchone()[0] == SCHEMA_VERSION
        finally:
            raw.close()
        raw = sqlite3.connect(path)
        raw.execute("PRAGMA user_version = 50")
        raw.commit()
        raw.close()
        with pytest.raises(ConfigError, match="newer than this build"):
            AgentEventStore(path)
