"""Unit tests for DataSyncEngine."""

from __future__ import annotations

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from open_navicat.errors import ConfigError, QueryExecutionError
from open_navicat.models.table_schema import ColumnInfo
from open_navicat.services.data_sync_engine import DataCompareResult, DataSyncEngine, RowDiff


def _mock_connector(rows, columns_meta, pk_cols=None):
    """Create a mock connector whose `execute` returns synchronously (tests wrap in _pool_loop)."""
    conn = MagicMock()
    col_result = MagicMock()
    col_result.rows = columns_meta
    col_result.success = True
    pk_result = MagicMock()
    pk_result.rows = pk_cols or [["id"]]
    pk_result.success = True
    data_result = MagicMock()
    data_result.rows = rows
    data_result.success = True
    data_result.is_select = True

    def execute_side_effect(sql, params=None):
        if "information_schema.COLUMNS" in sql:
            return col_result
        if "KEY_COLUMN_USAGE" in sql:
            return pk_result
        return data_result

    conn.execute = MagicMock(side_effect=execute_side_effect)
    return conn


class _FakeResult:
    """Minimal stand-in for ``QueryResult``."""

    def __init__(self, rows=None, success=True, error_message=""):
        self.rows = rows
        self.success = success
        self.error_message = error_message
        self.is_select = True


class _FakeConnector:
    """Connector double: records every statement, answers by SQL marker.

    ``execute`` is synchronous on purpose -- the engine drives the connector
    through ``_pool_loop().run_until_complete(...)``, which the tests replace
    with a pass-through.
    """

    def __init__(self, engine="mysql", database="db", handlers=None):
        self._info = SimpleNamespace(engine=engine, database=database)
        self.calls: list[tuple[str, tuple | None]] = []
        self._handlers = list(handlers or [])

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        for marker, result in self._handlers:
            if marker in sql:
                return result() if callable(result) else result
        return _FakeResult(rows=[])


@contextmanager
def _engine_env(src, tgt):
    """Patch the connection pool and the event loop the engine uses."""
    pool = MagicMock()
    pool.get = MagicMock(side_effect=[src, tgt])
    loop = MagicMock()
    loop.return_value.run_until_complete = MagicMock(side_effect=lambda c: c)
    with patch("open_navicat.services.data_sync_engine.connection_pool", pool):
        with patch("open_navicat.services.data_sync_engine._pool_loop", loop):
            yield


_MYSQL_COLUMNS = [
    ["id", "INT", "NO", None, None, None, None, "", ""],
    ["updated_at", "BIGINT", "YES", None, 19, 0, None, "", ""],
]

_PG_COLUMNS = [
    ["id", "integer", "NO", None, 32, 0, None, "", ""],
    ["updated_at", "bigint", "YES", None, 64, 0, None, "", ""],
]


def _mysql_handlers(rows, pk_cols=(("id",),), columns=None):
    return [
        ("information_schema.COLUMNS", _FakeResult(rows=columns or _MYSQL_COLUMNS)),
        ("information_schema.KEY_COLUMN_USAGE", _FakeResult(rows=[list(r) for r in pk_cols])),
        ("SELECT", _FakeResult(rows=rows)),
    ]


def _pg_handlers(rows, pk_cols=(("id",),), columns=None, schema="public"):
    return [
        ("to_regclass", _FakeResult(rows=[[schema]])),
        ("information_schema.columns", _FakeResult(rows=columns or _PG_COLUMNS)),
        ("information_schema.table_constraints", _FakeResult(rows=[list(r) for r in pk_cols])),
        ("SELECT", _FakeResult(rows=rows)),
    ]


def _last_select(calls) -> str:
    """SQL of the row-fetch statement (the last one the engine runs)."""
    selects = [sql for sql, _ in calls if sql.startswith("SELECT")]
    assert selects, "no SELECT was executed"
    return selects[-1]


def _params_for(calls, sql) -> tuple | None:
    for text, params in calls:
        if text == sql:
            return params
    raise AssertionError(f"statement not found: {sql}")


