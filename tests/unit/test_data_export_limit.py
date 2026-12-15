"""``data export --limit`` must cap the exported rows.

The exporter fetched a full batch (1000 rows by default) and only checked the
limit *after* the page was written, so ``--limit 10`` wrote 1000 rows to the
file.
"""

from __future__ import annotations

import re
from types import SimpleNamespace
from unittest.mock import patch

from typer.testing import CliRunner

from open_navicat.cli.data_cmd import data_app
from open_navicat.dal.connection_pool import connection_pool
from open_navicat.models.query_result import ColumnMeta, QueryResult

runner = CliRunner()


def _fake_execute(calls: list[str], available: int):
    """A connector that answers like a table with ``available`` rows."""

    def execute(cid: str, sql: str) -> QueryResult:
        calls.append(sql)
        limit_match = re.search(r"LIMIT\s+(\d+)", sql, re.IGNORECASE)
        offset_match = re.search(r"OFFSET\s+(\d+)", sql, re.IGNORECASE)
        limit = int(limit_match.group(1)) if limit_match else None
        offset = int(offset_match.group(1)) if offset_match else 0
        window = list(range(offset, available))
        if limit is not None:
            window = window[:limit]
        return QueryResult(
            success=True,
            columns=[ColumnMeta(name="id", data_type="INT")],
            rows=[[value] for value in window],
            row_count=len(window),
        )

    return execute


def _run_export(tmp_path, limit: int, available: int = 1000):
    calls: list[str] = []
    output = tmp_path / "out.csv"
    connector = SimpleNamespace(_info=SimpleNamespace(engine="mysql"))
    with (
        patch("open_navicat.cli.data_cmd._resolve_conn", return_value="conn-1"),
        patch(
            "open_navicat.cli.data_cmd.query_engine.execute",
            side_effect=_fake_execute(calls, available),
        ),
        patch.object(connection_pool, "get", return_value=connector),
    ):
        result = runner.invoke(
            data_app,
            ["export", "db.t", "--output", str(output), "--limit", str(limit)],
        )
    return result, output, calls


def test_export_limit_caps_the_written_rows(tmp_path) -> None:
    result, output, _calls = _run_export(tmp_path, limit=10)

    assert result.exit_code == 0, result.output
    lines = output.read_text(encoding="utf-8-sig").strip().splitlines()
    # One header line plus the 10 requested rows.
    assert len(lines) == 11
    assert "Exported 10 rows" in result.output


def test_export_limit_asks_the_database_for_no_more_than_needed(tmp_path) -> None:
    _result, _output, calls = _run_export(tmp_path, limit=10)

    assert calls, "no query was executed"
    # The page size has to shrink to the remaining rows, otherwise the
    # database hands back a full batch and the file grows past the limit.
    assert re.search(r"LIMIT\s+10\b", calls[0])


def test_export_without_limit_writes_everything(tmp_path) -> None:
    result, output, _calls = _run_export(tmp_path, limit=0, available=25)

    assert result.exit_code == 0, result.output
    lines = output.read_text(encoding="utf-8-sig").strip().splitlines()
    assert len(lines) == 26
    assert "Exported 25 rows" in result.output
