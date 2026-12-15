"""Data Synchronization Engine — row-level comparison between two tables.

Compares two tables (source vs target), detects row-level differences,
and generates INSERT / UPDATE / DELETE DML to sync target to source.
Supports both MySQL and PostgreSQL.

Two rules shape the implementation:

* **A failed query is never an empty table.**  ``execute()`` reports failures
  as ``success=False`` instead of raising, so every statement is checked and a
  failure becomes a :class:`QueryExecutionError`.  Treating it as "no rows"
  made a broken PostgreSQL comparison look like "both tables are in sync".
* **A comparison needs a real key.**  Rows are matched on the primary key.
  A table without one is refused: falling back to "the first column" merges
  distinct rows, under-reports the differences and writes the wrong data.

PostgreSQL specifics: placeholders are ``$1, $2, ...`` (asyncpg does not
understand ``%s``), parameters are always bound as tuples, and objects are
qualified by *schema* -- PostgreSQL has no cross-database references.
"""

from __future__ import annotations

import datetime
import decimal
import uuid
from dataclasses import dataclass, field
from typing import Any

from open_navicat.dal.connection_pool import _get_loop as _pool_loop
from open_navicat.dal.connection_pool import connection_pool
from open_navicat.drivers.registry import DRIVER_REGISTRY, normalize_engine
from open_navicat.errors import ConfigError, DatabaseConnectionError, QueryExecutionError
from open_navicat.models.table_schema import ColumnInfo
from open_navicat.sql.quoting import quote_identifier, quote_literal, quote_qualified

#: Canonical engine key of PostgreSQL, the one engine with its own placeholder
#: style and its own (schema-based) object naming.
_PG = "postgresql"


@dataclass
class RowDiff:
    """Difference for a single row."""

    action: str  # insert | update | delete
    pk_values: dict[str, object]
    set_values: dict[str, object] = field(default_factory=dict)
    old_values: dict[str, object] = field(default_factory=dict)


@dataclass
class DataCompareResult:
    """Result of comparing two tables."""

    source_rows: int = 0
    target_rows: int = 0
    inserts: list[RowDiff] = field(default_factory=list)
    updates: list[RowDiff] = field(default_factory=list)
    deletes: list[RowDiff] = field(default_factory=list)
    columns: list[ColumnInfo] = field(default_factory=list)
    pk_columns: list[str] = field(default_factory=list)
    source_table: str = ""
    target_table: str = ""
    #: Engine of the *target* connection -- the dialect the sync script has to
    #: be written in.
    engine: str = ""

    @property
    def total_diffs(self) -> int:
        return len(self.inserts) + len(self.updates) + len(self.deletes)


# ---- engine helpers -------------------------------------------------------


def _engine_of(connector: Any) -> str:
    """Canonical engine key of a connector, ``mysql`` when it cannot be told.

    ``ConnectionInfo.engine`` is free-form user input ("PostgreSQL", "pg"),
    so it goes through the driver registry.  An unknown key falls back to
    MySQL, which is what this engine assumed before engines were detected.
    """
    info = getattr(connector, "_info", None)
    raw = getattr(info, "engine", "") if info is not None else ""
    key = normalize_engine(str(raw or ""))
    return key if key in DRIVER_REGISTRY else "mysql"


def _bare_name(name: str) -> str:
    """Table name without its schema qualifier."""
    text = str(name or "")
    schema, separator, table = text.partition(".")
    if separator and schema and table:
        return table
    return text


def _bound_database(connector: Any) -> str:
    """Database a connector's pool is bound to."""
    info = getattr(connector, "_info", None)
    return str(getattr(info, "database", "") or "") if info is not None else ""


# ---- PostgreSQL incremental parameters ------------------------------------


def _as_int(value: str) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"incremental value {value!r} is not an integer") from exc


def _as_decimal(value: str) -> decimal.Decimal:
    try:
        return decimal.Decimal(str(value).strip())
    except (TypeError, ValueError, ArithmeticError) as exc:
        raise ConfigError(f"incremental value {value!r} is not a number") from exc


def _as_float(value: str) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"incremental value {value!r} is not a number") from exc


def _as_bool(value: str) -> bool:
    text = str(value).strip().lower()
    if text in ("1", "true", "t", "yes", "y", "on"):
        return True
    if text in ("0", "false", "f", "no", "n", "off"):
        return False
    raise ConfigError(f"incremental value {value!r} is not a boolean")


