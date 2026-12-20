"""CLI tests for ``opennavicat migrate``."""

from __future__ import annotations

import json

import pytest
from typer.testing import CliRunner

from open_navicat.cli.app import app
from open_navicat.security import context as security
from open_navicat.security.approvals import ApprovalStore
from open_navicat.security.audit import AuditLog
from open_navicat.security.policy import Policy
from open_navicat.services.migration_service import MigrationStore

runner = CliRunner()


@pytest.fixture(autouse=True)
def cli_context(tmp_path):
    security.configure(
        policy=Policy(),
        approvals=ApprovalStore(tmp_path / "approvals.sqlite"),
        audit=AuditLog(tmp_path / "audit.sqlite"),
    )
    try:
        yield tmp_path
    finally:
        security.reset()


@pytest.fixture()
def directory(tmp_path) -> str:
    return str(tmp_path / "migrations")


def _plan(directory: str, sql: str = "CREATE TABLE t (id int)", name: str = "t"):
    return MigrationStore(__import__("pathlib").Path(directory)).plan(
        sql, name=name, database="app"
    )


class TestPlan:
    def test_plan_from_sql_writes_a_file(self, directory, tmp_path) -> None:
        result = runner.invoke(
            app,
            [
                "migrate",
                "plan",
                "--sql",
                "CREATE TABLE t (id int)",
                "--name",
                "t",
                "--dir",
                directory,
            ],
        )
        assert result.exit_code == 0
        assert "planned" in result.output
        assert list(__import__("pathlib").Path(directory).glob("*.sql"))

    def test_plan_from_file(self, directory, tmp_path) -> None:
        script = tmp_path / "change.sql"
        script.write_text("ALTER TABLE users ADD COLUMN nickname text;", encoding="utf-8")
        result = runner.invoke(
            app, ["migrate", "plan", "--file", str(script), "--name", "nick", "--dir", directory]
        )
        assert result.exit_code == 0

    def test_plan_refuses_an_empty_script(self, directory) -> None:
        result = runner.invoke(app, ["migrate", "plan", "--sql", "  ", "--dir", directory])
        assert result.exit_code == 1
        assert "at least one statement" in result.output

    def test_plan_refuses_a_missing_file(self, directory, tmp_path) -> None:
        result = runner.invoke(
            app, ["migrate", "plan", "--file", str(tmp_path / "nope.sql"), "--dir", directory]
        )
        assert result.exit_code != 0

    def test_plan_without_input_and_with_a_tty_is_refused(self, directory) -> None:
        # CliRunner's stdin is not a tty but is empty, so the script is empty and
        # the service refuses it rather than writing an empty migration.
        result = runner.invoke(app, ["migrate", "plan", "--dir", directory])
        assert result.exit_code == 1


class TestListAndShow:
    def test_list_is_empty_at_first(self, directory) -> None:
        result = runner.invoke(app, ["migrate", "list", "--dir", directory])
        assert result.exit_code == 0
        assert "no migrations" in result.output

    def test_list_json_carries_the_id(self, directory) -> None:
        migration = _plan(directory)
        result = runner.invoke(app, ["migrate", "list", "--dir", directory, "--json"])
        payload = json.loads(result.output)
        assert payload[0]["id"] == migration.id
        assert payload[0]["status"] == "planned"

    def test_show_prints_the_statements(self, directory) -> None:
        migration = _plan(directory)
        result = runner.invoke(app, ["migrate", "show", migration.id, "--dir", directory])
        assert result.exit_code == 0
        assert "CREATE" in result.output

    def test_show_unknown_id_exits_non_zero(self, directory) -> None:
        result = runner.invoke(app, ["migrate", "show", "nope", "--dir", directory])
        assert result.exit_code == 1
        assert "unknown migration" in result.output


class TestReview:
    def test_a_clean_plan_reviews_cleanly(self, directory) -> None:
        migration = _plan(directory)
        result = runner.invoke(app, ["migrate", "review", migration.id, "--dir", directory])
        assert result.exit_code == 0
        assert "matches what was planned" in result.output

    def test_an_edited_plan_fails_review(self, directory) -> None:
        migration = _plan(directory)
        store = MigrationStore(__import__("pathlib").Path(directory))
        store.sql_path(migration.id).write_text("DROP TABLE users", encoding="utf-8")
        result = runner.invoke(app, ["migrate", "review", migration.id, "--dir", directory])
        assert result.exit_code == 1
        assert "changed after it was planned" in result.output

    def test_a_denied_table_fails_review(self, directory) -> None:
        security.configure(policy=Policy(denied_tables=("users",)))
        migration = _plan(directory, "DELETE FROM users WHERE id = 1", name="del")
        result = runner.invoke(app, ["migrate", "review", migration.id, "--dir", directory])
        assert result.exit_code == 1
        assert "policy denies" in result.output


class TestApply:
    def test_dry_run_needs_no_connection(self, directory) -> None:
        migration = _plan(directory)
        result = runner.invoke(
            app, ["migrate", "apply", migration.id, "--dir", directory, "--dry-run"]
        )
        assert result.exit_code == 0
        assert "would run" in result.output
        assert MigrationStore(__import__("pathlib").Path(directory)).get(migration.id).status == (
            "planned"
        )

    def test_a_drifted_plan_is_refused(self, directory) -> None:
        migration = _plan(directory)
        store = MigrationStore(__import__("pathlib").Path(directory))
        store.sql_path(migration.id).write_text("DROP TABLE users", encoding="utf-8")
        result = runner.invoke(app, ["migrate", "apply", migration.id, "--dir", directory, "--yes"])
        assert result.exit_code == 1
        assert "not what was reviewed" in " ".join(result.output.split())

    def test_a_destructive_plan_is_refused_under_a_narrow_policy(self, directory) -> None:
        security.configure(policy=Policy(max_tier="safe-write"))
        migration = _plan(directory, "DROP TABLE users", name="drop")
        result = runner.invoke(
            app, ["migrate", "apply", migration.id, "--dir", directory, "--dry-run"]
        )
        assert result.exit_code == 1
        assert "caps writes" in result.output


class TestRollback:
    def test_a_plan_without_a_down_script_says_so(self, directory) -> None:
        migration = _plan(directory)
        result = runner.invoke(
            app, ["migrate", "rollback", migration.id, "--dir", directory, "--dry-run"]
        )
        assert result.exit_code == 1
        assert "no down script" in result.output

    def test_a_dry_run_rollback_runs_nothing(self, directory, tmp_path) -> None:
        down = tmp_path / "down.sql"
        down.write_text("DROP TABLE t;", encoding="utf-8")
        result = runner.invoke(
            app,
            [
                "migrate",
                "plan",
                "--sql",
                "CREATE TABLE t (id int)",
                "--name",
                "t",
                "--down-file",
                str(down),
                "--dir",
                directory,
            ],
        )
        assert result.exit_code == 0
        store = MigrationStore(__import__("pathlib").Path(directory))
        migration = store.list()[0]
        rolled = runner.invoke(
            app, ["migrate", "rollback", migration.id, "--dir", directory, "--dry-run"]
        )
        assert rolled.exit_code == 0
        assert "dry run" in rolled.output
