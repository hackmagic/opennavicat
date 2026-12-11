"""Data Transfer Wizard — batch copy tables/structure between connections."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import replace
from typing import Any

from PySide6.QtCore import Qt, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from open_navicat.drivers.registry import get_connector_class
from open_navicat.i18n import t
from open_navicat.services.connection_manager import connection_manager
from open_navicat.services.metadata_service import metadata_service
from open_navicat.sql.quoting import quote_identifier, quote_qualified

_log = logging.getLogger(__name__)


class _TransferWorker(QThread):
    """Background thread for executing transfer.

    The worker owns **its own event loop and its own connectors**.  It used to
    drive the connection pool's loop -- a loop that belongs to the GUI thread --
    from this thread, which is not thread-safe: asyncio loops are bound to the
    thread that runs them, and the pool's connectors were created on that other
    loop.  The symptom was "This event loop is already running" (or a silently
    corrupt connection) as soon as the GUI ran a query while a transfer was in
    flight.

    Everything the transfer does now happens on the loop created in
    :meth:`run`, against connectors opened here and closed again in the
    ``finally`` block.
    """

    progress = Signal(int, str)
    finished = Signal(int, list)

    def __init__(
        self, src_id: str, tgt_id: str, src_db: str, tgt_db: str, tables: list[str], opts: dict
    ) -> None:
        super().__init__()
        self._src_id = src_id
        self._tgt_id = tgt_id
        self._src_db = src_db
        self._tgt_db = tgt_db
        self._tables = tables
        self._opts = opts
        self._processed = 0
        self._loop: asyncio.AbstractEventLoop | None = None

    # ---- loop / connector lifecycle ----

    def _run(self, coro: Any) -> Any:
        """Drive one coroutine on this worker's own loop."""
        if self._loop is None:  # pragma: no cover - defensive
            raise RuntimeError("the transfer loop is not running")
        return self._loop.run_until_complete(coro)

    def _open_connector(self, connection_id: str, database: str) -> Any:
        """Open a dedicated connector for ``connection_id`` on our own loop.

        The connector is built here rather than taken from the pool: a pooled
        connector belongs to the pool's loop and cannot be used from this
        thread.
        """
        info = connection_manager.get_saved(connection_id)
        if info is None:
            raise RuntimeError(f"connection '{connection_id}' is not saved locally")
        # The user picked a database in the widget; the profile's default may
        # be a different one.
        if database and database != info.database:
            info = replace(info, database=database)
        connector_cls = get_connector_class(info.engine)
        # The registry is typed as ``type[BaseConnector]``, whose constructor
        # takes no arguments, while every concrete connector takes the
        # profile -- the same call the connection pool makes.
        connector = connector_cls(info)  # type: ignore[call-arg]
        if not self._run(connector.connect()):
            raise RuntimeError(f"could not connect to {info.host}:{info.port}")
        return connector

    def run(self) -> None:
        errors: list[str] = []
        total = len(self._tables)
        src: Any = None
        tgt: Any = None

        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            src = self._open_connector(self._src_id, self._src_db)
            tgt = self._open_connector(self._tgt_id, self._tgt_db)
            for i, table in enumerate(self._tables):
                self.progress.emit(i, t("data_transfer.transferring_table", table=table))
                try:
                    self._transfer_table(src, tgt, table, errors)
                except Exception as e:
                    errors.append(f"{table}: {e}")
                self._processed += 1
        except Exception as e:
            errors.append(str(e))
        finally:
            for connector in (src, tgt):
                if connector is None:
                    continue
                try:
                    self._run(connector.disconnect())
                except Exception as exc:  # noqa: BLE001 - teardown must not raise
                    _log.warning("disconnect during transfer failed: %s", exc)
            try:
                self._loop.close()
            finally:
                self._loop = None
                asyncio.set_event_loop(None)

        self.finished.emit(total, errors)

    def _transfer_table(self, src, tgt, table: str, errors: list[str]) -> None:
        opts = self._opts

        # Detect engine for quoting
        src_info = getattr(src, "_info", None)
        src_engine = getattr(src_info, "engine", "mysql") if src_info else "mysql"
        tgt_info = getattr(tgt, "_info", None)
        tgt_engine = getattr(tgt_info, "engine", "mysql") if tgt_info else "mysql"

        # 1. Get source structure
        if opts.get("structure", True):
            ddl = self._source_ddl(src, table, src_engine)
            if ddl:
                self._ensure_target_schema(tgt, table, tgt_engine, errors)
                if opts.get("drop_if_exists", False):
                    self._run(
                        tgt.execute(
                            f"DROP TABLE IF EXISTS {quote_qualified(table, tgt_engine)}"
                        )
                    )
                created = self._run(tgt.execute(ddl))
                if not created.success:
                    # Surface the database's own message instead of reporting
                    # success for a table that was never created.
                    errors.append(f"{table} structure: {created.error_message}")
                    return

        # 2. Copy data
        if opts.get("data", True):
            src_ref = quote_qualified(table, src_engine)
            result = self._run(src.execute(f"SELECT * FROM {src_ref}"))
            if not result.rows:
                return

            cols = [c.name for c in result.columns] if result.columns else []
            if not cols:
                return

            batch_size = opts.get("batch_size", 1000)
            tgt_ref = quote_qualified(table, tgt_engine)
            col_list = ", ".join(quote_identifier(c, tgt_engine) for c in cols)
            placeholders = self._placeholders(len(cols), tgt_engine)
            insert_sql = f"INSERT INTO {tgt_ref} ({col_list}) VALUES ({placeholders})"

            if opts.get("truncate", False) and not opts.get("drop_if_exists", False):
                self._run(
                    tgt.execute(f"TRUNCATE TABLE {tgt_ref}")
                )

            for start in range(0, len(result.rows), batch_size):
                batch = result.rows[start : start + batch_size]
                for row in batch:
                    try:
                        self._run(
                            tgt.execute(insert_sql, tuple(row))
                        )
                    except Exception as e:
                        errors.append(f"{table} row insert: {e}")

    def _ensure_target_schema(
        self, tgt, table: str, tgt_engine: str, errors: list[str]
    ) -> None:
        """Create the target schema a cross-schema table needs.

        A table listed as ``sales.leads`` carries its schema in the name. The
        target database may not have that schema, and executing the dumped
        ``CREATE TABLE sales.leads`` then failed with ``模式 "sales" 不存在``
        -- after the user had already been told the transfer succeeded. Creating
        the schema up front is what makes a non-public object migratable at all.
        """
        schema, _, name = table.partition(".")
        if not name or not schema:
            return
        if tgt_engine == "mysql" or tgt_engine == "mariadb":
            # MySQL has no CREATE SCHEMA worth doing here: the database prefix
            # is the schema, and it must already exist on the target server.
            return
        sql = f"CREATE SCHEMA IF NOT EXISTS {quote_identifier(schema, tgt_engine)}"
        result = self._run(tgt.execute(sql))
        if not result.success and result.error_message:
            errors.append(f"{schema} schema: {result.error_message}")

    @staticmethod
    def _placeholders(count: int, engine: str) -> str:
        """Parameter placeholders in the target engine's own style.

        PostgreSQL binds with ``$1, $2, ...`` and rejects MySQL's ``%s``, so a
        cross-engine copy must not reuse one placeholder spelling everywhere.
        """
        if engine == "postgresql":
            return ", ".join(f"${i + 1}" for i in range(count))
        if engine in ("sqlserver",):
            return ", ".join("?" for _ in range(count))
        return ", ".join("%s" for _ in range(count))

    def _source_ddl(self, src, table: str, src_engine: str) -> str:
        """CREATE TABLE text for the source table, engine-appropriate.

        PostgreSQL used ``pg_get_tabledef``, a pgAdmin helper that does not
        exist in PostgreSQL, so structure copy always failed there. Route through
        ``metadata_service``, which knows how to obtain the real DDL -- with
        *this* worker's connector and loop, so the pool's loop is left alone.
        """
        from open_navicat.services.metadata_service import metadata_service

        if src_engine == "postgresql":
            # `table` may be schema-qualified; the service splits it correctly.
            return metadata_service.get_create_table_sql(
                self._src_id,
                self._src_db,
                table,
                connector=src,
                loop=self._loop,
            )
        result = self._run(
            src.execute(f"SHOW CREATE TABLE {quote_qualified(table, src_engine)}")
        )
        if result.rows and result.rows[0] and len(result.rows[0]) > 1:
            return str(result.rows[0][1])
        return ""