class TestDataSyncEngine:
    def test_identical_tables(self):
        engine = DataSyncEngine()
        cols = [
            ["id", "INT", "NO", None, None, None, None, "", ""],
        ]
        rows = [(1,), (2,), (3,)]
        with patch("open_navicat.services.data_sync_engine.connection_pool") as pool:
            pool.get = MagicMock(
                side_effect=[
                    _mock_connector(rows, cols),
                    _mock_connector(rows, cols),
                ]
            )
            with patch("open_navicat.services.data_sync_engine._pool_loop") as loop:
                loop.return_value.run_until_complete = MagicMock(side_effect=lambda c: c)
                result = engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert result.source_rows == 3
        assert result.target_rows == 3
        assert result.total_diffs == 0

    def test_inserts_detected(self):
        engine = DataSyncEngine()
        cols = [
            ["id", "INT", "NO", None, None, None, None, "", ""],
            ["name", "VARCHAR", "YES", 255, None, None, None, "", ""],
        ]
        src_rows = [(1, "a"), (2, "b"), (3, "c")]
        tgt_rows = [(1, "a")]
        with patch("open_navicat.services.data_sync_engine.connection_pool") as pool:
            pool.get = MagicMock(
                side_effect=[
                    _mock_connector(src_rows, cols),
                    _mock_connector(tgt_rows, cols),
                ]
            )
            with patch("open_navicat.services.data_sync_engine._pool_loop") as loop:
                loop.return_value.run_until_complete = MagicMock(side_effect=lambda c: c)
                result = engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert len(result.inserts) == 2
        assert len(result.deletes) == 0
        assert len(result.updates) == 0
        assert result.inserts[0].pk_values["id"] == 2
        assert result.inserts[1].pk_values["id"] == 3

    def test_updates_detected(self):
        engine = DataSyncEngine()
        cols = [
            ["id", "INT", "NO", None, None, None, None, "", ""],
            ["name", "VARCHAR", "YES", 255, None, None, None, "", ""],
        ]
        src_rows = [(1, "new_name"), (2, "b")]
        tgt_rows = [(1, "old_name"), (2, "b")]
        with patch("open_navicat.services.data_sync_engine.connection_pool") as pool:
            pool.get = MagicMock(
                side_effect=[
                    _mock_connector(src_rows, cols),
                    _mock_connector(tgt_rows, cols),
                ]
            )
            with patch("open_navicat.services.data_sync_engine._pool_loop") as loop:
                loop.return_value.run_until_complete = MagicMock(side_effect=lambda c: c)
                result = engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert len(result.updates) == 1
        assert result.updates[0].set_values["name"] == "new_name"
        assert result.updates[0].old_values["name"] == "old_name"

    def test_deletes_detected(self):
        engine = DataSyncEngine()
        cols = [["id", "INT", "NO", None, None, None, None, "", ""]]
        src_rows = [(1,)]
        tgt_rows = [(1,), (2,), (3,)]
        with patch("open_navicat.services.data_sync_engine.connection_pool") as pool:
            pool.get = MagicMock(
                side_effect=[
                    _mock_connector(src_rows, cols),
                    _mock_connector(tgt_rows, cols),
                ]
            )
            with patch("open_navicat.services.data_sync_engine._pool_loop") as loop:
                loop.return_value.run_until_complete = MagicMock(side_effect=lambda c: c)
                result = engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert len(result.deletes) == 2

    def test_generate_sync_script(self):
        result = DataCompareResult(
            columns=[
                ColumnInfo(name="id", data_type="INT"),
                ColumnInfo(name="name", data_type="VARCHAR"),
            ],
            pk_columns=["id"],
            inserts=[
                RowDiff(action="insert", pk_values={"id": 3}, set_values={"id": 3, "name": "c"})
            ],
            updates=[
                RowDiff(
                    action="update",
                    pk_values={"id": 1},
                    set_values={"name": "new"},
                    old_values={"name": "old"},
                )
            ],
            deletes=[RowDiff(action="delete", pk_values={"id": 2})],
            target_table="t",
        )
        engine = DataSyncEngine()
        script = engine.generate_sync_script(result)
        assert "INSERT INTO" in script
        assert "UPDATE" in script
        assert "DELETE FROM" in script
        assert "'c'" in script
        assert "'new'" in script


