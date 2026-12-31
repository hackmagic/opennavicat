"""StarRocks connector.

StarRocks' FE query port (9030) speaks the MySQL wire protocol and exposes
information_schema, so the MySQL connector is reused with the engine key
pinned to 'starrocks'.  Quoting and paging resolve to the MySQL dialect via
open_navicat.drivers.registry.sql_dialect.

Engine key: 'starrocks'.
"""

from __future__ import annotations

from open_navicat.drivers.mysql_connector import MySQLConnector


class StarRocksConnector(MySQLConnector):
    """StarRocks connector (starrocks)."""

    engine = "starrocks"
