"""Schema and Data Synchronization Engine.

Compares two databases (or two connections), detects structural differences,
generates DDL scripts, and optionally executes them on the target.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from open_navicat.models.table_schema import ColumnInfo, ForeignKeyInfo, IndexInfo, TableInfo
from open_navicat.services.metadata_service import metadata_service
from open_navicat.sql.plan import Plan, plan_from_statements
from open_navicat.sql.quoting import normalize_engine, quote_identifier
from open_navicat.sql.schema_diff import (
    _add_index_statements,
    _drop_index_statement,
    _fk_clauses,
    _modify_column_statement,
    drop_table_statements,
    order_creates,
    order_drops,
    table_ref,
)
from open_navicat.utils.sql_generator import _column_sql, generate_create_table

# ── Diff data models ──────────────────────────────────────────────────────


@dataclass
class ColumnDiff:
    """Difference of a single column between source and target."""

    column_name: str
    old_type: str = ""
    new_type: str = ""
    old_nullable: bool = True
    new_nullable: bool = True
    old_default: str = ""
    new_default: str = ""
    source_column: Optional[ColumnInfo] = None


@dataclass
class IndexDiff:
    """Difference of a single index."""

    index_name: str
    action: str = "add"  # add | remove | modify


@dataclass
class ForeignKeyDiff:
    """Difference of a single foreign key."""

    fk_name: str
    action: str = "add"  # add | remove


@dataclass
class TableDiff:
    """Differences found in a single table."""

    table_name: str
    added_columns: list[ColumnInfo] = field(default_factory=list)
    removed_columns: list[str] = field(default_factory=list)
    modified_columns: list[ColumnDiff] = field(default_factory=list)
    added_indexes: list[IndexInfo] = field(default_factory=list)
    removed_indexes: list[str] = field(default_factory=list)
    #: Name of a primary key that has to be dropped as a *constraint*: MySQL
    #: has no ``DROP INDEX `PRIMARY```.
    removed_primary_index: str = ""
    added_foreign_keys: list[ForeignKeyInfo] = field(default_factory=list)
    removed_foreign_keys: list[str] = field(default_factory=list)


@dataclass
class SyncDiff:
    """Complete comparison result between two databases."""

    source_db: str = ""
    target_db: str = ""
    added_tables: list[TableInfo] = field(default_factory=list)
    removed_tables: list[str] = field(default_factory=list)
    modified_tables: list[TableDiff] = field(default_factory=list)
    #: Target schema's dependency graph: table -> tables it references.  Used to
    #: order DROP statements so a parent is never dropped before its children.
    target_references: dict[str, set[str]] = field(default_factory=dict)

    @property
    def total_changes(self) -> int:
        count = len(self.added_tables) + len(self.removed_tables) + len(self.modified_tables)
        for td in self.modified_tables:
            count += (
                len(td.added_columns)
                + len(td.removed_columns)
                + len(td.modified_columns)
                + len(td.added_indexes)
                + len(td.removed_indexes)
                + (1 if td.removed_primary_index else 0)
                + len(td.added_foreign_keys)
                + len(td.removed_foreign_keys)
            )
        return count

    @property
    def has_changes(self) -> bool:
        return self.total_changes > 0


# ── Comparison helpers ────────────────────────────────────────────────────


def _index_signature(index: IndexInfo) -> tuple[tuple[str, ...], bool]:
    """What makes an index what it is: its columns and its uniqueness.

    The name is *not* part of it -- two indexes may share a name only by
    being the same index, and the name alone says nothing about the columns
    the index covers.
    """
    return (tuple(index.columns), bool(index.is_unique))


def _default_signature(value: object) -> str:
    """Comparable form of a column default.

    ``None``, ``""`` and ``"NULL"`` all mean "no default" and compare equal;
    every other default is compared as the trimmed text the server reported.
    """
    if value is None:
        return ""
    text = str(value).strip()
    if text.upper() == "NULL":
        return ""
    return text


def _drop_primary_key_statement(ref: str, index_name: str, engine: str) -> str:
    """Drop the primary key of a table.

    MySQL has no ``DROP INDEX `PRIMARY``` -- the primary key is dropped as a
    constraint.  Every other engine drops the index that backs it, which
    takes the constraint with it.
    """
    if normalize_engine(engine) in ("mysql", "mariadb"):
        return f"ALTER TABLE {ref} DROP PRIMARY KEY;"
    return _drop_index_statement(ref, index_name, engine)


# ── Sync Engine ───────────────────────────────────────────────────────────


class SyncEngine:
    """Compares database schemas and generates synchronization scripts."""

    def compare_databases(
        self,
        connection_id: str,
        source_db: str,
        target_db: str,
        target_connection_id: Optional[str] = None,
    ) -> SyncDiff:
        """Compare two databases on (possibly) two connections."""
        tcid = target_connection_id or connection_id
        diff = SyncDiff(source_db=source_db, target_db=target_db)

        # Get table lists
        src_tables = set(metadata_service.list_tables(connection_id, source_db))
        tgt_tables = set(metadata_service.list_tables(tcid, target_db))

        # Tables only in source → added
        for t in sorted(src_tables - tgt_tables):
            info = metadata_service.get_table_info(connection_id, source_db, t)
            if info:
                info.database = target_db
                diff.added_tables.append(info)

        # Tables only in target → removed
        diff.removed_tables = sorted(tgt_tables - src_tables)

        # Common tables → deep compare
        for t in sorted(src_tables & tgt_tables):
            src_info = metadata_service.get_table_info(connection_id, source_db, t)
            tgt_info = metadata_service.get_table_info(tcid, target_db, t)
            if src_info and tgt_info:
                td = self._compare_table(src_info, tgt_info)
                if td is not None:
                    diff.modified_tables.append(td)

        # Record what the target's tables point at, so a later drop can be
        # ordered without re-reading the schema.  Removed tables need this
        # too: two tables that are both dropped may reference each other, and
        # the child has to go first -- dropping the parent first fails with
        # "Cannot drop table ... referenced by a foreign key constraint" and
        # leaves the target half-synchronised.
        for name in sorted(tgt_tables):
            info = metadata_service.get_table_info(tcid, target_db, name)
            if info and info.foreign_keys:
                diff.target_references[name] = {fk.ref_table for fk in info.foreign_keys}

        return diff

    def _compare_table(self, src: TableInfo, tgt: TableInfo) -> Optional[TableDiff]:
        """Deep-compare two TableInfo objects, return TableDiff or None."""
        td = TableDiff(table_name=src.name)

        src_cols = {c.name: c for c in src.columns}
        tgt_cols = {c.name: c for c in tgt.columns}

        src_col_names = set(src_cols.keys())
        tgt_col_names = set(tgt_cols.keys())

        # Added columns
        for name in sorted(src_col_names - tgt_col_names):
            td.added_columns.append(src_cols[name])

        # Removed columns
        td.removed_columns = sorted(tgt_col_names - src_col_names)

        # Modified columns
        for name in sorted(src_col_names & tgt_col_names):
            sc = src_cols[name]
            tc = tgt_cols[name]
            if self._column_changed(sc, tc):
                td.modified_columns.append(
                    ColumnDiff(
                        column_name=name,
                        old_type=tc.data_type,
                        new_type=sc.data_type,
                        old_nullable=tc.nullable,
                        new_nullable=sc.nullable,
                        old_default=_default_signature(tc.default),
                        new_default=_default_signature(sc.default),
                        source_column=sc,
                    )
                )

        # Indexes.  A same-named index whose *columns* (or uniqueness) changed
        # is a different index: comparing by name alone reported "no change"
        # for ``idx_a(email)`` -> ``idx_a(name)``, so the sync script never
        # fixed the index and the comparison claimed the schemas were equal.
        src_idx = {i.name: i for i in src.indexes}
        tgt_idx = {i.name: i for i in tgt.indexes}
        shared = src_idx.keys() & tgt_idx.keys()
        redefined = [
            name
            for name in sorted(shared)
            if _index_signature(src_idx[name]) != _index_signature(tgt_idx[name])
        ]
        for name in redefined:
            # The old definition has to be dropped before the new one can be
            # created -- the name is the same.
            td.added_indexes.append(src_idx[name])
            if tgt_idx[name].is_primary:
                td.removed_primary_index = name
            else:
                td.removed_indexes.append(name)
        for name in sorted(src_idx.keys() - tgt_idx.keys()):
            td.added_indexes.append(src_idx[name])
        for name in sorted(tgt_idx.keys() - src_idx.keys()):
            if tgt_idx[name].is_primary:
                td.removed_primary_index = name
            else:
                td.removed_indexes.append(name)
        td.removed_indexes.sort()

        # Foreign keys
        src_fk = {f.name: f for f in src.foreign_keys}
        tgt_fk = {f.name: f for f in tgt.foreign_keys}
        src_fk_names = set(src_fk.keys())
        tgt_fk_names = set(tgt_fk.keys())
        for name in sorted(src_fk_names - tgt_fk_names):
            td.added_foreign_keys.append(src_fk[name])
        td.removed_foreign_keys = sorted(tgt_fk_names - src_fk_names)

        # Return None if nothing changed
        if (
            not td.added_columns
            and not td.removed_columns
            and not td.modified_columns
            and not td.added_indexes
            and not td.removed_indexes
            and not td.removed_primary_index
            and not td.added_foreign_keys
            and not td.removed_foreign_keys
        ):
            return None

        return td

    @staticmethod
    def _column_changed(a: ColumnInfo, b: ColumnInfo) -> bool:
        """Check if two ColumnInfo objects represent a meaningful change."""
        if a.data_type.upper() != b.data_type.upper():
            return True
        if a.nullable != b.nullable:
            return True
        if a.is_primary_key != b.is_primary_key:
            return True
        if a.is_auto_increment != b.is_auto_increment:
            return True
        if a.char_max_length != b.char_max_length:
            return True
        if a.numeric_precision != b.numeric_precision:
            return True
        if a.numeric_scale != b.numeric_scale:
            return True
        # A changed DEFAULT is a changed column: without this the
        # comparison called two columns with different defaults equal.
        if _default_signature(a.default) != _default_signature(b.default):
            return True
        return False

    # ── DDL generation ─────────────────────────────────────────────────

    def plan_sync(
        self,
        diff: SyncDiff,
        target_db: str = "",
        engine: str = "mysql",
        *,
        transactional: bool = True,
    ) -> Plan:
        """Dry-run view of :meth:`generate_sync_script`.

        Classifies each statement so a caller can show what is destructive
        before anything runs, and reports whether the whole change can be
        wrapped in one transaction on the target engine.
        """
        statements = self.generate_sync_script(diff, target_db=target_db, engine=engine)
        return plan_from_statements(statements, transactional=transactional)

    def generate_sync_script(
        self,
        diff: SyncDiff,
        target_db: str = "",
        engine: str = "mysql",
    ) -> list[str]:
        """Generate DDL statements to synchronize target with source.

        Statements are produced in a safe order: tables are created before the
        foreign keys that point at them, and dropped in reverse dependency order.
        Every identifier and literal is quoted for ``engine``.
        """
        statements: list[str] = []

        # ── 1. New tables, parents before children ─────────────────────────
        # A table whose foreign keys reference another new table must be created
        # after it, so order by dependency.
        create_refs = {
            table.name: {fk.ref_table for fk in table.foreign_keys} for table in diff.added_tables
        }
        by_name = {table.name: table for table in diff.added_tables}
        for name in order_creates([t.name for t in diff.added_tables], create_refs):
            statements.append(generate_create_table(by_name[name], engine=engine))

        # ── 2. Removed tables, children before parents ─────────────────────
        # DROP in reverse dependency order, otherwise dropping a parent fails
        # while a child still references it.  The reference graph here describes
        # the *target* schema, which is what is being dismantled.
        drop_refs = {
            td.table_name: {fk.ref_table for fk in td.added_foreign_keys}
            for td in diff.modified_tables
        }
        drop_refs.update(diff.target_references)
        removed = order_drops(list(diff.removed_tables), drop_refs)
        statements.extend(drop_table_statements(removed, engine, target_db))

        # ── 3. Modified tables ─────────────────────────────────────────────
        for td in diff.modified_tables:
            ref = table_ref(td.table_name, engine, target_db)

            for column in td.added_columns:
                statements.append(f"ALTER TABLE {ref} ADD COLUMN {_column_sql(column, engine)};")
            for column_name in td.removed_columns:
                statements.append(
                    f"ALTER TABLE {ref} DROP COLUMN {quote_identifier(column_name, engine)};"
                )
            for column_diff in td.modified_columns:
                source = column_diff.source_column
                if source is not None:
                    statements.append(
                        _modify_column_statement(ref, column_diff.column_name, source, engine)
                    )

            for index_name in td.removed_indexes:
                statements.append(_drop_index_statement(ref, index_name, engine))
            # A redefined index is dropped and re-created under the same name,
            # so the DROP has to come first.
            if td.removed_primary_index:
                statements.append(
                    _drop_primary_key_statement(ref, td.removed_primary_index, engine)
                )
            for index in td.added_indexes:
                statements.extend(_add_index_statements(ref, index, engine))

            add_kw, drop_kw = _fk_clauses(engine)
            for fk in td.added_foreign_keys:
                statements.append(
                    f"ALTER TABLE {ref} {add_kw} {quote_identifier(fk.name, engine)} "
                    f"FOREIGN KEY ({quote_identifier(fk.column, engine)}) REFERENCES "
                    f"{quote_identifier(fk.ref_table, engine)} "
                    f"({quote_identifier(fk.ref_column, engine)}) "
                    f"ON DELETE {fk.on_delete} ON UPDATE {fk.on_update};"
                )
            for fk_name in td.removed_foreign_keys:
                statements.append(
                    f"ALTER TABLE {ref} {drop_kw} {quote_identifier(fk_name, engine)};"
                )

        return statements


# Module-level singleton
sync_engine = SyncEngine()
