"""DuckDB connector — embedded analytic database, local-file backed."""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:  # pragma: no cover - typing only
    import duckdb

from open_navicat.drivers.base_connector import BaseConnector
from open_navicat.errors import DriverNotFoundError
from open_navicat.models import (
    ColumnInfo,
    ColumnMeta,
    ConnectionInfo,
    DatabaseInfo,
    QueryResult,
    TableInfo,
)

#: Statement keywords whose result is a row set.  A write statement reports
#: the number of affected rows through a single ``Count`` column, so the
#: keyword is what tells the two apart.
_ROW_STATEMENTS = frozenset(
    {
        "SELECT",
        "WITH",
        "SHOW",
        "DESCRIBE",
        "EXPLAIN",
        "PRAGMA",
        "SUMMARIZE",
        "TABLE",
        "CALL",
        "FROM",
    }
)


def _quote_ref(name: str) -> str:
    """Quote an identifier for DuckDB (double quotes, doubled inside).

    A dotted name is quoted part by part so ``schema.table`` stays a schema
    reference instead of becoming one oddly named table.
    """
    parts = [p for p in str(name).split(".") if p]
    return ".".join('"' + p.replace('"', '""') + '"' for p in parts)


def _order_direction(order_dir: str) -> str:
    """Normalise a sort direction; anything that is not DESC means ASC."""
    return "DESC" if str(order_dir or "").strip().upper() == "DESC" else "ASC"


