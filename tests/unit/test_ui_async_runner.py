"""Tests for the GUI's worker bridge (``open_navicat.ui.async_runner``).

The widgets used to call the pool's private loop directly and to hand results
back with ``QTimer.singleShot`` from a worker thread.  These tests pin down
both halves of the replacement: the blocking helper still returns the
coroutine's value on the pool loop, and :class:`AsyncCall` delivers a worker
thread's result through Qt signals.
"""

from __future__ import annotations

import asyncio
import threading
import time

import conftest
import pytest

from open_navicat.ui.async_runner import AsyncCall, call_async, run_sync, ui_loop

#: ``AsyncCall`` is a ``QObject`` and reports through Qt signals, so the module
#: needs a real Qt.  With Qt mocked, even the non-``qtbot`` tests here would run
#: against a ``MagicMock`` base class and fail for the wrong reason.
pytestmark = pytest.mark.skipif(
    not conftest.QT_IS_REAL,
    reason="AsyncCall needs real PySide6 (QObject + signals)",
)


class TestBlockingHelper:
    def test_run_sync_returns_the_result(self) -> None:
        async def _coro():
            await asyncio.sleep(0)
            return 41

        assert run_sync(_coro()) == 41

    def test_run_sync_uses_the_pool_loop(self) -> None:
        """Connectors live on the pool loop, so the helper must not make its own."""
        seen = {}

        async def _coro():
            seen["loop"] = asyncio.get_running_loop()

        run_sync(_coro())
        assert seen["loop"] is ui_loop()

    def test_exceptions_propagate(self) -> None:
        async def _boom():
            raise ValueError("nope")

        with pytest.raises(ValueError, match="nope"):
            run_sync(_boom())


class TestCallAsync:
    def test_runs_on_a_worker_thread(self) -> None:
        main = threading.get_ident()
        future = call_async(threading.get_ident)
        assert future.result(timeout=10) != main

    def test_result_and_exception_are_carried_by_the_future(self) -> None:
        assert call_async(lambda: "ok").result(timeout=10) == "ok"
        with pytest.raises(KeyError):
            call_async(lambda: {}["missing"]).result(timeout=10)


class TestAsyncCall:
    def test_result_is_delivered_by_signal(self, qtbot) -> None:
        call = AsyncCall()
        with qtbot.waitSignal(call.succeeded, timeout=10_000) as blocker:
            call.start(lambda: {"rows": 3})
        assert blocker.args == [{"rows": 3}]
        assert call.running is False
        assert call.wait(5) == {"rows": 3}

    def test_failure_is_reported_as_text(self, qtbot) -> None:
        def boom():
            raise RuntimeError("connection lost")

        call = AsyncCall()
        with qtbot.waitSignal(call.failed, timeout=10_000) as blocker:
            call.start(boom)
        assert "connection lost" in blocker.args[0]
        assert call.running is False

    def test_cancel_drops_the_result(self, qtbot) -> None:
        release = threading.Event()

        def slow():
            release.wait(10)
            return "too late"

        call = AsyncCall()
        try:
            with qtbot.waitSignal(call.failed, timeout=10_000) as blocker:
                call.start(slow)
                assert call.running is True
                call.cancel()
        finally:
            release.set()
        assert blocker.args == ["cancelled"]

    def test_a_second_start_while_running_is_refused(self) -> None:
        started = threading.Event()
        release = threading.Event()

        def slow() -> None:
            started.set()
            release.wait(10)

        call = AsyncCall()
        call.start(slow)
        # Wait for the worker to actually be inside the call: checking before it
        # starts would test the scheduler, not the guard.
        assert started.wait(5), "the worker thread never started"
        try:
            assert call.running is True
            with pytest.raises(RuntimeError, match="already running"):
                call.start(slow)
        finally:
            release.set()
            call.wait(10)

    def test_a_finished_call_can_be_started_again(self, qtbot) -> None:
        results: list[str] = []
        call = AsyncCall()
        call.succeeded.connect(results.append)
        with qtbot.waitSignal(call.succeeded, timeout=10_000):
            call.start(lambda: "first")
        with qtbot.waitSignal(call.succeeded, timeout=10_000):
            call.start(lambda: "second")
        assert results == ["first", "second"]

    def test_the_slot_runs_on_the_gui_thread(self, qtbot) -> None:
        """The whole point: widget code must not run on the worker thread."""
        main = threading.get_ident()
        seen: dict[str, int] = {}

        call = AsyncCall()
        call.succeeded.connect(lambda _value: seen.setdefault("thread", threading.get_ident()))
        with qtbot.waitSignal(call.succeeded, timeout=10_000):
            call.start(lambda: time.sleep(0.01))
        assert seen["thread"] == main

    def test_a_superseded_call_does_not_report_its_result(self, qtbot) -> None:
        """A cancelled call that finishes later must not overwrite the new one."""
        release = threading.Event()
        old_done = threading.Event()
        results: list[str] = []

        def old() -> str:
            release.wait(10)
            old_done.set()
            return "old"

        call = AsyncCall()
        call.succeeded.connect(results.append)
        call.failed.connect(lambda message: results.append(f"failed:{message}"))

        call.start(old)
        call.cancel()
        with qtbot.waitSignal(call.succeeded, timeout=10_000):
            call.start(lambda: "new")

        release.set()
        assert old_done.wait(5), "the abandoned call never finished"
        qtbot.wait(100)
        assert "old" not in results
        assert results[-1] == "new"
