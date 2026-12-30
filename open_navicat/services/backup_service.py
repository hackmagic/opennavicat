"""Backup Service — database backup and restore via mysqldump/mysql or pg_dump/psql.

Provides:
- Full database backup using mysqldump (MySQL) or pg_dump (PostgreSQL)
- Restore from SQL backup files
- List/manage backup files on disk
- Gzip compression support
"""

from __future__ import annotations

import gzip
import logging
import os
import shutil
import subprocess
import tempfile
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from typing import Any, Coroutine, Optional, TypeVar

from open_navicat.dal.connection_pool import _get_loop, connection_pool
from open_navicat.dal.local_config import local_db
from open_navicat.drivers.base_connector import BaseConnector
from open_navicat.errors import (
    DatabaseConnectionError,
    NavicatError,
    QueryExecutionError,
    QueryTimeoutError,
)
from open_navicat.models.connection import ConnectionInfo
from open_navicat.sql.quoting import quote_identifier, quote_literal

logger = logging.getLogger("opennavicat.backup")

_T = TypeVar("_T")

# ── Data model ───────────────────────────────────────────────────────────


class BackupRecord:
    """Metadata about a single backup file."""

    def __init__(
        self, file_path: str, database: str = "", size_bytes: int = 0, created_at: str = ""
    ) -> None:
        self.file_path = file_path
        self.database = database
        self.size_bytes = size_bytes
        self.created_at = created_at

    @property
    def file_name(self) -> str:
        return Path(self.file_path).name

    @property
    def size_human(self) -> str:
        if self.size_bytes < 1024:
            return f"{self.size_bytes} B"
        elif self.size_bytes < 1024 * 1024:
            return f"{self.size_bytes / 1024:.1f} KB"
        else:
            return f"{self.size_bytes / (1024 * 1024):.1f} MB"

    @property
    def is_compressed(self) -> bool:
        return self.file_path.endswith(".gz")

    def to_dict(self) -> dict:
        return {
            "file_name": self.file_name,
            "file_path": self.file_path,
            "database": self.database,
            "size_bytes": self.size_bytes,
            "size_human": self.size_human,
            "created_at": self.created_at,
            "is_compressed": self.is_compressed,
        }


# ── Backup Service ────────────────────────────────────────────────────────


class BackupTimeoutError(QueryTimeoutError, RuntimeError):
    """A dump or a restore exceeded its time budget.

    It is a :class:`~open_navicat.errors.QueryTimeoutError` (so the CLI can
    render its stable error code) *and* a :class:`RuntimeError` (so callers
    that already treat a failed backup as ``RuntimeError`` — the GUI panel —
    keep handling it).
    """


