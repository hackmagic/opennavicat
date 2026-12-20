"""Security & governance panel — approvals, policy, audit and migrations.

This is the human side of the agent contract in the desktop app: an AI client
asks for a write, the request lands in the approval queue, and a person reads
the statement here and approves or denies it.  The same panel shows the policy
in force, verifies the audit chain, and applies a reviewed migration against the
open connection.

Everything reads the same files the CLI and the MCP server do, so a decision
made here is visible to a waiting agent immediately, without a restart.
"""

from __future__ import annotations

import getpass
import json
import os
import threading
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from open_navicat.i18n import t
from open_navicat.security import context as security
from open_navicat.services.migration_service import (
    STATUS_APPLIED,
    STATUS_PLANNED,
    STATUS_ROLLED_BACK,
    MigrationStore,
    migrations,
)

_STATUSES = (STATUS_PLANNED, STATUS_APPLIED, STATUS_ROLLED_BACK)
_MIGRATION_STATUSES = dict(
    zip(_STATUSES, (t(f"security.migrations.status.{s}") for s in _STATUSES))
)
_PENDING = "pending"


def _approver() -> str:
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - identity is cosmetic
        return "human"


def _when(ts: float | None) -> str:
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S") if ts else "-"


def _fmt(value: str | None, fallback: str = "-") -> str:
    return value if value else fallback


class _Header(QWidget):
    """A title row with a stretch and an optional button slot."""

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        label = QLabel(title, self)
        label.setStyleSheet("font-size: 14px; font-weight: bold;")
        layout.addWidget(label)
        layout.addStretch()
        self._layout = layout

    def add_button(self, text: str, object_name: str = "", slot=None) -> QPushButton:
        button = QPushButton(text, self)
        if object_name:
            button.setObjectName(object_name)
        if slot:
            button.clicked.connect(slot)
        self._layout.addWidget(button)
        return button


