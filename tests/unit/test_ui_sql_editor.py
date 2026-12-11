"""Regression tests for the SQL editor's execution and painting paths.

Two defects are pinned here:

* The Run/Stop button toggled on ``_running`` alone.  Statements run
  synchronously on the Qt thread, so a click made while one was in flight was
  delivered only after it returned — by which time ``_running`` was already
  ``False`` and the handler ran the same statement a second time.
* ``_highlight_current_line`` imported ``QTextEdit`` from ``QtGui`` (it lives in
  ``QtWidgets``) and called a non-existent ``selectedTexts()``, so every cursor
  move raised; the line-number gutter and the fold gutter called
  ``QTextBlock.blockBoundingRect()``, which PySide6 does not expose.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtCore import QRect, QTimer  # noqa: E402
from PySide6.QtGui import QPaintEvent  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

if not isinstance(QApplication, type):  # pragma: no cover - mocked environment
    pytest.skip("PySide6 is mocked in this environment", allow_module_level=True)

from open_navicat.models import ColumnMeta, QueryResult  # noqa: E402
from open_navicat.ui.widgets import sql_editor as sql_editor_mod  # noqa: E402


@pytest.fixture(scope="module")
def qt_app():
    """A QApplication is required before any widget can be constructed."""
    app = QApplication.instance() or QApplication([])
    yield app


class FakeConnector:
    """Records every statement, and can queue a click while one is running."""

    def __init__(self, on_thread_id=None) -> None:
        self.statements: list[str] = []
        self._on_thread_id = on_thread_id

    async def execute(self, sql: str, params=None) -> QueryResult:
        self.statements.append(sql)
        if sql.startswith("SELECT CONNECTION_ID"):
            if self._on_thread_id is not None:
                self._on_thread_id()
            return QueryResult(
                success=True,
                columns=[ColumnMeta(name="id", data_type="int")],
                rows=[[1]],
            )
        if sql.startswith("EXPLAIN"):
            return QueryResult(
                success=True,
                columns=[ColumnMeta(name="plan", data_type="text")],
                rows=[["seq scan"]],
            )
        return QueryResult(
            success=True,
            columns=[ColumnMeta(name="n", data_type="int")],
            rows=[[1]],
        )


def test_highlight_current_line_does_not_raise(qt_app) -> None:
    """Cursor movement must not raise — it used to fail on a bad Qt import."""
    widget = sql_editor_mod.SQLEditorWidget("conn-1")
    widget._editor.setPlainText("SELECT (1)\nSELECT 2")

    widget._highlight_current_line()  # raised ImportError / AttributeError before

    cursor = widget._editor.textCursor()
    cursor.setPosition(7)  # inside the bracket pair
    widget._editor.setTextCursor(cursor)
    assert widget._bracket_match_extra_selection() is not None


def test_line_number_area_paints_without_attribute_error(qt_app) -> None:
    """The gutter must paint every visible block, not just the first one."""
    widget = sql_editor_mod.SQLEditorWidget("conn-1")
    widget._editor.setPlainText("SELECT 1\nSELECT 2\nSELECT 3\nSELECT 4")

    widget.line_number_area_paint_event(QPaintEvent(QRect(0, 0, 40, 400)))


def test_stop_click_queued_during_run_does_not_rerun_the_statement(qt_app, monkeypatch) -> None:
    """A Stop click made mid-statement must never start a second execution."""
    widget = sql_editor_mod.SQLEditorWidget("conn-1")
    widget._editor.setPlainText("SELECT 1")

    def queue_stop_click() -> None:
        # Queued while the statement blocks the Qt thread, so it can only be
        # delivered by the drain in ``_end_execution``.
        QTimer.singleShot(0, widget._btn_run.click)

    fake = FakeConnector(on_thread_id=queue_stop_click)
    monkeypatch.setattr(sql_editor_mod.connection_pool, "get", lambda _cid: fake)

    widget._execute()

    assert fake.statements.count("SELECT 1") == 1
    assert not widget._executing
    assert not widget._running


def test_execute_is_ignored_while_a_statement_is_in_flight(qt_app, monkeypatch) -> None:
    """Re-entering ``_execute`` during a run must be a no-op."""
    widget = sql_editor_mod.SQLEditorWidget("conn-1")
    widget._editor.setPlainText("SELECT 1")

    reentered: list[str] = []

    def reenter() -> None:
        reentered.append("clicked")
        widget._execute()  # a second trigger arriving mid-run

    fake = FakeConnector(on_thread_id=reenter)
    monkeypatch.setattr(sql_editor_mod.connection_pool, "get", lambda _cid: fake)

    widget._execute()

    assert reentered == ["clicked"]
    assert fake.statements.count("SELECT 1") == 1
