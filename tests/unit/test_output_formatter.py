"""Tests for the CLI output formatter (open_navicat.utils.output_formatter).

Database values must never be interpreted as Rich markup: a cell such as
``[active]`` would be swallowed as a style tag and ``[/]`` would raise
``MarkupError`` and abort the command.
"""

from __future__ import annotations

import io

import pytest
from rich.console import Console

from open_navicat.utils import output_formatter


@pytest.fixture()
def captured(monkeypatch: pytest.MonkeyPatch) -> io.StringIO:
    """Route every formatter print into a plain-text buffer."""
    buffer = io.StringIO()
    monkeypatch.setattr(
        output_formatter,
        "_console",
        Console(file=buffer, force_terminal=False, color_system=None, width=200),
    )
    return buffer


def test_table_keeps_bracket_value(captured: io.StringIO) -> None:
    output_formatter.format_output([{"status": "[active]"}], format="table")
    assert "[active]" in captured.getvalue()


def test_table_does_not_raise_on_closing_tag(captured: io.StringIO) -> None:
    output_formatter.format_output([{"status": "[/]"}], format="table")
    assert "[/]" in captured.getvalue()


def test_table_keeps_bracket_column_name(captured: io.StringIO) -> None:
    output_formatter.format_output([{"[active]": 1}], format="table")
    assert "[active]" in captured.getvalue()


def test_table_keeps_markup_like_value_mixed_with_text(captured: io.StringIO) -> None:
    output_formatter.format_output([{"note": "see [bold] docs"}], format="table")
    assert "see [bold] docs" in captured.getvalue()


def test_table_still_renders_empty_marker(captured: io.StringIO) -> None:
    output_formatter.format_output([{"a": None, "b": ""}], format="table")
    out = captured.getvalue()
    assert "a" in out and "b" in out
    assert "-" in out


def test_json_keeps_bracket_value(captured: io.StringIO) -> None:
    output_formatter.format_output([{"status": "[active]"}], format="json")
    assert "[active]" in captured.getvalue()


def test_csv_keeps_bracket_value(captured: io.StringIO) -> None:
    output_formatter.format_output([{"status": "[active]"}], format="csv")
    assert "[active]" in captured.getvalue()


def test_markdown_keeps_bracket_value(captured: io.StringIO) -> None:
    output_formatter.format_output([{"status": "[active]"}], format="markdown")
    assert "[active]" in captured.getvalue()


def test_markdown_does_not_raise_on_closing_tag(captured: io.StringIO) -> None:
    output_formatter.format_output([{"status": "[/]"}], format="markdown")
    assert "[/]" in captured.getvalue()


def test_empty_rows_still_print_marker(captured: io.StringIO) -> None:
    output_formatter.format_output([], format="table")
    assert "(empty)" in captured.getvalue()
