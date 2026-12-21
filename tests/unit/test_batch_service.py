# ruff: noqa: F811
"""End-to-end tests for guarded data batches against in-process SQLite."""

from __future__ import annotations

import hashlib
import json
from typing import Iterator

import pytest
from mcp_fakes import security_context  # noqa: F401

from open_navicat.errors import ApprovalError, NavicatError
from open_navicat.models.connection import ConnectionInfo
from open_navicat.security import context as security
from open_navicat.services import batch_service as batch_module
from open_navicat.services.batch_service import BatchService
from open_navicat.services.connection_manager import connection_manager
from open_navicat.services.query_engine import query_engine


@pytest.fixture()
def sqlite_env(tmp_path, monkeypatch, security_context) -> Iterator[str]:  # noqa: F811
    monkeypatch.chdir(tmp_path)
    cid = "batch-sqlite"
    info = ConnectionInfo(
        id=cid,
        name="Batch test",
        engine="sqlite",
        database=str(tmp_path / "batch.db"),
    )
    assert connection_manager.connect(info, persist=False)
    monkeypatch.setattr(
        batch_module.local_db,
        "get_connection",
        lambda cid_arg: info if cid_arg == cid else None,
    )
    for statement in (
        "CREATE TABLE students (id INTEGER PRIMARY KEY, name TEXT, parent_id INTEGER)",
        "CREATE TABLE users (id INTEGER PRIMARY KEY, username TEXT, password TEXT)",
        "CREATE TABLE notice_recipients (notice_id INTEGER, student_id INTEGER, "
        "PRIMARY KEY (notice_id, student_id))",
    ):
        setup = query_engine.execute(cid, statement)
        assert setup.success, setup.error_message
    yield cid
    connection_manager.disconnect(cid)


def _approve(plan_id: str) -> str:
    pending = batch_module.batch_service.request_approval(plan_id, "tester")
    security.get_approvals().approve(pending.id, by="approver")
    return pending.id


def _insert_plan(cid: str, rows: list[dict], **extra):
    recipe = {
        "template": "data.import",
        "table": "students",
        "rows": rows,
        "mode": "upsert",
        "keys": ["id"],
        **extra,
    }
    return batch_module.batch_service.plan(recipe, connection_id=cid)


def test_templates_expose_all_nine_shapes() -> None:
    service = BatchService()
    names = {item["name"] for item in service.templates()}
    assert "data.import" in names
    assert "user.import" in names
    assert len(names) == 9
    schema = service.template_schema("data.import")
    assert schema["risk"] == "high"
    assert "table" in schema["fields"]


def test_plan_preview_apply_requires_approval_and_writes(sqlite_env: str) -> None:
    plan = _insert_plan(sqlite_env, [{"id": 1, "name": "Ann"}, {"id": 2, "name": "Bob"}])
    assert plan.status == "planned"
    assert plan.stats["rowsValid"] == 2
    assert len(plan.preview) == 2
    assert "INSERT INTO" in plan.preview[0]["sql"]
    assert '"id"' in plan.preview[0]["sql"]
    assert "batch.db" not in plan.preview[0]["sql"]

    with pytest.raises(ApprovalError):
        batch_module.batch_service.apply(plan.id, actor="tester", wait=True)

    approval_id = _approve(plan.id)
    done = batch_module.batch_service.apply(
        plan.id,
        actor="tester",
        approval_id=approval_id,
        approver="approver",
        wait=True,
    )
    assert done.status == "succeeded", done.errors
    result = query_engine.execute(sqlite_env, "SELECT id, name FROM students ORDER BY id")
    assert result.success
    assert [tuple(row) for row in result.rows] == [(1, "Ann"), (2, "Bob")]


