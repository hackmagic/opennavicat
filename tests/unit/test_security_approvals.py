"""Tests for the out-of-band approval queue (open_navicat.security.approvals)."""

from __future__ import annotations

import pytest

from open_navicat.errors import ApprovalError
from open_navicat.security import approvals as a


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, now: float = 1_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture()
def clock() -> Clock:
    return Clock()


@pytest.fixture()
def store(tmp_path, clock) -> a.ApprovalStore:
    return a.ApprovalStore(tmp_path / "approvals.sqlite", clock=clock)


def _create(
    store: a.ApprovalStore,
    sql: str = "DELETE FROM users WHERE id = 1",
    **kwargs,
) -> a.Approval:
    fields = {
        "connection_id": "c1",
        "engine": "mysql",
        "database": "app",
        "sql": sql,
        "risk": "write",
        "tier": "safe-write",
        "reasons": ("row-scoped delete",),
    }
    fields.update(kwargs)
    return store.create(**fields)


class TestFingerprint:
    def test_whitespace_and_trailing_semicolon_do_not_matter(self) -> None:
        assert a.sql_fingerprint("DELETE  FROM users\nWHERE id = 1") == a.sql_fingerprint(
            "DELETE FROM users WHERE id = 1;"
        )

    def test_a_different_statement_has_a_different_hash(self) -> None:
        assert a.sql_fingerprint("DELETE FROM users WHERE id = 1") != a.sql_fingerprint(
            "DELETE FROM users WHERE id = 2"
        )


class TestCreate:
    def test_a_new_request_is_pending(self, store) -> None:
        approval = _create(store)
        assert approval.id.startswith("apr_")
        assert approval.status == a.STATUS_PENDING
        assert approval.connection_id == "c1"
        assert approval.reasons == ("row-scoped delete",)
        assert approval.expires_at > approval.created_at

    def test_an_identical_pending_request_is_reused(self, store) -> None:
        first = _create(store)
        second = _create(store)
        assert second.id == first.id
        assert store.pending_count() == 1

    def test_a_different_statement_gets_its_own_request(self, store) -> None:
        first = _create(store)
        second = _create(store, sql="DELETE FROM users WHERE id = 2")
        assert second.id != first.id

    def test_the_preview_is_redacted(self, store) -> None:
        approval = _create(store, sql="UPDATE users SET password = 'hunter2' WHERE id = 1")
        assert "hunter2" not in approval.sql_text
        assert "***" in approval.sql_text


class TestDecisions:
    def test_approve_then_consume(self, store) -> None:
        sql = "DELETE FROM users WHERE id = 1"
        approval = _create(store, sql=sql)
        approved = store.approve(approval.id, by="alice", note="ok")
        assert approved.status == a.STATUS_APPROVED
        assert approved.decided_by == "alice"

        consumed = store.consume(
            approval.id, connection_id="c1", sql_hash=a.sql_fingerprint(sql)
        )
        assert consumed.status == a.STATUS_CONSUMED
        assert consumed.consumed_at is not None

    def test_an_approval_cannot_be_used_twice(self, store) -> None:
        sql = "DELETE FROM users WHERE id = 1"
        approval = _create(store, sql=sql)
        store.approve(approval.id, by="alice")
        store.consume(approval.id, connection_id="c1", sql_hash=a.sql_fingerprint(sql))
        with pytest.raises(ApprovalError) as exc:
            store.consume(approval.id, connection_id="c1", sql_hash=a.sql_fingerprint(sql))
        assert "already used" in exc.value.detail

    def test_a_pending_request_cannot_be_consumed(self, store) -> None:
        approval = _create(store)
        with pytest.raises(ApprovalError) as exc:
            store.consume(approval.id, connection_id="c1", sql_hash="x")
        assert "still pending" in exc.value.detail

    def test_a_denied_request_cannot_be_consumed(self, store) -> None:
        approval = _create(store)
        store.deny(approval.id, by="alice", note="no")
        with pytest.raises(ApprovalError) as exc:
            store.consume(approval.id, connection_id="c1", sql_hash="x")
        assert "denied" in exc.value.detail
        assert "no" in exc.value.detail

    def test_a_wrong_connection_does_not_burn_the_approval(self, store) -> None:
        sql = "DELETE FROM users WHERE id = 1"
        approval = _create(store, sql=sql)
        store.approve(approval.id, by="alice")
        with pytest.raises(ApprovalError) as exc:
            store.consume(approval.id, connection_id="c2", sql_hash=a.sql_fingerprint(sql))
        assert "granted for connection" in exc.value.detail
        assert store.get(approval.id).status == a.STATUS_APPROVED

    def test_a_wrong_statement_does_not_burn_the_approval(self, store) -> None:
        approval = _create(store)
        store.approve(approval.id, by="alice")
        with pytest.raises(ApprovalError) as exc:
            store.consume(approval.id, connection_id="c1", sql_hash="not-the-hash")
        assert "different statement" in exc.value.detail
        assert store.get(approval.id).status == a.STATUS_APPROVED

    def test_an_unknown_id_is_reported(self, store) -> None:
        with pytest.raises(ApprovalError) as exc:
            store.approve("apr_missing")
        assert "unknown approval" in exc.value.detail

    def test_only_a_pending_request_can_be_approved(self, store) -> None:
        approval = _create(store)
        store.deny(approval.id, by="alice")
        with pytest.raises(ApprovalError):
            store.approve(approval.id, by="bob")

    def test_only_a_pending_request_can_be_denied(self, store) -> None:
        approval = _create(store)
        store.approve(approval.id, by="alice")
        with pytest.raises(ApprovalError):
            store.deny(approval.id, by="bob")


class TestExpiry:
    def test_a_request_expires_and_can_no_longer_be_consumed(self, store, clock) -> None:
        approval = _create(store, ttl_s=60)
        clock.advance(61)
        assert store.expire() == 1
        assert store.get(approval.id).status == a.STATUS_EXPIRED
        with pytest.raises(ApprovalError) as exc:
            store.consume(approval.id, connection_id="c1", sql_hash="x")
        assert "expired" in exc.value.detail

    def test_approving_an_expired_request_changes_its_status(self, store, clock) -> None:
        approval = _create(store, ttl_s=60)
        clock.advance(61)
        with pytest.raises(ApprovalError):
            store.approve(approval.id, by="alice")
        assert store.get(approval.id).status == a.STATUS_EXPIRED

    def test_listing_expires_stale_rows(self, store, clock) -> None:
        _create(store, ttl_s=60)
        clock.advance(61)
        assert store.list(status=a.STATUS_PENDING) == []
        assert store.pending_count() == 0


class TestListing:
    def test_list_filters_by_status(self, store) -> None:
        first = _create(store, sql="DELETE FROM a WHERE id = 1")
        second = _create(store, sql="DELETE FROM b WHERE id = 1")
        store.approve(second.id, by="alice")
        pending = store.list(status=a.STATUS_PENDING)
        approved = store.list(status=a.STATUS_APPROVED)
        assert [item.id for item in pending] == [first.id]
        assert [item.id for item in approved] == [second.id]

    def test_to_dict_carries_the_decision_fields(self, store) -> None:
        approval = _create(store)
        store.approve(approval.id, by="alice", note="looks right")
        payload = store.get(approval.id).to_dict()
        assert payload["status"] == "approved"
        assert payload["decidedBy"] == "alice"
        assert payload["note"] == "looks right"
        assert payload["expiresInSeconds"] >= 0
