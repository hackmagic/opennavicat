"""CockroachDB connector.

CockroachDB uses the PostgreSQL wire protocol on port 26257 and supports
asyncpg, so the PostgreSQL connector carries the implementation.  The subclass
pins the engine key to 'cockroachdb'; quoting, schema qualification and paging
resolve to the PostgreSQL dialect through the registry's dialect family.

Engine key: 'cockroachdb'.
"""

from __future__ import annotations

from open_navicat.drivers.postgresql_connector import PostgreSQLConnector


class CockroachDBConnector(PostgreSQLConnector):
    """CockroachDB connector (cockroachdb)."""

    engine = "cockroachdb"
