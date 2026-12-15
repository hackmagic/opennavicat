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

import threading
import time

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
        self.database = "test"

    def current_database(self) -> str:
        return self.database

    async def use_database(self, database: str) -> None:
        self.database = database

    async def execute(self, sql: str, params=None) -> QueryResult:
        self.statements.append(sql)
        if self._on_thread_id is not None:
            self._on_thread_id()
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


def _wait_finished(widget, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while widget._executing and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.005)
    QApplication.processEvents()
    assert not widget._executing


def test_stop_click_during_run_cancels_without_rerun(qt_app, monkeypatch) -> None:
    """Stop while in flight cancels the cooperative token and never reruns."""
    widget = sql_editor_mod.SQLEditorWidget("conn-1")
    widget._editor.setPlainText("SELECT 1")

    def queue_stop_click() -> None:
        QTimer.singleShot(0, widget._btn_run.click)

    calls: list[str] = []

    def execute(cid, sql, **kwargs):
        calls.append(sql)
        queue_stop_click()
        return QueryResult(success=True, rows=[[1]])

    from open_navicat.services.query_engine import query_engine

    monkeypatch.setattr(query_engine, "execute", execute)
    monkeypatch.setattr(sql_editor_mod.connection_pool, "get", lambda _cid: object())
    widget._execute()
    _wait_finished(widget)

    assert calls == ["SELECT 1"]
    assert not widget._running


def test_execute_is_ignored_while_a_statement_is_in_flight(qt_app, monkeypatch) -> None:
    """A second trigger while the worker is busy must be ignored."""
    widget = sql_editor_mod.SQLEditorWidget("conn-1")
    widget._editor.setPlainText("SELECT 1")
    started = threading.Event()
    release = threading.Event()
    calls: list[str] = []

    def execute(cid, sql, **kwargs):
        calls.append(sql)
        started.set()
        release.wait(3)
        return QueryResult(success=True, rows=[[1]])

    from open_navicat.services.query_engine import query_engine

    monkeypatch.setattr(query_engine, "execute", execute)
    monkeypatch.setattr(sql_editor_mod.connection_pool, "get", lambda _cid: object())
    widget._execute()
    assert started.wait(3)
    widget._execute()
    release.set()
    _wait_finished(widget)

    assert calls == ["SELECT 1"]


def test_execute_all_confirms_before_running_any_statement(qt_app, monkeypatch) -> None:
    widget = sql_editor_mod.SQLEditorWidget("conn-1")
    widget._editor.setPlainText("SELECT 1; DROP TABLE users")
    fake = FakeConnector()
    monkeypatch.setattr(sql_editor_mod.connection_pool, "get", lambda _cid: fake)
    from open_navicat.ui.dialogs import confirm_sql_dialog

    asked: list[str] = []
    monkeypatch.setattr(
        confirm_sql_dialog,
        "ConfirmSQLDialog",
        lambda sql, parent=None: type("D", (), {"exec": lambda self: asked.append(sql) or 0})(),
    )
    widget._execute_all()
    assert asked == ["SELECT 1; DROP TABLE users"]
    assert fake.statements == []
    assert not widget._executing


def test_execute_selected_requires_confirmation(qt_app, monkeypatch) -> None:
    widget = sql_editor_mod.SQLEditorWidget("conn-1")
    widget._editor.setPlainText("DELETE FROM users")
    cursor = widget._editor.textCursor()
    cursor.select(cursor.SelectionType.Document)
    widget._editor.setTextCursor(cursor)
    fake = FakeConnector()
    monkeypatch.setattr(sql_editor_mod.connection_pool, "get", lambda _cid: fake)
    from open_navicat.ui.dialogs import confirm_sql_dialog

    asked: list[str] = []
    monkeypatch.setattr(
        confirm_sql_dialog,
        "ConfirmSQLDialog",
        lambda sql, parent=None: type("D", (), {"exec": lambda self: asked.append(sql) or 0})(),
    )
    widget._execute_selected()
    assert asked == ["DELETE FROM users"]
    assert fake.statements == []
    assert not widget._executing
