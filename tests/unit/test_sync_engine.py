from __future__ import annotations

from unittest.mock import patch

from open_navicat.models.table_schema import ColumnInfo, ForeignKeyInfo, IndexInfo, TableInfo
from open_navicat.services.sync_engine import ColumnDiff, SyncEngine


class TestColumnChanged:
    def setup_method(self) -> None:
        self._engine = SyncEngine()

    def test_type_changed(self) -> None:
        a = ColumnInfo(name="c", data_type="INT")
        b = ColumnInfo(name="c", data_type="VARCHAR")
        assert self._engine._column_changed(a, b) is True

    def test_nullable_changed(self) -> None:
        a = ColumnInfo(name="c", data_type="INT", nullable=False)
        b = ColumnInfo(name="c", data_type="INT", nullable=True)
        assert self._engine._column_changed(a, b) is True

    def test_primary_key_changed(self) -> None:
        a = ColumnInfo(name="c", data_type="INT", is_primary_key=True)
        b = ColumnInfo(name="c", data_type="INT", is_primary_key=False)
        assert self._engine._column_changed(a, b) is True

    def test_auto_increment_changed(self) -> None:
        a = ColumnInfo(name="c", data_type="INT", is_auto_increment=True)
        b = ColumnInfo(name="c", data_type="INT", is_auto_increment=False)
        assert self._engine._column_changed(a, b) is True

    def test_unchanged(self) -> None:
        a = ColumnInfo(name="c", data_type="INT", nullable=False, is_primary_key=True)
        b = ColumnInfo(name="c", data_type="INT", nullable=False, is_primary_key=True)
        assert self._engine._column_changed(a, b) is False

    def test_char_length_changed(self) -> None:
        a = ColumnInfo(name="c", data_type="VARCHAR", char_max_length=255)
        b = ColumnInfo(name="c", data_type="VARCHAR", char_max_length=100)
        assert self._engine._column_changed(a, b) is True

    def test_precision_changed(self) -> None:
        a = ColumnInfo(name="c", data_type="DECIMAL", numeric_precision=10, numeric_scale=2)
        b = ColumnInfo(name="c", data_type="DECIMAL", numeric_precision=8, numeric_scale=2)
        assert self._engine._column_changed(a, b) is True


class TestCompareTable:
    def setup_method(self) -> None:
        self._engine = SyncEngine()

    def test_identical_tables(self) -> None:
        src = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="id", data_type="INT")])
        tgt = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="id", data_type="INT")])
        assert self._engine._compare_table(src, tgt) is None

    def test_added_column(self) -> None:
        src = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="id", data_type="INT"),
                                 ColumnInfo(name="name", data_type="VARCHAR")])
        tgt = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="id", data_type="INT")])
        td = self._engine._compare_table(src, tgt)
        assert td is not None
        assert len(td.added_columns) == 1
        assert td.added_columns[0].name == "name"

    def test_removed_column(self) -> None:
        src = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="id", data_type="INT")])
        tgt = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="id", data_type="INT"),
                                 ColumnInfo(name="old", data_type="VARCHAR")])
        td = self._engine._compare_table(src, tgt)
        assert td is not None
        assert td.removed_columns == ["old"]

    def test_modified_column_passes_source(self) -> None:
        src = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="c", data_type="VARCHAR",
                                            char_max_length=255, nullable=False,
                                            default="hello")])
        tgt = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="c", data_type="VARCHAR",
                                            char_max_length=100, nullable=True)])
        td = self._engine._compare_table(src, tgt)
        assert td is not None
        assert len(td.modified_columns) == 1
        cd = td.modified_columns[0]
        assert cd.source_column is not None
        assert cd.source_column.char_max_length == 255
        assert cd.source_column.nullable is False
        assert cd.source_column.default == "hello"


class _FakeMetadata:
    """Stand-in for ``metadata_service`` holding two fixed schemas."""

    def __init__(self, source: dict, target: dict) -> None:
        self._source = source
        self._target = target

    def _tables(self, database: str) -> dict:
        return self._source if database == "srcdb" else self._target

    def list_tables(self, connection_id: str, database: str) -> list[str]:
        return sorted(self._tables(database))

    def get_table_info(self, connection_id: str, database: str, table: str):
        return self._tables(database).get(table)


