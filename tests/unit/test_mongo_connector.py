"""Tests for MongoDB connector — uses mock motor client."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from open_navicat.drivers.dsn import dsn_to_connection
from open_navicat.drivers.mongo_connector import (
    MongoConnector,
    _python_type_to_str,
    build_mongo_uri,
)
from open_navicat.errors import DriverNotFoundError
from open_navicat.models import ConnectionInfo


@pytest.fixture
def conn_info() -> ConnectionInfo:
    return ConnectionInfo(
        id="m1",
        name="test_mongo",
        engine="mongodb",
        host="127.0.0.1",
        port=27017,
        database="testdb",
    )


class TestPythonTypeToStr:
    def test_none(self) -> None:
        assert _python_type_to_str(None) == "null"

    def test_bool(self) -> None:
        assert _python_type_to_str(True) == "bool"

    def test_int(self) -> None:
        assert _python_type_to_str(42) == "int64"

    def test_float(self) -> None:
        assert _python_type_to_str(3.14) == "double"

    def test_str(self) -> None:
        assert _python_type_to_str("hello") == "string"

    def test_list(self) -> None:
        assert _python_type_to_str([1, 2]) == "array"

    def test_dict(self) -> None:
        assert _python_type_to_str({"a": 1}) == "object"


class TestMongoUri:
    """The URI has to carry the credentials percent-encoded.

    The MongoDB URI spec reserves ``@ : / ? # [ ]`` inside the userinfo
    section, so an unencoded password cut the URI in half.
    """

    def test_plain_credentials_are_unchanged(self) -> None:
        info = ConnectionInfo(
            id="m2",
            name="plain",
            engine="mongodb",
            host="db.local",
            port=27017,
            user="app",
            password="secret",
            database="shop",
        )
        assert build_mongo_uri(info) == "mongodb://app:secret@db.local:27017/shop"

    def test_reserved_characters_are_percent_encoded(self) -> None:
        info = ConnectionInfo(
            id="m3",
            name="reserved",
            engine="mongodb",
            host="db.local",
            port=27017,
            user="us@er",
            password="p@ss:word/1?#[]",
            database="shop",
        )
        uri = build_mongo_uri(info)
        assert uri == "mongodb://us%40er:p%40ss%3Aword%2F1%3F%23%5B%5D@db.local:27017/shop"
        # no reserved character survives in the userinfo section
        assert "us@er" not in uri
        assert "p@ss" not in uri

    def test_without_credentials(self) -> None:
        info = ConnectionInfo(
            id="m4",
            name="anon",
            engine="mongodb",
            host="db.local",
            port=27017,
            user="",
            password="",
            database="shop",
        )
        assert build_mongo_uri(info) == "mongodb://db.local:27017/shop"

    def test_dsn_password_is_encoded_again(self) -> None:
        # The DSN parser decodes the percent escapes, so the connector has to
        # encode them again -- otherwise "p%40ss" would arrive as "p@ss".
        info = dsn_to_connection("mongodb://user:p%40ss%3Aword@db.local:27017/shop")
        assert info.password == "p@ss:word"
        assert "p%40ss%3Aword" in build_mongo_uri(info)


class TestMongoConnector:
    async def test_connect_without_motor_is_a_typed_driver_error(self, conn_info) -> None:
        # Returning False hid the reason behind "Could not connect to the server.";
        # a missing driver must raise DriverNotFoundError (AGENTS.md contract).
        c = MongoConnector(conn_info)
        with patch.dict("sys.modules", {"motor": None, "motor.motor_asyncio": None}):
            with pytest.raises(DriverNotFoundError):
                await c.connect()

    async def test_disconnect_when_not_connected(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        await c.disconnect()  # should not raise

    async def test_is_connected_when_none(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        assert await c.is_connected() is False

    async def test_ping_when_none(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        assert await c.ping() is False

    async def test_list_databases_when_none(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        assert await c.list_databases() == []

    async def test_list_tables_when_none(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        assert await c.list_tables("db") == []

    async def test_list_views_when_none(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        assert await c.list_views("db") == []

    async def test_list_routines_always_empty(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        assert await c.list_routines("db") == []

    async def test_execute_returns_error(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        result = await c.execute("SELECT 1")
        assert result.success is False
        assert "SQL" in result.error_message or "not support" in result.error_message.lower()

    async def test_execute_many_returns_zero(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        assert await c.execute_many("INSERT", []) == 0

    async def test_get_table_info_when_none(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        info = await c.get_table_info("db", "coll")
        assert info.name == "coll"
        assert info.engine == "MongoDB"

    async def test_batch_insert_when_none(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        assert await c.batch_insert("db", "coll", [{"k": "v"}]) == 0

    async def test_update_row_when_none(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        assert await c.update_row("db", "coll", {"a": 1}, {"_id": "x"}) == 0

    async def test_delete_row_when_none(self, conn_info) -> None:
        c = MongoConnector(conn_info)
        assert await c.delete_row("db", "coll", {"_id": "x"}) == 0
