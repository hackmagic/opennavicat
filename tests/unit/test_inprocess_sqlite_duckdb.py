"""In-process tests against real SQLite and DuckDB files.

Nothing is mocked here: a real aiosqlite/DuckDB connector is opened through the
connection pool, SQL runs on the pool loop, and the MCP tool layer is exercised
end to end (policy, approval queue, audit log, masking).  This is the layer
where the "it works with a fake connector" tests stop being convincing.

Both engines are embedded, so these tests need no Docker and stay fast.
"""

# ruff: noqa: F811 - the fixtures below are imported and then requested by name.

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any, Iterator

import pytest
from mcp_fakes import inline, security_context  # noqa: F401

from open_navicat.dal.connection_pool import connection_pool
from open_navicat.mcp import tools as mcp_tools
from open_navicat.models import ConnectionInfo
from open_navicat.services.connection_manager import connection_manager
from open_navicat.services.query_engine import query_engine

SEED = [
    (
        "INSERT INTO users (id, name, email, password, dept) "
        "VALUES (1, 'alice', 'alice@corp.example', 'hunter2', 'eng')"
    ),
    (
        "INSERT INTO users (id, name, email, password, dept) "
        "VALUES (2, 'bob', 'bob@corp.example', 's3cret', 'eng')"
    ),
]


def _open(tmp_path: Path, engine: str) -> Iterator[str]:
    cid = f"{engine}-{uuid.uuid4().hex[:8]}"
    info = ConnectionInfo(
        id=cid, name=f"{engine} demo", engine=engine, database=str(tmp_path / f"{engine}.db")
    )
    assert connection_manager.connect(info, persist=False) is True, connection_pool.last_error
    try:
        yield cid
    finally:
        connection_manager.disconnect(cid)


@pytest.fixture()
def sqlite_db(tmp_path, inline, security_context) -> Iterator[str]:
    yield from _open(tmp_path, "sqlite")


@pytest.fixture()
def duckdb_db(tmp_path, inline, security_context) -> Iterator[str]:
    pytest.importorskip("duckdb", reason="DuckDB is an optional extra")
    yield from _open(tmp_path, "duckdb")


def _create_users(cid: str) -> None:
    # ``id`` is explicit because DuckDB has no auto-incrementing INTEGER
    # PRIMARY KEY, and the schema must stay portable between both engines.
    result = query_engine.execute(
        cid,
        "CREATE TABLE users (id INTEGER, name TEXT, email TEXT, password TEXT, dept TEXT)",
    )
    assert result.success, result.error_message
    for sql in SEED:
        inserted = query_engine.execute(cid, sql)
        assert inserted.success, inserted.error_message


# ---- engine level -----------------------------------------------------------


class TestSQLiteEngine:
    def test_ddl_dml_and_read(self, sqlite_db: str) -> None:
        _create_users(sqlite_db)
        result = query_engine.execute(sqlite_db, "SELECT id, name FROM users ORDER BY id")
        assert result.success is True
        assert [c.name for c in result.columns] == ["id", "name"]
        assert result.rows == [[1, "alice"], [2, "bob"]]
        assert result.row_count == 2
        assert result.execution_time_ms >= 0

    def test_errors_are_data_not_exceptions(self, sqlite_db: str) -> None:
        result = query_engine.execute(sqlite_db, "SELECT * FROM not_here")
        assert result.success is False
        assert "not_here" in (result.error_message or "")

    def test_multi_statement_input_is_refused(self, sqlite_db: str) -> None:
        """A second statement must never ride along on a single execute."""
        _create_users(sqlite_db)
        result = query_engine.execute(
            sqlite_db, "INSERT INTO users (id, name) VALUES (3, 'carol'); DELETE FROM users"
        )
        assert result.success is False
        assert "one statement" in (result.error_message or "").lower()
        rows = query_engine.execute(sqlite_db, "SELECT count(*) AS n FROM users").rows
        assert rows == [[2]]

    def test_cte_and_returning(self, sqlite_db: str) -> None:
        _create_users(sqlite_db)
        cte = query_engine.execute(
            sqlite_db,
            "WITH named AS (SELECT id FROM users WHERE name = 'bob') SELECT id FROM named",
        )
        assert cte.success is True
        assert cte.rows == [[2]]
        returning = query_engine.execute(
            sqlite_db,
            "INSERT INTO users (id, name, dept) VALUES (3, 'carol', 'ops') RETURNING id, name",
        )
        assert returning.success is True
        assert returning.rows == [[3, "carol"]]

    def test_unicode_and_null_round_trip(self, sqlite_db: str) -> None:
        _create_users(sqlite_db)
        assert query_engine.execute(
            sqlite_db,
            "INSERT INTO users (id, name, email) VALUES (3, '\u5f20\u4e09', NULL)",
        ).success
        rows = query_engine.execute(
            sqlite_db, "SELECT name, email FROM users WHERE id = 3"
        ).rows
        assert rows == [["\u5f20\u4e09", None]]


