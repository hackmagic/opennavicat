"""Unit tests for BackupService."""

from __future__ import annotations

import gzip
import subprocess
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest

from open_navicat.errors import DatabaseConnectionError
from open_navicat.models.connection import ConnectionInfo
from open_navicat.models.query_result import QueryResult
from open_navicat.services.backup_service import (
    BackupRecord,
    BackupService,
    BackupTimeoutError,
    backup_service,
)


class TestBackupRecord:
    def test_file_name(self) -> None:
        r = BackupRecord(file_path="/tmp/test.sql", database="db", size_bytes=1024)
        assert r.file_name == "test.sql"

    def test_size_human(self) -> None:
        assert BackupRecord(file_path="", size_bytes=500).size_human == "500 B"
        assert BackupRecord(file_path="", size_bytes=2048).size_human == "2.0 KB"
        assert BackupRecord(file_path="", size_bytes=5 * 1024 * 1024).size_human == "5.0 MB"

    def test_is_compressed(self) -> None:
        assert BackupRecord(file_path="b.sql.gz").is_compressed is True
        assert BackupRecord(file_path="b.sql").is_compressed is False

    def test_to_dict(self) -> None:
        r = BackupRecord(file_path="/tmp/b.sql", database="db", size_bytes=100, created_at="ts")
        d = r.to_dict()
        assert d["file_name"] == "b.sql"
        assert d["database"] == "db"
        assert d["size_human"] == "100 B"


class TestBackupService:
    def setup_method(self) -> None:
        self._svc = BackupService()

    def test_singleton(self) -> None:
        assert backup_service is not None

    def test_default_backup_dir(self) -> None:
        assert self._svc.backup_dir == Path("./backups")

    def test_create_backup_calls_subprocess(self) -> None:
        info = ConnectionInfo(host="localhost", user="root", password="secret", engine="mysql")
        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db") as mock_db,
        ):
            mock_run.return_value = Mock(returncode=0, stderr="")
            mock_db.get_setting.return_value = []
            record = self._svc.create_backup(info, "testdb", compress=False)
            assert record.database == "testdb"
            mock_run.assert_called_once()

    def test_create_backup_postgresql(self) -> None:
        info = ConnectionInfo(
            host="localhost", user="postgres", password="pass", engine="postgresql", port=5432
        )
        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db") as mock_db,
        ):
            mock_run.return_value = Mock(returncode=0, stderr="")
            mock_db.get_setting.return_value = []
            record = self._svc.create_backup(info, "pgdb", compress=False)
            assert record.database == "pgdb"
            mock_run.assert_called_once()

    def test_list_backups(self) -> None:
        with (
            patch("pathlib.Path.iterdir") as mock_iter,
            patch("pathlib.Path.exists", return_value=True),
        ):
            f1 = Mock(spec=Path)
            f1.name = "dump.sql"
            f1.suffix = ".sql"
            f1.resolve.return_value = Path("/backups/dump.sql")
            f1.stat.return_value.st_size = 100
            f1.stat.return_value.st_mtime = 1000000
            mock_iter.return_value = [f1]
            records = self._svc.list_backups(str(Path("/backups")))
            assert len(records) == 1
            assert records[0].file_name == "dump.sql"

    def test_restore_backup_calls_subprocess(self) -> None:
        info = ConnectionInfo(host="localhost", user="root", password="secret", engine="mysql")
        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.Path.exists", return_value=True),
            patch("open_navicat.services.backup_service.Path.unlink"),
            patch("open_navicat.services.backup_service.connection_pool") as mock_pool,
            patch("builtins.open", MagicMock()),
        ):
            mock_pool.get.return_value = Mock()
            mock_run.return_value = Mock(returncode=0, stderr="")
            self._svc.restore_backup(info, "testdb", "/tmp/test.sql", create_db=False)
            mock_run.assert_called_once()

    def test_delete_backup(self) -> None:
        with patch("pathlib.Path.unlink") as mock_unlink:
            assert self._svc.delete_backup("/tmp/test.sql") is True
            mock_unlink.assert_called_once()

    def test_delete_backup_not_found(self) -> None:
        with patch("pathlib.Path.unlink", side_effect=FileNotFoundError):
            assert self._svc.delete_backup("/tmp/nonexistent.sql") is False

    def test_get_history(self) -> None:
        with patch("open_navicat.services.backup_service.local_db") as mock_db:
            mock_db.get_setting.return_value = [{"file_name": "a.sql"}]
            history = self._svc.get_history(limit=5)
            assert len(history) == 1
            assert history[0]["file_name"] == "a.sql"


