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


class TestSSLMode:
    def test_effective_mode_defaults(self) -> None:
        assert _info("mysql", use_ssl=True).effective_ssl_mode() == "require"
        assert (
            _info("mysql", use_ssl=True, ssl_ca="ca.pem").effective_ssl_mode() == "verify-full"
        )
        assert (
            _info("mysql", use_ssl=True, ssl_mode="verify_ca").effective_ssl_mode() == "verify-ca"
        )

    def test_require_mode_warns(self) -> None:
        assert _info("mysql", use_ssl=True).ssl_warning
        assert _info("mysql", use_ssl=True, ssl_mode="verify-full").ssl_warning == ""
        assert _info("mysql", use_ssl=False, ssl_mode="verify-full").ssl_warning == ""

    def test_mysql_verify_full_validates_chain_and_hostname(self) -> None:
        connector = mysql_mod.MySQLConnector(
            _info("mysql", use_ssl=True, ssl_mode="verify-full")
        )
        context = connector._ssl_context()
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is True

    def test_mysql_verify_ca_checks_chain_only(self) -> None:
        connector = mysql_mod.MySQLConnector(_info("mysql", use_ssl=True, ssl_mode="verify-ca"))
        context = connector._ssl_context()
        assert isinstance(context, ssl.SSLContext)
        assert context.verify_mode == ssl.CERT_REQUIRED
        assert context.check_hostname is False

    def test_postgresql_verify_full_validates_chain_and_hostname(self) -> None:
        connector = pg_mod.PostgreSQLConnector(
            _info("postgresql", use_ssl=True, ssl_mode="verify-full")
        )
        option = connector._ssl_option()
        assert isinstance(option, ssl.SSLContext)
        assert option.verify_mode == ssl.CERT_REQUIRED
        assert option.check_hostname is True

    def test_postgresql_verify_ca_checks_chain_only(self) -> None:
        connector = pg_mod.PostgreSQLConnector(
            _info("postgresql", use_ssl=True, ssl_mode="verify-ca")
        )
        option = connector._ssl_option()
        assert isinstance(option, ssl.SSLContext)
        assert option.verify_mode == ssl.CERT_REQUIRED
        assert option.check_hostname is False
