"""TiDB connector.

TiDB speaks the MySQL wire protocol and exposes the same information_schema
catalog, so the audited MySQL connector carries the implementation.  The
subclass pins the engine key, which keeps SQL quoting (backticks,
LIMIT ... OFFSET), schema diffing and the registry/dialect lookups aligned with
MySQL while still presenting TiDB as a first-class engine.

Engine key: 'tidb'.
"""

from __future__ import annotations

from open_navicat.drivers.mysql_connector import MySQLConnector


class TiDBConnector(MySQLConnector):
    """TiDB connector (tidb)."""

    engine = "tidb"