class DataTransferWidget(QWidget):
    """Batch data transfer between database connections."""

    def __init__(self, connection_id: str, parent=None) -> None:
        super().__init__(parent)
        self._connection_id = connection_id
        self._tables_list: list[str] = []
        self._worker: _TransferWorker | None = None
        self._setup_ui()
        self._load_connections()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)

        # Header
        header = QWidget()
        h_layout = QHBoxLayout(header)
        h_layout.setContentsMargins(0, 0, 0, 0)
        h_layout.addWidget(QLabel(t("data_transfer.title")))
        h_layout.addStretch()
        layout.addWidget(header)

        splitter = QSplitter(Qt.Orientation.Vertical)

        # ── Source & Target selection ──
        sel_frame = QGroupBox(t("data_transfer.label.source_target"))
        sel_layout = QHBoxLayout(sel_frame)

        # Source
        src_col = QVBoxLayout()
        src_col.addWidget(QLabel(t("data_transfer.label.source_conn")))
        self._src_conn = QComboBox()
        self._src_conn.currentIndexChanged.connect(self._load_src_dbs)
        src_col.addWidget(self._src_conn)
        self._src_db = QComboBox()
        self._src_db.currentIndexChanged.connect(self._load_src_tables)
        src_col.addWidget(self._src_db)
        sel_layout.addLayout(src_col)

        arrow = QLabel("  →  ")
        sel_layout.addWidget(arrow)

        # Target
        tgt_col = QVBoxLayout()
        tgt_col.addWidget(QLabel(t("data_transfer.label.target_conn")))
        self._tgt_conn = QComboBox()
        self._tgt_conn.currentIndexChanged.connect(self._load_tgt_dbs)
        tgt_col.addWidget(self._tgt_conn)
        self._tgt_db = QComboBox()
        tgt_col.addWidget(self._tgt_db)
        sel_layout.addLayout(tgt_col)

        splitter.addWidget(sel_frame)

        # ── Table list ──
        tbl_frame = QGroupBox(t("data_transfer.label.table_list"))
        tbl_layout = QVBoxLayout(tbl_frame)

        btn_row = QHBoxLayout()
        btn_select_all = QPushButton(t("data_transfer.btn.select_all"))
        btn_select_all.clicked.connect(lambda: self._toggle_all(True))
        btn_row.addWidget(btn_select_all)
        btn_deselect_all = QPushButton(t("data_transfer.btn.deselect_all"))
        btn_deselect_all.clicked.connect(lambda: self._toggle_all(False))
        btn_row.addWidget(btn_deselect_all)
        btn_row.addStretch()
        tbl_layout.addLayout(btn_row)

        self._table = QTableWidget()
        self._table.setColumnCount(2)
        self._table.setHorizontalHeaderLabels(
            [t("data_transfer.table_header_empty"), t("data_transfer.table_header_name")]
        )
        self._table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self._table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        tbl_layout.addWidget(self._table)

        splitter.addWidget(tbl_frame)

        # ── Options ──
        opt_frame = QGroupBox(t("data_transfer.label.options"))
        opt_layout = QHBoxLayout(opt_frame)

        self._opt_structure = QCheckBox(t("data_transfer.checkbox.structure"))
        self._opt_structure.setChecked(True)
        opt_layout.addWidget(self._opt_structure)
        self._opt_data = QCheckBox(t("data_transfer.checkbox.data"))
        self._opt_data.setChecked(True)
        opt_layout.addWidget(self._opt_data)
        self._opt_drop = QCheckBox("DROP IF EXISTS")
        opt_layout.addWidget(self._opt_drop)
        self._opt_truncate = QCheckBox(t("data_transfer.checkbox.truncate"))
        opt_layout.addWidget(self._opt_truncate)
        opt_layout.addWidget(QLabel(t("data_transfer.label.batch_size")))
        self._batch_size = QSpinBox()
        self._batch_size.setRange(1, 100000)
        self._batch_size.setValue(1000)
        opt_layout.addWidget(self._batch_size)
        opt_layout.addStretch()

        splitter.addWidget(opt_frame)

        layout.addWidget(splitter, 1)

        # ── Bottom buttons ──
        bottom = QHBoxLayout()
        self._btn_transfer = QPushButton(t("data_transfer.btn.start"))
        self._btn_transfer.setObjectName("primaryBtn")
        self._btn_transfer.clicked.connect(self._start_transfer)
        bottom.addWidget(self._btn_transfer)
        self._progress = QProgressBar()
        self._progress.hide()
        bottom.addWidget(self._progress, 1)
        self._status = QLabel(t("data_transfer.status.select_tables"))
        bottom.addWidget(self._status)
        layout.addLayout(bottom)

    # ── Data loading ──────────────────────────────────────────────

    def _load_connections(self) -> None:
        saved = connection_manager.list_saved()
        names = [s.name for s in saved]
        self._src_conn.addItems(names)
        self._tgt_conn.addItems(names)
        self._conn_map = {s.name: s.id for s in saved}
        if len(names) > 1:
            self._tgt_conn.setCurrentIndex(1)
        self._load_src_dbs()
        self._load_tgt_dbs()

    def _load_src_dbs(self) -> None:
        cid = self._conn_map.get(self._src_conn.currentText(), "")
        self._src_db.clear()
        if not cid:
            return
        try:
            dbs = metadata_service.list_databases(cid)
            self._src_db.addItems([d.name for d in dbs])
        except Exception as e:
            _log.warning("Failed to load source databases: %s", e)

    def _load_src_tables(self) -> None:
        cid = self._conn_map.get(self._src_conn.currentText(), "")
        db = self._src_db.currentText()
        self._tables_list = []
        if not cid or not db:
            return
        try:
            self._tables_list = metadata_service.list_tables(cid, db)
            self._fill_table_list()
        except Exception as e:
            _log.warning("Failed to load source tables: %s", e)

    def _load_tgt_dbs(self) -> None:
        cid = self._conn_map.get(self._tgt_conn.currentText(), "")
        self._tgt_db.clear()
        if not cid:
            return
        try:
            dbs = metadata_service.list_databases(cid)
            self._tgt_db.addItems([d.name for d in dbs])
        except Exception as e:
            _log.warning("Failed to load target databases: %s", e)

    def _fill_table_list(self) -> None:
        self._table.setRowCount(len(self._tables_list))
        for i, name in enumerate(self._tables_list):
            cb = QTableWidgetItem()
            cb.setCheckState(Qt.CheckState.Checked)
            self._table.setItem(i, 0, cb)
            self._table.setItem(i, 1, QTableWidgetItem(name))

    def _toggle_all(self, checked: bool) -> None:
        state = Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked
        for i in range(self._table.rowCount()):
            item = self._table.item(i, 0)
            if item:
                item.setCheckState(state)

    def _selected_tables(self) -> list[str]:
        result = []
        for i in range(self._table.rowCount()):
            item = self._table.item(i, 0)
            if item and item.checkState() == Qt.CheckState.Checked:
                name_item = self._table.item(i, 1)
                if name_item:
                    result.append(name_item.text())
        return result

    # ── Transfer ──────────────────────────────────────────────────

    @Slot()
    def _start_transfer(self) -> None:
        tables = self._selected_tables()
        if not tables:
            QMessageBox.warning(self, t("common.notice"), t("data_transfer.msg.no_tables"))
            return

        src_id = self._conn_map.get(self._src_conn.currentText(), "")
        tgt_id = self._conn_map.get(self._tgt_conn.currentText(), "")
        src_db = self._src_db.currentText()
        tgt_db = self._tgt_db.currentText()

        if not all([src_id, tgt_id, src_db, tgt_db]):
            QMessageBox.warning(self, t("common.notice"), t("data_transfer.msg.select_complete"))
            return

        opts = {
            "structure": self._opt_structure.isChecked(),
            "data": self._opt_data.isChecked(),
            "drop_if_exists": self._opt_drop.isChecked(),
            "truncate": self._opt_truncate.isChecked(),
            "batch_size": self._batch_size.value(),
        }

        tgt_conn_name = self._tgt_conn.currentText()
        reply = QMessageBox.question(
            self,
            t("data_transfer.msg.confirm"),
            t("data_transfer.confirm_detail", n=len(tables))
            + "\n"
            + "\n".join(f"  {tbl}" for tbl in tables[:10])
            + ("\n  ..." if len(tables) > 10 else "")
            + t("data_transfer.confirm_to", conn=tgt_conn_name, db=tgt_db),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if reply != QMessageBox.StandardButton.Yes:
            return

        self._btn_transfer.setEnabled(False)
        self._progress.show()
        self._progress.setRange(0, len(tables))
        self._progress.setValue(0)
        self._status.setText(t("data_transfer.msg.transferring"))

        self._worker = _TransferWorker(src_id, tgt_id, src_db, tgt_db, tables, opts)
        self._worker.progress.connect(self._on_progress)
        self._worker.finished.connect(self._on_finished)
        self._worker.start()

    def _on_progress(self, idx: int, msg: str) -> None:
        self._progress.setValue(idx)
        self._status.setText(msg)

    def _on_finished(self, total: int, errors: list[str]) -> None:
        self._progress.hide()
        self._btn_transfer.setEnabled(True)
        if errors:
            QMessageBox.warning(
                self,
                t("data_transfer.msg.partial_failure"),
                t("data_transfer.partial_failure_detail", errors=len(errors), total=total)
                + "\n"
                + "\n".join(errors[:5]),
            )
            self._status.setText(t("data_transfer.status_partial_failure", n=len(errors)))
        else:
            QMessageBox.information(
                self,
                t("data_transfer.msg.complete"),
                t("data_transfer.transfer_complete", total=total),
            )
            self._status.setText(t("data_transfer.status_complete", total=total))
