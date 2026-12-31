"""Qdrant connector - vector database over the REST API.

Qdrant is a vector search engine: collections hold points, and every point has
an id, one or more vectors and a JSON payload. This connector maps that model
onto the OpenNavicat SQL-shaped contract:

- databases: one logical database ("default");
- tables: collections (GET /collections);
- columns: id, vector(s) and payload fields;
- SELECT * FROM <collection> [LIMIT n] [OFFSET m]: scroll points;
- SEARCH <collection> <vector-json> [LIMIT n]: nearest-neighbour query;
- SHOW COLLECTIONS / DESCRIBE <collection>: discovery commands;
- batch_insert / update_row / delete_row: upsert, set payload, delete points.

httpx is a base dependency, so the engine needs no extra install.
"""

from __future__ import annotations

import json
import re
import time
import uuid
from typing import Any
from urllib.parse import quote as urlquote

try:
    import httpx
except ImportError:  # pragma: no cover - httpx is a base dependency
    httpx = None  # type: ignore[assignment]

from open_navicat.drivers.base_connector import BaseConnector
from open_navicat.errors import DriverNotFoundError, QueryExecutionError
from open_navicat.models import (
    ColumnInfo,
    ColumnMeta,
    ConnectionInfo,
    DatabaseInfo,
    QueryResult,
    TableInfo,
)

_DEFAULT_DB = "default"
_SAFE = ""
_WRAP = chr(34) + chr(39) + chr(96)
_SELECT_RE = re.compile(
    r"^\s*SELECT\s+\*\s+FROM\s+(?P<collection>[^\s;]+)"
    r"(?:\s+LIMIT\s+(?P<limit>\d+))?(?:\s+OFFSET\s+(?P<offset>\d+))?\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_SEARCH_RE = re.compile(
    r"^\s*SEARCH\s+(?P<collection>[^\s;]+)\s+(?P<vector>\[[^\]]*\]|\S+)"
    r"(?:\s+LIMIT\s+(?P<limit>\d+))?\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)
_DESCRIBE_RE = re.compile(
    r"^\s*(?:DESCRIBE|DESC)\s+(?P<collection>[^\s;]+)\s*;?\s*$",
    re.IGNORECASE,
)


def _unquote(name: str) -> str:
    """Strip identifier wrapper characters (quotes / backticks)."""
    text = (name or "").strip()
    while len(text) >= 2 and text[0] in _WRAP and text[-1] == text[0]:
        text = text[1:-1]
    return text


def _json_cell(value: Any) -> Any:
    """Render nested JSON payload values as text for the result grid."""
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, default=str)
    return value


def _point_ids(where: dict | None) -> list[Any]:
    """Point ids named by a where mapping, accepting a scalar or a sequence."""
    if not where:
        return []
    raw = where.get("id")
    if raw is None:
        return []
    if isinstance(raw, (list, tuple, set)):
        return list(raw)
    return [raw]


