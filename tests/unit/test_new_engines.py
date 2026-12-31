"""Tests for the wire-compatible engines and dialect families added together."""

from __future__ import annotations

import pytest

from open_navicat.drivers.base_connector import BaseConnector
from open_navicat.drivers.dsn import parse_dsn
from open_navicat.drivers.mysql_connector import MySQLConnector
from open_navicat.drivers.postgresql_connector import PostgreSQLConnector
from open_navicat.drivers.registry import (
    DRIVER_REGISTRY,
    get_connector_class,
    get_spec,
    normalize_engine,
    sql_dialect,
)
from open_navicat.sql.quoting import limit_clause, quote_identifier, quote_qualified
from open_navicat.sql.schema_diff import _is_mysql
from open_navicat.utils.sql_dialect import DIALECTS, translate_sql


class TestNewEngineSpecs:
    @pytest.mark.parametrize(
        ("engine", "port", "package", "optional", "base"),
        [
            ("tidb", 4000, "aiomysql", False, MySQLConnector),
            ("starrocks", 9030, "aiomysql", False, MySQLConnector),
            ("doris", 9030, "aiomysql", False, MySQLConnector),
            ("cockroachdb", 26257, "asyncpg", True, PostgreSQLConnector),
            ("yugabytedb", 5433, "asyncpg", True, PostgreSQLConnector),
            ("qdrant", 6333, "httpx", False, BaseConnector),
        ],
    )
    def test_spec(self, engine, port, package, optional, base) -> None:
        spec = get_spec(engine)
        assert spec.default_port == port
        assert spec.package == package
        assert spec.optional is optional
        cls = get_connector_class(engine)
        assert issubclass(cls, base)
        assert cls.engine == engine

    @pytest.mark.parametrize(
        ("alias", "engine"),
        [
            ("tidb-server", "tidb"),
            ("sr", "starrocks"),
            ("star-rocks", "starrocks"),
            ("apachedoris", "doris"),
            ("dorisdb", "doris"),
            ("cockroach", "cockroachdb"),
            ("crdb", "cockroachdb"),
            ("yugabyte", "yugabytedb"),
            ("ysql", "yugabytedb"),
            ("qd", "qdrant"),
            ("valkey", "redis"),
            ("dragonfly", "redis"),
            ("keydb", "redis"),
            ("garnet", "redis"),
        ],
    )
    def test_aliases(self, alias, engine) -> None:
        assert normalize_engine(alias) == engine

    def test_dsn_default_ports(self) -> None:
        assert parse_dsn("tidb://root@h/db").port == 4000
        assert parse_dsn("starrocks://root@h/db").port == 9030
        assert parse_dsn("doris://root@h/db").port == 9030
        assert parse_dsn("cockroachdb://root@h/db").port == 26257
        assert parse_dsn("yugabytedb://root@h/db").port == 5433
        assert parse_dsn("qdrant://h/db").port == 6333


class TestDialectFamilies:
    def test_sql_dialect(self) -> None:
        assert sql_dialect("tidb") == "mysql"
        assert sql_dialect("starrocks") == "mysql"
        assert sql_dialect("doris") == "mysql"
        assert sql_dialect("cockroachdb") == "postgresql"
        assert sql_dialect("yugabytedb") == "postgresql"
        assert sql_dialect("qdrant") == "qdrant"

    def test_quoting_and_limits_follow_family(self) -> None:
        assert quote_identifier("a b", "tidb") == quote_identifier("a b", "mysql")
        assert quote_identifier("a b", "starrocks") == quote_identifier("a b", "mysql")
        assert quote_identifier("a b", "cockroachdb") == quote_identifier("a b", "postgresql")
        assert quote_qualified("t", "yugabytedb", "db") == quote_qualified("t", "postgresql", "db")
        assert quote_qualified("t", "tidb", "db") == quote_qualified("t", "mysql", "db")
        assert limit_clause(10, 5, "doris") == limit_clause(10, 5, "mysql")

    def test_schema_diff_and_translation(self) -> None:
        assert _is_mysql("tidb") is True
        assert _is_mysql("starrocks") is True
        assert _is_mysql("cockroachdb") is False
        for engine in ("tidb", "starrocks", "doris"):
            assert DIALECTS[engine] == "mysql"
        for engine in ("cockroachdb", "yugabytedb"):
            assert DIALECTS[engine] == "postgres"
        assert translate_sql("SELECT 1 LIMIT 1", "tidb", "mysql") == "SELECT 1 LIMIT 1"
        assert DRIVER_REGISTRY["tidb"].engine == "tidb"
