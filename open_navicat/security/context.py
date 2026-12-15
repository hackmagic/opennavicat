"""Process-wide access to the policy, approval queue and audit log.

Three surfaces need the same three objects: the MCP tools, the CLI commands
that approve requests, and the audit viewer.  Building them per call would
re-read the policy file and reopen SQLite connections on every tool call, so
they are created once here.

``configure`` exists so tests (and an embedder that owns its own data
directory) can substitute all three, and ``reset`` exists so a test cannot leak
a temporary database into the next one.  Neither is used by the normal runtime
path.
"""

from __future__ import annotations

import threading

from open_navicat.security.approvals import ApprovalStore
from open_navicat.security.audit import AuditLog
from open_navicat.security.policy import Policy, load_policy

_lock = threading.RLock()
_policy: Policy | None = None
_approvals: ApprovalStore | None = None
_audit: AuditLog | None = None


def get_policy() -> Policy:
    """The policy in force for this process."""
    global _policy
    with _lock:
        if _policy is None:
            _policy = load_policy()
        return _policy


def get_approvals() -> ApprovalStore:
    """The shared approval queue."""
    global _approvals
    with _lock:
        if _approvals is None:
            _approvals = ApprovalStore()
        return _approvals


def get_audit() -> AuditLog:
    """The shared audit log."""
    global _audit
    with _lock:
        if _audit is None:
            _audit = AuditLog()
        return _audit


def configure(
    *,
    policy: Policy | None = None,
    approvals: ApprovalStore | None = None,
    audit: AuditLog | None = None,
) -> None:
    """Replace any of the three objects; ``None`` leaves the current one."""
    global _policy, _approvals, _audit
    with _lock:
        if policy is not None:
            _policy = policy
        if approvals is not None:
            _approvals = approvals
        if audit is not None:
            _audit = audit


def reset() -> None:
    """Forget everything and close the stores this module opened."""
    global _policy, _approvals, _audit
    with _lock:
        if _approvals is not None:
            _approvals.close()
        if _audit is not None:
            _audit.close()
        _policy = None
        _approvals = None
        _audit = None


__all__ = ["configure", "get_approvals", "get_audit", "get_policy", "reset"]