class TestPostgresqlStatements:
    """Defect 1: the PostgreSQL branch never worked and reported "in sync"."""

    def test_postgresql_uses_numbered_placeholders_and_tuple_params(self):
        engine = DataSyncEngine()
        src = _FakeConnector("postgresql", handlers=_pg_handlers([(1, 10)]))
        tgt = _FakeConnector("postgresql", handlers=_pg_handlers([(1, 10)]))
        with _engine_env(src, tgt):
            result = engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert result.total_diffs == 0

        for sql, params in src.calls + tgt.calls:
            assert "%s" not in sql, f"asyncpg does not understand %s: {sql}"
            if params is not None:
                assert isinstance(params, tuple), f"parameters must be a tuple: {params}"

        # The schema lookup binds the quoted table reference.
        schema_sql, schema_params = src.calls[0]
        assert "to_regclass($1)" in schema_sql
        assert schema_params == ('"t"',)

        # The column metadata binds schema and table separately.
        columns_sql, columns_params = src.calls[1]
        assert "c.table_schema = $1 AND c.table_name = $2" in columns_sql
        assert columns_params == ("public", "t")

        # The primary key lookup uses the same numbered placeholders.
        pk_sql, pk_params = src.calls[2]
        assert "tc.table_schema = $1 AND tc.table_name = $2" in pk_sql
        assert pk_params == ("public", "t")

    def test_postgresql_table_reference_is_schema_qualified(self):
        engine = DataSyncEngine()
        src = _FakeConnector("postgresql", handlers=_pg_handlers([(1, 10)]))
        tgt = _FakeConnector("postgresql", handlers=_pg_handlers([(1, 10)]))
        with _engine_env(src, tgt):
            engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert 'FROM "public"."t"' in _last_select(src.calls)
        assert 'FROM "public"."t"' in _last_select(tgt.calls)
        assert '"db"' not in _last_select(src.calls)

    def test_postgresql_uses_the_declared_schema(self):
        engine = DataSyncEngine()
        src = _FakeConnector("postgresql", handlers=_pg_handlers([(1, 10)], schema="reporting"))
        tgt = _FakeConnector("postgresql", handlers=_pg_handlers([(1, 10)], schema="reporting"))
        with _engine_env(src, tgt):
            engine.compare_tables("src", "db", "reporting.orders", "tgt", "db", "reporting.orders")
        assert 'FROM "reporting"."orders"' in _last_select(src.calls)

    def test_mysql_keeps_database_qualified_references(self):
        engine = DataSyncEngine()
        src = _FakeConnector("mysql", handlers=_mysql_handlers([(1, 10)]))
        tgt = _FakeConnector("mysql", handlers=_mysql_handlers([(1, 10)]))
        with _engine_env(src, tgt):
            engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert "FROM `db`.`t`" in _last_select(src.calls)
        assert "FROM `db`.`t`" in _last_select(tgt.calls)

    def test_failed_query_raises_instead_of_reporting_an_empty_table(self):
        engine = DataSyncEngine()
        failing = _FakeResult(rows=None, success=False, error_message="permission denied")
        src = _FakeConnector(
            "postgresql",
            handlers=[
                ("to_regclass", _FakeResult(rows=[["public"]])),
                ("information_schema.columns", failing),
            ],
        )
        tgt = _FakeConnector("postgresql", handlers=_pg_handlers([]))
        with _engine_env(src, tgt):
            with pytest.raises(QueryExecutionError) as excinfo:
                engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert "permission denied" in str(excinfo.value)

    def test_failed_row_query_raises(self):
        engine = DataSyncEngine()
        src = _FakeConnector(
            "mysql",
            handlers=[
                ("information_schema.COLUMNS", _FakeResult(rows=_MYSQL_COLUMNS)),
                ("information_schema.KEY_COLUMN_USAGE", _FakeResult(rows=[["id"]])),
                ("SELECT", _FakeResult(rows=None, success=False, error_message="table is gone")),
            ],
        )
        tgt = _FakeConnector("mysql", handlers=_mysql_handlers([]))
        with _engine_env(src, tgt):
            with pytest.raises(QueryExecutionError) as excinfo:
                engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert "table is gone" in str(excinfo.value)

    def test_postgresql_cross_database_comparison_is_refused(self):
        engine = DataSyncEngine()
        src = _FakeConnector("postgresql", database="db_a", handlers=_pg_handlers([]))
        tgt = _FakeConnector("postgresql", database="db_b", handlers=_pg_handlers([]))
        with _engine_env(src, tgt):
            with pytest.raises(ConfigError) as excinfo:
                engine.compare_tables("src", "db_a", "t", "tgt", "db_b", "t")
        assert "across databases" in str(excinfo.value)

    def test_missing_postgresql_table_is_reported(self):
        engine = DataSyncEngine()
        src = _FakeConnector("postgresql", handlers=[("to_regclass", _FakeResult(rows=[]))])
        tgt = _FakeConnector("postgresql", handlers=_pg_handlers([]))
        with _engine_env(src, tgt):
            with pytest.raises(ConfigError) as excinfo:
                engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert "does not exist" in str(excinfo.value)