class TestRemovedTableDropOrder:
    """Two tables that are both dropped may reference each other.

    Dropping the parent first fails with MySQL error 1217 ("Cannot drop
    table ... referenced by a foreign key constraint") and leaves the target
    half-synchronised, so the child has to be dropped first.
    """

    def setup_method(self) -> None:
        self._engine = SyncEngine()
        self._source = {"keep": TableInfo(name="keep", database="srcdb")}
        self._target = {
            "keep": TableInfo(name="keep", database="tgtdb"),
            "customers": TableInfo(name="customers", database="tgtdb"),
            "orders": TableInfo(
                name="orders",
                database="tgtdb",
                foreign_keys=[
                    ForeignKeyInfo(
                        name="fk_customer",
                        column="customer_id",
                        ref_table="customers",
                        ref_column="id",
                    )
                ],
            ),
        }

    def _compare(self):
        metadata = _FakeMetadata(self._source, self._target)
        with patch("open_navicat.services.sync_engine.metadata_service", metadata):
            return self._engine.compare_databases("c1", "srcdb", "tgtdb")

    def test_removed_tables_are_reported(self) -> None:
        diff = self._compare()
        assert diff.removed_tables == ["customers", "orders"]

    def test_references_of_removed_tables_are_collected(self) -> None:
        diff = self._compare()
        assert diff.target_references["orders"] == {"customers"}

    def test_child_is_dropped_before_its_parent(self) -> None:
        diff = self._compare()
        statements = self._engine.generate_sync_script(diff, target_db="tgtdb", engine="mysql")
        text = "\n".join(statements)
        assert text.index("DROP TABLE IF EXISTS `tgtdb`.`orders`") < text.index(
            "DROP TABLE IF EXISTS `tgtdb`.`customers`"
        )

    def test_a_removed_child_of_a_surviving_parent_is_dropped_first(self) -> None:
        # ``orders`` (removed) also references ``keep``, which survives: the
        # surviving table must not be touched by the drop list.
        self._target["orders"].foreign_keys.append(
            ForeignKeyInfo(
                name="fk_keep", column="keep_id", ref_table="keep", ref_column="id"
            )
        )
        diff = self._compare()
        statements = self._engine.generate_sync_script(diff, target_db="tgtdb", engine="mysql")
        assert statements == [
            "DROP TABLE IF EXISTS `tgtdb`.`orders`;",
            "DROP TABLE IF EXISTS `tgtdb`.`customers`;",
        ]


class TestIndexComparison:
    """An index is identified by its columns, not only by its name."""

    def setup_method(self) -> None:
        self._engine = SyncEngine()

    def _table(self, index: IndexInfo) -> TableInfo:
        return TableInfo(
            name="t",
            database="db",
            columns=[ColumnInfo(name="id", data_type="INT")],
            indexes=[index],
        )

    def test_same_name_other_columns_is_a_change(self) -> None:
        src = self._table(IndexInfo(name="idx_a", columns=["email"]))
        tgt = self._table(IndexInfo(name="idx_a", columns=["name"]))
        td = self._engine._compare_table(src, tgt)
        assert td is not None
        assert td.removed_indexes == ["idx_a"]
        assert [i.name for i in td.added_indexes] == ["idx_a"]
        assert td.added_indexes[0].columns == ["email"]

    def test_same_name_other_uniqueness_is_a_change(self) -> None:
        src = self._table(IndexInfo(name="idx_a", columns=["email"], is_unique=True))
        tgt = self._table(IndexInfo(name="idx_a", columns=["email"], is_unique=False))
        td = self._engine._compare_table(src, tgt)
        assert td is not None
        assert td.removed_indexes == ["idx_a"]
        assert [i.name for i in td.added_indexes] == ["idx_a"]

    def test_identical_index_is_not_a_change(self) -> None:
        src = self._table(IndexInfo(name="idx_a", columns=["email"]))
        tgt = self._table(IndexInfo(name="idx_a", columns=["email"]))
        assert self._engine._compare_table(src, tgt) is None

    def test_redefined_index_is_dropped_before_it_is_created(self) -> None:
        from open_navicat.services.sync_engine import SyncDiff, TableDiff

        diff = SyncDiff()
        td = TableDiff(table_name="t")
        td.removed_indexes = ["idx_a"]
        td.added_indexes.append(IndexInfo(name="idx_a", columns=["name"]))
        diff.modified_tables.append(td)
        statements = self._engine.generate_sync_script(diff, engine="mysql")
        assert statements.index("ALTER TABLE `t` DROP INDEX `idx_a`;") < statements.index(
            "CREATE INDEX `idx_a` ON `t` (`name`);"
        )

    def test_a_redefined_primary_key_is_dropped_as_a_constraint(self) -> None:
        from open_navicat.services.sync_engine import SyncDiff

        src = self._table(IndexInfo(name="PRIMARY", columns=["id"], is_primary=True,
                                    is_unique=True))
        tgt = self._table(IndexInfo(name="PRIMARY", columns=["other"], is_primary=True,
                                    is_unique=True))
        td = self._engine._compare_table(src, tgt)
        assert td is not None
        assert td.removed_primary_index == "PRIMARY"
        assert td.removed_indexes == []
        statements = self._engine.generate_sync_script(
            SyncDiff(modified_tables=[td]), engine="mysql"
        )
        assert statements == [
            "ALTER TABLE `t` DROP PRIMARY KEY;",
            "ALTER TABLE `t` ADD PRIMARY KEY (`id`);",
        ]

    def test_a_removed_primary_key_is_dropped_as_a_constraint(self) -> None:
        from open_navicat.services.sync_engine import SyncDiff

        src = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="id", data_type="INT")])
        tgt = self._table(IndexInfo(name="PRIMARY", columns=["id"], is_primary=True,
                                    is_unique=True))
        td = self._engine._compare_table(src, tgt)
        assert td is not None
        assert td.removed_primary_index == "PRIMARY"
        statements = self._engine.generate_sync_script(
            SyncDiff(modified_tables=[td]), engine="mysql"
        )
        assert statements == ["ALTER TABLE `t` DROP PRIMARY KEY;"]


