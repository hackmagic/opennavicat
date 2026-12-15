"""CLI tests for ``opennavicat policy``, ``audit`` and ``mcp approvals``."""

from __future__ import annotations

import json
import sqlite3

import pytest
from typer.testing import CliRunner

from open_navicat.cli.app import app
from open_navicat.security import context as security
from open_navicat.security.approvals import ApprovalStore
from open_navicat.security.audit import AuditLog
from open_navicat.security.policy import Policy

runner = CliRunner()


@pytest.fixture(autouse=True)
def cli_context(tmp_path):
    approvals = ApprovalStore(tmp_path / "approvals.sqlite")
    audit = AuditLog(tmp_path / "audit.sqlite")
    security.configure(policy=Policy(), approvals=approvals, audit=audit)
    try:
        yield approvals, audit
    finally:
        security.reset()


def _pending(approvals: ApprovalStore, sql: str = "DELETE FROM users WHERE id = 1"):
    return approvals.create(
        connection_id="c1",
        engine="mysql",
        database="app",
        sql=sql,
        risk="write",
        tier="safe-write",
        reasons=("row-scoped delete",),
    )


class TestPolicyCommands:
    def test_validate_accepts_the_default(self) -> None:
        result = runner.invoke(app, ["policy", "validate"])
        assert result.exit_code == 0
        assert "valid" in result.output

    def test_show_prints_the_document(self) -> None:
        result = runner.invoke(app, ["policy", "show"])
        assert result.exit_code == 0
        payload = json.loads(result.output)
        assert payload["defaultTier"] == "read"

    def test_validate_rejects_a_broken_file(self, tmp_path) -> None:
        target = tmp_path / "policy.json"
        target.write_text('{"maxTier": "everything"}', encoding="utf-8")
        result = runner.invoke(app, ["policy", "validate", "--path", str(target)])
        assert result.exit_code == 1
        assert "ONV-SEC-002" in result.output

    def test_init_writes_a_template_and_refuses_to_clobber(self, tmp_path) -> None:
        target = tmp_path / ".opennavicat" / "policy.json"
        first = runner.invoke(app, ["policy", "init", "--path", str(target)])
        assert first.exit_code == 0
        assert target.is_file()
        second = runner.invoke(app, ["policy", "init", "--path", str(target)])
        assert second.exit_code == 1
        forced = runner.invoke(app, ["policy", "init", "--path", str(target), "--force"])
        assert forced.exit_code == 0

    def test_explain_is_human_readable(self) -> None:
        result = runner.invoke(app, ["policy", "explain"])
        assert result.exit_code == 0
        assert "approval required" in result.output


class TestApprovalCommands:
    def test_list_is_empty_by_default(self) -> None:
        result = runner.invoke(app, ["mcp", "approvals", "list"])
        assert result.exit_code == 0
        assert "no approval requests" in result.output

    def test_list_and_show_a_pending_request(self, cli_context) -> None:
        approvals, _ = cli_context
        approval = _pending(approvals)
        listed = runner.invoke(app, ["mcp", "approvals", "list", "--json"])
        assert listed.exit_code == 0
        payload = json.loads(listed.output)
        assert payload[0]["id"] == approval.id

        shown = runner.invoke(app, ["mcp", "approvals", "show", approval.id, "--json"])
        assert json.loads(shown.output)["status"] == "pending"

    def test_approve_then_deny_a_second_request(self, cli_context) -> None:
        approvals, _ = cli_context
        first = _pending(approvals)
        approved = runner.invoke(
            app,
            ["mcp", "approvals", "approve", first.id, "--yes", "--by", "alice"],
        )
        assert approved.exit_code == 0
        assert approvals.get(first.id).status == "approved"
        assert approvals.get(first.id).decided_by == "alice"

        second = _pending(approvals, sql="DELETE FROM users WHERE id = 2")
        denied = runner.invoke(
            app,
            ["mcp", "approvals", "deny", second.id, "--by", "bob", "--note", "no"],
        )
        assert denied.exit_code == 0
        assert approvals.get(second.id).status == "denied"

    def test_an_unknown_id_exits_non_zero(self) -> None:
        result = runner.invoke(app, ["mcp", "approvals", "show", "apr_missing"])
        assert result.exit_code == 1
        assert "unknown approval" in result.output


class TestAuditCommands:
    def test_list_after_an_event(self, cli_context) -> None:
        _, audit = cli_context
        audit.record(action="execute_query", decision="executed", sql="SELECT 1")
        result = runner.invoke(app, ["audit", "list", "--json"])
        assert result.exit_code == 0
        payload = json.loads(result.output)
        assert payload[0]["action"] == "execute_query"

    def test_verify_reports_an_intact_chain(self, cli_context) -> None:
        _, audit = cli_context
        audit.record(action="execute_query", decision="executed")
        result = runner.invoke(app, ["audit", "verify"])
        assert result.exit_code == 0
        assert "intact" in result.output

    def test_verify_fails_on_a_tampered_chain(self, cli_context, tmp_path) -> None:
        _, audit = cli_context
        audit.record(action="execute_query", decision="executed", sql="SELECT 1")
        audit.record(action="execute_query", decision="executed", sql="SELECT 2")
        raw = sqlite3.connect(str(tmp_path / "audit.sqlite"))
        raw.execute("UPDATE audit_events SET sql_text = 'DROP TABLE users' WHERE seq = 1")
        raw.commit()
        raw.close()

        result = runner.invoke(app, ["audit", "verify"])
        assert result.exit_code == 1
        assert "seq 1" in result.output

    def test_export_writes_jsonl(self, cli_context, tmp_path) -> None:
        _, audit = cli_context
        audit.record(action="execute_query", decision="executed")
        target = tmp_path / "out" / "audit.jsonl"
        result = runner.invoke(app, ["audit", "export", str(target)])
        assert result.exit_code == 0
        assert len(target.read_text(encoding="utf-8").strip().splitlines()) == 1
