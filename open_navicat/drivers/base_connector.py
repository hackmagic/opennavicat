"""Abstract database connector interface.

This is the single contract every engine driver must satisfy.  It lives in
``open_navicat.drivers`` (not ``open_navicat.dal``) so that CLI, GUI,
migration tooling and a future MCP server all program against the same
interface without knowing which physical module implements it.

``open_navicat.dal.base_connector`` remains as a thin compatibility shim so
that pre-existing imports keep working.
"""

from __future__ import annotations

import re
from abc import ABC, abstractmethod
from typing import Any

from open_navicat.errors import QueryExecutionError
from open_navicat.models import DatabaseInfo, QueryResult, TableInfo

_USE_DATABASE_RE = re.compile(
    r"^\s*(?:(?:--[^\n]*(?:\n|$))|(?:/\*.*?\*/))*\s*USE\s+"
    r"(?:`([^`]+)`|\[([^\]]+)\]|\"([^\"]+)\"|([^\s;]+))\s*;?\s*$",
    re.IGNORECASE | re.DOTALL,
)


def parse_use_database(sql: str) -> str | None:
    """Return the target of a standalone ``USE`` statement, if any."""
    match = _USE_DATABASE_RE.match(sql or "")
    if not match:
        return None
    return next((part for part in match.groups() if part), None)


class BaseConnector(ABC):
    """Abstract interface for all database connectors."""

    #: Engine key this connector serves, e.g. ``"mysql"``.  Optional: the
    #: registry is authoritative, subclasses set this for introspection.
    engine: str = ""

    def __init__(self) -> None:
        # Populated by concrete connectors when connect()/execute() fail, so a
        # caller that only sees ``False`` can still explain *why*.
        self._last_error: BaseException | None = None

    @property
    def last_error(self) -> BaseException | None:
        """Original exception from the most recent failed operation, if any."""
        return self._last_error

    @property
    def info(self) -> Any:
        """Connection profile this connector was opened with.

        Every connector keeps its ``ConnectionInfo`` in ``_info``; exposing it
        here lets the service layer answer "which engine/database is this
        session on?" without knowing each connector's private attribute names
        (the MCP gate needs it to pick the right SQL dialect and to check the
        policy's read-only database list).  ``None`` for a connector that kept
        no profile.
        """
        return getattr(self, "_info", None)

    # ---- connection lifecycle ----

    @abstractmethod
    async def connect(self) -> bool: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    @abstractmethod
    async def is_connected(self) -> bool: ...

    @abstractmethod
    async def ping(self) -> bool: ...

    # ---- database context ----

    def current_database(self) -> str:
        """Return the database the next query executes against.

        Connectors whose server supports switching databases override this and
        :meth:`use_database`.  The default reads the profile's initial database.
        """
        info = getattr(self, "_info", None)
        return str(getattr(info, "database", "") or "")

    async def use_database(self, database: str) -> None:
        """Select the database for subsequent :meth:`execute` calls.

        Engines without a notion of multiple databases (or drivers that cannot
        safely move a pooled session) fail explicitly instead of silently
        running the query against the original database.
        """
        target = (database or "").strip()
        if not target or target == self.current_database():
            return
        engine = getattr(self, "engine", "") or type(self).__name__
        raise QueryExecutionError(f"{engine} connections cannot switch to database '{target}'")

    # ---- metadata ----

    @abstractmethod
    async def list_databases(self) -> list[DatabaseInfo]: ...

    @abstractmethod
    async def list_tables(self, database: str) -> list[str]: ...

    async def list_tables_with_info(self, database: str) -> list[dict]:
        """Return table list with metadata. Default: simple name list."""
        names = await self.list_tables(database)
        return [
            {"name": n, "auto_increment": None, "update_time": "", "data_length": 0, "engine": ""}
            for n in names
        ]

    @abstractmethod
    async def list_views(self, database: str) -> list[str]: ...

    @abstractmethod
    async def list_routines(self, database: str) -> list[tuple[str, str]]: ...

    async def list_triggers(self, database: str) -> list[tuple[str, str]]:
        """Return ``(trigger_name, table_name)`` pairs.

        Concrete rather than abstract so a connector that has no triggers -- a
        document store, or an engine that does not support them -- does not have
        to implement a method that can only return nothing.  Engines that do
        support triggers override this.
        """
        return []

    @abstractmethod
    async def get_table_info(self, database: str, table: str) -> TableInfo: ...

    # ---- query ----

    @abstractmethod
    async def execute(self, sql: str, params: tuple | None = None) -> QueryResult: ...

    @abstractmethod
    async def execute_many(self, sql: str, params_list: list[tuple]) -> int: ...

    @abstractmethod
    async def fetch_page(
        self,
        database: str,
        table: str,
        offset: int,
        limit: int,
        order_by: str | None = None,
        order_dir: str = "ASC",
    ) -> QueryResult: ...

    @abstractmethod
    async def batch_insert(self, database: str, table: str, rows: list[dict]) -> int: ...

    @abstractmethod
    async def update_row(self, database: str, table: str, values: dict, where: dict) -> int: ...

    @abstractmethod
    async def delete_row(self, database: str, table: str, where: dict) -> int: ...
