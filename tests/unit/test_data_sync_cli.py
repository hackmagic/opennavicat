"""CLI behaviour of ``data compare`` / ``data sync`` when the comparison fails.

The comparison used to return an empty result when a query failed, so the
command reported "✓ Tables are in sync!" for a PostgreSQL table it had never
actually read.  A failed comparison must now surface the error instead.
"""

from __future__ import annotations

from unittest.mock import patch

from typer.testing import CliRunner

from open_navicat.cli.data_cmd import data_app
from open_navicat.errors import ConfigError, QueryExecutionError
from open_navicat.services.data_sync_engine import data_sync_engine

runner = CliRunner()


def _invoke(args: list[str], error: Exception):
    with patch("open_navicat.cli.data_cmd._resolve_conn", return_value="conn-1"):
        with patch.object(data_sync_engine, "compare_tables", side_effect=error):
            return runner.invoke(data_app, args)


def test_data_compare_reports_a_failed_query() -> None:
    result = _invoke(
        ["compare", "c1:db.t", "c2:db.t"],
        QueryExecutionError("reading columns of 't' failed: relation \"t\" does not exist"),
    )
    assert result.exit_code == 2
    assert "ONV-QRY-001" in result.output
    assert "does not exist" in result.output
    assert "in sync" not in result.output


def test_data_sync_reports_a_failed_query() -> None:
    result = _invoke(
        ["sync", "c1:db.t", "c2:db.t"],
        QueryExecutionError("reading columns of 't' failed: permission denied"),
    )
    assert result.exit_code == 2
    assert "ONV-QRY-001" in result.output
    assert "permission denied" in result.output
    assert "already in sync" not in result.output


def test_data_compare_reports_a_missing_primary_key() -> None:
    result = _invoke(
        ["compare", "c1:db.t", "c2:db.t"],
        ConfigError("table 't' has no primary key: a row-level comparison needs a unique key"),
    )
    assert result.exit_code == 2
    assert "ONV-CFG-001" in result.output
    assert "primary key" in result.output