class _FakeConnector:
    """Stand-in for a driver connector — no server is involved."""

    instances: list[_FakeConnector] = []

    def __init__(self, info: ConnectionInfo) -> None:
        self.info = info
        self.statements: list[str] = []
        self.connected = False
        self.disconnected = False
        self.connect_result = True
        _FakeConnector.instances.append(self)

    async def connect(self) -> bool:
        self.connected = True
        return self.connect_result

    async def disconnect(self) -> None:
        self.disconnected = True

    async def execute(self, sql: str, params: tuple | None = None) -> QueryResult:
        self.statements.append(sql)
        return QueryResult(success=True, rows=[])


class TestBackupFileSafety:
    """The backup must never eat the user's own files."""

    def setup_method(self) -> None:
        self._svc = BackupService()
        self._info = ConnectionInfo(
            host="localhost", user="root", password="secret", engine="mysql"
        )

    def test_restore_keeps_original_backup_file(self, tmp_path: Path) -> None:
        backup = tmp_path / "test.sql"
        backup.write_text("SELECT 1;", encoding="utf-8")

        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db"),
        ):
            mock_run.return_value = Mock(returncode=0, stderr="")
            self._svc.restore_backup(self._info, "testdb", str(backup), create_db=False)

        assert backup.exists()
        assert backup.read_text(encoding="utf-8") == "SELECT 1;"

    def test_restore_gz_keeps_original_and_removes_temp_copy(self, tmp_path: Path) -> None:
        backup = tmp_path / "test.sql.gz"
        backup.write_bytes(gzip.compress(b"SELECT 1;"))

        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db"),
        ):
            mock_run.return_value = Mock(returncode=0, stderr="")
            self._svc.restore_backup(self._info, "testdb", str(backup), create_db=False)

        assert backup.exists()
        assert gzip.decompress(backup.read_bytes()) == b"SELECT 1;"
        # Only the original file is left — the expanded copy is temporary.
        assert [p.name for p in tmp_path.iterdir()] == ["test.sql.gz"]

    def test_compressed_backup_without_gz_suffix_keeps_output(self, tmp_path: Path) -> None:
        out = tmp_path / "mydump.sql"

        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db") as mock_db,
        ):
            mock_run.return_value = Mock(returncode=0, stderr="")
            mock_db.get_setting.return_value = []
            record = self._svc.create_backup(self._info, "testdb", str(out), compress=True)

        assert out.exists()
        assert out.stat().st_size > 0
        assert gzip.decompress(out.read_bytes()) == b""
        assert record.size_bytes == out.stat().st_size
        # No temporary leftovers next to the result.
        assert [p.name for p in tmp_path.iterdir()] == ["mydump.sql"]

    def test_backup_failure_removes_temp_file(self, tmp_path: Path) -> None:
        out = tmp_path / "backup.sql.gz"

        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db"),
        ):
            mock_run.return_value = Mock(returncode=1, stderr="boom")
            with pytest.raises(RuntimeError):
                self._svc.create_backup(self._info, "testdb", str(out), compress=True)

        assert not out.exists()
        assert list(tmp_path.iterdir()) == []

    def test_backup_timeout_raises_readable_error(self, tmp_path: Path) -> None:
        out = tmp_path / "backup.sql.gz"

        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db"),
        ):
            mock_run.side_effect = subprocess.TimeoutExpired(cmd="mysqldump", timeout=3600)
            with pytest.raises(BackupTimeoutError) as excinfo:
                self._svc.create_backup(self._info, "testdb", str(out), compress=True)

        assert "timed out" in str(excinfo.value)
        # The GUI panel handles backup failures as RuntimeError.
        assert isinstance(excinfo.value, RuntimeError)
        assert list(tmp_path.iterdir()) == []


