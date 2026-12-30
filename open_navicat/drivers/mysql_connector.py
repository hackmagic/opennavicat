"""MySQL/MariaDB connector implementation using aiomysql."""

from __future__ import annotations

import time

try:
    import aiomysql
except ImportError:
    aiomysql = None  # type: ignore[assignment]

from open_navicat.drivers.base_connector import BaseConnector, parse_use_database
from open_navicat.errors import DriverNotFoundError, QueryExecutionError
from open_navicat.models import (
    ColumnInfo,
    ColumnMeta,
    ConnectionInfo,
    DatabaseInfo,
    ForeignKeyInfo,
    IndexInfo,
    QueryResult,
    TableInfo,
)
from open_navicat.sql.quoting import quote_identifier, quote_qualified

#: Sort directions MySQL accepts.  ``order_dir`` reaches the statement as
#: text, so it is validated against this list instead of being pasted in.
_ORDER_DIRECTIONS = ("ASC", "DESC")


class MySQLConnector(BaseConnector):
    """Async MySQL connector backed by aiomysql."""

    def __init__(self, info: ConnectionInfo) -> None:
        super().__init__()
        self._info = info
        self._pool: aiomysql.Pool | None = None
        self._current_database: str = info.database or ""

    # ---- connection lifecycle ----

    def _ssl_context(self):
        """The PyMySQL TLS context, or ``None`` when the profile has SSL off.

        ``ssl_mode`` controls verification explicitly.  ``verify-full`` uses
        the configured CA (or the system trust store), validates the
        certificate chain and hostname; ``verify-ca`` validates only the chain;
        ``require`` encrypts without certificate verification and is treated as
        a compatibility mode with a warning in the profile.
        """
        if not self._info.use_ssl:
            return None
        import ssl as ssl_module

        mode = self._info.effective_ssl_mode()
        context = ssl_module.create_default_context(cafile=self._info.ssl_ca or None)
        if mode == "require":
            context.check_hostname = False
            context.verify_mode = ssl_module.CERT_NONE
        elif mode == "verify-ca":
            context.check_hostname = False
            context.verify_mode = ssl_module.CERT_REQUIRED
        if self._info.ssl_cert:
            context.load_cert_chain(self._info.ssl_cert, self._info.ssl_key or None)
        return context

    async def connect(self) -> bool:
        if aiomysql is None:
            raise DriverNotFoundError(
                "MySQL driver (aiomysql) is not installed; " "reinstall OpenNavicat to restore it"
            )
        try:
            kwargs: dict = {
                "host": self._info.host,
                "port": self._info.port,
                "user": self._info.user,
                "password": self._info.password,
                "db": self._info.database if self._info.database else None,
                "charset": self._info.charset,
                "minsize": self._info.pool_min,
                "maxsize": self._info.pool_max,
                "connect_timeout": self._info.connect_timeout,
                "autocommit": True,
            }
            ssl_context = self._ssl_context()
            if ssl_context is not None:
                kwargs["ssl"] = ssl_context
            self._pool = await aiomysql.create_pool(**kwargs)
            self._current_database = self._info.database or ""
            return True
        except Exception as exc:
            self._last_error = exc
            return False

    async def disconnect(self) -> None:
        if self._pool:
            self._pool.close()
            await self._pool.wait_closed()
            self._pool = None

    async def is_connected(self) -> bool:
        return self._pool is not None and not self._pool._closed

    # ---- database context ----

    def current_database(self) -> str:
        return self._current_database

    async def _select_database_on_connection(self, conn: object, database: str) -> None:
        select_db = getattr(conn, "select_db", None)
        if callable(select_db):
            await select_db(database)
            return
        async with conn.cursor() as cur:  # type: ignore[attr-defined]
            await cur.execute(f"USE {quote_identifier(database, 'mysql')}")

    async def use_database(self, database: str) -> None:
        target = (database or "").strip()
        if not target or target == self._current_database:
            return
        pool = self._pool
        if pool is None:
            raise QueryExecutionError("MySQL connection is not open")
        try:
            async with pool.acquire() as conn:
                await self._select_database_on_connection(conn, target)
        except Exception as exc:
            self._last_error = exc
            raise QueryExecutionError(f"MySQL cannot switch to database '{target}': {exc}") from exc
        self._current_database = target

    async def ping(self) -> bool:
        if not self._pool:
            return False
        pool = self._pool
        try:
            async with pool.acquire() as conn:
                if self._current_database:
                    await self._select_database_on_connection(conn, self._current_database)
                async with conn.cursor() as cur:
                    await cur.execute("SELECT 1")
                    return True
        except Exception:
            return False

    # ---- metadata ----

    async def list_databases(self) -> list[DatabaseInfo]:
        sql = "SELECT SCHEMA_NAME, DEFAULT_CHARACTER_SET_NAME, DEFAULT_COLLATION_NAME FROM information_schema.SCHEMATA ORDER BY SCHEMA_NAME"
        rows = await self._fetch_all(sql)
        return [
            DatabaseInfo(
                name=r[0],
                charset=r[1] or "utf8mb4",
                collation=r[2] or "utf8mb4_general_ci",
            )
            for r in rows
        ]

    async def list_tables(self, database: str) -> list[str]:
        sql = "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE' ORDER BY TABLE_NAME"
        rows = await self._fetch_all(sql, (database,))
        return [str(r[0]) for r in rows]

    async def list_tables_with_info(self, database: str) -> list[dict]:
        """Return table list with metadata: name, auto_increment, update_time, data_length, engine."""
        sql = """
            SELECT TABLE_NAME, AUTO_INCREMENT, UPDATE_TIME,
                   DATA_LENGTH, ENGINE
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'BASE TABLE'
            ORDER BY TABLE_NAME
        """
        rows = await self._fetch_all(sql, (database,))
        return [
            {
                "name": str(r[0]),
                "auto_increment": r[1],
                "update_time": str(r[2]) if r[2] else "",
                "data_length": r[3] or 0,
                "engine": str(r[4]) if r[4] else "",
            }
            for r in rows
        ]

    async def list_views(self, database: str) -> list[str]:
        sql = "SELECT TABLE_NAME FROM information_schema.TABLES WHERE TABLE_SCHEMA = %s AND TABLE_TYPE = 'VIEW' ORDER BY TABLE_NAME"
        rows = await self._fetch_all(sql, (database,))
        return [str(r[0]) for r in rows]

    async def list_routines(self, database: str) -> list[tuple[str, str]]:
        sql = "SELECT ROUTINE_NAME, ROUTINE_TYPE FROM information_schema.ROUTINES WHERE ROUTINE_SCHEMA = %s ORDER BY ROUTINE_NAME"
        try:
            rows = await self._fetch_all(sql, (database,))
            return [(str(r[0]), str(r[1]) if len(r) > 1 else "PROCEDURE") for r in rows]
        except Exception:
            return []

    async def list_triggers(self, database: str) -> list[tuple[str, str]]:
        """Trigger name paired with the table it fires on."""
        sql = (
            "SELECT TRIGGER_NAME, EVENT_OBJECT_TABLE FROM information_schema.TRIGGERS "
            "WHERE TRIGGER_SCHEMA = %s ORDER BY TRIGGER_NAME"
        )
        try:
            rows = await self._fetch_all(sql, (database,))
            return [(str(r[0]), str(r[1])) for r in rows]
        except Exception:
            return []

    async def get_table_info(self, database: str, table: str) -> TableInfo:
        info = TableInfo(name=table, database=database)

        # Table-level info
        tbl_sql = """
            SELECT ENGINE, TABLE_COLLATION, TABLE_COMMENT, AUTO_INCREMENT,
                   TABLE_ROWS, CREATE_TIME, UPDATE_TIME
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
        """
        rows = await self._fetch_all(tbl_sql, (database, table))
        if rows:
            r = rows[0]
            info.engine = r[0] or "InnoDB"
            info.collation = r[1] or "utf8mb4_general_ci"
            info.comment = r[2] or ""
            info.auto_increment = r[3]
            info.row_count = r[4] or 0
            info.create_time = str(r[5] or "")
            info.update_time = str(r[6] or "")

        # Columns
        col_sql = """
            SELECT COLUMN_NAME, COLUMN_TYPE, IS_NULLABLE, COLUMN_DEFAULT,
                   EXTRA, COLUMN_COMMENT, CHARACTER_SET_NAME, COLLATION_NAME,
                   IF(COLUMN_KEY = 'PRI', TRUE, FALSE),
                   IF(COLUMN_KEY = 'UNI', TRUE, FALSE),
                   NUMERIC_PRECISION, NUMERIC_SCALE, CHARACTER_MAXIMUM_LENGTH
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
            ORDER BY ORDINAL_POSITION
        """
        col_rows = await self._fetch_all(col_sql, (database, table))
        for r in col_rows:
            info.columns.append(
                ColumnInfo(
                    name=r[0],
                    data_type=r[1],
                    nullable=(r[2] == "YES"),
                    default=r[3],
                    is_auto_increment="auto_increment" in (r[4] or ""),
                    comment=r[5] or "",
                    character_set=r[6] or "",
                    collation=r[7] or "",
                    is_primary_key=bool(r[8]),
                    is_unique=bool(r[9]),
                    numeric_precision=r[10],
                    numeric_scale=r[11],
                    char_max_length=r[12],
                )
            )

        # Indexes
        idx_sql = """
            SELECT INDEX_NAME, COLUMN_NAME, NON_UNIQUE, INDEX_TYPE,
                   IF(INDEX_NAME = 'PRIMARY', TRUE, FALSE)
            FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s
            ORDER BY INDEX_NAME, SEQ_IN_INDEX
        """
        idx_rows = await self._fetch_all(idx_sql, (database, table))
        idx_map: dict[str, IndexInfo] = {}
        for r in idx_rows:
            name = r[0]
            if name not in idx_map:
                idx_map[name] = IndexInfo(
                    name=name,
                    is_unique=not bool(r[2]),
                    is_primary=bool(r[4]),
                    index_type=r[3] or "BTREE",
                )
            idx_map[name].columns.append(r[1])
        info.indexes = list(idx_map.values())

        # Foreign keys
        fk_sql = """
            SELECT k.CONSTRAINT_NAME, k.COLUMN_NAME,
                   k.REFERENCED_TABLE_NAME, k.REFERENCED_COLUMN_NAME,
                   COALESCE(r.DELETE_RULE, 'RESTRICT'), COALESCE(r.UPDATE_RULE, 'RESTRICT')
            FROM information_schema.KEY_COLUMN_USAGE k
            LEFT JOIN information_schema.REFERENTIAL_CONSTRAINTS r
              ON k.CONSTRAINT_NAME = r.CONSTRAINT_NAME
              AND k.CONSTRAINT_SCHEMA = r.CONSTRAINT_SCHEMA
            WHERE k.TABLE_SCHEMA = %s AND k.TABLE_NAME = %s
              AND k.REFERENCED_TABLE_NAME IS NOT NULL
            ORDER BY k.CONSTRAINT_NAME, k.ORDINAL_POSITION
        """
        fk_rows = await self._fetch_all(fk_sql, (database, table))
        for r in fk_rows:
            info.foreign_keys.append(
                ForeignKeyInfo(
                    name=r[0],
                    column=r[1],
                    ref_table=r[2],
                    ref_column=r[3],
                    on_delete=r[4],
                    on_update=r[5],
                )
            )

        return info

    # ---- query execution ----

    async def execute(self, sql: str, params: tuple | None = None) -> QueryResult:
        result = QueryResult()
        start = time.perf_counter()
        try:
            pool = self._pool
            if pool is None:
                raise QueryExecutionError("MySQL connection is not open")
            async with pool.acquire() as conn:
                if self._current_database:
                    await self._select_database_on_connection(conn, self._current_database)
                async with conn.cursor() as cur:
                    await cur.execute(sql, params or ())

                    if cur.description:
                        # SELECT-like
                        result.columns = [
                            ColumnMeta(name=d[0], data_type=str(d[1])) for d in cur.description
                        ]
                        result.rows = await cur.fetchall()
                        result.row_count = len(result.rows)
                        result.affected_rows = cur.rowcount
                    else:
                        # INSERT/UPDATE/DELETE/DDL
                        result.affected_rows = cur.rowcount
                        if cur.lastrowid:
                            result.insert_id = cur.lastrowid

            used = parse_use_database(sql)
            if used:
                self._current_database = used
            result.execution_time_ms = (time.perf_counter() - start) * 1000
        except Exception as e:
            result.success = False
            result.error_message = str(e)
        return result

    async def execute_many(self, sql: str, params_list: list[tuple]) -> int:
        pool = self._pool
        if pool is None:
            raise QueryExecutionError("MySQL connection is not open")
        async with pool.acquire() as conn:
            if self._current_database:
                await self._select_database_on_connection(conn, self._current_database)
            async with conn.cursor() as cur:
                await cur.executemany(sql, params_list)
                return cur.rowcount

    async def fetch_page(
        self,
        database: str,
        table: str,
        offset: int,
        limit: int,
        order_by: str | None = None,
        order_dir: str = "ASC",
    ) -> QueryResult:
        # Identifiers come from the server's catalog, so a name that itself
        # contains a backtick would close the quoting early; ``quote_*``
        # doubles it instead.  ``order_dir`` is text, so it is whitelisted.
        quoted_table = quote_qualified(table, "mysql", database)
        direction = str(order_dir or "ASC").strip().upper()
        if direction not in _ORDER_DIRECTIONS:
            direction = "ASC"
        order = f"ORDER BY {quote_identifier(order_by, 'mysql')} {direction}" if order_by else ""
        sql = f"SELECT * FROM {quoted_table} {order} LIMIT %s OFFSET %s"
        return await self.execute(sql, (limit, offset))

    async def batch_insert(self, database: str, table: str, rows: list[dict]) -> int:
        if not rows:
            return 0
        columns = list(rows[0].keys())
        placeholders = ", ".join(["%s"] * len(columns))
        col_names = ", ".join(quote_identifier(c, "mysql") for c in columns)
        sql = (
            f"INSERT INTO {quote_qualified(table, 'mysql', database)} "
            f"({col_names}) VALUES ({placeholders})"
        )
        params = [tuple(r[c] for c in columns) for r in rows]
        return await self.execute_many(sql, params)

    async def update_row(
        self,
        database: str,
        table: str,
        values: dict,
        where: dict,
    ) -> int:
        set_clause = ", ".join(f"{quote_identifier(k, 'mysql')} = %s" for k in values)
        where_clause = " AND ".join(f"{quote_identifier(k, 'mysql')} = %s" for k in where)
        sql = (
            f"UPDATE {quote_qualified(table, 'mysql', database)} "
            f"SET {set_clause} WHERE {where_clause}"
        )
        params = tuple(list(values.values()) + list(where.values()))
        result = await self.execute(sql, params)
        return result.affected_rows

    async def delete_row(self, database: str, table: str, where: dict) -> int:
        where_clause = " AND ".join(f"{quote_identifier(k, 'mysql')} = %s" for k in where)
        sql = f"DELETE FROM {quote_qualified(table, 'mysql', database)} WHERE {where_clause}"
        result = await self.execute(sql, tuple(where.values()))
        return result.affected_rows

    # ---- private helpers ----

    async def _fetch_all(self, sql: str, params: tuple = ()) -> list[tuple]:
        if self._pool is None:
            raise QueryExecutionError("MySQL connection is not open")
        async with self._pool.acquire() as conn:
            async with conn.cursor() as cur:
                await cur.execute(sql, params)
                return await cur.fetchall()