class TestColumnDefaultComparison:
    """A changed DEFAULT is a changed column."""

    def setup_method(self) -> None:
        self._engine = SyncEngine()

    def test_different_default_is_a_change(self) -> None:
        a = ColumnInfo(name="c", data_type="INT", default="1")
        b = ColumnInfo(name="c", data_type="INT", default="0")
        assert self._engine._column_changed(a, b) is True

    def test_same_default_is_not_a_change(self) -> None:
        a = ColumnInfo(name="c", data_type="INT", default="1")
        b = ColumnInfo(name="c", data_type="INT", default="1")
        assert self._engine._column_changed(a, b) is False

    def test_no_default_and_null_default_are_the_same(self) -> None:
        a = ColumnInfo(name="c", data_type="INT")
        b = ColumnInfo(name="c", data_type="INT", default=None)
        assert self._engine._column_changed(a, b) is False

    def test_default_change_is_reported_with_both_values(self) -> None:
        src = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="c", data_type="INT", default="1")])
        tgt = TableInfo(name="t", database="db",
                        columns=[ColumnInfo(name="c", data_type="INT", default="0")])
        td = self._engine._compare_table(src, tgt)
        assert td is not None
        assert len(td.modified_columns) == 1
        assert td.modified_columns[0].old_default == "0"
        assert td.modified_columns[0].new_default == "1"


class TestGenerateSyncScript:
    def setup_method(self) -> None:
        self._engine = SyncEngine()

    def test_added_index_primary_key(self) -> None:
        from open_navicat.services.sync_engine import SyncDiff, TableDiff
        diff = SyncDiff()
        td = TableDiff(table_name="t")
        td.added_indexes.append(IndexInfo(name="PRIMARY", columns=["id"],
                                          is_primary=True, is_unique=True))
        diff.modified_tables.append(td)
        stmts = self._engine.generate_sync_script(diff)
        assert any("ADD PRIMARY KEY" in s for s in stmts)
        assert not any("UNIQUE INDEX" in s for s in stmts)

    def test_added_index_unique(self) -> None:
        from open_navicat.services.sync_engine import SyncDiff, TableDiff
        diff = SyncDiff()
        td = TableDiff(table_name="t")
        td.added_indexes.append(IndexInfo(name="idx_email", columns=["email"],
                                          is_unique=True, is_primary=False))
        diff.modified_tables.append(td)
        stmts = self._engine.generate_sync_script(diff)
        assert any("UNIQUE INDEX" in s for s in stmts)

    def test_modified_column_uses_full_info(self) -> None:
        from open_navicat.services.sync_engine import SyncDiff, TableDiff
        diff = SyncDiff()
        td = TableDiff(table_name="t")
        td.modified_columns.append(ColumnDiff(
            column_name="c",
            source_column=ColumnInfo(name="c", data_type="VARCHAR",
                                     char_max_length=255, nullable=False),
        ))
        diff.modified_tables.append(td)
        stmts = self._engine.generate_sync_script(diff)
        matching = [s for s in stmts if "MODIFY COLUMN" in s]
        assert len(matching) == 1
        assert "255" in matching[0]
        assert "NOT NULL" in matching[0]