class QdrantConnector(BaseConnector):
    """Async Qdrant connector talking to the REST API (default port 6333)."""

    engine = "qdrant"

    def __init__(self, info: ConnectionInfo) -> None:
        super().__init__()
        self._info = info
        self._client: Any = None
        scheme = "https" if getattr(info, "use_ssl", False) else "http"
        host = info.host or "127.0.0.1"
        if ":" in host and not host.startswith("["):
            host = f"[{host}]"
        port = info.port or 6333
        self._base_url = f"{scheme}://{host}:{port}"
        self._api_key = getattr(info, "password", "") or ""

    # ---- connection lifecycle ----

    async def connect(self) -> bool:
        if httpx is None:
            raise DriverNotFoundError(
                "Qdrant driver (httpx) is not installed; reinstall OpenNavicat to restore it"
            )
        headers = {"api-key": self._api_key} if self._api_key else {}
        try:
            client = httpx.AsyncClient(
                base_url=self._base_url,
                headers=headers,
                timeout=float(self._info.connect_timeout or 10),
            )
            response = await client.get("/collections")
            response.raise_for_status()
            self._client = client
            return True
        except Exception as exc:
            self._last_error = exc
            return False

    async def disconnect(self) -> None:
        if self._client is not None:
            try:
                await self._client.aclose()
            finally:
                self._client = None

    async def is_connected(self) -> bool:
        return self._client is not None and not getattr(self._client, "is_closed", False)

    async def ping(self) -> bool:
        if self._client is None:
            return False
        try:
            response = await self._client.get("/readyz")
            return response.status_code == 200
        except Exception:
            return False

    # ---- HTTP helper ----

    async def _request(self, method: str, path: str, payload: dict | None = None) -> Any:
        client = self._client
        if client is None:
            raise QueryExecutionError("Qdrant connection is not open")
        try:
            response = await client.request(method, path, json=payload)
            response.raise_for_status()
            body = response.json() if response.content else {}
        except httpx.HTTPStatusError as exc:
            error = ""
            try:
                error = str(exc.response.json().get("status", {}).get("error", ""))
            except Exception:
                error = exc.response.text[:200]
            raise QueryExecutionError(
                f"Qdrant {method} {path} failed ({exc.response.status_code}): {error}"
            ) from exc
        except QueryExecutionError:
            raise
        except Exception as exc:
            raise QueryExecutionError(f"Qdrant {method} {path} failed: {exc}") from exc
        if isinstance(body, dict) and "result" in body:
            return body["result"]
        return body

    # ---- metadata ----

    async def list_databases(self) -> list[DatabaseInfo]:
        return [DatabaseInfo(name=_DEFAULT_DB, charset="UTF-8", collation="binary")]

    async def list_tables(self, database: str) -> list[str]:
        if self._client is None:
            return []
        try:
            result = await self._request("GET", "/collections")
        except QueryExecutionError:
            return []
        rows = result.get("collections", []) if isinstance(result, dict) else []
        names = [
            str(item.get("name"))
            for item in rows
            if isinstance(item, dict) and item.get("name")
        ]
        return sorted(names)

    async def list_views(self, database: str) -> list[str]:
        return []

    async def list_routines(self, database: str) -> list[tuple[str, str]]:
        return []

    async def get_table_info(self, database: str, table: str) -> TableInfo:
        info = TableInfo(name=table, database=database or _DEFAULT_DB, engine="qdrant")
        if self._client is None:
            return info
        result = await self._request("GET", f"/collections/{urlquote(table, safe=_SAFE)}")
        result = result if isinstance(result, dict) else {}
        params = (result.get("config") or {}).get("params") or {}
        vectors = params.get("vectors") or {}
        columns = [
            ColumnInfo(name="id", data_type="uuid", is_primary_key=True, ordinal_position=1)
        ]
        if isinstance(vectors, dict) and "size" in vectors:
            columns.append(
                ColumnInfo(
                    name="vector",
                    data_type=f"vector({vectors.get('size')})",
                    comment=str(vectors.get("distance", "")),
                    ordinal_position=2,
                )
            )
        elif isinstance(vectors, dict):
            for index, (name, spec) in enumerate(sorted(vectors.items()), start=2):
                spec = spec if isinstance(spec, dict) else {}
                columns.append(
                    ColumnInfo(
                        name=str(name),
                        data_type=f"vector({spec.get('size')})",
                        comment=str(spec.get("distance", "")),
                        ordinal_position=index,
                    )
                )
        schema = result.get("payload_schema") or {}
        position = len(columns) + 1
        for name, meta in sorted(schema.items()):
            meta = meta if isinstance(meta, dict) else {}
            columns.append(
                ColumnInfo(
                    name=str(name),
                    data_type=str(meta.get("data_type") or "payload"),
                    ordinal_position=position,
                )
            )
            position += 1
        info.columns = columns
        info.row_count = int(result.get("points_count") or result.get("vectors_count") or 0)
        info.comment = f"Qdrant collection (points={info.row_count})"
        return info

    # ---- shaping ----

    @staticmethod
    def _shape_points(
        points: list[dict], *, include_score: bool = False
    ) -> tuple[list[ColumnMeta], list[list[Any]]]:
        payload_keys: list[str] = []
        has_vector = False
        for point in points:
            payload = point.get("payload") or {}
            if isinstance(payload, dict):
                for key in payload:
                    if key not in payload_keys:
                        payload_keys.append(key)
            if point.get("vector") is not None:
                has_vector = True
        base = 2 if include_score else 1
        columns: list[ColumnMeta] = []
        if include_score:
            columns.append(ColumnMeta(name="score", data_type="float", ordinal_position=1))
        columns.append(ColumnMeta(name="id", data_type="uuid", ordinal_position=base))
        for index, key in enumerate(payload_keys, start=base + 1):
            columns.append(ColumnMeta(name=key, data_type="payload", ordinal_position=index))
        if has_vector:
            columns.append(
                ColumnMeta(name="vector", data_type="vector", ordinal_position=len(columns) + 1)
            )
        rows: list[list[Any]] = []
        for point in points:
            payload = point.get("payload") or {}
            if not isinstance(payload, dict):
                payload = {}
            row: list[Any] = []
            if include_score:
                row.append(point.get("score"))
            row.append(point.get("id"))
            row.extend(_json_cell(payload.get(key)) for key in payload_keys)
            if has_vector:
                row.append(_json_cell(point.get("vector")))
            rows.append(row)
        return columns, rows

    async def _scroll(self, collection: str, limit: int, skip: int = 0) -> list[dict]:
        """Read limit points starting at skip using the scroll API."""
        skip = max(int(skip), 0)
        limit = max(int(limit), 0)
        wanted = skip + limit
        collected: list[dict] = []
        next_offset: Any = None
        path = f"/collections/{urlquote(collection, safe=_SAFE)}/points/scroll"
        while len(collected) < wanted:
            body: dict[str, Any] = {
                "limit": min(wanted - len(collected), 256),
                "with_payload": True,
                "with_vector": False,
            }
            if next_offset is not None:
                body["offset"] = next_offset
            result = await self._request("POST", path, body)
            result = result if isinstance(result, dict) else {}
            points = result.get("points") or []
            if not points:
                break
            collected.extend(points)
            next_offset = result.get("next_page_offset")
            if next_offset is None:
                break
        return collected[skip : skip + limit]

    # ---- query ----

    async def execute(self, sql: str, params: tuple | None = None) -> QueryResult:
        if self._client is None:
            return QueryResult(success=False, error_message="Not connected")
        text = (sql or "").strip()
        start = time.monotonic()
        try:
            upper = text.upper()
            if upper in {"SHOW COLLECTIONS", "LIST COLLECTIONS", "SHOW TABLES", "LIST TABLES"}:
                names = await self.list_tables(_DEFAULT_DB)
                return QueryResult(
                    success=True,
                    columns=[ColumnMeta(name="name", data_type="string", ordinal_position=1)],
                    rows=[[name] for name in names],
                    row_count=len(names),
                    execution_time_ms=(time.monotonic() - start) * 1000,
                )
            match = _DESCRIBE_RE.match(text)
            if match:
                table = _unquote(match.group("collection"))
                info = await self.get_table_info(_DEFAULT_DB, table)
                rows = [[c.name, c.data_type, c.comment] for c in info.columns]
                return QueryResult(
                    success=True,
                    columns=[
                        ColumnMeta(name="column", data_type="string", ordinal_position=1),
                        ColumnMeta(name="type", data_type="string", ordinal_position=2),
                        ColumnMeta(name="comment", data_type="string", ordinal_position=3),
                    ],
                    rows=rows,
                    row_count=len(rows),
                    execution_time_ms=(time.monotonic() - start) * 1000,
                )
            match = _SELECT_RE.match(text)
            if match:
                collection = _unquote(match.group("collection"))
                limit = int(match.group("limit") or 100)
                skip = int(match.group("offset") or 0)
                points = await self._scroll(collection, limit, skip)
                columns, rows = self._shape_points(points)
                return QueryResult(
                    success=True,
                    columns=columns,
                    rows=rows,
                    row_count=len(rows),
                    execution_time_ms=(time.monotonic() - start) * 1000,
                )
            match = _SEARCH_RE.match(text)
            if match:
                collection = _unquote(match.group("collection"))
                vector = json.loads(match.group("vector"))
                limit = int(match.group("limit") or 10)
                result = await self._request(
                    "POST",
                    f"/collections/{urlquote(collection, safe=_SAFE)}/points/query",
                    {
                        "query": vector,
                        "limit": limit,
                        "with_payload": True,
                        "with_vector": False,
                    },
                )
                raw = result.get("points") if isinstance(result, dict) else result
                points = [p for p in (raw or []) if isinstance(p, dict)]
                columns, rows = self._shape_points(points, include_score=True)
                return QueryResult(
                    success=True,
                    columns=columns,
                    rows=rows,
                    row_count=len(rows),
                    execution_time_ms=(time.monotonic() - start) * 1000,
                )
            return QueryResult(
                success=False,
                error_message=(
                    "Qdrant speaks REST, not SQL. Supported commands: "
                    "SHOW COLLECTIONS, DESCRIBE <collection>, "
                    "SELECT * FROM <collection> [LIMIT n] [OFFSET m], "
                    "SEARCH <collection> <vector-json> [LIMIT n]."
                ),
            )
        except Exception as exc:
            self._last_error = exc
            return QueryResult(success=False, error_message=str(exc))

    async def execute_many(self, sql: str, params_list: list[tuple]) -> int:
        return 0

    async def fetch_page(
        self,
        database: str,
        table: str,
        offset: int,
        limit: int,
        order_by: str | None = None,
        order_dir: str = "ASC",
    ) -> QueryResult:
        if self._client is None:
            return QueryResult(success=False, error_message="Not connected")
        start = time.monotonic()
        try:
            points = await self._scroll(table, int(limit), int(offset))
            columns, rows = self._shape_points(points)
            return QueryResult(
                success=True,
                columns=columns,
                rows=rows,
                row_count=len(rows),
                execution_time_ms=(time.monotonic() - start) * 1000,
            )
        except Exception as exc:
            self._last_error = exc
            return QueryResult(success=False, error_message=str(exc))

    async def batch_insert(self, database: str, table: str, rows: list[dict]) -> int:
        if self._client is None or not rows:
            return 0
        points: list[dict[str, Any]] = []
        for row in rows:
            data = dict(row)
            point_id = data.pop("id", None) or str(uuid.uuid4())
            vector = data.pop("vector", None)
            payload = data.pop("payload", None)
            payload = {**data, **payload} if isinstance(payload, dict) else data
            point: dict[str, Any] = {"id": point_id, "payload": payload}
            if vector is not None:
                point["vector"] = vector
            points.append(point)
        try:
            await self._request(
                "PUT",
                f"/collections/{urlquote(table, safe=_SAFE)}/points?wait=true",
                {"points": points},
            )
            return len(points)
        except Exception as exc:
            self._last_error = exc
            return 0

    async def update_row(self, database: str, table: str, values: dict, where: dict) -> int:
        if self._client is None:
            return 0
        point_ids = _point_ids(where)
        if not point_ids:
            raise QueryExecutionError("Qdrant update_row needs an id in the WHERE clause")
        payload = {key: value for key, value in values.items() if key not in ("id", "vector")}
        try:
            await self._request(
                "POST",
                f"/collections/{urlquote(table, safe=_SAFE)}/points/payload?wait=true",
                {"payload": payload, "points": point_ids},
            )
            return len(point_ids)
        except Exception as exc:
            self._last_error = exc
            return 0

    async def delete_row(self, database: str, table: str, where: dict) -> int:
        if self._client is None:
            return 0
        point_ids = _point_ids(where)
        if point_ids:
            body: dict[str, Any] = {"points": point_ids}
            count = len(point_ids)
        else:
            conditions = [
                {"key": str(key), "match": {"value": value}}
                for key, value in (where or {}).items()
            ]
            if not conditions:
                raise QueryExecutionError("Qdrant delete_row needs a WHERE clause")
            body = {"filter": {"must": conditions}}
            count = 1
        try:
            await self._request(
                "POST",
                f"/collections/{urlquote(table, safe=_SAFE)}/points/delete?wait=true",
                body,
            )
            return count
        except Exception as exc:
            self._last_error = exc
            return 0