class TestPasswordNeverInCommandLine:
    """The password must not travel in argv (CWE-214).

    A command-line argument is readable by every other process on the
    machine; the environment of the child process is not.
    """

    def setup_method(self) -> None:
        self._svc = BackupService()
        self._info = ConnectionInfo(
            host="localhost", user="root", password="s3cr3t", engine="mysql"
        )

    def test_mysqldump_arguments_hold_no_password(self) -> None:
        cmd = BackupService._build_mysqldump_cmd(self._info, "testdb")
        assert not any("s3cr3t" in part for part in cmd)
        assert not any(part.startswith("--password") for part in cmd)

    def test_mysql_restore_arguments_hold_no_password(self) -> None:
        cmd = BackupService._build_mysql_cmd(self._info, "testdb")
        assert cmd[0] == "mysql"
        assert not any("s3cr3t" in part for part in cmd)
        assert not any(part.startswith("--password") for part in cmd)

    def test_dump_passes_the_password_through_the_environment(self, tmp_path: Path) -> None:
        out = tmp_path / "dump.sql"

        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db"),
        ):
            mock_run.return_value = Mock(returncode=0, stderr="")
            self._svc.create_backup(self._info, "testdb", str(out), compress=False)

        argv = mock_run.call_args[0][0]
        env = mock_run.call_args[1]["env"]
        assert argv[0] == "mysqldump"
        assert not any("s3cr3t" in part for part in argv)
        assert env["MYSQL_PWD"] == "s3cr3t"

    def test_restore_passes_the_password_through_the_environment(self, tmp_path: Path) -> None:
        backup = tmp_path / "test.sql"
        backup.write_text("SELECT 1;", encoding="utf-8")

        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db"),
        ):
            mock_run.return_value = Mock(returncode=0, stderr="")
            self._svc.restore_backup(self._info, "testdb", str(backup), create_db=False)

        argv = mock_run.call_args[0][0]
        env = mock_run.call_args[1]["env"]
        assert argv[0] == "mysql"
        assert not any("s3cr3t" in part for part in argv)
        assert env["MYSQL_PWD"] == "s3cr3t"

    def test_postgresql_keeps_using_pgpassword(self, tmp_path: Path) -> None:
        info = ConnectionInfo(
            host="localhost",
            port=5432,
            user="postgres",
            password="pgsecret",
            engine="postgresql",
        )
        out = tmp_path / "dump.sql"

        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db"),
        ):
            mock_run.return_value = Mock(returncode=0, stderr="")
            self._svc.create_backup(info, "pgdb", str(out), compress=False)

        argv = mock_run.call_args[0][0]
        env = mock_run.call_args[1]["env"]
        assert argv[0] == "pg_dump"
        assert not any("pgsecret" in part for part in argv)
        assert env["PGPASSWORD"] == "pgsecret"

    def test_no_password_means_no_password_variable(self, tmp_path: Path) -> None:
        info = ConnectionInfo(host="localhost", user="root", password="", engine="mysql")
        out = tmp_path / "dump.sql"

        with (
            patch("open_navicat.services.backup_service.subprocess.run") as mock_run,
            patch("open_navicat.services.backup_service.local_db"),
        ):
            mock_run.return_value = Mock(returncode=0, stderr="")
            self._svc.create_backup(info, "testdb", str(out), compress=False)

        env = mock_run.call_args[1]["env"]
        assert "MYSQL_PWD" not in env


