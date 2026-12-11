"""Tests for connection teardown on process exit.

An open connector keeps a non-daemon worker thread alive (aiosqlite starts one
per connection) and CPython joins non-daemon threads *before* it runs atexit
handlers, so a GUI that never closed its connections hung on exit instead of
terminating.
"""

from __future__ import annotations

import pytest

from open_navicat.dal.connection_pool import (
    close_open_connections,
    connection_pool,
)


class _FakeConnector:
    """Minimal connector: the pool only calls ``disconnect()`` on teardown."""

    def __init__(self, *, fail: bool = False) -> None:
        self.disconnected = False
        self._fail = fail

    async def disconnect(self) -> None:
        if self._fail:
            raise RuntimeError("disconnect failed")
        self.disconnected = True


@pytest.fixture(autouse=True)
def _clean_pool():
    """Keep the module-level pool empty around every test."""
    connection_pool._connectors.clear()
    connection_pool._tunnels.clear()
    yield
    connection_pool._connectors.clear()
    connection_pool._tunnels.clear()


class TestCloseOpenConnections:
    def test_closes_every_pooled_connection(self) -> None:
        first = _FakeConnector()
        second = _FakeConnector()
        connection_pool._connectors["a"] = first  # type: ignore[assignment]
        connection_pool._connectors["b"] = second  # type: ignore[assignment]

        close_open_connections()

        assert first.disconnected is True
        assert second.disconnected is True
        assert connection_pool.active_connections == []

    def test_is_a_noop_without_connections(self) -> None:
        close_open_connections()
        assert connection_pool.active_connections == []

    def test_never_raises_when_disconnect_fails(self) -> None:
        connection_pool._connectors["bad"] = _FakeConnector(fail=True)  # type: ignore[assignment]

        # The pool already swallows a failing disconnect; the helper must not
        # turn a teardown problem into a crash on the way out.
        close_open_connections()

        assert connection_pool.active_connections == []


class TestGuiExitPath:
    def test_main_window_close_event_closes_connections(self) -> None:
        pytest.importorskip("PySide6")
        from PySide6.QtWidgets import QApplication

        if not isinstance(QApplication, type):  # pragma: no cover - mocked env
            pytest.skip("PySide6 is mocked in this environment")

        from open_navicat.ui.main_window import MainWindow

        app = QApplication.instance() or QApplication([])
        assert app is not None

        connector = _FakeConnector()
        connection_pool._connectors["gui"] = connector  # type: ignore[assignment]

        window = MainWindow()
        try:
            window.close()
        finally:
            window.deleteLater()

        assert connector.disconnected is True
        assert connection_pool.active_connections == []
