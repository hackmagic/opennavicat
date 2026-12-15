"""Tests for the reviewable migration store (open_navicat.services.migration_service)."""

from __future__ import annotations

import json

import pytest

from open_navicat.errors import ConfigError, PolicyDeniedError
from open_navicat.models import QueryResult
from open_navicat.security import context as security
from open_navicat.security.approvals import ApprovalStore
from open_navicat.security.audit import AuditLog
from open_navicat.security.policy import Policy
from open_navicat.services import migration_service as m


class Ok:
    success = True
    affected_rows = 1
    duration_ms = 1.0
    error_message = ""


class Fail:
    success = False
    affected_rows = 0
    duration_ms = 1.0
    error_message = "duplicate key"


@pytest.fixture(autouse=True)
def context(tmp_path):
    security.configure(
        policy=Policy(),
        approvals=ApprovalStore(tmp_path / "approvals.sqlite"),
        audit=AuditLog(tmp_path / "audit.sqlite"),
    )
    try:
        yield
    finally:
        security.reset()


@pytest.fixture()
def store(tmp_path) -> m.MigrationStore:
    return m.MigrationStore(tmp_path / "migrations")


class Recorder:
    """An executor that records what it was asked to run."""

    def __init__(self, results=None) -> None:
        self.calls: list[tuple[str, str]] = []
        self.results = results or []

    def __call__(self, target: str, sql: str):
        self.calls.append((target, sql))
        if self.results:
            outcome = self.results.pop(0)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        return Ok()


class TestChecksum:
    def test_line_endings_and_trailing_spaces_do_not_matter(self) -> None:
        assert m.checksum("CREATE TABLE t (\n  id int\n)") == m.checksum(
            "CREATE TABLE t (\r\n  id int   \r\n)"
        )

    def test_a_changed_statement_changes_the_hash(self) -> None:
        assert m.checksum("DROP TABLE a") != m.checksum("DROP TABLE b")


class TestClassify:
    def test_each_statement_is_rated(self) -> None:
        changes = m.classify(
            "SELECT 1; INSERT INTO t VALUES (1); DROP TABLE t; ALTER TABLE t ADD c int"
        )
        assert [c.verb for c in changes] == ["SELECT", "INSERT", "DROP", "ALTER"]
        assert changes[0].risk == "read"
        assert changes[1].risk == "write"
        assert changes[2].risk == "high-risk"
        assert changes[2].is_destructive is True
        assert changes[3].is_destructive is True

    def test_comments_alone_produce_nothing(self) -> None:
        assert m.classify("-- just a note\n") == ()


class TestPlan:
    def test_plan_writes_sql_and_sidecar(self, store) -> None:
        migration = store.plan("CREATE TABLE t (id int)", name="add t", database="app")
        assert store.sql_path(migration.id).is_file()
        meta = json.loads(store.meta_path(migration.id).read_text(encoding="utf-8"))
        assert meta["checksum"] == migration.checksum
        assert meta["status"] == "planned"
        assert meta["database"] == "app"
        assert meta["sqlHashReviewed"] == migration.checksum

    def test_the_id_carries_the_name_and_a_timestamp(self, store) -> None:
        migration = store.plan("SELECT 1", name="Widen email column", now=1_700_000_000)
        assert migration.id == "20231114-221320-widen-email-column"

    def test_two_plans_in_the_same_second_do_not_collide(self, store) -> None:
        first = store.plan("SELECT 1", name="same", now=1_700_000_000)
        second = store.plan("SELECT 2", name="same", now=1_700_000_000)
        assert first.id != second.id
        assert second.id.endswith("-2")

    def test_an_empty_script_is_refused(self, store) -> None:
        with pytest.raises(ConfigError):
            store.plan("   \n")
        with pytest.raises(ConfigError):
            store.plan("-- nothing but a comment")

    def test_a_down_script_is_stored(self, store) -> None:
        migration = store.plan(
            "CREATE TABLE t (id int)", name="t", down_sql="DROP TABLE t"
        )
        assert store.down_path(migration.id).read_text(encoding="utf-8").strip() == "DROP TABLE t"

    def test_risk_is_the_worst_statement(self, store) -> None:
        migration = store.plan("SELECT 1; DROP TABLE t", name="mixed")
        assert migration.risk == "high-risk"
        assert migration.destructive_count == 1
        assert migration.summary_line() == "2 statement(s), 1 destructive"


