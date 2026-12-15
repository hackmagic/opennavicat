"""Access tiers and risk levels, shared by every policy-aware surface.

This vocabulary used to live inside :mod:`open_navicat.mcp.safety`.  It moved
here because the security package (policy files, approvals, audit) is the lower
layer: ``mcp`` and ``cli`` both speak it, and a policy file must be validated
without importing the MCP adapter.  ``mcp.safety`` re-exports every name, so
existing callers keep working unchanged.

Deliberate constraints:

* **Fail closed.**  An unknown tier spelling raises rather than degrading to a
  wider one, so a typo in a policy file cannot grant ``full``.
* **No I/O.**  This module only parses strings; it is safe to import anywhere.
"""

from __future__ import annotations

import re

from open_navicat.errors import PolicyDeniedError

# ---- tiers -----------------------------------------------------------------

TIER_READ = "read"
TIER_SAFE_WRITE = "safe-write"
TIER_FULL = "full"

#: Everything :func:`normalize_tier` can return, in widening order.
TIERS: tuple[str, ...] = (TIER_READ, TIER_SAFE_WRITE, TIER_FULL)

#: Accepted spellings, including the ones humans type in config files.
_TIER_ALIASES: dict[str, str] = {
    "read": TIER_READ,
    "readonly": TIER_READ,
    "read-only": TIER_READ,
    "safe": TIER_SAFE_WRITE,
    "safe-write": TIER_SAFE_WRITE,
    "safewrite": TIER_SAFE_WRITE,
    "write": TIER_SAFE_WRITE,
    "full": TIER_FULL,
    "all": TIER_FULL,
    "unrestricted": TIER_FULL,
}


# ---- risk levels -----------------------------------------------------------

RISK_READ = "read"
RISK_WRITE = "write"
RISK_HIGH = "high-risk"

#: Escalation order; the highest risk in a batch rates the whole batch.
RISK_ORDER: dict[str, int] = {RISK_READ: 0, RISK_WRITE: 1, RISK_HIGH: 2}

#: Every risk level a policy file may name.
RISKS: tuple[str, ...] = (RISK_READ, RISK_WRITE, RISK_HIGH)

#: Ceiling per tier.  ``full`` is the only tier that can reach ``high-risk``.
TIER_CEILING: dict[str, str] = {
    TIER_READ: RISK_READ,
    TIER_SAFE_WRITE: RISK_WRITE,
    TIER_FULL: RISK_HIGH,
}


def normalize_tier(value: str | None, default: str = TIER_READ) -> str:
    """Return the canonical tier name for ``value``.

    Empty/None falls back to ``default``; an unknown spelling raises
    :class:`PolicyDeniedError` rather than silently degrading to ``full`` —
    a typo in a config file must not widen access.
    """
    if value is None or not str(value).strip():
        return default
    key = re.sub(r"[\s_]+", "-", str(value).strip().lower())
    tier = _TIER_ALIASES.get(key)
    if tier is None:
        raise PolicyDeniedError(
            f"unknown access tier {value!r}; expected one of "
            + ", ".join(f"'{t}'" for t in TIERS),
            recoverable=True,
        )
    return tier


def clamp_tier(requested: str | None, ceiling: str | None) -> str:
    """The narrower of two tiers.

    Used for the operator's own limit, which is a ceiling rather than a default:
    a client may ask for a wider tier, but asking is not the same as being
    allowed.  An empty ceiling means no limit was configured.
    """
    want = normalize_tier(requested)
    if ceiling is None or not str(ceiling).strip():
        return want
    limit = normalize_tier(ceiling)
    return want if TIERS.index(want) <= TIERS.index(limit) else limit


__all__ = [
    "RISKS",
    "RISK_HIGH",
    "RISK_ORDER",
    "RISK_READ",
    "RISK_WRITE",
    "TIER_CEILING",
    "TIER_FULL",
    "TIER_READ",
    "TIER_SAFE_WRITE",
    "TIERS",
    "clamp_tier",
    "normalize_tier",
]