class TestPrimaryKeyRequirement:
    """Defect 2: a table without a primary key was matched on its first column."""

    def test_table_without_primary_key_is_refused(self):
        engine = DataSyncEngine()
        src = _FakeConnector("mysql", handlers=_mysql_handlers([(1,)], pk_cols=()))
        tgt = _FakeConnector("mysql", handlers=_mysql_handlers([(1,)], pk_cols=()))
        with _engine_env(src, tgt):
            with pytest.raises(ConfigError) as excinfo:
                engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        message = str(excinfo.value)
        assert "primary key" in message
        assert "'t'" in message

    def test_postgresql_table_without_primary_key_is_refused(self):
        engine = DataSyncEngine()
        src = _FakeConnector("postgresql", handlers=_pg_handlers([(1,)], pk_cols=()))
        tgt = _FakeConnector("postgresql", handlers=_pg_handlers([(1,)], pk_cols=()))
        with _engine_env(src, tgt):
            with pytest.raises(ConfigError) as excinfo:
                engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert "primary key" in str(excinfo.value)


class TestIncrementalWindow:
    """Defect 3: only the source was filtered, so history looked like deletes."""

    def test_incremental_window_filters_source_and_target(self):
        engine = DataSyncEngine()
        src = _FakeConnector("mysql", handlers=_mysql_handlers([(2, 20)]))
        tgt = _FakeConnector("mysql", handlers=_mysql_handlers([(2, 20)]))
        with _engine_env(src, tgt):
            engine.compare_tables(
                "src",
                "db",
                "t",
                "tgt",
                "db",
                "t",
                incremental_column="updated_at",
                last_sync_value="2024-01-01",
            )
        src_select = _last_select(src.calls)
        tgt_select = _last_select(tgt.calls)
        assert "updated_at" in src_select
        assert "updated_at" in tgt_select
        # The value is bound, never spliced into the statement.
        assert "2024-01-01" not in src_select
        assert "2024-01-01" not in tgt_select
        assert _params_for(src.calls, src_select) == ("2024-01-01",)
        assert _params_for(tgt.calls, tgt_select) == ("2024-01-01",)

    def test_postgresql_incremental_value_is_bound_with_a_typed_cast(self):
        engine = DataSyncEngine()
        src = _FakeConnector("postgresql", handlers=_pg_handlers([(1, 42)]))
        tgt = _FakeConnector("postgresql", handlers=_pg_handlers([(1, 42)]))
        with _engine_env(src, tgt):
            engine.compare_tables(
                "src",
                "db",
                "t",
                "tgt",
                "db",
                "t",
                incremental_column="updated_at",
                last_sync_value="42",
            )
        src_select = _last_select(src.calls)
        assert "$1::bigint" in src_select
        assert "42" not in src_select
        # asyncpg encodes the value into the inferred type: an int8 needs an int.
        assert _params_for(src.calls, src_select) == (42,)
        assert "$1::bigint" in _last_select(tgt.calls)

    def test_unknown_incremental_column_is_refused(self):
        engine = DataSyncEngine()
        src = _FakeConnector("mysql", handlers=_mysql_handlers([(1,)]))
        tgt = _FakeConnector("mysql", handlers=_mysql_handlers([(1,)]))
        with _engine_env(src, tgt):
            with pytest.raises(ConfigError) as excinfo:
                engine.compare_tables(
                    "src",
                    "db",
                    "t",
                    "tgt",
                    "db",
                    "t",
                    incremental_column="nope",
                    last_sync_value="1",
                )
        assert "nope" in str(excinfo.value)

    def test_invalid_incremental_value_is_refused(self):
        engine = DataSyncEngine()
        src = _FakeConnector("postgresql", handlers=_pg_handlers([(1, 42)]))
        tgt = _FakeConnector("postgresql", handlers=_pg_handlers([(1, 42)]))
        with _engine_env(src, tgt):
            with pytest.raises(ConfigError) as excinfo:
                engine.compare_tables(
                    "src",
                    "db",
                    "t",
                    "tgt",
                    "db",
                    "t",
                    incremental_column="updated_at",
                    last_sync_value="not-a-number",
                )
        assert "not-a-number" in str(excinfo.value)