class TestReading:
    def test_get_round_trips_the_review_record(self, store) -> None:
        created = store.plan("CREATE TABLE t (id int)", name="t", notes="why")
        loaded = store.get(created.id)
        assert loaded is not None
        assert loaded.checksum == created.checksum
        assert loaded.notes == "why"
        assert loaded.statements[0].verb == "CREATE"

    def test_unknown_id_is_none(self, store) -> None:
        assert store.get("nope") is None

    def test_list_is_newest_first_and_filters(self, store) -> None:
        first = store.plan("SELECT 1", name="a", now=1_700_000_000)
        second = store.plan("SELECT 2", name="b", now=1_700_000_010)
        assert [x.id for x in store.list()] == [second.id, first.id]
        assert [x.id for x in store.list(status="applied")] == []


class TestDrift:
    def test_an_untouched_file_has_no_drift(self, store) -> None:
        migration = store.plan("CREATE TABLE t (id int)", name="t")
        assert store.drift(migration) == ""

    def test_editing_the_sql_after_planning_is_detected(self, store) -> None:
        migration = store.plan("CREATE TABLE t (id int)", name="t")
        store.sql_path(migration.id).write_text(
            "CREATE TABLE t (id int); DROP TABLE users", encoding="utf-8"
        )
        reloaded = store.get(migration.id)
        assert reloaded is not None
        message = store.drift(reloaded)
        assert "changed after it was planned" in message

    def test_a_missing_file_is_drift(self, store) -> None:
        migration = store.plan("CREATE TABLE t (id int)", name="t")
        store.sql_path(migration.id).unlink()
        reloaded = store.get(migration.id)
        assert reloaded is not None
        assert "missing" in store.drift(reloaded)


class TestApply:
    def _planned(self, store, sql="CREATE TABLE t (id int)", **kwargs):
        return store.plan(sql, name="t", database="app", **kwargs)

    def test_dry_run_runs_nothing_and_leaves_it_planned(self, store) -> None:
        migration = self._planned(store)
        executor = Recorder()
        outcome = store.apply(migration.id, dry_run=True, executor=executor)
        assert outcome["ok"] is True
        assert outcome["dryRun"] is True
        assert executor.calls == []
        assert store.get(migration.id).status == "planned"

    def test_apply_runs_every_statement_and_marks_it_applied(self, store) -> None:
        migration = self._planned(store, "CREATE TABLE a (id int); CREATE TABLE b (id int)")
        executor = Recorder()
        outcome = store.apply(migration.id, actor="alice", connection_id="c1", executor=executor)
        assert outcome["ok"] is True
        assert outcome["executed"] == 2
        assert [sql for _, sql in executor.calls][0].startswith("CREATE TABLE a")
        applied = store.get(migration.id)
        assert applied.status == "applied"
        assert applied.applied_by == "alice"
        assert applied.history[-1]["action"] == "apply"

    def test_applying_twice_is_refused(self, store) -> None:
        migration = self._planned(store)
        store.apply(migration.id, connection_id="c1", executor=Recorder())
        with pytest.raises(ConfigError) as exc:
            store.apply(migration.id, connection_id="c1", executor=Recorder())
        assert "already applied" in exc.value.detail

    def test_a_drifted_file_is_never_run(self, store) -> None:
        migration = self._planned(store)
        store.sql_path(migration.id).write_text("DROP TABLE users", encoding="utf-8")
        executor = Recorder()
        with pytest.raises(ConfigError) as exc:
            store.apply(migration.id, connection_id="c1", executor=executor)
        assert "not what was reviewed" in exc.value.detail
        assert executor.calls == []

    def test_a_failure_stops_the_run_and_is_recorded(self, store) -> None:
        migration = self._planned(store, "CREATE TABLE a (id int); CREATE TABLE b (id int)")
        executor = Recorder([Ok(), Fail()])
        outcome = store.apply(migration.id, connection_id="c1", executor=executor)
        assert outcome["ok"] is False
        assert outcome["executed"] == 1
        assert len(executor.calls) == 2
        reloaded = store.get(migration.id)
        assert reloaded.status == "planned"
        assert reloaded.history[-1]["ok"] is False
        assert reloaded.history[-1]["executed"] == 1

    def test_a_driver_exception_is_reported_not_raised(self, store) -> None:
        migration = self._planned(store)
        executor = Recorder([RuntimeError("connection reset")])
        outcome = store.apply(migration.id, connection_id="c1", executor=executor)
        assert outcome["ok"] is False
        assert "connection reset" in json.dumps(outcome["results"])

    def test_no_connection_is_refused(self, store) -> None:
        migration = self._planned(store)
        with pytest.raises(ConfigError) as exc:
            store.apply(migration.id, executor=Recorder())
        assert "no connection" in str(exc.value)

    def test_apply_writes_an_audit_event(self, store) -> None:
        migration = self._planned(store)
        store.apply(migration.id, actor="alice", connection_id="c1", executor=Recorder())
        event = security.get_audit().list_events()[0]
        assert event.action == "migrate_apply"
        assert event.actor == "alice"
        assert event.outcome == "ok"
        assert event.detail.startswith(migration.id)


