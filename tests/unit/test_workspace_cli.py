"""CLI tests for ``opennavicat workspace``."""

from __future__ import annotations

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
    security.configure(
        policy=Policy(),
        approvals=ApprovalStore(tmp_path / "approvals.sqlite"),
        audit=AuditLog(tmp_path / "audit.sqlite"),
    )
    try:
        yield tmp_path
    finally:
        security.reset()


class TestInit:
    def test_init_scaffolds_policy_migrations_and_readme(self, tmp_path) -> None:
        target = tmp_path / ".opennavicat"
        result = runner.invoke(app, ["workspace", "init", "--dir", str(target)])
        assert result.exit_code == 0
        assert (target / "policy.json").is_file()
        assert (target / "migrations").is_dir()
        readme = (target / "README.md").read_text(encoding="utf-8")
        assert "policy.json" in readme
        assert "approvals.sqlite" in readme

    def test_init_does_not_clobber_an_existing_policy(self, tmp_path) -> None:
        target = tmp_path / ".opennavicat"
        target.mkdir()
        (target / "policy.json").write_text('{"maxTier": "read"}', encoding="utf-8")
        result = runner.invoke(app, ["workspace", "init", "--dir", str(target)])
        assert result.exit_code == 0
        assert '"maxTier": "read"' in (target / "policy.json").read_text(encoding="utf-8")

    def test_init_force_overwrites(self, tmp_path) -> None:
        target = tmp_path / ".opennavicat"
        target.mkdir()
        (target / "policy.json").write_text('{"maxTier": "read"}', encoding="utf-8")
        result = runner.invoke(app, ["workspace", "init", "--dir", str(target), "--force"])
        assert result.exit_code == 0
        assert '"defaultTier"' in (target / "policy.json").read_text(encoding="utf-8")


class TestStatus:
    def test_status_reports_an_empty_workspace(self, tmp_path) -> None:
        target = tmp_path / ".opennavicat"
        target.mkdir()
        result = runner.invoke(app, ["workspace", "status", "--dir", str(target)])
        assert result.exit_code == 0
        assert "MISSING" in result.output
        assert "migrations: 0" in result.output

    def test_status_reports_a_present_workspace(self, tmp_path) -> None:
        target = tmp_path / ".opennavicat"
        runner.invoke(app, ["workspace", "init", "--dir", str(target)])
        result = runner.invoke(app, ["workspace", "status", "--dir", str(target)])
        assert result.exit_code == 0
        assert "present" in result.output
        assert "intact" in result.output
