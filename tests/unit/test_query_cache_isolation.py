"""Cache isolation and invalidation regressions for QueryEngine."""

from __future__ import annotations

import importlib

from open_navicat.models.query_result import QueryResult
from open_navicat.services.query_engine import QueryEngine, is_write
from open_navicat.utils.query_cache import query_cache
from open_navicat.utils.sql_formatter import is_cacheable_read


class FakeConnector:
    def __init__(self, database: str = "sales") -> None:
        self.database = database
        self.calls: list[tuple[str, str]] = []

    def current_database(self) -> str:
        return self.database

    async def use_database(self, database: str) -> None:
        self.database = database

    async def execute(self, sql: str, params=None) -> QueryResult:
        self.calls.append((sql, self.database))
        if sql.strip().upper().startswith("USE "):
            return QueryResult(success=True)
        return QueryResult(success=True, rows=[[self.database]])


def _install(monkeypatch, connector: FakeConnector, cid: str) -> QueryEngine:
    query_cache.invalidate()
    module = importlib.import_module("open_navicat.services.query_engine")

    monkeypatch.setattr(module.connection_pool, "get", lambda _cid: connector)
    return QueryEngine()


def test_cache_is_isolated_by_database(monkeypatch) -> None:
    connector = FakeConnector("sales")
    engine = _install(monkeypatch, connector, "cache-db")
    first = engine.execute("cache-db", "SELECT revenue FROM orders")
    second = engine.execute("cache-db", "SELECT revenue FROM orders")
    other = engine.execute("cache-db", "SELECT revenue FROM orders", database="hr")
    assert first.rows == [["sales"]]
    assert second.rows == [["sales"]]
    assert other.rows == [["hr"]]
    assert connector.calls == [
        ("SELECT revenue FROM orders", "sales"),
        ("SELECT revenue FROM orders", "hr"),
    ]


def test_commented_use_and_cte_write_invalidate_cache(monkeypatch) -> None:
    connector = FakeConnector("sales")
    engine = _install(monkeypatch, connector, "cache-inval")
    engine.execute("cache-inval", "SELECT 1")
    engine.execute("cache-inval", "/* switch */ USE hr")
    engine.execute("cache-inval", "SELECT 1")
    engine.execute("cache-inval", "-- cleanup\nWITH doomed AS (SELECT 1) DELETE FROM t")
    engine.execute("cache-inval", "SELECT 1")
    assert len(connector.calls) == 5


def test_locking_select_is_not_cached_or_classified_read_only() -> None:
    assert is_write("SELECT * FROM t FOR UPDATE")
    assert is_write("WITH x AS (SELECT 1) DELETE FROM t")
    assert not is_cacheable_read("SELECT * FROM t FOR SHARE")
    assert not is_cacheable_read("SELECT * INTO copied FROM t")


def test_async_submit_invalidates_write_cache(monkeypatch) -> None:
    connector = FakeConnector("sales")
    engine = _install(monkeypatch, connector, "cache-submit")
    engine.execute("cache-submit", "SELECT 1")
    assert query_cache.get("cache-submit", "sales", "SELECT 1") is not None
    query_id = engine.submit("cache-submit", "UPDATE t SET x = 1")
    assert query_cache.get("cache-submit", "sales", "SELECT 1") is None
    result = engine.result(query_id)
    assert result.success
