"""Tests for the hash-linked audit trail (open_navicat.security.audit)."""

from __future__ import annotations

import json
import sqlite3

import pytest

from open_navicat.security import audit as a


@pytest.fixture()
def log(tmp_path) -> a.AuditLog:
    return a.AuditLog(tmp_path / "audit.sqlite")


def _record(log: a.AuditLog, **overrides):
    fields = {
        "action": "execute_query",
        "decision": "executed",
        "connection_id": "c1",
        "database": "app",
        "sql": "SELECT 1",
        "risk": "read",
        "tier": "read",
    }
    fields.update(overrides)
    return log.record(**fields)


class TestWriting:
    def test_the_first_event_starts_at_genesis(self, log) -> None:
        event = _record(log)
        assert event.seq == 1
        assert event.prev_hash == a.GENESIS
        assert len(event.hash) == 64
        assert event.ts > 0

    def test_events_link_to_their_predecessor(self, log) -> None:
        first = _record(log)
        second = _record(log, action="execute_command")
        assert second.seq == 2
        assert second.prev_hash == first.hash
        assert second.hash != first.hash

    def test_the_statement_is_redacted_and_trimmed(self, log) -> None:
        event = _record(log, sql="UPDATE users SET password = 'hunter2'")
        assert "hunter2" not in event.sql_text
        assert len(_record(log, sql="x" * 10_000).sql_text) <= a.MAX_SQL_CHARS

    def test_the_detail_is_redacted(self, log) -> None:
        event = _record(log, detail="login failed for password=hunter2")
        assert "hunter2" not in event.detail

    def test_counts_are_optional(self, log) -> None:
        event = _record(log, row_count=5, affected_rows=2, duration_ms=12.3456)
        assert event.row_count == 5
        assert event.affected_rows == 2
        assert event.duration_ms == 12.346


class TestReading:
    def test_get_by_id(self, log) -> None:
        event = _record(log)
        assert log.get(event.id).seq == event.seq

    def test_unknown_id(self, log) -> None:
        assert log.get("evt_missing") is None

    def test_list_is_newest_first_and_limited(self, log) -> None:
        for _ in range(3):
            _record(log)
        events = log.list_events(limit=2)
        assert [e.seq for e in events] == [3, 2]
        assert log.count() == 3

    def test_list_filters(self, log) -> None:
        _record(log, action="execute_query")
        _record(log, action="open_session", decision="allowed")
        _record(log, action="execute_query", outcome="error", decision="denied")
        assert [e.seq for e in log.list_events(action="execute_query")] == [3, 1]
        assert [e.seq for e in log.list_events(decision="denied")] == [3]
        assert [e.seq for e in log.list_events(outcome="error")] == [3]


class TestVerification:
    def test_an_untouched_log_verifies(self, log) -> None:
        for _ in range(5):
            _record(log)
        result = log.verify()
        assert result.ok is True
        assert result.checked == 5

    def test_an_empty_log_verifies(self, log) -> None:
        assert log.verify().ok is True

    def test_editing_a_row_breaks_the_chain(self, log, tmp_path) -> None:
        for _ in range(3):
            _record(log)
        raw = sqlite3.connect(str(tmp_path / "audit.sqlite"))
        raw.execute("UPDATE audit_events SET sql_text = 'DELETE FROM users' WHERE seq = 2")
        raw.commit()
        raw.close()

        result = log.verify()
        assert result.ok is False
        assert result.first_bad_seq == 2
        assert "do not match" in result.reason

    def test_deleting_a_row_breaks_the_chain(self, log, tmp_path) -> None:
        for _ in range(3):
            _record(log)
        raw = sqlite3.connect(str(tmp_path / "audit.sqlite"))
        raw.execute("DELETE FROM audit_events WHERE seq = 2")
        raw.commit()
        raw.close()

        result = log.verify()
        assert result.ok is False
        assert result.first_bad_seq == 3
        assert "previous-event hash" in result.reason

    def test_verification_serialises(self, log) -> None:
        _record(log)
        payload = log.verify().to_dict()
        assert payload == {"ok": True, "checked": 1}


class TestExport:
    def test_jsonl_round_trips(self, log, tmp_path) -> None:
        _record(log)
        target = tmp_path / "export" / "audit.jsonl"
        assert log.export(target) == 1
        lines = target.read_text(encoding="utf-8").strip().splitlines()
        assert json.loads(lines[0])["action"] == "execute_query"

    def test_json_round_trips(self, log, tmp_path) -> None:
        for _ in range(2):
            _record(log)
        target = tmp_path / "audit.json"
        assert log.export(target, fmt="json") == 2
        assert len(json.loads(target.read_text(encoding="utf-8"))) == 2

    def test_an_unknown_format_is_refused(self, log, tmp_path) -> None:
        with pytest.raises(ValueError):
            log.export(tmp_path / "audit.csv", fmt="csv")
