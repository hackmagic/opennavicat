"""MySQL connector: identifier escaping and sort-direction whitelist.

Identifiers come from the server catalog, so a table or column whose name
contains a backtick used to close the quoting early and rewrite the
statement.  ``order_dir`` reached the statement as raw text.
"""

from __future__ import annotations

from typing import Any

import pytest

from open_navicat.drivers.mysql_connector import MySQLConnector
from open_navicat.models.connection import ConnectionInfo
from open_navicat.models.query_result import QueryResult


class _CapturingConnector(MySQLConnector):
    """Connector that records the SQL instead of talking to a server."""

    def __init__(self) -> None:
        super().__init__(ConnectionInfo(name="test", host="127.0.0.1"))
        self.statements: list[str] = []

    async def execute(self, sql: str, params: tuple | None = None) -> QueryResult:
        self.statements.append(sql)
        return QueryResult(success=True, affected_rows=1)

    async def execute_many(self, sql: str, params_list: list[tuple]) -> int:
        self.statements.append(sql)
        return len(params_list)


@pytest.fixture()
def connector() -> _CapturingConnector:
    return _CapturingConnector()


class TestIdentifierEscaping:
    @pytest.mark.asyncio
    async def test_fetch_page_escapes_backtick_in_table_name(
        self, connector: _CapturingConnector
    ) -> None:
        await connector.fetch_page("db", "we`ird", 0, 10)
        assert connector.statements[0].startswith("SELECT * FROM `db`.`we``ird`")

    @pytest.mark.asyncio
    async def test_fetch_page_escapes_backtick_in_column_name(
        self, connector: _CapturingConnector
    ) -> None:
        await connector.fetch_page("db", "t", 0, 10, order_by="c`ol")
        assert "ORDER BY `c``ol`" in connector.statements[0]

    @pytest.mark.asyncio
    async def test_batch_insert_escapes_identifiers(
        self, connector: _CapturingConnector
    ) -> None:
        await connector.batch_insert("db", "t`1", [{"a`b": 1}])
        sql = connector.statements[0]
        assert sql.startswith("INSERT INTO `db`.`t``1`")
        assert "(`a``b`)" in sql

    @pytest.mark.asyncio
    async def test_update_row_escapes_identifiers(
        self, connector: _CapturingConnector
    ) -> None:
        await connector.update_row("db", "t`1", {"a`b": 1}, {"c`d": 2})
        sql = connector.statements[0]
        assert sql.startswith("UPDATE `db`.`t``1` SET `a``b` = %s WHERE `c``d` = %s")

    @pytest.mark.asyncio
    async def test_delete_row_escapes_identifiers(
        self, connector: _CapturingConnector
    ) -> None:
        await connector.delete_row("db", "t`1", {"c`d": 2})
        assert connector.statements[0].startswith(
            "DELETE FROM `db`.`t``1` WHERE `c``d` = %s"
        )


class TestOrderDirectionWhitelist:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("given", "expected"),
        [
            ("ASC", "ASC"),
            ("asc", "ASC"),
            ("DESC", "DESC"),
            ("desc", "DESC"),
            ("DESC; DROP TABLE t", "ASC"),
            ("", "ASC"),
        ],
    )
    async def test_only_asc_and_desc_reach_the_statement(
        self,
        connector: _CapturingConnector,
        given: str,
        expected: str,
    ) -> None:
        await connector.fetch_page("db", "t", 0, 10, order_by="c", order_dir=given)
        assert f"ORDER BY `c` {expected}" in connector.statements[0]

    @pytest.mark.asyncio
    async def test_no_order_by_means_no_order_clause(
        self, connector: _CapturingConnector
    ) -> None:
        await connector.fetch_page("db", "t", 0, 10)
        assert "ORDER BY" not in connector.statements[0]


class TestBaseContract:
    @pytest.mark.asyncio
    async def test_fetch_page_matches_the_base_signature(
        self, connector: _CapturingConnector
    ) -> None:
        # The base class calls this with keyword arguments; a mismatch used to
        # raise TypeError at runtime.
        result: Any = await connector.fetch_page(
            database="db", table="t", offset=0, limit=10, order_by=None, order_dir="ASC"
        )
        assert result.success is True
