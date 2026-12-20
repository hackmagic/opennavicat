"""Global conftest — mock PySide6 only when not installed (for CI without Qt).

When Qt is mocked, a widget can still be imported (the mock answers every
attribute), but no ``QApplication`` exists: pytest-qt's ``qapp`` fixture then
fails with ``isinstance(app, MagicMock)``.  GUI tests are therefore skipped on
such an interpreter instead of erroring — the code under test is the Qt layer,
and pretending it ran would be worse than saying it did not.
"""

from __future__ import annotations

import sys
from unittest.mock import MagicMock

import pytest

QT_IS_REAL = True

# ── Only mock PySide6 when it's not actually installed ──────────────────
try:
    import PySide6  # noqa: F401
except ImportError:
    QT_IS_REAL = False

    def _mock_module(name: str) -> MagicMock:
        m = MagicMock()
        m.__version__ = "6.11.0"  # pytest-qt needs __version__ on all Qt modules
        sys.modules[name] = m
        return m

    _pyside6 = MagicMock()
    _pyside6.__version__ = "6.11.0"
    sys.modules["PySide6"] = _pyside6

    # pytest-qt does `from PySide6 import QtCore` which goes through
    # attribute access, NOT sys.modules. Set as attrs on the parent mock.
    for _sub in (
        "QtCore",
        "QtWidgets",
        "QtGui",
        "QtNetwork",
        "QtSvg",
        "QtSvgWidgets",
        "QtPrintSupport",
        "QtConcurrent",
        "QtDBus",
        "QtXml",
    ):
        m = _mock_module(f"PySide6.{_sub}")
        setattr(_pyside6, _sub, m)

    # Sub-packages that fail to import with mocked PySide6
    sys.modules.setdefault("open_navicat.ui.widgets.model_designer", MagicMock())
    sys.modules.setdefault("open_navicat.ui.widgets.object_designer", MagicMock())

#: Fixtures that need a real Qt: pytest-qt cannot build an application on top
#: of a ``MagicMock``, so every test requesting one is skipped, not errored.
_QT_FIXTURES = frozenset({"qtbot", "qapp", "qtmodeltester"})


def pytest_collection_modifyitems(config, items) -> None:
    if QT_IS_REAL:
        return
    skip = pytest.mark.skip(
        reason="PySide6 is not installed for this interpreter, so Qt is mocked "
        "and pytest-qt cannot create a QApplication"
    )
    for item in items:
        if _QT_FIXTURES.intersection(getattr(item, "fixturenames", ())):
            item.add_marker(skip)