def _as_date(value: str) -> datetime.date:
    try:
        return datetime.date.fromisoformat(str(value).strip())
    except ValueError as exc:
        raise ConfigError(f"incremental value {value!r} is not a date") from exc


def _as_datetime(value: str) -> datetime.datetime:
    text = str(value).strip().replace("Z", "+00:00")
    try:
        return datetime.datetime.fromisoformat(text)
    except ValueError as exc:
        raise ConfigError(f"incremental value {value!r} is not a timestamp") from exc


def _as_uuid(value: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value).strip())
    except ValueError as exc:
        raise ConfigError(f"incremental value {value!r} is not a UUID") from exc


def _pg_incremental_param(data_type: str, value: str) -> tuple[str, Any]:
    """SQL cast and Python value for a bound PostgreSQL incremental parameter.

    asyncpg encodes the Python value into the type PostgreSQL inferred for
    the placeholder, so a textual ``last_sync_value`` has to be converted to
    the column's own type before it is bound -- ``'5'`` is not an int8, and
    comparing an integer column against text would sort "10" before "9".
    The cast pins the type explicitly so the comparison cannot silently
    degrade into a lexicographic one.
    """
    dtype = (data_type or "").strip().lower()
    if dtype in (
        "smallint",
        "integer",
        "bigint",
        "int2",
        "int4",
        "int8",
        "smallserial",
        "serial",
        "bigserial",
    ):
        return "::bigint", _as_int(value)
    if dtype in ("numeric", "decimal", "money"):
        return "::numeric", _as_decimal(value)
    if dtype in ("real", "double precision", "float4", "float8"):
        return "::double precision", _as_float(value)
    if dtype == "boolean":
        return "::boolean", _as_bool(value)
    if dtype == "date":
        return "::date", _as_date(value)
    if dtype in (
        "timestamp without time zone",
        "timestamp with time zone",
        "timestamp",
        "timestamptz",
    ):
        return "::timestamptz", _as_datetime(value)
    if dtype == "uuid":
        return "::uuid", _as_uuid(value)
    return "::text", str(value)


