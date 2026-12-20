"""Policy as code — one document every surface reads.

Why a file instead of a flag: the MCP server, the CLI and (later) the GUI all
gate the same work, and a decision that lives in a command line only exists for
the process that was started with it.  A policy file is reviewable, diffable and
can be committed next to the schema it protects.

Discovery order, first match wins:

1. an explicit path (``--policy`` / ``load_policy(path=...)``);
2. ``$OPENNAVICAT_POLICY``;
3. ``.opennavicat/policy.json`` in the current directory or any parent;
4. ``<config dir>/policy.json``;
5. the built-in default below.

Unknown keys are rejected.  A misspelled ``deniedTables`` that is silently
ignored is worse than a startup error: the operator believes a table is
protected when it is not.  Keys starting with ``_`` are treated as comments so
a JSON file can still explain itself.
"""

from __future__ import annotations

import fnmatch
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from open_navicat.config import CONFIG_DIR
from open_navicat.errors import PolicyConfigError, PolicyDeniedError
from open_navicat.security.tiers import (
    RISK_HIGH,
    RISK_READ,
    RISK_WRITE,
    RISKS,
    TIER_FULL,
    TIER_READ,
    TIERS,
    clamp_tier,
    normalize_tier,
)

#: Directory a project commits its policy in.
WORKSPACE_DIR = ".opennavicat"
#: File name inside :data:`WORKSPACE_DIR` and the user config directory.
POLICY_FILENAME = "policy.json"
#: Environment override, useful in CI and for a throwaway policy.
POLICY_ENV = "OPENNAVICAT_POLICY"

#: The document version this build understands.
POLICY_VERSION = 1

_DEFAULT_ROW_LIMIT = 100
_DEFAULT_TIMEOUT_S = 30.0
_DEFAULT_APPROVAL_TTL_S = 900.0


