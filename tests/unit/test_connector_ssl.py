"""The MySQL and PostgreSQL connectors must honour the profile's SSL choice.

Both used to ignore ``use_ssl`` / ``ssl_ca`` / ``ssl_cert`` / ``ssl_key``
entirely, so a user who ticked "SSL" still sent the password and every result
set in clear text with no warning.
"""

from __future__ import annotations

import ssl
from typing import Any

import pytest

from open_navicat.drivers import mysql_connector as mysql_mod
from open_navicat.drivers import postgresql_connector as pg_mod
from open_navicat.models import ConnectionInfo


def _info(engine: str, **overrides: Any) -> ConnectionInfo:
    base: dict[str, Any] = {
        "engine": engine,
        "host": "db01",
        "port": 3306 if engine == "mysql" else 5432,
        "user": "app",
        "password": "secret",
        "database": "app",
    }
    base.update(overrides)
    return ConnectionInfo(**base)


class TestPostgreSQL:
    def test_ssl_off_passes_nothing(self) -> None:
        connector = pg_mod.PostgreSQLConnector(_info("postgresql"))
        assert "ssl" not in connector._connection_options("app")

    def test_ssl_without_ca_requires_encryption(self) -> None:
        connector = pg_mod.PostgreSQLConnector(_info("postgresql", use_ssl=True))
        assert connector._connection_options("app")["ssl"] == "require"


class TestMySQL:
    def test_ssl_off_passes_nothing(self) -> None:
        connector = mysql_mod.MySQLConnector(_info("mysql"))
        assert connector._ssl_context() is None

    def test_ssl_without_ca_encrypts_without_verifying(self) -> None:
        connector = mysql_mod.MySQLConnector(_info("mysql", use_ssl=True))
        context = connector._ssl_context()
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode == ssl.CERT_NONE

    @pytest.mark.asyncio
    async def test_pool_receives_the_ssl_context(self, monkeypatch) -> None:
        captured: dict[str, Any] = {}

        async def create_pool(**kwargs: Any) -> object:
            captured.update(kwargs)
            return object()

        monkeypatch.setattr(mysql_mod, "aiomysql", type("M", (), {"create_pool": create_pool}))
        connector = mysql_mod.MySQLConnector(_info("mysql", use_ssl=True))

        assert await connector.connect() is True
        assert isinstance(captured["ssl"], ssl.SSLContext)

    @pytest.mark.asyncio
    async def test_pool_omits_ssl_when_off(self, monkeypatch) -> None:
        captured: dict[str, Any] = {}

        async def create_pool(**kwargs: Any) -> object:
            captured.update(kwargs)
            return object()

        monkeypatch.setattr(mysql_mod, "aiomysql", type("M", (), {"create_pool": create_pool}))
        connector = mysql_mod.MySQLConnector(_info("mysql"))

        assert await connector.connect() is True
        assert "ssl" not in captured
