# ruff: noqa: F811
"""MCP surface for guarded data batches, against in-process SQLite."""

from __future__ import annotations

from typing import Iterator

import pytest
from mcp_fakes import inline, security_context  # noqa: F401

from open_navicat.mcp import tools
from open_navicat.models.connection import ConnectionInfo
from open_navicat.security import context as security
from open_navicat.services import batch_service as batch_module
from open_navicat.services.connection_manager import connection_manager
from open_navicat.services.query_engine import query_engine


@pytest.fixture()
def batch_env(tmp_path, monkeypatch, inline, security_context) -> Iterator[str]:  # noqa: F811
    monkeypatch.chdir(tmp_path)
    cid = "mcp-batch-sqlite"
    info = ConnectionInfo(
        id=cid,
        name="MCP batch test",
        engine="sqlite",
        database=str(tmp_path / "mcp-batch.db"),
    )
    assert connection_manager.connect(info, persist=False)
    monkeypatch.setattr(
        batch_module.local_db,
        "get_connection",
        lambda cid_arg: info if cid_arg == cid else None,
    )
    setup = query_engine.execute(cid, "CREATE TABLE students (id INTEGER PRIMARY KEY, name TEXT)")
    assert setup.success, setup.error_message
    yield cid
    connection_manager.disconnect(cid)


def test_batch_tools_are_in_contract() -> None:
    names = {contract.name for contract in tools.CONTRACTS}
    assert {
        "batch_templates",
        "batch_plan",
        "batch_preview",
        "batch_apply",
        "batch_status",
        "batch_cancel",
    } <= names
    out = tools.batch_templates()
    assert out["ok"] is True
    assert len(out["templates"]) == 9
    plan_schema = next(c for c in tools.CONTRACTS if c.name == "batch_plan")
    assert plan_schema.parameters["properties"]["recipe"]["type"] == "string"


def test_batch_apply_requires_human_approval(batch_env: str) -> None:
    planned = tools.batch_plan(
        '{"template": "data.import", "table": "students", '
        '"rows": [{"id": 1, "name": "Ann"}], "keys": ["id"]}',
        connection_id=batch_env,
    )
    assert planned["ok"] is True, planned
    plan_id = planned["plan"]["id"]

    pending = tools.batch_apply(plan_id)
    assert pending["ok"] is False
    assert pending["approval"]["id"]
    assert pending["plan"]["status"] == "planned"

    security.get_approvals().approve(pending["approval"]["id"], by="human")
    done = tools.batch_apply(plan_id, approval_id=pending["approval"]["id"])
    assert done["ok"] is True, done
    assert done["plan"]["status"] == "succeeded"
    assert done["plan"]["result"]["totals"]["rowsAffected"] == 1

    rows = query_engine.execute(batch_env, "SELECT id, name FROM students")
    assert rows.rows == [[1, "Ann"]]


def test_batch_apply_rejects_plan_tampering(batch_env: str) -> None:
    planned = tools.batch_plan(
        '{"template": "data.import", "table": "students", '
        '"rows": [{"id": 2, "name": "Bob"}], "keys": ["id"]}',
        connection_id=batch_env,
    )
    plan_id = planned["plan"]["id"]
    pending = tools.batch_apply(plan_id)
    security.get_approvals().approve(pending["approval"]["id"], by="human")

    path = batch_module.batch_service.store.plan_path(plan_id)
    path.write_text(path.read_text(encoding="utf-8").replace('"Bob"', '"Evil"'), encoding="utf-8")
    blocked = tools.batch_apply(plan_id, approval_id=pending["approval"]["id"])
    assert blocked["ok"] is False
    assert blocked["error"]["code"] == "ONV-BAT-004"


def test_batch_status_and_cancel(batch_env: str) -> None:
    planned = tools.batch_plan(
        '{"template": "data.import", "table": "students", '
        '"rows": [{"id": 3, "name": "Cy"}], "keys": ["id"]}',
        connection_id=batch_env,
    )
    plan_id = planned["plan"]["id"]
    status = tools.batch_status(plan_id)
    assert status["ok"] is True
    assert status["plan"]["status"] == "planned"
    cancelled = tools.batch_cancel(plan_id)
    assert cancelled["ok"] is True
    assert cancelled["plan"]["status"] == "cancelled"
    assert tools.batch_status(plan_id)["plan"]["status"] == "cancelled"
