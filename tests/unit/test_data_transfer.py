"""The data-transfer worker must own its event loop and its connectors.

It used to drive the connection pool's loop from the worker thread.  asyncio
loops belong to the thread that runs them, so as soon as the GUI executed a
query while a transfer was in flight the transfer hit "This event loop is
already running" (or silently used a connection owned by another loop).
"""

from __future__ import annotations

import importlib
import threading

import pytest

pytest.importorskip("PySide6")

from open_navicat.models.connection import ConnectionInfo  # noqa: E402
from open_navicat.models.query_result import ColumnMeta, QueryResult  # noqa: E402
from open_navicat.ui.widgets import data_transfer as data_transfer_mod  # noqa: E402

# ``open_navicat.services.metadata_service`` resolves to the singleton when it
# is imported as an attribute, so the module itself has to be fetched by name.
metadata_service_mod = importlib.import_module("open_navicat.services.metadata_service")

if not isinstance(data_transfer_mod._TransferWorker, type):  # pragma: no cover
    pytest.skip("PySide6 is mocked in this environment", allow_module_level=True)


class _FakeConnector:
    """Connector double that records where it was used."""

    instances: list[_FakeConnector] = []

    def __init__(self, info: ConnectionInfo) -> None:
        self.info = info
        self.connected = False
        self.disconnected = False
        self.thread_ids: list[int] = []
        self.statements: list[str] = []
        self.fail_connect = False
        self.fail_execute = False
        _FakeConnector.instances.append(self)

    async def connect(self) -> bool:
        self.thread_ids.append(threading.get_ident())
        self.connected = True
        return not self.fail_connect

    async def disconnect(self) -> None:
        self.thread_ids.append(threading.get_ident())
        self.disconnected = True

    async def execute(self, sql: str, params: tuple | None = None) -> QueryResult:
        self.thread_ids.append(threading.get_ident())
        self.statements.append(sql)
        if self.fail_execute:
            raise RuntimeError("boom")
        return QueryResult(
            success=True,
            columns=[ColumnMeta(name="id", data_type="INT")],
            rows=[[1]],
            row_count=1,
        )


@pytest.fixture(autouse=True)
def _reset() -> None:
    _FakeConnector.instances.clear()


def _worker(monkeypatch: pytest.MonkeyPatch, tables: list[str] | None = None) -> object:
    monkeypatch.setattr(
        data_transfer_mod.connection_manager,
        "get_saved",
        lambda cid: ConnectionInfo(id=cid, name=cid, host="db", engine="mysql"),
    )
    monkeypatch.setattr(
        data_transfer_mod, "get_connector_class", lambda engine: _FakeConnector
    )
    # The pool's loop must never be touched by the transfer.
    monkeypatch.setattr(
        metadata_service_mod,
        "_pool_loop",
        lambda: pytest.fail("the pool's event loop was used from the worker"),
    )
    return data_transfer_mod._TransferWorker(
        src_id="src",
        tgt_id="tgt",
        src_db="db1",
        tgt_db="db2",
        tables=tables if tables is not None else ["t1"],
        opts={"structure": False, "data": True, "batch_size": 100},
    )


class TestWorkerExecution:
    def test_worker_opens_its_own_connectors_and_closes_them(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        worker = _worker(monkeypatch)
        errors: list[list[str]] = []
        worker.finished.connect(lambda total, errs: errors.append(errs))

        worker.run()

        assert len(_FakeConnector.instances) == 2
        for connector in _FakeConnector.instances:
            assert connector.connected is True
            assert connector.disconnected is True
        assert errors == [[]]

    def test_worker_never_drives_the_pool_loop(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        worker = _worker(monkeypatch)
        worker.run()

        # The pool's loop getter must not have been used at all.
        connection_pool_mod = importlib.import_module("open_navicat.dal.connection_pool")
        monkeypatch.setattr(
            connection_pool_mod,
            "_get_loop",
            lambda: pytest.fail("the pool's event loop was used from the worker"),
        )
        assert worker._loop is None  # the worker's own loop was closed

    def test_data_is_copied_through_the_workers_connectors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        worker = _worker(monkeypatch)
        worker.run()

        source, target = _FakeConnector.instances
        assert any("SELECT" in sql for sql in source.statements)
        assert any("INSERT" in sql for sql in target.statements)

    def test_a_failing_connection_is_reported_not_swallowed(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        worker = _worker(monkeypatch)

        def factory(engine: str) -> type[_FakeConnector]:
            class _Failing(_FakeConnector):
                def __init__(self, info: ConnectionInfo) -> None:
                    super().__init__(info)
                    self.fail_connect = True

            return _Failing

        monkeypatch.setattr(data_transfer_mod, "get_connector_class", factory)
        errors: list[list[str]] = []
        worker.finished.connect(lambda total, errs: errors.append(errs))

        worker.run()

        assert errors and errors[0], "the connection failure was not reported"
        assert "could not connect" in errors[0][0]

    def test_connectors_are_closed_even_when_a_statement_fails(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        worker = _worker(monkeypatch)

        def factory(engine: str) -> type[_FakeConnector]:
            class _Failing(_FakeConnector):
                def __init__(self, info: ConnectionInfo) -> None:
                    super().__init__(info)
                    self.fail_execute = True

            return _Failing

        monkeypatch.setattr(data_transfer_mod, "get_connector_class", factory)
        errors: list[list[str]] = []
        worker.finished.connect(lambda total, errs: errors.append(errs))

        worker.run()

        assert errors and errors[0]
        for connector in _FakeConnector.instances:
            assert connector.disconnected is True