class TestPolicy:
    def test_max_tier_caps_a_destructive_migration(self, store) -> None:
        security.configure(policy=Policy(max_tier="safe-write"))
        migration = store.plan("DROP TABLE users", name="drop", database="app")
        with pytest.raises(PolicyDeniedError) as exc:
            store.apply(migration.id, connection_id="c1", executor=Recorder())
        assert "maxTier" in exc.value.detail or "caps writes" in exc.value.detail

    def test_a_denied_table_is_refused(self, store) -> None:
        security.configure(policy=Policy(denied_tables=("users",)))
        migration = store.plan("DELETE FROM users WHERE id = 1", name="del", database="app")
        with pytest.raises(PolicyDeniedError):
            store.apply(migration.id, connection_id="c1", executor=Recorder())

    def test_a_read_only_database_refuses_a_write(self, store) -> None:
        security.configure(policy=Policy(read_only_databases=("prod",)))
        migration = store.plan("DELETE FROM users WHERE id = 1", name="del", database="prod")
        with pytest.raises(PolicyDeniedError) as exc:
            store.apply(migration.id, connection_id="c1", executor=Recorder())
        assert "read-only" in exc.value.detail


class TestRollback:
    def test_rollback_runs_the_down_script(self, store) -> None:
        migration = store.plan(
            "CREATE TABLE t (id int)", name="t", down_sql="DROP TABLE t", database="app"
        )
        store.apply(migration.id, connection_id="c1", executor=Recorder())
        executor = Recorder()
        outcome = store.rollback(migration.id, actor="alice", connection_id="c1", executor=executor)
        assert outcome["ok"] is True
        assert executor.calls[0][1] == "DROP TABLE t"
        reloaded = store.get(migration.id)
        assert reloaded.status == "rolled-back"
        assert reloaded.rolled_back_at is not None

    def test_a_missing_down_script_is_refused_with_advice(self, store) -> None:
        migration = store.plan("CREATE TABLE t (id int)", name="t")
        with pytest.raises(ConfigError) as exc:
            store.rollback(migration.id, connection_id="c1", executor=Recorder())
        assert "no down script" in exc.value.detail

    def test_rollback_dry_run_runs_nothing(self, store) -> None:
        migration = store.plan("CREATE TABLE t (id int)", name="t", down_sql="DROP TABLE t")
        executor = Recorder()
        outcome = store.rollback(migration.id, dry_run=True, executor=executor)
        assert outcome["ok"] is True
        assert executor.calls == []

    def test_rollback_obeys_the_policy(self, store) -> None:
        security.configure(policy=Policy(max_tier="safe-write"))
        migration = store.plan(
            "CREATE TABLE t (id int)", name="t", down_sql="DROP TABLE t", database="app"
        )
        with pytest.raises(PolicyDeniedError):
            store.rollback(migration.id, connection_id="c1", executor=Recorder())


class TestResults:
    def test_query_results_are_read_for_affected_rows(self, store) -> None:
        migration = store.plan("INSERT INTO t VALUES (1)", name="ins", database="app")
        executor = Recorder(
            [
                QueryResult(
                    success=True, columns=[], rows=[], row_count=0, affected_rows=7
                )
            ]
        )
        outcome = store.apply(migration.id, connection_id="c1", executor=executor)
        assert outcome["results"][0]["affectedRows"] == 7
