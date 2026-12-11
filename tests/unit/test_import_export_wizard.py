"""Import/export wizard: database/table selection and the i18n key set.

The wizard used to open from the GUI with an empty database *and* an empty
table name, so an import ran against no table and an export quoted an empty
identifier into illegal SQL.  It now has a page that lists the databases of
the live connection and the tables of the selected database, and the choice
made there is what the import/export actually uses.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

if not isinstance(QApplication, type):  # pragma: no cover - mocked environment
    pytest.skip("PySide6 is mocked in this environment", allow_module_level=True)

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import open_navicat.i18n as i18n_pkg  # noqa: E402
from open_navicat.dal.connection_pool import connection_pool  # noqa: E402
from open_navicat.models.query_result import ColumnMeta, QueryResult  # noqa: E402
from open_navicat.models.table_schema import DatabaseInfo  # noqa: E402
from open_navicat.sql.migration import MigrationResult  # noqa: E402
from open_navicat.ui.dialogs.import_export_wizard import (  # noqa: E402
    ConfirmPage,
    DatabaseTablePage,
    ExportWizard,
    FilePage,
    FormatPage,
    ImportWizard,
    OptionsPage,
)

CONN_ID = "fake-conn"


# ---- doubles -------------------------------------------------------------


class FakeConnector:
    """Minimal connector double: databases, tables and one paged SELECT."""

    def __init__(self, databases, tables, engine="mysql"):
        self._databases = list(databases)
        self._tables = dict(tables)
        self._info = SimpleNamespace(engine=engine)
        self.executed: list[str] = []
        self.db_error: Exception | None = None
        self.table_error: Exception | None = None

    async def list_databases(self):
        if self.db_error is not None:
            raise self.db_error
        return [DatabaseInfo(name=name) for name in self._databases]

    async def list_tables(self, database):
        if self.table_error is not None:
            raise self.table_error
        return list(self._tables.get(database, []))

    async def execute(self, sql):
        self.executed.append(sql)
        if len(self.executed) == 1:
            return QueryResult(
                columns=[
                    ColumnMeta(name="id", data_type="INT"),
                    ColumnMeta(name="name", data_type="TEXT"),
                ],
                rows=[[1, "ada"]],
            )
        return QueryResult()


class FakeTreeItem:
    """Object-browser tree item double."""

    def __init__(self, payload):
        self._payload = payload

    def data(self, column, role):
        return self._payload

    def parent(self):
        return None


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture()
def connector(monkeypatch):
    """A fake connector served by the pool for ``CONN_ID``."""
    fake = FakeConnector(
        databases=["app", "log"],
        tables={"app": ["users", "orders"], "log": ["events"]},
    )
    monkeypatch.setattr(connection_pool, "get", lambda cid: fake if cid == CONN_ID else None)
    return fake


# ---- i18n -----------------------------------------------------------------


def _i18n_dir() -> Path:
    return Path(i18n_pkg.__file__).parent


def test_i18n_keys_are_symmetric():
    """zh_CN and en_US must carry exactly the same key set."""
    zh = json.loads((_i18n_dir() / "zh_CN.json").read_text(encoding="utf-8"))
    en = json.loads((_i18n_dir() / "en_US.json").read_text(encoding="utf-8"))
    assert set(zh) == set(en)
    assert len(zh) == len(en)
    assert len(zh) > 0


def test_new_wizard_keys_are_translated():
    """Every key the new page uses exists in both catalogues."""
    zh = json.loads((_i18n_dir() / "zh_CN.json").read_text(encoding="utf-8"))
    en = json.loads((_i18n_dir() / "en_US.json").read_text(encoding="utf-8"))
    for key in (
        "import_export.step_target",
        "import_export.label.target_database",
        "import_export.label.target_table",
        "import_export.label.source_database",
        "import_export.label.source_table",
        "import_export.msg.load_databases_failed",
        "import_export.msg.load_tables_failed",
        "import_export.msg.no_databases",
        "import_export.msg.no_tables",
        "import_export.msg.select_target",
    ):
        assert zh.get(key), key
        assert en.get(key), key
        assert zh[key] != key
        assert en[key] != key


# ---- page order ----------------------------------------------------------


def _page_types(wizard):
    return [type(wizard.page(page_id)) for page_id in wizard.pageIds()]


def test_import_wizard_page_order(qt_app):
    wiz = ImportWizard(CONN_ID, "", "")
    assert _page_types(wiz) == [FormatPage, DatabaseTablePage, FilePage, OptionsPage, ConfirmPage]


def test_export_wizard_page_order(qt_app):
    wiz = ExportWizard(CONN_ID, "", "")
    assert _page_types(wiz) == [FormatPage, DatabaseTablePage, FilePage, OptionsPage, ConfirmPage]


# ---- the selection page --------------------------------------------------


def test_page_lists_databases_and_tables(qt_app, connector):
    page = DatabaseTablePage(CONN_ID, is_import=True)
    page.refresh_databases()

    assert [page._db_combo.itemText(i) for i in range(page._db_combo.count())] == ["app", "log"]
    assert page.database() == "app"
    assert [page._table_combo.itemText(i) for i in range(page._table_combo.count())] == [
        "users",
        "orders",
    ]
    assert page.table() == "users"
    assert page.error_message() == ""


def test_page_refreshes_tables_when_database_changes(qt_app, connector):
    page = DatabaseTablePage(CONN_ID, is_import=True)
    page.refresh_databases()

    page._db_combo.setCurrentText("log")

    assert page.database() == "log"
    assert [page._table_combo.itemText(i) for i in range(page._table_combo.count())] == ["events"]
    assert page.table() == "events"


def test_page_prefills_defaults(qt_app, connector):
    page = DatabaseTablePage(CONN_ID, is_import=True)
    page.set_defaults("log", "events")
    page.refresh_databases()

    assert page.database() == "log"
    assert page.table() == "events"


def test_page_reports_listing_failure(qt_app, connector):
    connector.db_error = RuntimeError("connection refused")
    page = DatabaseTablePage(CONN_ID, is_import=True)
    page.refresh_databases()

    assert page.error_message()
    assert "connection refused" in page.error_message()
    assert page._status.text() == page.error_message()
    # A failed listing must not look like "this connection has no database".
    assert page._db_combo.count() == 0


def test_page_reports_table_listing_failure(qt_app, connector):
    connector.table_error = RuntimeError("permission denied")
    page = DatabaseTablePage(CONN_ID, is_import=True)
    page.refresh_databases()

    assert page.error_message()
    assert "permission denied" in page.error_message()
    assert page._status.text() == page.error_message()


def test_page_matches_schema_qualified_table_name(qt_app, connector):
    """PostgreSQL lists ``public.people``; the browser shows ``people``."""
    connector._databases = ["app"]
    connector._tables = {"app": ["public.people", "public.orders"]}
    page = DatabaseTablePage(CONN_ID, is_import=True)
    page.set_defaults("app", "people")
    page.refresh_databases()

    assert page.table() == "public.people"


# ---- the selection reaches the import/export ----------------------------


def test_import_uses_selected_database_and_table(qt_app, connector, tmp_path, monkeypatch):
    calls: list[dict] = []

    async def fake_run_migration(conn, database, table, path, **kwargs):
        calls.append({"database": database, "table": table, "path": path})
        return MigrationResult(rows_read=1, rows_written=1, committed=True)

    import open_navicat.sql.migration as migration_mod

    monkeypatch.setattr(migration_mod, "run_migration", fake_run_migration)

    source = tmp_path / "in.csv"
    source.write_text("id,name\n1,ada\n", encoding="utf-8")

    wiz = ImportWizard(CONN_ID, "app", "users")
    wiz._target_page.refresh_databases()
    # The user picks another database/table than the pre-filled default.
    wiz._target_page._db_combo.setCurrentText("log")
    wiz._target_page._table_combo.setCurrentText("events")
    wiz._file_page._path_input.setText(str(source))

    wiz._run_import()

    assert len(calls) == 1
    assert calls[0]["database"] == "log"
    assert calls[0]["table"] == "events"
    assert calls[0]["path"] == str(source)


def test_import_reports_missing_selection(qt_app, connector, tmp_path):
    from open_navicat.i18n import t

    wiz = ImportWizard(CONN_ID, "", "")
    wiz._file_page._path_input.setText(str(tmp_path / "in.csv"))
    wiz._run_import()

    assert wiz._confirm_page._result.text() == t("import_export.msg.select_target")


def test_import_reports_listing_failure(qt_app, connector, tmp_path):
    connector.db_error = RuntimeError("connection refused")
    wiz = ImportWizard(CONN_ID, "", "")
    wiz._target_page.refresh_databases()
    wiz._file_page._path_input.setText(str(tmp_path / "in.csv"))

    wiz._run_import()

    text = wiz._confirm_page._result.text()
    assert "connection refused" in text


def test_export_uses_selected_database_and_table(qt_app, connector, tmp_path, monkeypatch):
    calls: list[tuple] = []
    import open_navicat.sql.quoting as quoting_mod

    original = quoting_mod.quote_qualified

    def spy(name, engine="mysql", database=None):
        calls.append((name, engine, database))
        return original(name, engine, database)

    monkeypatch.setattr(quoting_mod, "quote_qualified", spy)

    out = tmp_path / "out.csv"
    wiz = ExportWizard(CONN_ID, "app", "users")
    wiz._target_page.refresh_databases()
    wiz._target_page._db_combo.setCurrentText("log")
    wiz._target_page._table_combo.setCurrentText("events")
    wiz._file_page._path_input.setText(str(out))

    wiz._run_export()

    assert calls == [("events", "mysql", "log")]
    assert connector.executed
    assert "`log`.`events`" in connector.executed[0]
    assert "ada" in out.read_text(encoding="utf-8-sig")


def test_export_reports_missing_selection(qt_app, connector, tmp_path):
    from open_navicat.i18n import t

    wiz = ExportWizard(CONN_ID, "", "")
    wiz._file_page._path_input.setText(str(tmp_path / "out.csv"))
    wiz._run_export()

    assert wiz._confirm_page._result.text() == t("import_export.msg.select_target")
    assert not connector.executed


def test_wizard_loads_the_selection_page_on_navigation(qt_app, connector):
    """Reaching the page in the wizard loads the live listing."""
    wiz = ImportWizard(CONN_ID, "", "")
    wiz.restart()  # start at the format page
    wiz.next()  # Format -> Database and Table

    assert wiz.currentId() == 1
    assert wiz._target_page.database() == "app"
    assert wiz._target_page.table() == "users"
    assert wiz._target_page.error_message() == ""


# ---- the object browser pre-fills the wizard -----------------------------


def _main_window():
    from open_navicat.ui.main_window import MainWindow

    return MainWindow()


def test_main_window_prefills_from_the_object_browser(qt_app, monkeypatch):
    window = _main_window()
    try:
        item = FakeTreeItem(
            {"type": "table", "name": "users", "database": "app", "connection_id": "conn-1"}
        )
        monkeypatch.setattr(type(window._object_browser), "currentItem", lambda self: item)

        assert window._get_wizard_prefill("conn-1") == ("app", "users")
        # A selection of another connection must not pre-fill this one.
        assert window._get_wizard_prefill("conn-2") == ("", "")
    finally:
        # ``close()`` would persist the window geometry into the developer's
        # real settings store; the window was never shown, so just drop it.
        window.deleteLater()


def test_main_window_prefill_is_empty_without_a_selection(qt_app, monkeypatch):
    window = _main_window()
    try:
        monkeypatch.setattr(type(window._object_browser), "currentItem", lambda self: None)
        assert window._get_wizard_prefill("conn-1") == ("", "")
    finally:
        # ``close()`` would persist the window geometry into the developer's
        # real settings store; the window was never shown, so just drop it.
        window.deleteLater()