def _positive_int(value: Any, field: str, *, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise PolicyConfigError(f"{field} must be a positive integer, got {value!r}")
    if maximum is not None and value > maximum:
        raise PolicyConfigError(f"{field} must be at most {maximum}, got {value}")
    return value


def _positive_float(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise PolicyConfigError(f"{field} must be a positive number, got {value!r}")
    return float(value)


def _string_list(value: Any, field: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        raise PolicyConfigError(f"{field} must be a list of strings, got {type(value).__name__}")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise PolicyConfigError(f"{field} must contain non-empty strings, got {item!r}")
        out.append(item.strip())
    return tuple(out)


def _tier(value: Any, field: str) -> str:
    try:
        return normalize_tier(value)
    except PolicyDeniedError as err:
        raise PolicyConfigError(f"{field}: {err.detail}") from err


def _risk(value: Any, field: str) -> str:
    text = str(value).strip().lower().replace("_", "-")
    if text == "high" or text == "highrisk":
        text = RISK_HIGH
    if text not in RISKS:
        raise PolicyConfigError(
            f"{field} must name a risk level ({', '.join(RISKS)}), got {value!r}"
        )
    return text


@dataclass(frozen=True)
class Policy:
    """The resolved access policy.

    Immutable on purpose: a caller that wants a different policy loads a
    different document, so two threads cannot observe a half-updated rule.
    """

    version: int = POLICY_VERSION
    #: Tier used when the caller does not ask for one.
    default_tier: str = TIER_READ
    #: Widest tier any surface may reach, whatever the caller requests.
    max_tier: str = TIER_FULL
    #: Databases (glob patterns) where only reads are allowed.
    read_only_databases: tuple[str, ...] = ()
    #: Tables (glob patterns, ``schema.table`` or bare name) that may not be
    #: read or written through an agent surface.
    denied_tables: tuple[str, ...] = ()
    #: Risk levels that need a human approval, out of band.
    require_approval: tuple[str, ...] = (RISK_WRITE, RISK_HIGH)
    #: Maximum rows a tool returns in one call.
    row_limit: int = _DEFAULT_ROW_LIMIT
    #: Wall-clock budget for one statement, seconds.
    timeout_s: float = _DEFAULT_TIMEOUT_S
    #: Mask personal-data columns in results before they leave the process.
    mask_results: bool = True
    #: How long an approval stays valid, seconds.
    approval_ttl_s: float = _DEFAULT_APPROVAL_TTL_S
    #: Where the document came from (a path, an env var, or the default).
    source: str = "built-in default"

    # ---- matching ----------------------------------------------------------

    @staticmethod
    def _matches(pattern: str, *candidates: str) -> bool:
        needle = pattern.strip().lower()
        if not needle:
            return False
        return any(fnmatch.fnmatchcase(c.strip().lower(), needle) for c in candidates if c)

    def database_is_read_only(self, database: str) -> bool:
        """True when ``database`` matches a read-only pattern."""
        return any(self._matches(p, database) for p in self.read_only_databases)

    def table_is_denied(self, database: str, table: str) -> bool:
        """True when ``table`` matches a denied pattern.

        Both the bare name and the qualified ``database.table`` are matched, so
        ``secrets`` protects the table in every schema while
        ``app.secrets`` protects exactly one.
        """
        bare = table.rsplit(".", 1)[-1]
        qualified = table if "." in table else f"{database}.{table}" if database else table
        return any(
            self._matches(pattern, table, bare, qualified) for pattern in self.denied_tables
        )

    # ---- enforcement -------------------------------------------------------

    def effective_tier(self, requested: str | None, operator_ceiling: str | None = None) -> str:
        """Narrow ``requested`` by this policy and by the process ceiling."""
        wanted = normalize_tier(requested, default=self.default_tier)
        by_policy = clamp_tier(wanted, self.max_tier)
        return clamp_tier(by_policy, operator_ceiling) if operator_ceiling else by_policy

    def approval_required(self, risk: str) -> bool:
        """True when a human must approve a statement at this risk level."""
        return risk in self.require_approval and risk != RISK_READ

    def check_database(self, database: str, *, writing: bool) -> None:
        """Refuse a write against a read-only database."""
        if writing and database and self.database_is_read_only(database):
            raise PolicyDeniedError(
                f"database '{database}' is read-only in the policy in force "
                f"({self.source}); writes are refused",
                recoverable=True,
            )

    def check_tables(self, database: str, tables: tuple[str, ...] | list[str]) -> None:
        """Refuse a request that touches a denied table.

        Checked before execution, including for reads: an agent that can dump a
        credentials table has done the damage whether or not the statement is a
        write.
        """
        denied = sorted({t for t in tables if t and self.table_is_denied(database, t)})
        if denied:
            raise PolicyDeniedError(
                "the policy in force denies access to "
                + ", ".join(denied)
                + f" ({self.source})",
                recoverable=True,
            )

    # ---- presentation ------------------------------------------------------

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.version,
            "defaultTier": self.default_tier,
            "maxTier": self.max_tier,
            "readOnlyDatabases": list(self.read_only_databases),
            "deniedTables": list(self.denied_tables),
            "requireApproval": list(self.require_approval),
            "limits": {"rowLimit": self.row_limit, "timeoutSeconds": self.timeout_s},
            "maskResults": self.mask_results,
            "approvalTtlSeconds": self.approval_ttl_s,
            "source": self.source,
        }

    def describe(self) -> list[str]:
        """Human sentences for ``opennavicat policy show``."""
        lines = [
            f"policy source: {self.source}",
            f"default tier: {self.default_tier} (max {self.max_tier})",
            f"row limit: {self.row_limit}, timeout: {self.timeout_s:g}s, "
            f"mask results: {'yes' if self.mask_results else 'no'}",
            f"approval required for: {', '.join(self.require_approval) or 'nothing'} "
            f"(valid {self.approval_ttl_s:g}s)",
        ]
        if self.read_only_databases:
            lines.append("read-only databases: " + ", ".join(self.read_only_databases))
        if self.denied_tables:
            lines.append("denied tables: " + ", ".join(self.denied_tables))
        return lines


#: Keys a document may carry, with their accepted spellings.
_KEY_ALIASES: dict[str, str] = {
    "version": "version",
    "defaulttier": "default_tier",
    "default_tier": "default_tier",
    "maxtier": "max_tier",
    "max_tier": "max_tier",
    "readonlydatabases": "read_only_databases",
    "read_only_databases": "read_only_databases",
    "deniedtables": "denied_tables",
    "denied_tables": "denied_tables",
    "requireapproval": "require_approval",
    "require_approval": "require_approval",
    "limits": "limits",
    "rowlimit": "row_limit",
    "row_limit": "row_limit",
    "timeoutseconds": "timeout_s",
    "timeout_seconds": "timeout_s",
    "maskresults": "mask_results",
    "mask_results": "mask_results",
    "approvalttlseconds": "approval_ttl_s",
    "approval_ttl_seconds": "approval_ttl_s",
    # Presentation metadata: ``Policy.to_dict()`` includes it so ``policy show
    # --json`` is self-describing; feeding that output back in is ignored.
    "source": "source",
}


def parse_policy(raw: Mapping[str, Any], *, source: str = "policy document") -> Policy:
    """Validate one decoded document and return a :class:`Policy`.

    Every failure is a :class:`PolicyConfigError` naming the offending field:
    a policy that cannot be understood must stop the process, never fall back
    to something more permissive.
    """
    if not isinstance(raw, Mapping):
        raise PolicyConfigError(f"{source} must contain a JSON object")

    values: dict[str, Any] = {}
    for key, value in raw.items():
        if key.startswith("_"):
            continue
        canonical = _KEY_ALIASES.get(str(key).strip().lower())
        if canonical is None:
            allowed = ", ".join(sorted(set(_KEY_ALIASES.values())))
            raise PolicyConfigError(f"{source}: unknown key {key!r}; allowed keys: {allowed}")
        if canonical in values:
            raise PolicyConfigError(f"{source}: key {key!r} is set twice")
        if canonical == "source":
            continue
        values[canonical] = value

    version = values.get("version", POLICY_VERSION)
    if version != POLICY_VERSION:
        raise PolicyConfigError(
            f"{source}: unsupported policy version {version!r}; this build reads version "
            f"{POLICY_VERSION}"
        )

    limits = values.get("limits", {})
    if limits is None:
        limits = {}
    if not isinstance(limits, Mapping):
        raise PolicyConfigError(f"{source}: limits must be an object")

    def limit(name: str, alias: str) -> Any:
        if name in values:
            return values[name]
        return limits.get(alias, limits.get(name))

    row_limit = limit("row_limit", "rowLimit")
    timeout_s = limit("timeout_s", "timeoutSeconds")
    approval_ttl_s = values.get("approval_ttl_s")

    require_approval = values.get("require_approval")
    risks: tuple[str, ...]
    if require_approval is None:
        risks = (RISK_WRITE, RISK_HIGH)
    else:
        risks = tuple(
            _risk(item, "requireApproval")
            for item in _string_list(require_approval, "requireApproval")
        )

    mask = values.get("mask_results", True)
    if not isinstance(mask, bool):
        raise PolicyConfigError(f"{source}: maskResults must be true or false")

    return Policy(
        version=POLICY_VERSION,
        default_tier=_tier(values.get("default_tier", TIER_READ), "defaultTier"),
        max_tier=_tier(values.get("max_tier", TIER_FULL), "maxTier"),
        read_only_databases=_string_list(
            values.get("read_only_databases"), "readOnlyDatabases"
        ),
        denied_tables=_string_list(values.get("denied_tables"), "deniedTables"),
        require_approval=risks,
        row_limit=_positive_int(row_limit, "limits.rowLimit")
        if row_limit is not None
        else _DEFAULT_ROW_LIMIT,
        timeout_s=_positive_float(timeout_s, "limits.timeoutSeconds")
        if timeout_s is not None
        else _DEFAULT_TIMEOUT_S,
        mask_results=mask,
        approval_ttl_s=_positive_float(approval_ttl_s, "approvalTtlSeconds")
        if approval_ttl_s is not None
        else _DEFAULT_APPROVAL_TTL_S,
        source=source,
    )


def workspace_dir(*, start: Path | None = None) -> Path:
    """The nearest ``.opennavicat`` directory, or one in the current directory.

    Policy, migrations and any future workspace artifact live here so a
    repository can commit them together.  An existing directory wins over
    creating a new one, which keeps a nested project from silently writing its
    own policy next to a parent's.
    """
    current = (start or Path.cwd()).resolve()
    for directory in (current, *current.parents):
        candidate = directory / WORKSPACE_DIR
        if candidate.is_dir():
            return candidate
    return current / WORKSPACE_DIR


def find_policy(*, start: Path | None = None, env: Mapping[str, str] | None = None) -> Path | None:
    """Locate the policy document without reading it, or return ``None``."""
    environment = os.environ if env is None else env
    override = environment.get(POLICY_ENV, "").strip()
    if override:
        return Path(override).expanduser()

    current = (start or Path.cwd()).resolve()
    for directory in (current, *current.parents):
        candidate = directory / WORKSPACE_DIR / POLICY_FILENAME
        if candidate.is_file():
            return candidate

    user = CONFIG_DIR / POLICY_FILENAME
    return user if user.is_file() else None


def read_policy(path: Path) -> Policy:
    """Read and validate one document."""
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as err:
        raise PolicyConfigError(f"cannot read policy {path}: {err}") from err
    try:
        raw = json.loads(text)
    except json.JSONDecodeError as err:
        raise PolicyConfigError(f"policy {path} is not valid JSON: {err}") from err
    return parse_policy(raw, source=str(path))


def load_policy(
    path: str | Path | None = None,
    *,
    start: Path | None = None,
    env: Mapping[str, str] | None = None,
) -> Policy:
    """Load the policy in force, or the built-in default.

    An explicitly named policy that does not exist is an error: the operator
    asked for a specific document, and silently running with the default would
    be a downgrade.
    """
    if path:
        explicit = Path(path).expanduser()
        if not explicit.is_file():
            raise PolicyConfigError(f"policy file not found: {explicit}")
        return read_policy(explicit)

    found = find_policy(start=start, env=env)
    if found is None:
        return Policy()
    if not found.is_file():
        raise PolicyConfigError(f"{POLICY_ENV} points at a missing file: {found}")
    return read_policy(found)


#: Written by ``opennavicat policy init``.  Every rule is present so the file
#: documents itself; the values are the conservative default.
TEMPLATE: dict[str, Any] = {
    "_comment": (
        "OpenNavicat policy. Commit this file with your schema. "
        "deniedTables and readOnlyDatabases accept glob patterns."
    ),
    "version": POLICY_VERSION,
    "defaultTier": TIER_READ,
    "maxTier": TIER_FULL,
    "readOnlyDatabases": [],
    "deniedTables": [],
    "requireApproval": [RISK_WRITE, RISK_HIGH],
    "limits": {"rowLimit": _DEFAULT_ROW_LIMIT, "timeoutSeconds": _DEFAULT_TIMEOUT_S},
    "maskResults": True,
    "approvalTtlSeconds": _DEFAULT_APPROVAL_TTL_S,
}


def write_template(path: Path, *, force: bool = False) -> Path:
    """Write :data:`TEMPLATE` to ``path``; refuses to clobber without ``force``."""
    if path.exists() and not force:
        raise PolicyConfigError(f"{path} already exists; pass --force to overwrite")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(TEMPLATE, indent=2) + "\n", encoding="utf-8")
    return path


__all__ = [
    "POLICY_ENV",
    "POLICY_FILENAME",
    "POLICY_VERSION",
    "Policy",
    "TEMPLATE",
    "WORKSPACE_DIR",
    "find_policy",
    "load_policy",
    "parse_policy",
    "read_policy",
    "workspace_dir",
    "write_template",
]
