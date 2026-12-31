"""Tests for the Qdrant REST connector with an in-memory fake client."""

from __future__ import annotations

import json

import pytest

from open_navicat.drivers import qdrant_connector as qdrant_mod
from open_navicat.drivers.qdrant_connector import QdrantConnector
from open_navicat.errors import QueryExecutionError
from open_navicat.models import ConnectionInfo


class FakeResponse:
    def __init__(self, body, status_code=200):
        self._body = body
        self.status_code = status_code
        self.content = json.dumps(body).encode() if body is not None else b""
        self.text = self.content.decode()

    def json(self):
        return self._body

    def raise_for_status(self):
        return None


class FakeClient:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []
        self.is_closed = False

    async def request(self, method, path, json=None):
        self.calls.append((method, path, json))
        return FakeResponse(self.handler(method, path, json))

    async def get(self, path):
        return await self.request("GET", path)

    async def aclose(self):
        self.is_closed = True


def make_connector(handler):
    info = ConnectionInfo(
        id="q1", name="test_qdrant", engine="qdrant", host="127.0.0.1", port=6333
    )
    conn = QdrantConnector(info)
    conn._client = FakeClient(handler)
    return conn


class TestQdrantConnector:
    async def test_list_databases(self) -> None:
        conn = make_connector(lambda m, p, j: {})
        dbs = await conn.list_databases()
        assert [d.name for d in dbs] == ["default"]

    async def test_list_tables_sorted(self) -> None:
        conn = make_connector(
            lambda m, p, j: {"result": {"collections": [{"name": "zeta"}, {"name": "alpha"}]}}
        )
        assert await conn.list_tables("default") == ["alpha", "zeta"]

    async def test_get_table_info(self) -> None:
        def handler(method, path, payload):
            return {
                "result": {
                    "config": {"params": {"vectors": {"size": 4, "distance": "Cosine"}}},
                    "payload_schema": {"title": {"data_type": "keyword"}},
                    "points_count": 7,
                }
            }

        conn = make_connector(handler)
        info = await conn.get_table_info("default", "docs")
        assert info.row_count == 7
        assert [c.name for c in info.columns] == ["id", "vector", "title"]
        assert info.columns[1].data_type == "vector(4)"
        assert info.columns[2].data_type == "keyword"

    async def test_execute_select_scrolls(self) -> None:
        def handler(method, path, payload):
            assert method == "POST" and path.endswith("/points/scroll")
            return {
                "result": {
                    "points": [
                        {"id": 1, "payload": {"title": "a", "meta": {"k": 1}}},
                        {"id": 2, "payload": {"title": "b"}},
                    ],
                    "next_page_offset": None,
                }
            }

        conn = make_connector(handler)
        res = await conn.execute("SELECT * FROM docs LIMIT 5")
        assert res.success
        assert res.row_count == 2
        assert [c.name for c in res.columns] == ["id", "title", "meta"]
        assert res.rows[0] == [1, "a", json.dumps({"k": 1})]

    async def test_execute_search(self) -> None:
        def handler(method, path, payload):
            assert path.endswith("/points/query")
            assert payload["query"] == [0.1, 0.2]
            return {
                "result": {
                    "points": [{"id": 3, "score": 0.9, "payload": {"title": "c"}}]
                }
            }

        conn = make_connector(handler)
        res = await conn.execute("SEARCH docs [0.1, 0.2] LIMIT 3")
        assert res.success
        assert [c.name for c in res.columns] == ["score", "id", "title"]
        assert res.rows == [[0.9, 3, "c"]]

    async def test_execute_show_collections(self) -> None:
        conn = make_connector(
            lambda m, p, j: {"result": {"collections": [{"name": "docs"}]}}
        )
        res = await conn.execute("SHOW COLLECTIONS")
        assert res.rows == [["docs"]]

    async def test_execute_describe(self) -> None:
        def handler(method, path, payload):
            return {
                "result": {
                    "config": {"params": {"vectors": {"size": 2, "distance": "Dot"}}},
                    "payload_schema": {},
                    "points_count": 1,
                }
            }

        conn = make_connector(handler)
        res = await conn.execute("DESCRIBE docs")
        assert res.success
        assert [r[0] for r in res.rows] == ["id", "vector"]

    async def test_execute_rejects_raw_sql(self) -> None:
        conn = make_connector(lambda m, p, j: {})
        res = await conn.execute("DELETE FROM docs")
        assert res.success is False
        assert "REST" in res.error_message

    async def test_fetch_page_offsets(self) -> None:
        def handler(method, path, payload):
            return {
                "result": {
                    "points": [{"id": i, "payload": {}} for i in range(1, 4)],
                    "next_page_offset": None,
                }
            }

        conn = make_connector(handler)
        res = await conn.fetch_page("default", "docs", 1, 2)
        assert res.success
        assert [r[0] for r in res.rows] == [2, 3]

    async def test_batch_insert_builds_points(self) -> None:
        calls = []

        def handler(method, path, payload):
            calls.append((method, path, payload))
            return {"result": {}}

        conn = make_connector(handler)
        count = await conn.batch_insert(
            "default", "docs", [{"id": 1, "vector": [0.1, 0.2], "title": "x"}]
        )
        assert count == 1
        method, path, payload = calls[0]
        assert method == "PUT"
        assert path == "/collections/docs/points?wait=true"
        point = payload["points"][0]
        assert point["id"] == 1
        assert point["vector"] == [0.1, 0.2]
        assert point["payload"] == {"title": "x"}

    async def test_update_row_requires_id(self) -> None:
        conn = make_connector(lambda m, p, j: {"result": {}})
        with pytest.raises(QueryExecutionError):
            await conn.update_row("default", "docs", {"title": "y"}, {"title": "x"})

    async def test_update_row_sets_payload(self) -> None:
        calls = []

        def handler(method, path, payload):
            calls.append((method, path, payload))
            return {"result": {}}

        conn = make_connector(handler)
        n = await conn.update_row("default", "docs", {"title": "y", "id": 1}, {"id": 1})
        assert n == 1
        assert calls[0][1] == "/collections/docs/points/payload?wait=true"
        assert calls[0][2]["payload"] == {"title": "y"}
        assert calls[0][2]["points"] == [1]

    async def test_delete_row_by_filter(self) -> None:
        calls = []

        def handler(method, path, payload):
            calls.append(payload)
            return {"result": {}}

        conn = make_connector(handler)
        n = await conn.delete_row("default", "docs", {"title": "x"})
        assert n == 1
        assert calls[0] == {"filter": {"must": [{"key": "title", "match": {"value": "x"}}]}}

    async def test_ping(self) -> None:
        conn = make_connector(lambda m, p, j: {"status": "ok"})
        assert await conn.ping() is True

    async def test_connect_failure_records_error(self, monkeypatch) -> None:
        class BoomClient:
            def __init__(self, **kwargs):
                pass

            async def get(self, path):
                raise RuntimeError("refused")

            async def aclose(self):
                pass

        monkeypatch.setattr(qdrant_mod.httpx, "AsyncClient", BoomClient)
        info = ConnectionInfo(
            id="q2", name="q", engine="qdrant", host="127.0.0.1", port=6333
        )
        conn = QdrantConnector(info)
        assert await conn.connect() is False
        assert "refused" in str(conn._last_error)