class _NoIndexScan(list):
    """A column list that refuses a linear ``.index`` scan.

    The engine has to resolve the position of a primary-key column through a
    name -> index map; a ``list.index`` per column and per row made the
    comparison O(rows x columns) on a wide table.
    """

    def index(self, *args, **kwargs):  # noqa: D102 - deliberate trap
        raise AssertionError("the column list was scanned linearly")


class TestColumnLookup:
    """Defect 5: the primary-key position was looked up per row and column."""

    def test_pk_positions_maps_names_to_positions(self):
        assert DataSyncEngine._pk_positions(["id"], ["id", "name"], "t") == [0]
        assert DataSyncEngine._pk_positions(["name"], ["id", "name"], "t") == [1]
        assert DataSyncEngine._pk_positions(["id", "name"], ["id", "name"], "t") == [0, 1]

    def test_unknown_pk_column_is_reported(self):
        with pytest.raises(ConfigError) as excinfo:
            DataSyncEngine._pk_positions(["nope"], ["id"], "t")
        assert "nope" in str(excinfo.value)

    def test_comparison_does_not_scan_the_column_list(self):
        engine = DataSyncEngine()
        columns = [
            ColumnInfo(name="id", data_type="INT"),
            ColumnInfo(name="name", data_type="VARCHAR"),
        ]
        names = _NoIndexScan(["id", "name"])
        src = _FakeConnector("mysql", handlers=_mysql_handlers([(1, "a")]))
        tgt = _FakeConnector("mysql", handlers=_mysql_handlers([(1, "a")]))
        with patch.object(DataSyncEngine, "_read_columns", return_value=(columns, names)):
            with _engine_env(src, tgt):
                result = engine.compare_tables("src", "db", "t", "tgt", "db", "t")
        assert result.total_diffs == 0


class TestSyncScriptQuoting:
    """Defect 4: string literals were not escaped for the target engine."""

    def _result(self, **kwargs) -> DataCompareResult:
        return DataCompareResult(
            columns=[
                ColumnInfo(name="id", data_type="INT"),
                ColumnInfo(name="note", data_type="VARCHAR"),
            ],
            pk_columns=["id"],
            inserts=[
                RowDiff(
                    action="insert", pk_values={"id": 1}, set_values={"id": 1, "note": "a\\b'c"}
                )
            ],
            target_table="t",
            **kwargs,
        )

    def test_mysql_escapes_backslashes(self):
        script = DataSyncEngine().generate_sync_script(self._result())
        assert "'a\\\\b''c'" in script

    def test_postgresql_keeps_backslashes_but_doubles_quotes(self):
        script = DataSyncEngine().generate_sync_script(self._result(engine="postgresql"))
        assert "'a\\b''c'" in script
        assert "`" not in script
        assert '"t"' in script

    def test_script_follows_the_engine_recorded_on_the_result(self):
        result = self._result(engine="postgresql")
        result.target_table = "public.t"
        script = DataSyncEngine().generate_sync_script(result)
        assert '"public"."t"' in script
        assert "INSERT INTO" in script

    def test_explicit_engine_argument_wins(self):
        script = DataSyncEngine().generate_sync_script(self._result(), "postgresql")
        assert '"t"' in script
