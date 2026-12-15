"""Tests for the security & governance panel (approvals / policy / audit / migrations)."""

from __future__ import annotations

import json
import sqlite3

import pytest

pytest.importorskip("PySide6")

from PySide6.QtWidgets import QApplication  # noqa: E402

if not isinstance(QApplication, type):  # pragma: no cover - mocked environment
    pytest.skip("PySide6 is mocked in this environment", allow_module_level=True)

from open_navicat.i18n import t  # noqa: E402
from open_navicat.security import context as security  # noqa: E402
from open_navicat.security.approvals import ApprovalStore  # noqa: E402
from open_navicat.security.audit import AuditLog  # noqa: E402
from open_navicat.security.policy import Policy  # noqa: E402
from open_navicat.services.migration_service import MigrationStore  # noqa: E402
from open_navicat.ui.widgets.security_panel import SecurityPanel  # noqa: E402


@pytest.fixture()
def panel(tmp_path, monkeypatch, qtbot):
    approvals = ApprovalStore(tmp_path / "approvals.sqlite")
    audit = AuditLog(tmp_path / "audit.sqlite")
    security.configure(policy=Policy(), approvals=approvals, audit=audit)
    messages: dict[str, list] = {"question": [], "information": [], "warning": []}

    class FakeMessageBox:
        class StandardButton:
            Yes = 0x00004000
            No = 0x00010000

        @staticmethod
        def question(*args, **kwargs):
            messages["question"].append(args)
            return FakeMessageBox.StandardButton.Yes

        @staticmethod
        def information(*args, **kwargs):
            messages["information"].append(args)

        @staticmethod
        def warning(*args, **kwargs):
            messages["warning"].append(args)

    monkeypatch.setattr("open_navicat.ui.widgets.security_panel.QMessageBox", FakeMessageBox)
    try:
        widget = SecurityPanel("", str(tmp_path / "migrations"), None)
        qtbot.addWidget(widget)
        yield widget, approvals, audit, messages
    finally:
        security.reset()


def _select(tab, row: int = 0) -> None:
    """Select a table row the way a click would."""
    tab._table.selectRow(row)
    tab._show_selected()


def _pending(approvals, sql="DELETE FROM users WHERE id = 5"):
    return approvals.create(
        connection_id="c1",
        engine="mysql",
        database="app",
        sql=sql,
        risk="write",
        tier="safe-write",
        reasons=("row-scoped delete",),
    )


class TestTabs:
    def test_four_tabs_are_present(self, panel) -> None:
        widget, _, _, _ = panel
        tabs = widget._tabs
        assert tabs.count() == 4
        assert tabs.tabText(0) == t("security.tab.approvals")
        assert tabs.tabText(1) == t("security.tab.policy")
        assert tabs.tabText(2) == t("security.tab.audit")
        assert tabs.tabText(3) == t("security.tab.migrations")


class TestApprovals:
    def test_a_pending_request_is_listed(self, panel) -> None:
        widget, approvals, _, _ = panel
        approval = _pending(approvals)
        tab = widget._tabs.widget(0)
        tab._refresh()
        assert tab._table.rowCount() == 1
        assert tab._table.item(0, 0).text() == approval.id

    def test_selecting_a_row_shows_the_statement(self, panel) -> None:
        widget, approvals, _, _ = panel
        _pending(approvals)
        tab = widget._tabs.widget(0)
        tab._refresh()
        _select(tab)
        detail = tab._detail.toPlainText()
        assert "DELETE FROM users WHERE id = 5" in detail
        assert "row-scoped delete" in detail

    def test_approve_changes_the_status(self, panel) -> None:
        widget, approvals, _, _ = panel
        approval = _pending(approvals)
        tab = widget._tabs.widget(0)
        tab._refresh()
        _select(tab)
        tab._approve()
        assert approvals.get(approval.id).status == "approved"

    def test_deny_changes_the_status(self, panel) -> None:
        widget, approvals, _, _ = panel
        approval = _pending(approvals)
        tab = widget._tabs.widget(0)
        tab._refresh()
        _select(tab)
        tab._deny()
        assert approvals.get(approval.id).status == "denied"


class TestPolicy:
    def test_the_policy_document_is_shown(self, panel) -> None:
        widget, _, _, _ = panel
        text = widget._tabs.widget(1)._text.toPlainText()
        document = text.split("--- policy document ---\n", 1)[1]
        assert json.loads(document)["defaultTier"] == "read"


class TestAudit:
    def test_events_are_listed(self, panel) -> None:
        widget, _, audit, _ = panel
        audit.record(action="execute_query", decision="executed", sql="SELECT 1")
        audit.record(action="execute_query", decision="denied", sql="DROP TABLE t")
        tab = widget._tabs.widget(2)
        tab._refresh()
        assert tab._table.rowCount() == 2
        assert tab._table.item(0, 2).text() == "execute_query"

    def test_verify_reports_intact(self, panel) -> None:
        widget, _, audit, messages = panel
        audit.record(action="execute_query", decision="executed")
        widget._tabs.widget(2)._verify()
        assert messages["information"][-1][2] == t("security.audit.verify_ok", checked=1)

    def test_verify_reports_a_broken_chain(self, panel) -> None:
        widget, _, audit, messages = panel
        audit.record(action="execute_query", decision="executed", sql="SELECT 1")
        audit.record(action="execute_query", decision="executed", sql="SELECT 2")
        raw = sqlite3.connect(str(security.get_audit()._db.path))
        raw.execute("UPDATE audit_events SET sql_text = 'DROP TABLE users' WHERE seq = 1")
        raw.commit()
        raw.close()
        widget._tabs.widget(2)._verify()
        result = security.get_audit().verify()
        assert messages["warning"][-1][2] == t(
            "security.audit.verify_broken",
            seq=result.first_bad_seq,
            reason=result.reason,
        )


class TestMigrations:
    def test_migrations_are_listed(self, panel) -> None:
        widget, _, _, _ = panel
        tab = widget._tabs.widget(3)
        migration = tab._migrations().plan("CREATE TABLE t (id int)", name="t")
        tab._refresh()
        assert tab._table.rowCount() == 1
        assert tab._table.item(0, 0).text() == migration.id

    def test_apply_without_a_connection_prompts(self, panel) -> None:
        widget, _, _, messages = panel
        tab = widget._tabs.widget(3)
        tab._migrations().plan("CREATE TABLE t (id int)", name="t")
        tab._refresh()
        _select(tab)
        tab._apply()
        assert messages["information"]  # told to open a connection first
