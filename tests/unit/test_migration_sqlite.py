"""End-to-end migration apply against a real SQLite database.

The unit tests above fake the executor.  This one proves the whole path the CLI
uses: plan a change, apply it, and see the rows in a real file — plus the two
refusals (re-apply, drift) that make the workflow reviewable.
"""

from __future__ import annotations

import asyncio

import pytest

from open_navicat.drivers.sqlite_connector import SQLiteConnector
from open_navicat.errors import ConfigError
from open_navicat.models import ConnectionInfo
from open_navicat.security import context as security
from open_navicat.security.approvals import ApprovalStore
from open_navicat.security.audit import AuditLog
from open_navicat.security.policy import Policy
from open_navicat.services.migration_service import MigrationStore


@pytest.fixture(autouse=True)
def security_context(tmp_path):
    security.configure(
        policy=Policy(),
        approvals=ApprovalStore(tmp_path / "approvals.sqlite"),
        audit=AuditLog(tmp_path / "audit.sqlite"),
    )
    try:
        yield
    finally:
        security.reset()


class SqliteRunner:
    """A synchronous executor over an async SQLite connector."""

    def __init__(self, connector: SQLiteConnector) -> None:
        self.connector = connector

    def __call__(self, _target: str, sql: str):
        return asyncio.run(self.connector.execute(sql))


def _connector(tmp_path) -> SQLiteConnector:
    connector = SQLiteConnector(
        ConnectionInfo(
            id="sqlite", name="test", engine="sqlite", database=str(tmp_path / "demo.db")
        )
    )
    assert asyncio.run(connector.connect()) is True
    return connector


class TestRealSqlite:
    def test_plan_and_apply_against_a_real_database(self, tmp_path) -> None:
        store = MigrationStore(tmp_path / "migrations")
        connector = _connector(tmp_path)
        try:
            migration = store.plan(
                "CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT NOT NULL);"
                "INSERT INTO users (name) VALUES ('alice'), ('bob');",
                name="users",
                database=str(tmp_path / "demo.db"),
            )
            outcome = store.apply(
                migration.id, connection_id="sqlite", executor=SqliteRunner(connector)
            )
            assert outcome["ok"] is True
            assert outcome["executed"] == 2
            assert store.get(migration.id).status == "applied"

            result = asyncio.run(connector.execute("SELECT COUNT(*) AS n FROM users"))
            assert result.success is True
            assert result.rows[0][0] == 2
        finally:
            asyncio.run(connector.disconnect())

    def test_reapply_is_refused(self, tmp_path) -> None:
        store = MigrationStore(tmp_path / "migrations")
        connector = _connector(tmp_path)
        try:
            migration = store.plan("CREATE TABLE t (id INTEGER)", name="t")
            store.apply(migration.id, connection_id="sqlite", executor=SqliteRunner(connector))
            with pytest.raises(ConfigError) as exc:
                store.apply(migration.id, connection_id="sqlite", executor=SqliteRunner(connector))
            assert "already applied" in exc.value.detail
        finally:
            asyncio.run(connector.disconnect())

    def test_an_edited_file_is_never_run(self, tmp_path) -> None:
        store = MigrationStore(tmp_path / "migrations")
        connector = _connector(tmp_path)
        try:
            migration = store.plan("CREATE TABLE t (id INTEGER)", name="t")
            store.sql_path(migration.id).write_text("DROP TABLE t", encoding="utf-8")
            with pytest.raises(ConfigError):
                store.apply(migration.id, connection_id="sqlite", executor=SqliteRunner(connector))
            result = asyncio.run(
                connector.execute("SELECT name FROM sqlite_master WHERE type='table'")
            )
            assert result.rows == []
        finally:
            asyncio.run(connector.disconnect())
