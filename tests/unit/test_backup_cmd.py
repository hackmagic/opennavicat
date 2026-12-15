"""Unit tests for the backup CLI commands."""

from __future__ import annotations

import subprocess
from unittest.mock import Mock, patch

from typer.testing import CliRunner

from open_navicat.cli.backup_cmd import backup_app
from open_navicat.services.backup_service import BackupTimeoutError

runner = CliRunner()


def _patch_cli() -> object:
    """Neutralise the connection lookup of the backup commands."""
    return (
        patch("open_navicat.cli.backup_cmd._resolve_conn", return_value="cid"),
        patch("open_navicat.cli.backup_cmd._get_conn_info", return_value=Mock()),
    )


def test_backup_create_reports_timeout_without_traceback() -> None:
    resolve, get_info = _patch_cli()
    with (
        resolve,
        get_info,
        patch(
            "open_navicat.services.backup_service.backup_service.create_backup",
            side_effect=BackupTimeoutError("mysqldump timed out after 3600s"),
        ),
    ):
        result = runner.invoke(backup_app, ["create", "testdb"])

    assert result.exit_code == 1
    assert "timed out" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_backup_create_reports_raw_subprocess_timeout() -> None:
    resolve, get_info = _patch_cli()
    with (
        resolve,
        get_info,
        patch(
            "open_navicat.services.backup_service.backup_service.create_backup",
            side_effect=subprocess.TimeoutExpired(cmd="mysqldump", timeout=3600),
        ),
    ):
        result = runner.invoke(backup_app, ["create", "testdb"])

    assert result.exit_code == 1
    assert "timed out" in result.output.lower()


def test_backup_restore_reports_timeout_without_traceback() -> None:
    resolve, get_info = _patch_cli()
    with (
        resolve,
        get_info,
        patch(
            "open_navicat.services.backup_service.backup_service.restore_backup",
            side_effect=BackupTimeoutError("mysql restore timed out after 7200s"),
        ),
    ):
        result = runner.invoke(backup_app, ["restore", "testdb", "backup.sql"])

    assert result.exit_code == 1
    assert "timed out" in result.output
