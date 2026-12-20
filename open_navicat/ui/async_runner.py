"""One place for running work off the Qt GUI thread.

Two different problems live at this boundary, so there are two helpers:

* **Coroutines bound to the connection pool.**  The pool owns a single event
  loop that it pumps with ``run_until_complete``; a connector opened through
  it (aiosqlite, asyncpg, ...) is bound to that loop and cannot be awaited from
  another one.  :func:`run_sync` is the only correct way to drive such a
  coroutine, and it blocks the caller — exactly what the ~90 inline
  ``_get_loop().run_until_complete(...)`` calls did.  Keeping it here means the
  dependency on the pool's private loop lives in one file.
* **Synchronous work that does not touch a pooled connector** — an HTTP call to
  the LLM, an export, a file scan.  :class:`AsyncCall` runs it in a worker
  thread and reports back through Qt signals.

Signals, not ``QTimer.singleShot``: a single-shot timer is created in the
*calling* thread, and creating one off the GUI thread is unsupported.  Qt
resolves ``AutoConnection`` to a queued connection when the emitting and
receiving threads differ, so a slot connected to :class:`AsyncCall` always runs
on the GUI thread where it may touch widgets.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Callable, Coroutine
from concurrent.futures import Future
from functools import partial
from typing import Any, TypeVar

from PySide6.QtCore import QObject, Signal

_log = logging.getLogger(__name__)

_T = TypeVar("_T")


def ui_loop() -> asyncio.AbstractEventLoop:
    """The event loop the connection pool runs its connectors on."""
    from open_navicat.dal.connection_pool import _get_loop

    return _get_loop()


def run_sync(coro: Coroutine[Any, Any, _T]) -> _T:
    """Run a pool-bound coroutine to completion and return its result.

    This blocks the calling thread.  Use it for connector calls (metadata
    listing, a query driven by a modal dialog) and prefer :class:`AsyncCall`
    for anything slow that does not need a pooled connector.
    """
    return ui_loop().run_until_complete(coro)


def call_async(fn: Callable[[], _T]) -> Future[_T]:
    """Run a blocking callable in a worker thread; returns its future.

    The thread is a *daemon* on purpose: a hung HTTP call must not keep the
    process alive at exit (the previous inline ``threading.Thread`` was a
    daemon for exactly this reason, and ``ThreadPoolExecutor``'s threads are
    not).
    """
    future: Future[_T] = Future()

    def runner() -> None:
        if not future.set_running_or_notify_cancel():
            return  # cancelled before it started
        try:
            future.set_result(fn())
        except BaseException as exc:  # noqa: BLE001 - handed to the caller
            future.set_exception(exc)

    threading.Thread(target=runner, name="opennavicat-ui", daemon=True).start()
    return future


class AsyncCall(QObject):
    """Run one blocking callable off the GUI thread and report back safely.

    Usage from a widget::

        self._call = AsyncCall(self)          # keep a reference alive
        self._call.succeeded.connect(self._show_answer)
        self._call.failed.connect(self._show_error)
        self._call.start(lambda: ai_service.nl2sql(prompt, schema))

    The callable must be thread-safe on its own terms: it may touch the
    network, the filesystem or a *dedicated* connector, but not a widget and
    not a connector owned by the pool loop (use :func:`run_sync` for those).
    """

    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._future: Future[Any] | None = None
        self._cancelled = False
        #: Bumped on every start so a superseded call cannot report its result.
        self._generation = 0

    # ---- state -------------------------------------------------------------

    @property
    def running(self) -> bool:
        """True while a call is in flight and still wanted.

        A cancelled call keeps running in its thread, but its result will be
        dropped, so it no longer counts as "running" and a new call may
        replace it.
        """
        return self._future is not None and not self._future.done() and not self._cancelled

    # ---- actions -----------------------------------------------------------

    def start(self, fn: Callable[[], Any]) -> None:
        """Start ``fn`` in a worker thread."""
        if self.running:
            raise RuntimeError("this AsyncCall is already running")
        self._cancelled = False
        self._generation += 1
        generation = self._generation
        future: Future[Any] = call_async(fn)
        self._future = future
        future.add_done_callback(partial(self._on_done, generation))

    def cancel(self) -> None:
        """Abandon the result and tell the caller right away.

        A thread cannot be interrupted, so the work still runs to completion;
        its result is dropped.  ``failed('cancelled')`` is emitted immediately
        so a dialog that is closing can react without waiting for the thread.
        """
        if self._future is not None and not self._future.done():
            self._cancelled = True
            self.failed.emit("cancelled")

    def wait(self, timeout: float | None = None) -> Any:
        """Block until the call finishes (tests and modal flows only)."""
        if self._future is None:
            return None
        return self._future.result(timeout)

    # ---- internals ---------------------------------------------------------

    def _on_done(self, generation: int, future: Future[Any]) -> None:
        # Runs on the worker thread: emit signals only, never touch widgets.
        if generation != self._generation or self._cancelled:
            return  # cancelled, or a newer call replaced this one
        if future.cancelled():
            self.failed.emit("cancelled")
            return
        exc = future.exception()
        if exc is not None:
            _log.warning("background GUI call failed: %s", exc, exc_info=True)
            self.failed.emit(str(exc) or type(exc).__name__)
            return
        self.succeeded.emit(future.result())
