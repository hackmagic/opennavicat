"""The Qt fixture guard in ``tests/unit/conftest.py``.

Python 3.14 has no PySide6 wheel yet, so CI mocks Qt and pytest-qt cannot build
a ``QApplication``: every GUI test errored at setup.  The conftest now skips
those tests on such an interpreter, which is only useful if the hook actually
marks them — hence this test, which exercises the hook directly.
"""

from __future__ import annotations

from typing import Any

import conftest


class _Item:
    """The part of a pytest item the hook touches."""

    def __init__(self, fixturenames: tuple[str, ...]) -> None:
        self.fixturenames = fixturenames
        self.markers: list[Any] = []

    def add_marker(self, marker: Any) -> None:
        self.markers.append(marker)


def test_gui_tests_are_skipped_when_qt_is_mocked(monkeypatch) -> None:
    monkeypatch.setattr(conftest, "QT_IS_REAL", False)
    items = [_Item(("qtbot",)), _Item(("qapp",)), _Item(("tmp_path",))]
    conftest.pytest_collection_modifyitems(None, items)
    assert len(items[0].markers) == 1
    assert len(items[1].markers) == 1
    assert items[2].markers == []


def test_nothing_is_skipped_when_qt_is_real(monkeypatch) -> None:
    monkeypatch.setattr(conftest, "QT_IS_REAL", True)
    items = [_Item(("qtbot",))]
    conftest.pytest_collection_modifyitems(None, items)
    assert items[0].markers == []
