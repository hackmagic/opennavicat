"""Apache Doris connector.

Apache Doris' FE query port (9030) speaks the MySQL wire protocol and exposes
information_schema.  The MySQL connector is reused with the engine key pinned
to 'doris' so quoting and paging resolve to the MySQL dialect.

Engine key: 'doris'.
"""

from __future__ import annotations

from open_navicat.drivers.mysql_connector import MySQLConnector


class DorisConnector(MySQLConnector):
    """Apache Doris connector (doris)."""

    engine = "doris"
