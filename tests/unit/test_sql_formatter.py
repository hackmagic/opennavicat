"""Unit tests for the SQL classifier used by the AI confirmation gateway."""

from __future__ import annotations

import pytest

from open_navicat.utils.sql_formatter import classify_sql, requires_confirmation


class TestClassifySqlMultiStatement:
    """The whole script is classified, not only its first statement."""

    def test_write_hidden_behind_read_is_not_a_select(self) -> None:
        assert classify_sql("SELECT 1; DROP TABLE users") == "ddl"

    def test_write_hidden_behind_read_needs_confirmation(self) -> None:
        assert requires_confirmation("SELECT 1; DROP TABLE users") is True

    def test_dml_hidden_behind_read_is_dml(self) -> None:
        assert classify_sql("SELECT 1; DELETE FROM users") == "dml"

    def test_call_hidden_behind_read_needs_confirmation(self) -> None:
        assert requires_confirmation("SELECT 1; CALL do_something()") is True

    def test_batch_of_reads_stays_a_select(self) -> None:
        assert classify_sql("SELECT 1; SELECT 2") == "select"
        assert requires_confirmation("SELECT 1; SELECT 2") is False

    def test_trailing_statement_is_considered(self) -> None:
        assert requires_confirmation("SELECT 1;\nDROP TABLE users;") is True


class TestClassifySqlWriteVerbs:
    """Verbs that write but that sqlparse does not type."""

    @pytest.mark.parametrize(
        "sql",
        [
            "GRANT ALL ON *.* TO bob",
            "REVOKE ALL ON db.t FROM bob",
            "LOAD DATA INFILE 'x.txt' INTO TABLE users",
            "CALL do_something()",
            "EXEC do_something",
            "EXECUTE do_something",
            "DO $$ BEGIN END $$;",
            "TRUNCATE TABLE users",
            "MERGE INTO t USING s ON (t.id = s.id) WHEN MATCHED THEN UPDATE SET t.x = 1",
            "REPLACE INTO users VALUES (1)",
            "COPY users FROM STDIN",
            "UPSERT INTO users VALUES (1)",
            "SET autocommit = 1",
            "DROP TABLE users",
            "DELETE FROM users",
        ],
    )
    def test_write_verb_is_not_a_select(self, sql: str) -> None:
        assert classify_sql(sql) != "select"

    @pytest.mark.parametrize(
        "sql",
        [
            "GRANT ALL ON *.* TO bob",
            "LOAD DATA INFILE 'x.txt' INTO TABLE users",
            "CALL do_something()",
            "TRUNCATE TABLE users",
        ],
    )
    def test_write_verb_needs_confirmation(self, sql: str) -> None:
        assert requires_confirmation(sql) is True


class TestClassifySqlReads:
    """Reads must stay silent, including the dialects sqlparse cannot type."""

    @pytest.mark.parametrize(
        "sql",
        [
            "SELECT * FROM users",
            "select 1",
            "SHOW TABLES",
            "DESC users",
            "EXPLAIN SELECT 1",
            "WITH c AS (SELECT 1) SELECT * FROM c",
        ],
    )
    def test_read_is_a_select(self, sql: str) -> None:
        assert classify_sql(sql) == "select"
        assert requires_confirmation(sql) is False

    def test_data_modifying_cte_is_not_a_select(self) -> None:
        """``WITH ... DELETE`` deletes rows even though sqlparse says SELECT."""
        sql = "WITH d AS (DELETE FROM users RETURNING *) SELECT * FROM d"
        assert classify_sql(sql) == "dml"
        assert requires_confirmation(sql) is True


class TestRequiresConfirmation:
    """The gate fails closed: only a provable read may run unconfirmed."""

    def test_empty_sql_needs_confirmation(self) -> None:
        assert classify_sql("") == "unknown"
        assert requires_confirmation("") is True

    def test_whitespace_needs_confirmation(self) -> None:
        assert classify_sql("   ") == "unknown"

    def test_unrecognised_statement_needs_confirmation(self) -> None:
        assert classify_sql("gibberish") == "unknown"
        assert requires_confirmation("gibberish") is True