class DuckDBConnector(BaseConnector):
    """Embedded DuckDB connector for local analytic queries."""

    def __init__(self, info: ConnectionInfo) -> None:
        super().__init__()
        self._info = info
        self._db: Any = None

    async def connect(self) -> bool:
        try:
            import duckdb
        except ImportError as exc:
            # A missing driver must be reported as such (ONV-DRV-002); saying
            # "could not connect to DuckDB" sent the user looking for a
            # database problem instead of a missing package.
            raise DriverNotFoundError(
                "DuckDB driver (duckdb) is not installed; install with: pip install duckdb",
                from_exc=exc,
            ) from exc
        try:
            path = self._info.database or ":memory:"
            self._db = duckdb.connect(path)
            return True
        except Exception as exc:
            self._last_error = exc
            return False

    async def disconnect(self) -> None:
        if self._db:
            self._db.close()
            self._db = None

    async def is_connected(self) -> bool:
        return self._db is not None

    async def ping(self) -> bool:
        try:
            if self._db:
                self._db.execute("SELECT 1")
                return True
            return False
        except Exception:
            return False

    async def list_databases(self) -> list[DatabaseInfo]:
        return [DatabaseInfo(name=f"duckdb_{id(self)}")]

    async def list_tables(self, database: str) -> list[str]:
        if not self._db:
            return []
        rows = self._db.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
        ).fetchall()
        return [r[0] for r in rows]

    async def list_views(self, database: str) -> list[str]:
        return []

    async def list_routines(self, database: str) -> list[tuple[str, str]]:
        return []

    async def get_table_info(self, database: str, table: str) -> TableInfo:
        info = TableInfo(name=table, database=database)
        if not self._db:
            return info
        try:
            cols = self._db.execute(f"DESCRIBE {_quote_ref(table)}").fetchall()
            for col in cols:
                info.columns.append(ColumnInfo(name=col[0], data_type=col[1]))
        except Exception:
            pass
        return info

    async def execute(self, sql: str, params: tuple | None = None) -> QueryResult:
        start = time.monotonic()
        if not self._db:
            return QueryResult(success=False, error_message="Not connected")
        try:
            result = self._run(sql, params)
            stmt = sql.strip().upper().split()[0] if sql.strip() else ""
            if stmt in _ROW_STATEMENTS:
                desc = result.description
                columns = []
                for d in desc:
                    col_name = d[0]
                    col_type = str(d[1]) if len(d) > 1 else ""
                    columns.append(ColumnMeta(name=col_name, data_type=col_type))
                rows = [list(r) for r in result.fetchall()]
                elapsed = (time.monotonic() - start) * 1000
                return QueryResult(
                    success=True,
                    columns=columns,
                    rows=rows,
                    row_count=len(rows),
                    execution_time_ms=elapsed,
                )
            affected = self._affected_rows(result)
            elapsed = (time.monotonic() - start) * 1000
            return QueryResult(
                success=True,
                affected_rows=affected,
                row_count=0,
                execution_time_ms=elapsed,
            )
        except Exception as e:
            self._last_error = e
            return QueryResult(success=False, error_message=str(e))

    async def execute_many(self, sql: str, params_list: list[tuple]) -> int:
        if not self._db:
            return 0
        count = 0
        for params in params_list:
            self._run(sql, params)
            count += 1
        return count

    async def fetch_page(
        self,
        database: str,
        table: str,
        offset: int,
        limit: int,
        order_by: str | None = None,
        order_dir: str = "ASC",
    ) -> QueryResult:
        """Read one page of ``table``.

        The signature follows :class:`BaseConnector` exactly: ``order_dir`` is
        a direction string, not a boolean, so a caller that pages a table with
        ``order_dir="DESC"`` does not blow up with a ``TypeError``.
        """
        _ = database
        sql = f"SELECT * FROM {_quote_ref(table)}"
        if order_by:
            sql += f" ORDER BY {_quote_ref(order_by)} {_order_direction(order_dir)}"
        sql += f" LIMIT {int(limit)} OFFSET {int(offset)}"
        return await self.execute(sql)

    async def batch_insert(self, database: str, table: str, rows: list[dict]) -> int:
        _ = database
        if not self._db or not rows:
            return 0
        cols = ", ".join(_quote_ref(c) for c in rows[0].keys())
        placeholders = ", ".join("?" for _ in rows[0])
        values = [tuple(r.values()) for r in rows]
        self._db.executemany(
            f"INSERT INTO {_quote_ref(table)} ({cols}) VALUES ({placeholders})", values
        )
        return len(rows)

    async def update_row(self, database: str, table: str, values: dict, where: dict) -> int:
        """Update the rows matching ``where``; returns how many were touched."""
        _ = database
        if not self._db or not values or not where:
            return 0
        set_parts = ", ".join(f"{_quote_ref(k)} = ?" for k in values)
        where_parts = " AND ".join(f"{_quote_ref(k)} = ?" for k in where)
        params = list(values.values()) + list(where.values())
        sql = f"UPDATE {_quote_ref(table)} SET {set_parts} WHERE {where_parts}"
        return self._affected_rows(self._run(sql, tuple(params)))

    async def delete_row(self, database: str, table: str, where: dict) -> int:
        """Delete the rows matching ``where``; returns how many were removed."""
        _ = database
        if not self._db or not where:
            return 0
        where_parts = " AND ".join(f"{_quote_ref(k)} = ?" for k in where)
        sql = f"DELETE FROM {_quote_ref(table)} WHERE {where_parts}"
        return self._affected_rows(self._run(sql, tuple(where.values())))

    # ---- internal helpers ----

    def _run(self, sql: str, params: tuple | None = None) -> Any:
        """Execute ``sql``, binding ``params`` to DuckDB's ``?`` placeholders.

        DuckDB binds a positional list, so the tuple the base connector hands
        over is passed on as-is.  Dropping it made every parameterised
        statement fail with "Values were not provided for the following
        prepared statement parameters".
        """
        if params:
            return self._db.execute(sql, list(params))
        return self._db.execute(sql)

    @staticmethod
    def _affected_rows(result: Any) -> int:
        """How many rows a write statement touched.

        DuckDB reports the count of a write statement as a single ``Count``
        row; a statement with no such result yields nothing.
        """
        try:
            rows = result.fetchall()
        except Exception:
            return 0
        if not rows or not rows[0]:
            return 0
        value = rows[0][0]
        return int(value) if isinstance(value, int) else 0
