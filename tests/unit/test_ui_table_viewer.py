"""Regression tests for the table viewer's column naming and SQL preview.

* Header items carry a display-only type icon (``"Abc name"``, ``"# id"``).
  Reading that text as an identifier produced invalid SQL for edits, sorting and
  the copy actions, so every consumer must go through ``_column_name_at``.
* ``preview_sql`` planned the raw edit stack while ``_commit_batch`` merged it
  first, so a preview of two edits in one row showed only the last one while the
  commit wrote both.
"""

from __future__ import annotations

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication, QTableWidget  # noqa: E402

if not isinstance(QApplication, type):  # pragma: no cover - mocked environment
    pytest.skip("PySide6 is mocked in this environment", allow_module_level=True)

from open_navicat.ui.widgets import table_viewer as table_viewer_mod  # noqa: E402
from open_navicat.ui.widgets.grid_editor import ChangeKind, PendingChange  # noqa: E402


@pytest.fixture(scope="module")
def qt_app():
    """A QApplication is required before any widget can be constructed."""
    app = QApplication.instance() or QApplication([])
    yield app


def _bare_viewer(qt_app) -> table_viewer_mod.TableViewerWidget:
    """A viewer without ``__init__`` — these tests only exercise pure helpers."""
    viewer = table_viewer_mod.TableViewerWidget.__new__(table_viewer_mod.TableViewerWidget)
    viewer._table_widget = QTableWidget(0, 2)
    viewer._loaded_column_names = []
    return viewer


def test_column_name_ignores_the_header_type_icon(qt_app) -> None:
    viewer = _bare_viewer(qt_app)
    viewer._table_widget.setHorizontalHeaderLabels(["# id", "Abc name"])
    viewer._loaded_column_names = ["id", "name"]

    assert viewer._column_name_at(0) == "id"
    assert viewer._column_name_at(1) == "name"
    # Out of range falls back to the header text rather than raising.
    assert viewer._column_name_at(7) == ""


def _update(column: str, value: object) -> PendingChange:
    return PendingChange(
        kind=ChangeKind.UPDATE,
        table="users",
        database="app",
        key_columns=["id"],
        key_values={"id": 1},
        values={column: value},
    )


def test_preview_merges_edits_exactly_like_the_commit(qt_app, monkeypatch) -> None:
    viewer = _bare_viewer(qt_app)
    edits = [_update("a", 1), _update("b", 2)]
    monkeypatch.setattr(viewer, "_pending_changes", lambda: edits, raising=False)
    viewer._engine = lambda: "mysql"  # type: ignore[method-assign]

    captured: dict[str, list[PendingChange]] = {}

    def fake_plan(changes, engine="mysql"):
        captured["changes"] = list(changes)
        return []

    monkeypatch.setattr(table_viewer_mod, "plan_changes", fake_plan)

    assert viewer.preview_sql() == ""
    # Without the merge the preview kept only the last edit of the row.
    assert len(captured["changes"]) == 1
    assert captured["changes"][0].values == {"a": 1, "b": 2}
