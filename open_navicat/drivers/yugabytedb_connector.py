"""YugabyteDB connector.

YugabyteDB's YSQL API speaks the PostgreSQL wire protocol on port 5433 and
supports asyncpg.  The PostgreSQL connector carries the implementation; the
subclass pins the engine key so quoting and paging resolve to the PostgreSQL
dialect.

Engine key: 'yugabytedb'.
"""

from __future__ import annotations

from open_navicat.drivers.postgresql_connector import PostgreSQLConnector


class YugabyteDBConnector(PostgreSQLConnector):
    """YugabyteDB connector (yugabytedb)."""

    engine = "yugabytedb"