def test_upsert_updates_existing_rows(sqlite_env: str) -> None:
    seed = _insert_plan(sqlite_env, [{"id": 1, "name": "Ann"}])
    batch_module.batch_service.apply(
        seed.id, actor="tester", approval_id=_approve(seed.id), wait=True
    )
    plan = _insert_plan(sqlite_env, [{"id": 1, "name": "Anne"}, {"id": 2, "name": "Bob"}])
    done = batch_module.batch_service.apply(
        plan.id, actor="tester", approval_id=_approve(plan.id), wait=True
    )
    assert done.status == "succeeded", done.errors
    result = query_engine.execute(sqlite_env, "SELECT id, name FROM students ORDER BY id")
    assert [tuple(row) for row in result.rows] == [(1, "Anne"), (2, "Bob")]


def test_snapshot_taken_for_update(sqlite_env: str) -> None:
    seed = _insert_plan(
        sqlite_env,
        [{"id": 1, "name": "Ann", "parent_id": 10}, {"id": 2, "name": "Bob", "parent_id": 11}],
    )
    batch_module.batch_service.apply(
        seed.id, actor="tester", approval_id=_approve(seed.id), wait=True
    )
    update = _insert_plan(
        sqlite_env,
        [{"id": 1, "name": "Anne"}],
        mode="update",
        keys=["id"],
    )
    done = batch_module.batch_service.apply(
        update.id, actor="tester", approval_id=_approve(update.id), wait=True
    )
    assert done.status == "succeeded", done.errors
    snapshot = done.result["ops"][0].get("snapshot")
    assert snapshot
    with open(snapshot, encoding="utf-8") as handle:
        saved = json.load(handle)
    assert saved[0]["before"][0]["name"] == "Ann"
    assert done.result["ops"][0]["rowsAffected"] == 1


def test_delete_requires_keys_or_where(sqlite_env: str) -> None:
    with pytest.raises(NavicatError):
        batch_module.batch_service.plan(
            {
                "template": "data.import",
                "table": "students",
                "rows": [{"id": 1}],
                "mode": "delete",
                "keys": [],
                "guards": {"require_where": True},
            },
            connection_id=sqlite_env,
        )


def test_max_affected_rows_guard_rejects_plan(sqlite_env: str) -> None:
    with pytest.raises(NavicatError) as err:
        _insert_plan(
            sqlite_env,
            [{"id": 1, "name": "Ann"}, {"id": 2, "name": "Bob"}],
            guards={"max_affected_rows": 1},
        )
    assert "max_affected_rows" in err.value.detail


def test_tenant_guard_rejects_mixed_rows(sqlite_env: str) -> None:
    plan = _insert_plan(
        sqlite_env,
        [{"id": 1, "name": "Ann", "parent_id": 10}, {"id": 2, "name": "Bob", "parent_id": 99}],
        guards={"tenant_column": "parent_id", "tenant_value": 10},
    )
    assert plan.stats["rowsValid"] == 1
    assert plan.stats["rowsFailed"] == 1


def test_unknown_template_and_missing_table(sqlite_env: str) -> None:
    with pytest.raises(NavicatError):
        batch_module.batch_service.plan({"template": "nope"}, connection_id=sqlite_env)
    with pytest.raises(NavicatError):
        batch_module.batch_service.plan(
            {"template": "data.import", "rows": [{"id": 1}], "mode": "insert"},
            connection_id=sqlite_env,
        )


def test_user_import_hashes_password_and_masks_preview(sqlite_env: str) -> None:
    plan = batch_module.batch_service.plan(
        {
            "template": "user.import",
            "table": "users",
            "rows": [{"id": 7, "username": "Eve", "password": "s3cret"}],
            "keys": ["id"],
        },
        connection_id=sqlite_env,
    )
    assert "s3cret" not in json.dumps(plan.to_dict(), ensure_ascii=False)
    assert plan.preview[0]["values"]["password"] == "***"
    assert hashlib.sha256(b"s3cret").hexdigest() in plan.preview[0]["sql"]
    done = batch_module.batch_service.apply(
        plan.id, actor="tester", approval_id=_approve(plan.id), wait=True
    )
    assert done.status == "succeeded", done.errors
    result = query_engine.execute(sqlite_env, "SELECT username, password FROM users")
    assert result.success
    assert result.rows == [["Eve", hashlib.sha256(b"s3cret").hexdigest()]]