class BackupService:
    """Service for creating, restoring, and managing database backups.

    Uses the ``mysqldump`` and ``mysql`` CLI tools under the hood,
    since they are the most reliable way to produce consistent backups.
    """

    DEFAULT_OUTPUT_DIR = Path("./backups")

    #: Seconds the dump / restore subprocess may run before it is killed.
    DUMP_TIMEOUT = 3600
    RESTORE_TIMEOUT = 7200

    def __init__(self) -> None:
        self._backup_dir: Path = self.DEFAULT_OUTPUT_DIR

    @property
    def backup_dir(self) -> Path:
        return self._backup_dir

    @backup_dir.setter
    def backup_dir(self, path: Path) -> None:
        self._backup_dir = path
        self._backup_dir.mkdir(parents=True, exist_ok=True)

    # ── Backup ───────────────────────────────────────────────────────

    def create_backup(
        self,
        conn_info: ConnectionInfo,
        database: str,
        output_file: Optional[str] = None,
        compress: bool = True,
    ) -> BackupRecord:
        """Execute mysqldump (MySQL) or pg_dump (PostgreSQL) and return a BackupRecord.

        The dump is written to a temporary sibling file and only moved onto
        the requested output path once it is complete, so a failed dump
        neither leaves a half-written file (it holds business data) behind
        nor destroys an existing backup.

        Raises FileNotFoundError if the dump tool is not installed.
        Raises RuntimeError if the dump fails.
        Raises BackupTimeoutError if the dump exceeds the timeout.
        """
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        if not output_file:
            self._backup_dir.mkdir(parents=True, exist_ok=True)
            ext = ".sql.gz" if compress else ".sql"
            output_file = str(self._backup_dir / f"{database}_{ts}{ext}")

        is_pg = conn_info.engine == "postgresql"
        tool_name = "pg_dump" if is_pg else "mysqldump"

        # Build command
        if is_pg:
            cmd = self._build_pg_dump_cmd(conn_info, database)
        else:
            cmd = self._build_mysqldump_cmd(conn_info, database)

        final_path = Path(output_file)
        dump_path = self._temp_sibling(final_path, "dump")

        env = self._tool_env(conn_info, is_pg)

        try:
            self._run_dump(cmd, dump_path, tool_name, is_pg, env)
        except Exception:
            # A failed dump must not leave its partial output on disk.
            self._discard(dump_path)
            raise
        self._version_advisories(conn_info, tool_name, check_version=True)

        # Publish the result: gzip it into a temporary file and move that
        # onto the final path (or move the plain dump when not compressing).
        gz_path: Optional[Path] = self._temp_sibling(final_path, "gz") if compress else None
        try:
            if gz_path is not None:
                with open(dump_path, "rb") as f_in:
                    with gzip.open(gz_path, "wb") as f_out:
                        shutil.copyfileobj(f_in, f_out)
                os.replace(gz_path, final_path)
            else:
                os.replace(dump_path, final_path)
        except Exception:
            if gz_path is not None:
                self._discard(gz_path)
            raise
        finally:
            # The uncompressed dump is a temporary artifact in every case:
            # it was either moved onto the final path (and no longer exists)
            # or it was compressed and is now redundant.  The requested
            # output file is never touched here.
            self._discard(dump_path)

        stat = final_path
        record = BackupRecord(
            file_path=str(stat.resolve()),
            database=database,
            size_bytes=stat.stat().st_size,
            created_at=ts,
        )
        self._save_record(record)
        return record

    def _run_dump(
        self,
        cmd: list[str],
        dump_path: Path,
        tool_name: str,
        is_pg: bool,
        env: dict[str, str],
    ) -> None:
        """Run the dump tool, writing its standard output into ``dump_path``."""
        try:
            dump_file = open(dump_path, "w", encoding="utf-8")
        except OSError as exc:
            raise RuntimeError(f"cannot write backup file '{dump_path}': {exc}") from exc

        try:
            with dump_file:
                proc = subprocess.run(
                    cmd,
                    stdout=dump_file,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=self.DUMP_TIMEOUT,
                    env=env,
                )
        except FileNotFoundError:
            # Only the tool lookup can fail here; the dump file is opened
            # before the call.
            raise FileNotFoundError(
                f"{tool_name} not found. Ensure {'PostgreSQL' if is_pg else 'MySQL'} "
                "client tools are installed and available in PATH."
            ) from None
        except subprocess.TimeoutExpired as exc:
            raise BackupTimeoutError(f"{tool_name} timed out after {self.DUMP_TIMEOUT}s") from exc

        if proc.returncode != 0:
            stderr = proc.stderr or "unknown error"
            raise RuntimeError(f"{tool_name} failed: {stderr.strip()}")

    def _run_version_checked(
        self, conn_info: ConnectionInfo, tool_name: str, *, version_text: str | None = None
    ) -> None:
        """Check the local restore tool version before it touches a backup."""
        self._version_advisories(
            conn_info, tool_name, version_text=version_text, check_version=True
        )

    @staticmethod
    def _temp_sibling(final_path: Path, tag: str) -> Path:
        """Return a temporary sibling path for ``final_path``.

        The name is derived from the *suffix* of the target and never by
        stripping text: the old ``output.replace(".gz", "")`` returned the
        very same path for an output name without ``.gz`` — the compressed
        backup then deleted its own result — and it also mangled
        directories such as ``D:\\backup.gz\\mydb.sql.gz``.
        """
        return final_path.with_name(f"{final_path.stem}.{tag}.tmp")

    @staticmethod
    def _discard(path: Path) -> None:
        """Remove a temporary artifact; a missing file is not an error."""
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("could not remove temporary file %s: %s", path, exc)

    @staticmethod
    def _tool_env(conn_info: ConnectionInfo, is_pg: bool) -> dict[str, str]:
        """Environment for the dump / restore subprocess, carrying the password.

        The password travels in the environment (``PGPASSWORD`` for
        PostgreSQL, ``MYSQL_PWD`` for the MySQL client tools) and *never* as a
        command-line argument: an argument is world-readable on the machine
        (task manager, ``wmic process get commandline``), the environment of
        another process is not.  The variable is never logged -- the argument
        list is what gets logged, and it does not contain the password.
        """
        env = os.environ.copy()
        if conn_info.password:
            env["PGPASSWORD" if is_pg else "MYSQL_PWD"] = conn_info.password
        return env

    @staticmethod
    def _tool_version(tool_name: str) -> str:
        """Best-effort version string of a CLI backup tool, for advisory checks."""
        if tool_name not in ("mysqldump", "pg_dump", "mysql", "psql", "pg_restore"):
            return ""
        try:
            proc = subprocess.Popen(
                [tool_name, "--version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
            )
            output, _ = proc.communicate(timeout=10)
        except Exception:
            return ""
        return str(output or "").strip()

    def _version_advisories(
        self,
        conn_info: ConnectionInfo,
        tool_name: str,
        *,
        version_text: str | None = None,
        check_version: bool = False,
    ) -> list[dict[str, Any]]:
        """Return security advisories that apply to the local backup CLI."""
        if not check_version:
            return []
        if version_text is None:
            version_text = self._tool_version(tool_name)
        if not version_text:
            return []
        from open_navicat.security.advisories import find_advisories

        findings = find_advisories(conn_info.engine, version_text)
        for finding in findings:
            logger.warning(
                "backup tool %s %s: %s (%s; fixed in %s)",
                tool_name,
                finding["cve"],
                finding["title"],
                finding["affected"],
                finding["fixedVersion"],
            )
        return findings

    @staticmethod
    def _build_mysqldump_cmd(info: ConnectionInfo, database: str) -> list[str]:
        """Build the mysqldump argument list from connection info.

        The password is *not* part of the argument list; it is passed through
        the ``MYSQL_PWD`` environment variable (see :meth:`_tool_env`).
        """
        cmd = [
            "mysqldump",
            f"--host={info.host}",
            f"--port={info.port}",
            f"--user={info.user}",
        ]
        cmd.extend(
            [
                "--routines",
                "--triggers",
                "--events",
                "--add-drop-table",
                "--single-transaction",
                "--quick",
                "--set-charset",
                database,
            ]
        )
        return cmd

    @staticmethod
    def _build_mysql_cmd(info: ConnectionInfo, database: str) -> list[str]:
        """Build the mysql argument list used by the restore path.

        Like :meth:`_build_mysqldump_cmd`, the password is passed through the
        ``MYSQL_PWD`` environment variable and never appears in argv.
        """
        return [
            "mysql",
            f"--host={info.host}",
            f"--port={info.port}",
            f"--user={info.user}",
            database,
        ]

    @staticmethod
    def _build_pg_dump_cmd(info: ConnectionInfo, database: str) -> list[str]:
        """Build the pg_dump argument list from connection info."""
        cmd = [
            "pg_dump",
            f"--host={info.host}",
            f"--port={info.port}",
            f"--username={info.user}",
            "--no-owner",
            "--no-privileges",
            "--clean",
            "--if-exists",
            database,
        ]
        return cmd

    @staticmethod
    def _build_pg_restore_cmd(info: ConnectionInfo, database: str) -> list[str]:
        """Build the pg_restore argument list from connection info."""
        cmd = [
            "pg_restore",
            f"--host={info.host}",
            f"--port={info.port}",
            f"--username={info.user}",
            "--no-owner",
            "--no-privileges",
            "--clean",
            "--if-exists",
            "--dbname",
            database,
        ]
        return cmd

    @staticmethod
    def _build_psql_cmd(info: ConnectionInfo, database: str) -> list[str]:
        """Build the psql argument list for SQL text restore."""
        cmd = [
            "psql",
            f"--host={info.host}",
            f"--port={info.port}",
            f"--username={info.user}",
            "--no-psqlrc",
            "--set",
            "ON_ERROR_STOP=1",
            "--dbname",
            database,
        ]
        return cmd

    # ── Restore ──────────────────────────────────────────────────────

    def restore_backup(
        self,
        conn_info: ConnectionInfo,
        database: str,
        backup_file: str,
        create_db: bool = True,
    ) -> None:
        """Restore a database from a backup file using mysql/psql CLI.

        The backup file the caller passed in is never modified nor removed:
        a compressed backup is expanded into a temporary file that is deleted
        once the restore finished.
        """
        backup_path = Path(backup_file)
        if not backup_path.exists():
            raise FileNotFoundError(f"Backup file not found: {backup_file}")

        is_pg = conn_info.engine == "postgresql"

        # Create database if needed
        if create_db:
            self._create_database(conn_info, database)

        # Decompress if needed.  The expanded copy is a temporary file — the
        # original backup the user handed over has to survive the restore.
        decompressed_tmp: Optional[Path] = None
        input_path = backup_path
        if backup_path.suffix.lower() == ".gz":
            decompressed_tmp = self._decompress_to_temp(backup_path)
            input_path = decompressed_tmp

        env = self._tool_env(conn_info, is_pg)

        try:
            if is_pg:
                # pg_restore for .dump/.backup files, psql for .sql
                is_binary = input_path.suffix in (".dump", ".backup", ".custom")
                if is_binary:
                    self._run_version_checked(conn_info, "pg_restore")
                    cmd = self._build_pg_restore_cmd(conn_info, database)
                    cmd.append(str(input_path))
                else:
                    self._run_version_checked(conn_info, "psql")
                    cmd = self._build_psql_cmd(conn_info, database)
            else:
                self._run_version_checked(conn_info, "mysql")
                cmd = self._build_mysql_cmd(conn_info, database)

            with open(input_path, "r", encoding="utf-8") as f:
                proc = subprocess.run(
                    cmd,
                    stdin=f,
                    capture_output=True,
                    text=True,
                    timeout=self.RESTORE_TIMEOUT,
                    env=env,
                )
                if proc.returncode != 0:
                    stderr = proc.stderr or "unknown error"
                    tool = "pg_restore/psql" if is_pg else "mysql"
                    raise RuntimeError(f"{tool} restore failed: {stderr.strip()}")
        except FileNotFoundError:
            tool = "psql/pg_restore" if is_pg else "mysql"
            raise FileNotFoundError(
                f"{tool} client not found. Ensure {'PostgreSQL' if is_pg else 'MySQL'} "
                "client tools are installed."
            ) from None
        except subprocess.TimeoutExpired as exc:
            tool = "pg_restore/psql" if is_pg else "mysql"
            raise BackupTimeoutError(
                f"{tool} restore timed out after {self.RESTORE_TIMEOUT}s"
            ) from exc
        finally:
            # Only the file this method created is removed — never the
            # backup the caller passed in.
            if decompressed_tmp is not None:
                self._discard(decompressed_tmp)

    # ── Restore helpers ──────────────────────────────────────────────

    def _create_database(self, conn_info: ConnectionInfo, database: str) -> None:
        """Create ``database`` when it does not exist yet.

        A dedicated connection to the engine's *system* database is used: the
        pooled connector (if there is one) is bound to the profile's
        database, which is not necessarily the database being restored into,
        and the CLI never opens the pool at all.
        """
        is_pg = conn_info.engine == "postgresql"
        engine_key = "postgresql" if is_pg else "mysql"
        system_db = "postgres" if is_pg else "mysql"

        pooled = connection_pool.get(conn_info.id)
        if pooled is not None:
            connector = pooled
            owned = False
        else:
            connector = self._open_admin_connector(conn_info, system_db)
            owned = True

        try:
            if is_pg and self._database_exists(connector, database, engine_key):
                return
            quoted = quote_identifier(database, engine_key)
            if is_pg:
                sql = f"CREATE DATABASE {quoted}"
            else:
                sql = f"CREATE DATABASE IF NOT EXISTS {quoted}"
            result = self._run(connector.execute(sql))
            if not result.success:
                raise QueryExecutionError(
                    f"could not create database '{database}': {result.error_message}"
                )
        finally:
            if owned:
                self._close_connector(connector)

    def _open_admin_connector(self, conn_info: ConnectionInfo, system_db: str) -> BaseConnector:
        """Open a short-lived connection to the engine's system database."""
        admin_info = replace(conn_info, database=system_db)
        connector_cls: type[BaseConnector]
        if conn_info.engine == "postgresql":
            from open_navicat.drivers.postgresql_connector import PostgreSQLConnector

            connector_cls = PostgreSQLConnector
        else:
            from open_navicat.drivers.mysql_connector import MySQLConnector

            connector_cls = MySQLConnector

        connector = connector_cls(admin_info)
        try:
            connected = self._run(connector.connect())
            if not connected:
                raw = getattr(connector, "last_error", None)
                detail = (
                    f"could not connect to {conn_info.host}:{conn_info.port} as "
                    f"{conn_info.user}"
                )
                if raw is not None:
                    detail = f"{detail}: {raw}"
                raise DatabaseConnectionError(
                    detail,
                    from_exc=raw if isinstance(raw, BaseException) else None,
                )
        except NavicatError:
            self._close_connector(connector)
            raise
        except Exception as exc:
            self._close_connector(connector)
            raise DatabaseConnectionError(
                f"could not connect to {conn_info.host}:{conn_info.port} as "
                f"{conn_info.user} to create the target database",
                from_exc=exc,
            ) from exc
        return connector

    def _database_exists(self, connector: BaseConnector, database: str, engine_key: str) -> bool:
        """Report whether ``database`` already exists (PostgreSQL only).

        PostgreSQL has no ``CREATE DATABASE IF NOT EXISTS`` and creating an
        existing database is an error, which would abort a restore into a
        database the user already has.
        """
        sql = "SELECT 1 FROM pg_database WHERE datname = " f"{quote_literal(database, engine_key)}"
        result = self._run(connector.execute(sql))
        if not result.success:
            raise QueryExecutionError(
                f"could not check whether database '{database}' exists: " f"{result.error_message}"
            )
        return bool(result.rows)

    @staticmethod
    def _close_connector(connector: BaseConnector) -> None:
        """Close a temporary connector; a failure must not mask the error."""
        try:
            BackupService._run(connector.disconnect())
        except Exception as exc:  # noqa: BLE001 - cleanup must never raise
            logger.warning("could not close the temporary connection: %s", exc)

    @staticmethod
    def _decompress_to_temp(backup_path: Path) -> Path:
        """Expand a gzipped backup into a temporary file next to it."""
        suffix = backup_path.with_suffix("").suffix or ".sql"
        fd, tmp_name = tempfile.mkstemp(
            prefix=f"{backup_path.stem}.", suffix=suffix, dir=str(backup_path.parent)
        )
        os.close(fd)
        tmp_path = Path(tmp_name)
        try:
            with gzip.open(backup_path, "rb") as f_in:
                with open(tmp_path, "wb") as f_out:
                    shutil.copyfileobj(f_in, f_out)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise
        return tmp_path

    @staticmethod
    def _run(coro: Coroutine[Any, Any, _T]) -> _T:
        """Run a coroutine on the connection-pool event loop."""
        return _get_loop().run_until_complete(coro)

    # ── List backups ─────────────────────────────────────────────────

    def list_backups(self, directory: Optional[str] = None) -> list[BackupRecord]:
        """Scan a directory for backup files and return records."""
        scan_dir = Path(directory) if directory else self._backup_dir
        if not scan_dir.exists():
            return []

        records: list[BackupRecord] = []
        for f in sorted(scan_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if f.suffix in (".sql", ".gz") and not f.name.startswith("."):
                records.append(
                    BackupRecord(
                        file_path=str(f.resolve()),
                        size_bytes=f.stat().st_size,
                        created_at=datetime.fromtimestamp(f.stat().st_mtime).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),
                    )
                )
        return records

    def delete_backup(self, file_path: str) -> bool:
        """Delete a backup file from disk."""
        try:
            Path(file_path).unlink()
            return True
        except FileNotFoundError:
            return False

    # ── Persist history ──────────────────────────────────────────────

    def _save_record(self, record: BackupRecord) -> None:
        """Save a backup record to local config history."""
        history = local_db.get_setting("backup_history", [])
        history.insert(0, record.to_dict())
        # Keep last 100 entries
        if len(history) > 100:
            history = history[:100]
        local_db.set_setting("backup_history", history)

    def get_history(self, limit: int = 50) -> list[dict]:
        """Get backup history from local config."""
        history = local_db.get_setting("backup_history", [])
        return history[:limit]


# Module-level singleton
backup_service = BackupService()
