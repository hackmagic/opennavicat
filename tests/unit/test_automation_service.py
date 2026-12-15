"""Unit tests for AutomationService."""

from __future__ import annotations

import logging
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from open_navicat.models.connection import ConnectionInfo
from open_navicat.services.automation_service import AutomationService, automation_service


class TestAutomationService:
    def setup_method(self) -> None:
        self._svc = AutomationService()
        self._svc._scheduler = MagicMock()

    def test_singleton(self) -> None:
        assert automation_service is not None

    def test_start(self) -> None:
        self._svc._scheduler.running = False
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            mock_db.list_jobs.return_value = []
            self._svc.start()
            self._svc.scheduler.start.assert_called_once()

    def test_stop_when_running(self) -> None:
        self._svc._scheduler.running = True
        self._svc.stop()
        self._svc.scheduler.shutdown.assert_called_once_with(wait=False)

    def test_stop_when_not_running(self) -> None:
        self._svc._scheduler.running = False
        self._svc.stop()
        self._svc.scheduler.shutdown.assert_not_called()

    def test_add_backup_job(self) -> None:
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            job = self._svc.add_backup_job("nightly", "c1", "prod")
            assert job["name"] == "nightly"
            assert job["job_type"] == "backup"
            assert job["connection_id"] == "c1"
            assert "id" in job
            mock_db.save_job.assert_called_once()

    def test_add_backup_job_disabled(self) -> None:
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            job = self._svc.add_backup_job("off", "c1", "db", enabled=False)
            assert job["enabled"] is False
            mock_db.save_job.assert_called_once()

    def test_add_query_job(self) -> None:
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            job = self._svc.add_query_job("q1", "c1", "SELECT 1")
            assert job["job_type"] == "query"
            mock_db.save_job.assert_called_once()

    def test_add_sync_job(self) -> None:
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            job = self._svc.add_sync_job("sync1", "c1", "src", "tgt")
            assert job["job_type"] == "sync"
            mock_db.save_job.assert_called_once()

    def test_list_jobs(self) -> None:
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            mock_db.list_jobs.return_value = [{"id": "j1", "name": "test"}]
            jobs = self._svc.list_jobs()
            assert len(jobs) == 1
            assert jobs[0]["id"] == "j1"

    def test_remove_job(self) -> None:
        self._svc._scheduler.running = True
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            self._svc.remove_job("j1")
            self._svc._scheduler.remove_job.assert_called_once_with("j1")
            mock_db.delete_job.assert_called_once_with("j1")

    def test_remove_job_not_running(self) -> None:
        self._svc._scheduler.running = False
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            self._svc.remove_job("j1")
            self._svc._scheduler.remove_job.assert_not_called()
            mock_db.delete_job.assert_called_once_with("j1")

    def test_get_job(self) -> None:
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            mock_db.get_job.return_value = {"id": "j1"}
            assert self._svc.get_job("j1") == {"id": "j1"}

    def test_enable_job(self) -> None:
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            mock_db.get_job.return_value = {"id": "j1", "enabled": False}
            self._svc.enable_job("j1", True)
            mock_db.save_job.assert_called_once()
            saved = mock_db.save_job.call_args[0][0]
            assert saved["enabled"] is True

    def test_enable_job_nonexistent(self) -> None:
        with patch("open_navicat.services.automation_service.local_db") as mock_db:
            mock_db.get_job.return_value = None
            self._svc.enable_job("j1", True)
            mock_db.save_job.assert_not_called()

    def test_scheduler_lazy_init(self) -> None:
        svc = AutomationService()
        assert svc._scheduler is None
        sched = svc.scheduler
        assert sched is not None
        assert svc._scheduler is sched


class _RecordingConnector:
    """Connector double that records every statement it is asked to run."""

    def __init__(self, engine: str = "mysql") -> None:
        self._info = SimpleNamespace(engine=engine, database="db")
        self.statements: list[str] = []

    def execute(self, sql, params=None):
        self.statements.append(sql)
        return SimpleNamespace(success=True, row_count=1, error_message="")


class TestSchedulingFailures:
    """A broken cron expression and a refused job need different fixes."""

    def setup_method(self) -> None:
        self._svc = AutomationService()
        self._svc._scheduler = MagicMock()

    def _job(self, cron_expr: str) -> dict:
        return {"id": "j1", "job_type": "backup", "cron_expr": cron_expr}

    def test_invalid_cron_is_reported_as_a_cron_problem(self, caplog) -> None:
        with caplog.at_level(logging.WARNING, logger="open_navicat.services.automation_service"):
            self._svc._schedule_job(self._job("not a cron expression"))
        assert "Invalid cron expression" in caplog.text
        self._svc.scheduler.add_job.assert_not_called()

    def test_cron_with_the_wrong_number_of_fields_is_reported(self, caplog) -> None:
        with caplog.at_level(logging.WARNING, logger="open_navicat.services.automation_service"):
            self._svc._schedule_job(self._job("0 2 * *"))
        assert "Invalid cron expression" in caplog.text
        self._svc.scheduler.add_job.assert_not_called()

    def test_a_refused_job_is_reported_as_a_scheduling_problem(self, caplog) -> None:
        self._svc.scheduler.add_job.side_effect = RuntimeError("scheduler is not running")
        with caplog.at_level(logging.WARNING, logger="open_navicat.services.automation_service"):
            self._svc._schedule_job(self._job("0 2 * * *"))
        assert "Failed to schedule job j1" in caplog.text
        # The cron expression was fine -- it must not be reported as the cause.
        assert "Invalid cron expression" not in caplog.text

    def test_a_valid_cron_is_registered(self) -> None:
        self._svc._schedule_job(self._job("0 2 * * *"))
        self._svc.scheduler.add_job.assert_called_once()


class TestQueryJobDatabaseQuoting:
    """The database name is an identifier, not a fragment of SQL."""

    def _statements(self, engine: str, database: str) -> list[str]:
        svc = AutomationService()
        svc._scheduler = MagicMock()
        connector = _RecordingConnector(engine)
        conn_info = ConnectionInfo(
            name="c", engine=engine, host="db.local", user="root", database="db"
        )
        pool = MagicMock()
        pool.get = MagicMock(return_value=connector)
        loop = MagicMock()
        loop.run_until_complete = MagicMock(side_effect=lambda coro: coro)
        db = MagicMock()
        db.get_connection = MagicMock(return_value=conn_info)
        job = {
            "id": "j1",
            "connection_id": "c1",
            "config": {"sql": "SELECT 1", "database": database},
        }
        with (
            patch("open_navicat.services.automation_service.local_db", db),
            patch("open_navicat.dal.local_config.local_db", db),
            patch("open_navicat.dal.connection_pool.connection_pool", pool),
            patch("open_navicat.dal.connection_pool._loop", loop),
        ):
            svc._run_query_job(job)
        return connector.statements

    def test_mysql_database_name_is_quoted(self) -> None:
        statements = self._statements("mysql", "we`ird")
        assert "USE `we``ird`" in statements

    def test_postgresql_database_name_is_quoted(self) -> None:
        statements = self._statements("postgresql", 'we"ird')
        assert 'SET search_path TO "we""ird"' in statements

    def test_a_plain_database_name_still_works(self) -> None:
        statements = self._statements("mysql", "shop")
        assert "USE `shop`" in statements