class _ApprovalsTab(QWidget):
    """Pending and historical change requests, with approve / deny."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        header = _Header(t("security.tab.approvals"), self)
        self._btn_refresh = header.add_button(
            t("security.approvals.btn.refresh"), "ghost", self._refresh
        )
        self._btn_approve = header.add_button(
            t("security.approvals.btn.approve"), "primary", self._approve
        )
        self._btn_deny = header.add_button(t("security.approvals.btn.deny"), "danger", self._deny)
        layout.addWidget(header)

        splitter = QSplitter(Qt.Orientation.Vertical, self)
        self._table = QTableWidget(splitter)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.setColumnCount(7)
        self._table.setHorizontalHeaderLabels(
            [
                t("security.approvals.col.id"),
                t("security.approvals.col.status"),
                t("security.approvals.col.risk"),
                t("security.approvals.col.connection"),
                t("security.approvals.col.database"),
                t("security.approvals.col.expires"),
                t("security.approvals.col.statement"),
            ]
        )
        self._table.horizontalHeader().setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.verticalHeader().setVisible(False)
        self._table.itemSelectionChanged.connect(self._show_selected)

        self._detail = QTextEdit(splitter)
        self._detail.setReadOnly(True)

        splitter.addWidget(self._table)
        splitter.addWidget(self._detail)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

        self._items: dict[str, dict] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(5000)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()
        self._refresh()

    def _store(self):
        return security.get_approvals()

    def _refresh(self) -> None:
        rows: list[dict] = list(self._store().list(limit=100))
        self._items = {item.id: item.to_dict() for item in rows}
        self._table.setRowCount(len(rows))
        for i, item in enumerate(rows):
            for col, value in enumerate(
                [
                    item.id,
                    item.status,
                    item.risk,
                    item.connection_id or "-",
                    item.database or "-",
                    _when(item.expires_at),
                    (item.sql_text or "").replace("\n", " ")[:120],
                ]
            ):
                cell = QTableWidgetItem(str(value))
                if col == 1:
                    cell.setForeground(
                        Qt.GlobalColor.green
                        if item.status == "approved"
                        else Qt.GlobalColor.red
                        if item.status in ("denied", "expired")
                        else Qt.GlobalColor.darkYellow
                    )
                self._table.setItem(i, col, cell)
        if not rows:
            self._detail.setPlainText(t("security.approvals.empty"))
        else:
            self._show_selected()

    def _selected(self) -> dict | None:
        row = self._table.currentRow()
        if row < 0 or row >= len(self._items):
            return None
        return self._items[self._table.item(row, 0).text()]

    def _show_selected(self) -> None:
        payload = self._selected()
        if payload is None:
            return
        self._detail.setPlainText(self._describe(payload))

    @staticmethod
    def _describe(payload: dict) -> str:
        lines = [
            f"{payload.get('risk', '?')}  on  {payload.get('connectionId', '-')}"
            f" ({payload.get('engine', '?')}, {payload.get('database', '-')})",
            "",
            payload.get("sql", "") or "",
            "",
            f"status: {payload.get('status', '?')}   requested by: {payload.get('requestedBy', '-')}",
            f"expires: {payload.get('expiresAt', '-')}",
        ]
        reasons = payload.get("reasons") or []
        if reasons:
            lines.append("reasons: " + "; ".join(reasons))
        if payload.get("decidedBy"):
            lines.append(f"decided by: {payload['decidedBy']}  ({payload.get('note', '')})")
        return "\n".join(lines)

    def _approve(self) -> None:
        payload = self._selected()
        if payload is None:
            QMessageBox.information(self, t("common.notice"), t("security.approvals.none_selected"))
            return
        if not self._confirm(t("security.approvals.msg.confirm_approve")):
            return
        try:
            approved = self._store().approve(payload["id"], by=_approver())
        except Exception as err:  # noqa: BLE001 - surfaced to the user
            QMessageBox.warning(self, t("common.notice"), str(err))
            return
        self._refresh()
        QMessageBox.information(
            self, t("common.notice"), t("security.approvals.approved", id=approved.id)
        )

    def _deny(self) -> None:
        payload = self._selected()
        if payload is None:
            QMessageBox.information(self, t("common.notice"), t("security.approvals.none_selected"))
            return
        if not self._confirm(t("security.approvals.msg.confirm_deny")):
            return
        try:
            denied = self._store().deny(payload["id"], by=_approver())
        except Exception as err:  # noqa: BLE001 - surfaced to the user
            QMessageBox.warning(self, t("common.notice"), str(err))
            return
        self._refresh()
        QMessageBox.information(
            self, t("common.notice"), t("security.approvals.denied", id=denied.id)
        )

    @staticmethod
    def _confirm(question: str) -> bool:
        return (
            QMessageBox.question(
                None,
                t("security.title"),
                question,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )


class _PolicyTab(QWidget):
    """The policy document in force, read-only, plus its source."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        header = _Header(t("security.tab.policy"), self)
        self._btn_refresh = header.add_button(
            t("security.policy.btn.refresh"), "ghost", self._refresh
        )
        self._btn_edit = header.add_button(
            t("security.policy.btn.open_file"), "ghost", self._open_file
        )
        layout.addWidget(header)

        self._source = QLabel("", self)
        self._source.setWordWrap(True)
        self._source.setStyleSheet("color: #888;")
        layout.addWidget(self._source)

        self._text = QTextEdit(self)
        self._text.setReadOnly(True)
        self._text.setLineWrapMode(QTextEdit.LineWrapMode.NoWrap)
        layout.addWidget(self._text, 1)

        self._refresh()

    def _policy(self):
        return security.get_policy()

    def _refresh(self) -> None:
        try:
            doc = self._policy()
        except Exception as err:  # noqa: BLE001 - show the failure in place
            self._source.setText("")
            self._text.setPlainText(f"⚠ {err}")
            return
        self._source.setText(t("security.policy.source", source=doc.source))
        explain = "\n".join(doc.describe())
        payload = json.dumps(doc.to_dict(), indent=2, ensure_ascii=False)
        self._text.setPlainText(f"{explain}\n\n--- policy document ---\n{payload}")

    def _open_file(self) -> None:
        from open_navicat.security.policy import find_policy

        path = find_policy()
        if path is None:
            QMessageBox.information(self, t("common.notice"), t("security.policy.missing"))
            return
        import subprocess
        import sys

        try:
            if sys.platform == "win32":
                os.startfile(str(path))  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(path)])
            else:
                subprocess.Popen(["xdg-open", str(path)])
        except OSError as err:
            QMessageBox.warning(self, t("common.notice"), str(err))


