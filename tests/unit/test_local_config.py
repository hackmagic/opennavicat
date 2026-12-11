"""Unit tests for local configuration database."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import threading
from pathlib import Path

import pytest

from open_navicat.dal.local_config import LocalConfigDB
from open_navicat.models.connection import ConnectionInfo


@pytest.fixture
def db() -> LocalConfigDB:
    """Create a temporary LocalConfigDB for testing."""
    tmp = tempfile.mkdtemp()
    db_path = Path(tmp) / "test_config.sqlite"
    return LocalConfigDB(db_path)


class TestLocalConfigDB:
    def test_save_and_list_connections(self, db: LocalConfigDB) -> None:
        info = ConnectionInfo(
            name="Test Server",
            host="192.168.1.1",
            port=3306,
            user="root",
        )
        db.save_connection(info)
        connections = db.list_connections()
        assert len(connections) == 1
        assert connections[0].name == "Test Server"
        assert connections[0].host == "192.168.1.1"

    def test_delete_connection(self, db: LocalConfigDB) -> None:
        info = ConnectionInfo(name="To Delete", host="localhost")
        db.save_connection(info)
        assert len(db.list_connections()) == 1
        db.delete_connection(info.id)
        assert len(db.list_connections()) == 0

    def test_get_connection(self, db: LocalConfigDB) -> None:
        info = ConnectionInfo(name="Get Me", host="10.0.0.1", port=3307)
        db.save_connection(info)
        loaded = db.get_connection(info.id)
        assert loaded is not None
        assert loaded.name == "Get Me"
        assert loaded.port == 3307

    def test_get_nonexistent(self, db: LocalConfigDB) -> None:
        assert db.get_connection("nonexistent") is None

    def test_migrate_old_schema(self) -> None:
        """Verify schema migration from old DB missing color/conn_group columns."""
        import sqlite3

        tmp = tempfile.mkdtemp()
        old_db = Path(tmp) / "old_config.sqlite"
        conn = sqlite3.connect(str(old_db))
        conn.execute("""
            CREATE TABLE connections (
                id          TEXT PRIMARY KEY,
                name        TEXT NOT NULL,
                host        TEXT NOT NULL,
                port        INTEGER NOT NULL,
                user        TEXT NOT NULL,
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
        """)
        conn.execute(
            "INSERT INTO connections (id, name, host, port, user) VALUES (?, ?, ?, ?, ?)",
            ("old-1", "Legacy Server", "10.0.0.1", 3306, "admin"),
        )
        conn.commit()
        conn.close()

        migrated = LocalConfigDB(old_db)
        # list_connections should work (migration added conn_group)
        rows = migrated.list_connections()
        assert len(rows) == 1
        assert rows[0].name == "Legacy Server"
        assert rows[0].group == ""
        # save_connection should work too
        new_info = ConnectionInfo(name="New", host="10.0.0.2")
        migrated.save_connection(new_info)
        assert len(migrated.list_connections()) == 2

    def test_settings(self, db: LocalConfigDB) -> None:
        db.set_setting("theme", "dark")
        assert db.get_setting("theme") == "dark"

        db.set_setting("window_size", {"width": 1280, "height": 800})
        assert db.get_setting("window_size") == {"width": 1280, "height": 800}

    def test_snippets(self, db: LocalConfigDB) -> None:
        sid = db.save_snippet("count_users", "SELECT COUNT(*) FROM users", "Count all users")
        assert sid > 0
        snippets = db.list_snippets()
        assert len(snippets) == 1
        assert snippets[0]["name"] == "count_users"


class TestEnginePersistence:
    """A connection must keep its engine across a save/load round trip.

    Regression: ``connections`` used to have no ``engine`` column at all, so
    every profile read back as the ConnectionInfo default ("mysql") and
    postgres/mongo/redis/sqlite connections silently became MySQL ones.
    """

    @pytest.mark.parametrize(
        "engine,host,port,database",
        [
            ("mysql", "db.local", 3306, "app"),
            ("postgresql", "pg.local", 5432, "analytics"),
            ("mongodb", "mongo.local", 27017, "shop"),
            ("redis", "cache.local", 6379, "3"),
            ("sqlite", "", 0, "/tmp/app.db"),
            ("duckdb", "", 0, ":memory:"),
            ("sqlserver", "sql01", 1433, "master"),
        ],
    )
    def test_engine_round_trip(self, db: LocalConfigDB, engine, host, port, database) -> None:
        info = ConnectionInfo(
            name=f"{engine}-conn", engine=engine, host=host, port=port, database=database
        )
        db.save_connection(info)
        loaded = db.get_connection(info.id)
        assert loaded is not None
        assert loaded.engine == engine
        assert loaded.database == database

    def test_engine_defaults_when_blank(self, db: LocalConfigDB) -> None:
        info = ConnectionInfo(name="blank", engine="")
        db.save_connection(info)
        assert db.get_connection(info.id).engine == "mysql"

    def test_legacy_database_is_migrated(self, tmp_path) -> None:
        """A config created before the engine column still opens and migrates.

        Mirrors the real v0.8 schema: everything present except ``engine``.
        """
        legacy = tmp_path / "legacy.sqlite"
        raw = sqlite3.connect(legacy)
        raw.executescript(
            """
            CREATE TABLE connections (
                id          TEXT PRIMARY KEY,
                name        TEXT NOT NULL,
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
                updated_at  TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                color       TEXT DEFAULT '',
                conn_group  TEXT DEFAULT ''
            );
            INSERT INTO connections (id, name, host, port, user, database)
            VALUES ('abc123', 'Old Profile', '10.0.0.9', 3306, 'root', 'legacy_db');
            """
        )
        raw.commit()
        raw.close()

        migrated = LocalConfigDB(legacy)
        rows = migrated.list_connections()
        assert len(rows) == 1
        # Pre-engine profiles were MySQL by definition.
        assert rows[0].engine == "mysql"
        assert rows[0].name == "Old Profile"
        assert rows[0].database == "legacy_db"

        # The column now exists and is writable, so the next save keeps the engine.
        upgraded = ConnectionInfo(
            id="abc123",
            name="Old Profile",
            engine="postgresql",
            host="10.0.0.9",
            port=5432,
            database="legacy_db",
        )
        migrated.save_connection(upgraded)
        assert migrated.get_connection("abc123").engine == "postgresql"


class TestThreadSafety:
    """``local_db`` is created on the importing thread but used by the MCP
    service thread (``mcp/runner.py``); a plain sqlite3 connection refuses
    that with ``ProgrammingError``."""

    def test_read_and_write_from_another_thread(self, db: LocalConfigDB) -> None:
        db.save_connection(ConnectionInfo(name="main thread", host="10.0.0.1"))
        errors: list[BaseException] = []
        seen: list[str] = []

        def worker() -> None:
            try:
                db.save_connection(ConnectionInfo(name="worker", host="10.0.0.2"))
                seen.extend(c.name for c in db.list_connections())
                db.set_setting("from_worker", {"ok": True})
                assert db.get_setting("from_worker") == {"ok": True}
            except BaseException as exc:  # noqa: BLE001 - reported to the test
                errors.append(exc)

        thread = threading.Thread(target=worker)
        thread.start()
        thread.join(timeout=10)

        assert not thread.is_alive()
        assert errors == []
        assert sorted(seen) == ["main thread", "worker"]

    def test_concurrent_writers_do_not_lose_rows(self, db: LocalConfigDB) -> None:
        errors: list[BaseException] = []

        def worker(index: int) -> None:
            try:
                for step in range(10):
                    db.add_query_history("conn", "db", f"select {index}-{step}", ms=1)
            except BaseException as exc:  # noqa: BLE001 - reported to the test
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=20)

        assert errors == []
        assert len(db.get_all_query_history()) == 40
