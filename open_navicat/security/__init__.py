"""Security governance for machine-driven database access.

The package is deliberately layered below :mod:`open_navicat.mcp`:

* :mod:`open_navicat.security.tiers` — the shared tier/risk vocabulary;
* :mod:`open_navicat.security.policy` — the policy document and its rules;
* :mod:`open_navicat.security.approvals` — out-of-band, single-use approvals;
* :mod:`open_navicat.security.audit` — the hash-linked audit trail;
* :mod:`open_navicat.security.context` — process-wide singletons.

Nothing here imports the MCP SDK or a database driver, so the rules can be
tested (and reused by the CLI/GUI) without either one.
"""

from __future__ import annotations

from open_navicat.security.approvals import (
    STATUS_APPROVED,
    STATUS_CONSUMED,
    STATUS_DENIED,
    STATUS_EXPIRED,
    STATUS_PENDING,
    Approval,
    ApprovalStore,
    sql_fingerprint,
)
from open_navicat.security.audit import AuditEvent, AuditLog, AuditVerification
from open_navicat.security.policy import Policy, find_policy, load_policy, parse_policy
from open_navicat.security.tiers import (
    RISK_HIGH,
    RISK_ORDER,
    RISK_READ,
    RISK_WRITE,
    TIER_FULL,
    TIER_READ,
    TIER_SAFE_WRITE,
    TIERS,
    clamp_tier,
    normalize_tier,
)

__all__ = [
    "Approval",
    "ApprovalStore",
    "AuditEvent",
    "AuditLog",
    "AuditVerification",
    "Policy",
    "RISK_HIGH",
    "RISK_ORDER",
    "RISK_READ",
    "RISK_WRITE",
    "STATUS_APPROVED",
    "STATUS_CONSUMED",
    "STATUS_DENIED",
    "STATUS_EXPIRED",
    "STATUS_PENDING",
    "TIER_FULL",
    "TIER_READ",
    "TIER_SAFE_WRITE",
    "TIERS",
    "clamp_tier",
    "find_policy",
    "load_policy",
    "normalize_tier",
    "parse_policy",
    "sql_fingerprint",
]