class TestCreateDatabase:
    """``create_db`` must use the real connector API."""

    def setup_method(self) -> None:
        self._svc = BackupService()
        _FakeConnector.instances.clear()

    def test_postgresql_uses_system_database_and_quoted_name(self) -> None:
        info = ConnectionInfo(
            host="db.local", port=5432, user="postgres", password="pw", engine="postgresql"
        )

        with (
            patch("open_navicat.drivers.postgresql_connector.PostgreSQLConnector", _FakeConnector),
            patch("open_navicat.services.backup_service.connection_pool") as mock_pool,
        ):
            mock_pool.get.return_value = None
            self._svc._create_database(info, 'my"db')

        connector = _FakeConnector.instances[-1]
        assert connector.info.database == "postgres"
        assert connector.connected is True
        assert connector.disconnected is True
        assert 'CREATE DATABASE "my""db"' in connector.statements

    def test_mysql_quotes_identifier_with_backticks(self) -> None:
        info = ConnectionInfo(
            host="db.local", port=3306, user="root", password="pw", engine="mysql"
        )

        with (
            patch("open_navicat.drivers.mysql_connector.MySQLConnector", _FakeConnector),
            patch("open_navicat.services.backup_service.connection_pool") as mock_pool,
        ):
            mock_pool.get.return_value = None
            self._svc._create_database(info, "my`db")

        connector = _FakeConnector.instances[-1]
        assert connector.info.database == "mysql"
        assert connector.disconnected is True
        assert "CREATE DATABASE IF NOT EXISTS `my``db`" in connector.statements

    def test_postgresql_skips_existing_database(self) -> None:
        info = ConnectionInfo(
            host="db.local", port=5432, user="postgres", password="pw", engine="postgresql"
        )

        class _ExistingDbConnector(_FakeConnector):
            async def execute(self, sql: str, params: tuple | None = None) -> QueryResult:
                self.statements.append(sql)
                return QueryResult(success=True, rows=[[1]])

        with (
            patch(
                "open_navicat.drivers.postgresql_connector.PostgreSQLConnector",
                _ExistingDbConnector,
            ),
            patch("open_navicat.services.backup_service.connection_pool") as mock_pool,
        ):
            mock_pool.get.return_value = None
            self._svc._create_database(info, "testdb")

        connector = _FakeConnector.instances[-1]
        assert not any("CREATE DATABASE" in s for s in connector.statements)
        assert any("pg_database" in s for s in connector.statements)

    def test_pooled_connector_is_reused_and_left_open(self) -> None:
        info = ConnectionInfo(
            host="db.local", port=3306, user="root", password="pw", engine="mysql"
        )
        pooled = _FakeConnector(info)

        with patch("open_navicat.services.backup_service.connection_pool") as mock_pool:
            mock_pool.get.return_value = pooled
            self._svc._create_database(info, "testdb")

        assert pooled.disconnected is False
        assert "CREATE DATABASE IF NOT EXISTS `testdb`" in pooled.statements

    def test_connection_failure_raises_readable_error(self) -> None:
        info = ConnectionInfo(
            host="db.local", port=3306, user="root", password="pw", engine="mysql"
        )

        class _FailingConnector(_FakeConnector):
            async def connect(self) -> bool:
                self.connected = True
                return False

        with (
            patch("open_navicat.drivers.mysql_connector.MySQLConnector", _FailingConnector),
            patch("open_navicat.services.backup_service.connection_pool") as mock_pool,
        ):
            mock_pool.get.return_value = None
            with pytest.raises(DatabaseConnectionError) as excinfo:
                self._svc._create_database(info, "testdb")

        assert "could not connect" in str(excinfo.value)
        # The temporary connector is closed even when the connect failed.
        assert _FakeConnector.instances[-1].disconnected is True