class TestDuckDBEngine:
    def test_ddl_dml_and_read(self, duckdb_db: str) -> None:
        _create_users(duckdb_db)
        result = query_engine.execute(duckdb_db, "SELECT name FROM users ORDER BY id")
        assert result.success is True, result.error_message
        assert [row[0] for row in result.rows] == ["alice", "bob"]

    def test_analytical_query(self, duckdb_db: str) -> None:
        _create_users(duckdb_db)
        result = query_engine.execute(
            duckdb_db,
            "SELECT count(*) AS n, max(name) AS last_name FROM users",
        )
        assert result.success is True, result.error_message
        assert list(result.rows[0]) == [2, "bob"]

    def test_engine_and_database_are_visible_to_the_gate(self, duckdb_db: str) -> None:
        """The MCP gate resolves the dialect from the live connector, not a saved profile."""
        connector = connection_pool.get(duckdb_db)
        assert connector is not None
        assert connector.info is not None
        assert connector.info.engine == "duckdb"
        assert mcp_tools._engine_of(duckdb_db) == "duckdb"
        assert mcp_tools._default_database(duckdb_db).endswith("duckdb.db")


# ---- MCP tool level ---------------------------------------------------------


class TestMCPAgainstRealSQLite:
    def test_read_returns_rows_columns_and_masks_secrets(self, sqlite_db: str) -> None:
        _create_users(sqlite_db)
        payload = mcp_tools.execute_query(
            "SELECT dept, name, email, password FROM users ORDER BY id",
            connection_id=sqlite_db,
        )
        assert payload["ok"] is True, json.dumps(payload, default=str)[:500]
        assert [c["name"] for c in payload["columns"]] == ["dept", "name", "email", "password"]
        assert payload["rowCount"] == 2
        # A non-personal column passes through untouched.
        assert payload["rows"][0][0] == "eng"
        flat = json.dumps(payload["rows"])
        assert "alice" not in flat
        assert "hunter2" not in flat
        assert "alice@corp.example" not in flat
        assert "****" in flat

    def test_masking_can_be_disabled_explicitly(self, sqlite_db: str) -> None:
        _create_users(sqlite_db)
        payload = mcp_tools.execute_query(
            "SELECT password FROM users WHERE id = 1", connection_id=sqlite_db, mask=False
        )
        assert payload["ok"] is True
        assert payload["rows"] == [["hunter2"]]

    def test_read_only_session_reports_sql_errors_as_data(self, sqlite_db: str) -> None:
        payload = mcp_tools.execute_query("SELECT * FROM ghost", connection_id=sqlite_db)
        assert payload["ok"] is False
        assert payload["error"]["code"].startswith("ONV-")
        assert "ghost" in payload["error"]["detail"]

    def test_write_is_refused_at_the_read_tier(self, sqlite_db: str) -> None:
        _create_users(sqlite_db)
        payload = mcp_tools.execute_query(
            "DELETE FROM users WHERE id = 1", connection_id=sqlite_db
        )
        assert payload["ok"] is False
        assert payload["error"]["code"].startswith("ONV-SEC")
        assert "tier" in payload["policy"]
        # Nothing ran.
        assert query_engine.execute(sqlite_db, "SELECT count(*) FROM users").rows == [[2]]

    def test_unscoped_delete_is_refused_even_at_the_full_tier(self, sqlite_db: str) -> None:
        _create_users(sqlite_db)
        payload = mcp_tools.execute_query(
            "DELETE FROM users", connection_id=sqlite_db, tier="full"
        )
        assert payload["ok"] is False
        assert payload["policy"]["risk"] == "high-risk"
        assert query_engine.execute(sqlite_db, "SELECT count(*) FROM users").rows == [[2]]

    def test_write_runs_after_a_human_approves(self, sqlite_db, security_context) -> None:
        _create_users(sqlite_db)
        sql = "DELETE FROM users WHERE id = 1"
        first = mcp_tools.execute_query(sql, connection_id=sqlite_db, tier="full")
        assert first["ok"] is False
        assert first["error"]["code"] == "ONV-SEC-003"
        approval_id = first["approval"]["id"]
        assert first["approval"]["status"] == "pending"

        approved = security_context.get_approvals().approve(approval_id, by="reviewer")
        assert approved.status == "approved"

        second = mcp_tools.execute_query(
            sql, connection_id=sqlite_db, tier="full", approval_id=approval_id
        )
        assert second["ok"] is True, json.dumps(second, default=str)[:500]
        assert second["affectedRows"] == 1
        assert query_engine.execute(sqlite_db, "SELECT id FROM users").rows == [[2]]

        # An approval is single use: replaying it must not run the write again.
        third = mcp_tools.execute_query(
            sql, connection_id=sqlite_db, tier="full", approval_id=approval_id
        )
        assert third["ok"] is False
        assert third["error"]["code"].startswith("ONV-SEC")

    def test_approval_for_another_statement_is_rejected(self, sqlite_db, security_context) -> None:
        _create_users(sqlite_db)
        first = mcp_tools.execute_query(
            "DELETE FROM users WHERE id = 1", connection_id=sqlite_db, tier="full"
        )
        approval_id = first["approval"]["id"]
        security_context.get_approvals().approve(approval_id)
        swapped = mcp_tools.execute_query(
            "DELETE FROM users", connection_id=sqlite_db, tier="full", approval_id=approval_id
        )
        assert swapped["ok"] is False
        assert query_engine.execute(sqlite_db, "SELECT count(*) FROM users").rows == [[2]]

    def test_dry_run_changes_nothing(self, sqlite_db: str) -> None:
        _create_users(sqlite_db)
        payload = mcp_tools.execute_query(
            "DELETE FROM users WHERE id = 1", connection_id=sqlite_db, dry_run=True
        )
        assert payload["ok"] is True
        assert payload["dryRun"] is True
        assert query_engine.execute(sqlite_db, "SELECT count(*) FROM users").rows == [[2]]

    def test_denied_table_is_refused(self, sqlite_db, security_context) -> None:
        _create_users(sqlite_db)
        from open_navicat.security.policy import Policy

        security_context.configure(
            policy=Policy(denied_tables=("users",)),
            approvals=security_context.get_approvals(),
            audit=security_context.get_audit(),
        )
        payload = mcp_tools.execute_query("SELECT * FROM users", connection_id=sqlite_db)
        assert payload["ok"] is False
        assert payload["error"]["code"].startswith("ONV-SEC")

    def test_read_only_database_refuses_writes_but_allows_reads(self, sqlite_db, security_context) -> None:
        _create_users(sqlite_db)
        from open_navicat.security.policy import Policy

        security_context.configure(
            policy=Policy(read_only_databases=("*",)),
            approvals=security_context.get_approvals(),
            audit=security_context.get_audit(),
        )
        read = mcp_tools.execute_query("SELECT count(*) FROM users", connection_id=sqlite_db)
        assert read["ok"] is True
        write = mcp_tools.execute_query(
            "DELETE FROM users WHERE id = 1", connection_id=sqlite_db, tier="full"
        )
        assert write["ok"] is False
        assert query_engine.execute(sqlite_db, "SELECT count(*) FROM users").rows == [[2]]

    def test_audit_trail_records_the_gated_call(self, sqlite_db, security_context) -> None:
        _create_users(sqlite_db)
        mcp_tools.execute_query("SELECT count(*) FROM users", connection_id=sqlite_db)
        mcp_tools.execute_query("DELETE FROM users WHERE id = 1", connection_id=sqlite_db)
        events = security_context.get_audit().list_events(limit=10)
        assert events, "a gated call must leave an audit event"
        outcomes = {e.outcome for e in events}
        assert "ok" in outcomes
        assert "refused" in outcomes
        assert all(e.actor for e in events)


class TestMCPAgainstRealDuckDB:
    def test_read_round_trip(self, duckdb_db: str) -> None:
        _create_users(duckdb_db)
        payload = mcp_tools.execute_query(
            "SELECT id, dept FROM users ORDER BY id", connection_id=duckdb_db
        )
        assert payload["ok"] is True, json.dumps(payload, default=str)[:500]
        assert [tuple(row) for row in payload["rows"]] == [(1, "eng"), (2, "eng")]

    def test_write_needs_approval_here_too(self, duckdb_db: str) -> None:
        _create_users(duckdb_db)
        payload = mcp_tools.execute_query(
            "DELETE FROM users WHERE id = 1", connection_id=duckdb_db, tier="full"
        )
        assert payload["ok"] is False
        assert payload["error"]["code"] == "ONV-SEC-003"
        assert query_engine.execute(duckdb_db, "SELECT count(*) FROM users").rows == [[2]]


def test_pool_and_engine_agree_on_the_session(sqlite_db: str) -> None:
    """The pool, the manager and the engine must all see the same connector."""
    connector: Any = connection_pool.get(sqlite_db)
    assert connector is connection_manager.get_connector(sqlite_db)
    assert sqlite_db in connection_manager.active_ids
    assert connection_manager.disconnect is not None