def test_batch_template_seed_flow(sqlite_env: str) -> None:
    plan = batch_module.batch_service.plan(
        {
            "template": "notice.add_remove_students",
            "add": [{"notice_id": 7, "student_id": 101}, {"notice_id": 7, "student_id": 102}],
            "remove": [{"notice_id": 7, "student_id": 102}],
        },
        connection_id=sqlite_env,
    )
    assert plan.stats["ops"] == 2
    done = batch_module.batch_service.apply(
        plan.id, actor="tester", approval_id=_approve(plan.id), wait=True
    )
    assert done.status == "succeeded", done.errors
    result = query_engine.execute(
        sqlite_env, "SELECT student_id FROM notice_recipients ORDER BY student_id"
    )
    assert [tuple(row) for row in result.rows] == [(101,)]


def test_cancel_marks_queued_plan(sqlite_env: str) -> None:
    plan = _insert_plan(sqlite_env, [{"id": 3, "name": "Cy"}])
    status = batch_module.batch_service.cancel(plan.id)
    assert status["plan"]["status"] == "cancelled"


def test_plan_list_and_status(sqlite_env: str) -> None:
    plan = _insert_plan(sqlite_env, [{"id": 4, "name": "Di"}])
    summaries = batch_module.batch_service.list()
    assert any(item["id"] == plan.id for item in summaries)
    status = batch_module.batch_service.status(plan.id)
    assert status["plan"]["id"] == plan.id
    assert status["plan"]["status"] == "planned"


def test_modified_plan_is_refused(sqlite_env: str) -> None:
    plan = _insert_plan(sqlite_env, [{"id": 5, "name": "Ed"}])
    stored = batch_module.batch_service.store.require(plan.id)
    stored.prepared_ops[0]["table"] = "other"
    batch_module.batch_service.store.save(stored)
    with pytest.raises(NavicatError):
        batch_module.batch_service.apply(
            plan.id, actor="tester", approval_id=_approve(plan.id), wait=True
        )


def test_file_source_import_and_digest_tamper(sqlite_env: str, tmp_path) -> None:
    csv_path = tmp_path / "students.csv"
    csv_path.write_text("id,name\n1,Ann\n2,Bob\n", encoding="utf-8")
    recipe = {
        "template": "data.import",
        "table": "students",
        "source": str(csv_path),
        "format": "csv",
        "mode": "upsert",
        "keys": ["id"],
    }
    plan = batch_module.batch_service.plan(recipe, connection_id=sqlite_env)
    source = plan.prepared_ops[0]["source"]
    assert source["kind"] == "file"
    assert source["sha256"] == hashlib.sha256(csv_path.read_bytes()).hexdigest()
    assert plan.stats["rowsValid"] == 2
    done = batch_module.batch_service.apply(
        plan.id, actor="tester", approval_id=_approve(plan.id), wait=True
    )
    assert done.status == "succeeded", done.errors
    result = query_engine.execute(sqlite_env, "SELECT id, name FROM students ORDER BY id")
    assert result.success
    assert [tuple(row) for row in result.rows] == [(1, "Ann"), (2, "Bob")]

    changed = batch_module.batch_service.plan(recipe, connection_id=sqlite_env)
    csv_path.write_text("id,name\n1,Changed\n", encoding="utf-8")
    with pytest.raises(NavicatError) as exc:
        batch_module.batch_service.apply(
            changed.id,
            actor="tester",
            approval_id=_approve(changed.id),
            wait=True,
        )
    assert exc.value.code == "ONV-BAT-004"