class DataSyncEngine:
    """Row-level data comparison and sync between two database tables.

    Both sides are still read in full: telling an insert from an update and
    a delete needs every primary key of both tables, so the peak memory grows
    with the size of the two tables -- a paged fetch is not implemented yet.
    What *is* optimised is the per-row work: the position of a primary-key
    column is looked up through a map instead of a linear scan per column and
    per row.
    """

    # ---- public API ----

    def compare_tables(
        self,
        source_conn_id: str,
        source_database: str,
        source_table: str,
        target_conn_id: str,
        target_database: str,
        target_table: str = "",
        incremental_column: str = "",
        last_sync_value: str = "",
    ) -> DataCompareResult:
        """Compare rows between source and target tables.

        If ``incremental_column`` is set, only rows whose value in that column
        is greater than ``last_sync_value`` are compared.  The same filter is
        applied to *both* sides: filtering only the source made every
        historical row of the target look like a row to delete.
        """
        target_table = target_table or source_table
        result = DataCompareResult(
            source_table=source_table,
            target_table=target_table,
        )

        src_conn = connection_pool.get(source_conn_id)
        tgt_conn = connection_pool.get(target_conn_id)
        if not src_conn or not tgt_conn:
            raise DatabaseConnectionError("Source or target connection not found")

        src_engine = _engine_of(src_conn)
        tgt_engine = _engine_of(tgt_conn)
        # The script is executed against the *target*, so it has to be written
        # in the target's dialect.
        result.engine = tgt_engine

        if src_engine == _PG and tgt_engine == _PG:
            self._assert_same_database(
                src_conn, tgt_conn, source_database, target_database, source_table, target_table
            )

        # PostgreSQL resolves the schema once per side: metadata, primary key
        # and rows must all describe the same table.
        src_schema = self._pg_schema(src_conn, src_engine, source_table)
        tgt_schema = self._pg_schema(tgt_conn, tgt_engine, target_table)

        # ---- column metadata (source) ----
        columns, col_names = self._read_columns(
            src_conn, src_engine, source_database, source_table, src_schema
        )
        result.columns = columns
        if not col_names:
            raise ConfigError(
                f"table '{source_table}' has no readable columns in database "
                f"'{source_database}': it may not exist, or the current user may lack privileges"
            )

        # ---- primary key (source) ----
        result.pk_columns = self._read_primary_key(
            src_conn, src_engine, source_database, source_table, src_schema
        )

        # ---- incremental window (identical filter on both sides) ----
        src_where, src_params = self._incremental_clause(
            src_engine, incremental_column, columns, source_table, last_sync_value
        )
        tgt_where, tgt_params = self._incremental_clause(
            tgt_engine, incremental_column, columns, target_table, last_sync_value
        )

        # ---- rows ----
        src_ref = self._table_ref(src_engine, source_database, source_table, src_schema)
        src_sql = f"SELECT {self._columns_csv(col_names, src_engine)} FROM {src_ref}{src_where}"
        src_rows = self._execute(
            src_conn, src_sql, src_params or None, what=f"reading rows of '{source_table}'"
        )

        tgt_ref = self._table_ref(tgt_engine, target_database, target_table, tgt_schema)
        tgt_sql = f"SELECT {self._columns_csv(col_names, tgt_engine)} FROM {tgt_ref}{tgt_where}"
        tgt_rows = self._execute(
            tgt_conn, tgt_sql, tgt_params or None, what=f"reading rows of '{target_table}'"
        )

        result.source_rows = len(src_rows.rows or [])
        result.target_rows = len(tgt_rows.rows or [])

        # Build lookup keyed by PK tuple.  The position of every primary-key
        # column is resolved *once* through a name -> index map: a linear
        # ``list.index`` scan per column and per row made the comparison
        # O(rows x columns) on a wide table.
        pk_positions = self._pk_positions(result.pk_columns, col_names, source_table)

        def pk_key(row: tuple) -> tuple:
            return tuple(row[pos] for pos in pk_positions)

        src_map: dict[tuple, tuple] = {}
        for row in src_rows.rows or []:
            src_map[pk_key(row)] = row

        tgt_map: dict[tuple, tuple] = {}
        for row in tgt_rows.rows or []:
            tgt_map[pk_key(row)] = row

        # Find inserts (in source, not in target)
        for pk, row in src_map.items():
            if pk not in tgt_map:
                result.inserts.append(
                    RowDiff(
                        action="insert",
                        pk_values=dict(zip(result.pk_columns, pk)),
                        set_values=dict(zip(col_names, row)),
                    )
                )

        # Find deletes (in target, not in source)
        for pk, row in tgt_map.items():
            if pk not in src_map:
                result.deletes.append(
                    RowDiff(
                        action="delete",
                        pk_values=dict(zip(result.pk_columns, pk)),
                    )
                )

        # Find updates (in both, different values)
        for pk, src_row in src_map.items():
            tgt_row = tgt_map.get(pk)
            if tgt_row is None:
                continue
            diff_values = {}
            old_values = {}
            for i, col in enumerate(col_names):
                sv = src_row[i]
                tv = tgt_row[i]
                if sv != tv:
                    diff_values[col] = sv
                    old_values[col] = tv
            if diff_values:
                result.updates.append(
                    RowDiff(
                        action="update",
                        pk_values=dict(zip(result.pk_columns, pk)),
                        set_values=diff_values,
                        old_values=old_values,
                    )
                )

        return result

    def generate_sync_script(self, result: DataCompareResult, engine: str = "") -> str:
        """Generate DML script to sync target to source.

        Args:
            engine: Target engine ("mysql", "postgresql", ...).  Defaults to the
                engine recorded on ``result``, and to MySQL when that is unknown.
        """
        if not result.columns:
            return ""
        engine = normalize_engine(engine or result.engine or "mysql")
        stmts: list[str] = []
        db_table = quote_qualified(result.target_table, engine)

        def quote(value: Any) -> str:
            """Render a value as a SQL literal.

            ``quote_literal`` escapes per engine: a quote is doubled
            everywhere, and MySQL doubles backslashes as well because they are
            escape characters there.  Without that, a value containing a
            backslash closed the literal early -- and could turn the rest of
            the value into SQL.
            """
            return quote_literal(value, engine)

        # INSERT
        for diff in result.inserts:
            cols = ", ".join(quote_identifier(k, engine) for k in diff.set_values)
            vals = ", ".join(quote(v) for v in diff.set_values.values())
            stmts.append(f"INSERT INTO {db_table} ({cols}) VALUES ({vals});")

        # UPDATE
        for diff in result.updates:
            sets = ", ".join(
                f"{quote_identifier(k, engine)} = {quote(v)}" for k, v in diff.set_values.items()
            )
            where = " AND ".join(
                f"{quote_identifier(k, engine)} = {quote(v)}"
                if v is not None
                else f"{quote_identifier(k, engine)} IS NULL"
                for k, v in diff.pk_values.items()
            )
            stmts.append(f"UPDATE {db_table} SET {sets} WHERE {where};")

        # DELETE
        for diff in result.deletes:
            where = " AND ".join(
                f"{quote_identifier(k, engine)} = {quote(v)}"
                if v is not None
                else f"{quote_identifier(k, engine)} IS NULL"
                for k, v in diff.pk_values.items()
            )
            stmts.append(f"DELETE FROM {db_table} WHERE {where};")

        return "\n".join(stmts)

    # ---- internals ----

    @staticmethod
    def _pk_positions(pk_columns: list[str], col_names: list[str], table: str) -> list[int]:
        """Position of every primary-key column inside a row tuple.

        Resolved through a name -> index map built once per comparison, so
        the lookup costs O(1) per key instead of a linear scan per column and
        per row.
        """
        index_by_name = {name: position for position, name in enumerate(col_names)}
        positions: list[int] = []
        for pk in pk_columns:
            if pk not in index_by_name:
                raise ConfigError(
                    f"primary key column '{pk}' of table '{table}' is not among the "
                    f"compared columns ({', '.join(col_names)})"
                )
            positions.append(index_by_name[pk])
        return positions

    def _execute(self, connector: Any, sql: str, params: tuple | None, *, what: str) -> Any:
        """Run one statement, turning a failed query into a raised error.

        ``execute()`` reports failures as ``success=False`` with an
        ``error_message`` instead of raising.  Swallowing that turned a broken
        statement into "the table is empty", which is how a PostgreSQL
        comparison reported "both tables are in sync" while comparing
        nothing at all.
        """
        result = _pool_loop().run_until_complete(connector.execute(sql, params))
        if not getattr(result, "success", True):
            message = str(getattr(result, "error_message", "") or "unknown database error")
            raise QueryExecutionError(f"{what} failed: {message}")
        return result

    def _assert_same_database(
        self,
        src_conn: Any,
        tgt_conn: Any,
        source_database: str,
        target_database: str,
        source_table: str,
        target_table: str,
    ) -> None:
        """Refuse a PostgreSQL comparison that spans two databases.

        PostgreSQL cannot reference another database -- ``"db"."table"`` is
        rejected outright -- so both tables have to live in the same one.
        Objects are qualified by schema instead.
        """
        checks = (
            (str(source_database or ""), str(target_database or "")),
            (_bound_database(src_conn), _bound_database(tgt_conn)),
        )
        for left, right in checks:
            if left and right and left != right:
                raise ConfigError(
                    f"PostgreSQL cannot compare tables across databases: "
                    f"'{source_table}' (database '{left}') and '{target_table}' "
                    f"(database '{right}') are in different databases. Compare them inside "
                    f"one database using schema-qualified names "
                    f"(e.g. 'public.{source_table}'), or copy the data with a dump/restore."
                )

    def _read_columns(
        self, connector: Any, engine: str, database: str, table: str, pg_schema: str
    ) -> tuple[list[ColumnInfo], list[str]]:
        """Column metadata of a table, as ``(columns, names)``."""
        if engine == _PG:
            sql = (
                "SELECT c.column_name, c.data_type, c.is_nullable, "
                "c.character_maximum_length, c.numeric_precision, c.numeric_scale, "
                "c.column_default, '', "
                "col_description(format('%I.%I', c.table_schema, c.table_name)::regclass, "
                "c.ordinal_position) "
                "FROM information_schema.columns c "
                "WHERE c.table_schema = $1 AND c.table_name = $2 "
                "ORDER BY c.ordinal_position"
            )
            params: tuple = (pg_schema, _bare_name(table))
        else:
            sql = (
                "SELECT COLUMN_NAME, DATA_TYPE, IS_NULLABLE, "
                "CHARACTER_MAXIMUM_LENGTH, NUMERIC_PRECISION, NUMERIC_SCALE, "
                "COLUMN_DEFAULT, EXTRA, COLUMN_COMMENT "
                "FROM information_schema.COLUMNS "
                "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
                "ORDER BY ORDINAL_POSITION"
            )
            params = (database, table)

        rows = (
            self._execute(connector, sql, params, what=f"reading the columns of '{table}'").rows
            or []
        )

        columns: list[ColumnInfo] = []
        for r in rows:
            columns.append(
                ColumnInfo(
                    name=r[0],
                    data_type=r[1],
                    nullable=(r[2] == "YES"),
                    char_max_length=r[3],
                    numeric_precision=r[4],
                    numeric_scale=r[5],
                    default=r[6],
                    comment=r[8] or "",
                    is_auto_increment=(engine != _PG and "auto_increment" in (r[7] or "")),
                )
            )
        return columns, [c.name for c in columns]

    def _read_primary_key(
        self, connector: Any, engine: str, database: str, table: str, pg_schema: str
    ) -> list[str]:
        """Primary key columns of a table.

        A table without a primary key is refused: matching rows on "the first
        column" merges rows that share that value, so the comparison reports
        fewer differences than really exist and the generated UPDATE/DELETE
        statements hit the wrong rows.
        """
        if engine == _PG:
            sql = (
                "SELECT kcu.column_name "
                "FROM information_schema.table_constraints tc "
                "JOIN information_schema.key_column_usage kcu "
                "ON tc.constraint_catalog = kcu.constraint_catalog "
                "AND tc.constraint_schema = kcu.constraint_schema "
                "AND tc.constraint_name = kcu.constraint_name "
                "WHERE tc.constraint_type = 'PRIMARY KEY' "
                "AND tc.table_schema = $1 AND tc.table_name = $2 "
                "ORDER BY kcu.ordinal_position"
            )
            params: tuple = (pg_schema, _bare_name(table))
        else:
            sql = (
                "SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE "
                "WHERE TABLE_SCHEMA=%s AND TABLE_NAME=%s "
                "AND CONSTRAINT_NAME='PRIMARY' ORDER BY ORDINAL_POSITION"
            )
            params = (database, table)

        rows = (
            self._execute(connector, sql, params, what=f"reading the primary key of '{table}'").rows
            or []
        )
        pk_cols = [str(r[0]) for r in rows]
        if not pk_cols:
            raise ConfigError(
                f"table '{table}' has no primary key: a row-level comparison needs a unique "
                f"key to match rows on. Add a primary key (or a unique index) before comparing."
            )
        return pk_cols

    def _pg_schema(self, connector: Any, engine: str, table: str) -> str:
        """Schema a PostgreSQL table lives in; empty for every other engine.

        ``to_regclass`` asks the server where a name resolves to, which honours
        ``search_path`` -- the same way an unqualified reference in a later
        statement does -- so metadata and rows always describe the same table.
        """
        if engine != _PG:
            return ""
        sql = (
            "SELECT n.nspname FROM pg_catalog.pg_class c "
            "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
            "WHERE c.oid = pg_catalog.to_regclass($1)"
        )
        rows = (
            self._execute(
                connector,
                sql,
                (quote_qualified(table, _PG),),
                what=f"resolving table '{table}'",
            ).rows
            or []
        )
        if not rows:
            raise ConfigError(
                f"table '{table}' does not exist in the connected PostgreSQL database "
                f"(or the current user cannot see it)"
            )
        return str(rows[0][0])

    def _table_ref(self, engine: str, database: str, table: str, pg_schema: str) -> str:
        """Quoted, engine-correct reference to a table.

        MySQL keeps ``db`.`table``; PostgreSQL qualifies by schema
        (``"schema"."table"``) because a database prefix is not valid there.
        """
        if engine == _PG:
            return quote_qualified(f"{pg_schema}.{_bare_name(table)}", engine)
        return quote_qualified(table, engine, database)

    @staticmethod
    def _columns_csv(col_names: list[str], engine: str) -> str:
        """Comma separated, quoted column list."""
        return ", ".join(quote_identifier(c, engine) for c in col_names)

    def _incremental_clause(
        self,
        engine: str,
        column: str,
        columns: list[ColumnInfo],
        table: str,
        value: str,
    ) -> tuple[str, tuple]:
        """``WHERE`` clause and parameters restricting a table to the window.

        The value is bound, never spliced into the statement.
        """
        if not column:
            return "", ()

        data_type = ""
        for col in columns:
            if col.name == column:
                data_type = col.data_type
                break
        else:
            raise ConfigError(f"incremental column '{column}' does not exist in table '{table}'")

        ident = quote_identifier(column, engine)
        if engine == _PG:
            cast, bound = _pg_incremental_param(data_type, value)
            return f" WHERE {ident} > $1{cast}", (bound,)
        return f" WHERE {ident} > %s", (str(value),)


data_sync_engine = DataSyncEngine()