class _AuditTab(QWidget):
    """The audit trail: list, verify the hash chain, export."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        header = _Header(t("security.tab.audit"), self)
        self._btn_verify = header.add_button(
            t("security.audit.btn.verify"), "primary", self._verify
        )
        self._btn_export = header.add_button(t("security.audit.btn.export"), "ghost", self._export)
        self._btn_refresh = header.add_button(
            t("security.audit.btn.refresh"), "ghost", self._refresh
        )
        layout.addWidget(header)

        self._table = QTableWidget(self)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.setColumnCount(8)
        self._table.setHorizontalHeaderLabels(
            [
                t("security.audit.col.seq"),
                t("security.audit.col.when"),
                t("security.audit.col.action"),
                t("security.audit.col.decision"),
                t("security.audit.col.conn"),
                t("security.audit.col.risk"),
                t("security.audit.col.outcome"),
                t("security.audit.col.rows"),
            ]
        )
        self._table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.verticalHeader().setVisible(False)
        layout.addWidget(self._table, 1)

        self._refresh()

    def _audit(self):
        return security.get_audit()

    def _refresh(self) -> None:
        events = self._audit().list_events(limit=200)
        self._table.setRowCount(len(events))
        for i, event in enumerate(events):
            for col, value in enumerate(
                [
                    str(event.seq),
                    _when(event.ts),
                    event.action,
                    event.decision,
                    event.connection_id or "-",
                    event.risk or "-",
                    event.outcome,
                    "-" if event.row_count is None else str(event.row_count),
                ]
            ):
                self._table.setItem(i, col, QTableWidgetItem(value))

    def _verify(self) -> None:
        result = self._audit().verify()
        if result.ok:
            QMessageBox.information(
                self,
                t("common.notice"),
                t("security.audit.verify_ok", checked=result.checked),
            )
        else:
            QMessageBox.warning(
                self,
                t("common.notice"),
                t(
                    "security.audit.verify_broken",
                    seq=result.first_bad_seq,
                    reason=result.reason,
                ),
            )

    def _export(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self, t("security.audit.btn.export"), "audit.jsonl", "JSONL (*.jsonl);;JSON (*.json)"
        )
        if not path:
            return
        fmt = "json" if path.endswith(".json") else "jsonl"
        try:
            written = self._audit().export(path, fmt=fmt)
        except Exception as err:  # noqa: BLE001 - surfaced to the user
            QMessageBox.warning(self, t("common.notice"), str(err))
            return
        QMessageBox.information(
            self, t("common.notice"), t("security.audit.export_ok", count=written, path=path)
        )


class _MigrationsTab(QWidget):
    """Reviewable migrations: list, inspect, apply or roll back."""

    done = Signal(object)

    def __init__(self, connection_id: str = "", migration_dir: str = "", parent=None) -> None:
        super().__init__(parent)
        self._connection_id = connection_id
        self._migration_dir = Path(migration_dir) if migration_dir else None
        self._store: MigrationStore | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)

        header = _Header(t("security.tab.migrations"), self)
        self._btn_refresh = header.add_button(
            t("security.migrations.btn.refresh"), "ghost", self._refresh
        )
        self._btn_apply = header.add_button(
            t("security.migrations.btn.apply"), "primary", self._apply
        )
        self._btn_rollback = header.add_button(
            t("security.migrations.btn.rollback"), "ghost", self._rollback
        )
        layout.addWidget(header)

        splitter = QSplitter(Qt.Orientation.Vertical, self)
        self._table = QTableWidget(splitter)
        self._table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self._table.setAlternatingRowColors(True)
        self._table.setColumnCount(5)
        self._table.setHorizontalHeaderLabels(
            [
                t("security.migrations.col.id"),
                t("security.migrations.col.status"),
                t("security.migrations.col.risk"),
                t("security.migrations.col.statements"),
                t("security.migrations.col.created"),
            ]
        )
        self._table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self._table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self._table.verticalHeader().setVisible(False)
        self._table.itemSelectionChanged.connect(self._show_selected)

        self._detail = QTextEdit(splitter)
        self._detail.setReadOnly(True)

        splitter.addWidget(self._table)
        splitter.addWidget(self._detail)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 2)
        layout.addWidget(splitter, 1)

        self._items: dict[str, dict] = {}
        self._timer = QTimer(self)
        self._timer.setInterval(10000)
        self._timer.timeout.connect(self._refresh)
        self._timer.start()
        self._refresh()

    def _migrations(self) -> MigrationStore:
        if self._store is None:
            self._store = migrations(directory=self._migration_dir)
        return self._store

    def _refresh(self) -> None:
        found = self._migrations().list(limit=100)
        self._items = {item.id: item.to_dict() for item in found}
        self._table.setRowCount(len(found))
        for i, item in enumerate(found):
            status_label = _MIGRATION_STATUSES.get(item.status, item.status)
            for col, value in enumerate(
                [
                    item.id,
                    status_label,
                    item.risk,
                    str(len(item.statements)),
                    _when(item.created_at),
                ]
            ):
                self._table.setItem(i, col, QTableWidgetItem(str(value)))
        if not found:
            self._detail.setPlainText(t("security.migrations.empty"))
        else:
            self._show_selected()

    def _selected(self) -> dict | None:
        row = self._table.currentRow()
        if row < 0 or row >= len(self._items):
            return None
        return self._items[self._table.item(row, 0).text()]

    def _show_selected(self) -> None:
        payload = self._selected()
        if payload is None:
            return
        lines = [payload.get("name", payload["id"]), ""]
        for index, stmt in enumerate(payload.get("statements", []), start=1):
            lines.append(
                f"{index}. [{stmt.get('verb', '?')}/{stmt.get('risk', '?')}] {stmt.get('sql', '')}"
            )
        self._detail.setPlainText("\n".join(lines))

    def _apply(self) -> None:
        payload = self._selected()
        if payload is None:
            QMessageBox.information(
                self, t("common.notice"), t("security.migrations.none_selected")
            )
            return
        if not self._confirm(t("security.migrations.confirm_apply")):
            return
        if not self._connection_id:
            QMessageBox.information(
                self, t("common.notice"), t("security.migrations.need_connection")
            )
            return
        self._run("apply", payload["id"])

    def _rollback(self) -> None:
        payload = self._selected()
        if payload is None:
            QMessageBox.information(
                self, t("common.notice"), t("security.migrations.none_selected")
            )
            return
        if not self._confirm(t("security.migrations.confirm_rollback")):
            return
        if not self._connection_id:
            QMessageBox.information(
                self, t("common.notice"), t("security.migrations.need_connection")
            )
            return
        self._run("rollback", payload["id"])

    def _run(self, action: str, migration_id: str) -> None:
        def work() -> None:
            store = self._migrations()
            try:
                if action == "apply":
                    outcome = store.apply(
                        migration_id, actor=_approver(), connection_id=self._connection_id
                    )
                else:
                    outcome = store.rollback(
                        migration_id, actor=_approver(), connection_id=self._connection_id
                    )
            except Exception as err:  # noqa: BLE001 - delivered to the UI
                self.done.emit({"ok": False, "error": str(err), "action": action})
                return
            self.done.emit({**outcome, "action": action})

        self.setEnabled(False)
        threading.Thread(target=work, daemon=True).start()

    def _on_done(self, outcome: dict) -> None:
        self.setEnabled(True)
        self._refresh()
        action = outcome.get("action", "apply")
        if outcome.get("ok"):
            message = (
                t("security.migrations.applied")
                if action == "apply"
                else t("security.migrations.rolled_back")
            )
            QMessageBox.information(self, t("common.notice"), message)
        else:
            QMessageBox.warning(
                self, t("common.notice"), outcome.get("error") or t("security.migrations.failed")
            )

    @staticmethod
    def _confirm(question: str) -> bool:
        return (
            QMessageBox.question(
                None,
                t("security.title"),
                question,
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            == QMessageBox.StandardButton.Yes
        )


class SecurityPanel(QWidget):
    """Tabs for approvals, policy, audit and migrations."""

    def __init__(self, connection_id: str = "", migration_dir: str = "", parent=None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self._tabs = QTabWidget(self)
        self._tabs.addTab(_ApprovalsTab(self), t("security.tab.approvals"))
        self._tabs.addTab(_PolicyTab(self), t("security.tab.policy"))
        self._tabs.addTab(_AuditTab(self), t("security.tab.audit"))
        self._migrations = _MigrationsTab(connection_id, migration_dir, self)
        self._migrations.done.connect(self._migrations._on_done)
        self._tabs.addTab(self._migrations, t("security.tab.migrations"))
        layout.addWidget(self._tabs)
