"""Unified structured error model for OpenNavicat.

Every user-facing failure in the codebase is expressed as a :class:`NavicatError`
(or one of its subclasses).  A single error carries both a stable machine
identity and the context needed to decide what to do with it:

``code``        stable machine key, e.g. ``ONV-QRY-002``.  Codes are never
                reused and never renamed; add new ones instead.
``message_key`` localizable key for UI text (future error i18n).
``detail``      human description, always passed through the redactor so
                passwords, tokens and DSN credentials cannot leak into logs.
``source``      origin domain: ``connection`` / ``query`` / ``driver`` /
                ``ai`` / ``plugin`` / ``config`` / ``sql``.
``stage``       the step that failed: ``resolve`` / ``import`` / ``connect`` /
                ``execute`` / ``parse`` / ``request`` ...
``recoverable`` the caller may retry the *operation*; the surrounding
                connection still looks alive.
``retryable``   the operation may be retried automatically (no side effects).

``NavicatError.to_dict()`` produces a stable JSON-friendly payload so the CLI,
the GUI and a future MCP server all render the *same* error identity instead of
each inventing their own string.

Design is original: DBX's public error contract was only consulted for *shape*
(which fields a caller needs), not copied.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

#: Error contract version.  Bump only when a field type/meaning changes.
ERROR_CONTRACT_VERSION = 1

# ---- domains -------------------------------------------------------------
SOURCE_CONNECTION = "connection"
SOURCE_QUERY = "query"
SOURCE_DRIVER = "driver"
SOURCE_SQL = "sql"
SOURCE_AI = "ai"
SOURCE_PLUGIN = "plugin"
SOURCE_CONFIG = "config"
#: A security policy decision rather than a technical failure.
SOURCE_SECURITY = "security"
#: Program update checks, downloads and installation.
SOURCE_UPDATE = "update"

# ---- stages --------------------------------------------------------------
STAGE_RESOLVE = "resolve"
STAGE_IMPORT = "import"
STAGE_CONNECT = "connect"
STAGE_EXECUTE = "execute"
STAGE_PARSE = "parse"
STAGE_REQUEST = "request"
STAGE_LOAD = "load"
STAGE_VERIFY = "verify"

# ---- stable error codes --------------------------------------------------
ERR_CONNECTION_FAILED = "ONV-CNN-001"
ERR_CONNECTION_CLOSED = "ONV-CNN-002"
ERR_SSH_TUNNEL_FAILED = "ONV-CNN-003"
ERR_ENGINE_UNSUPPORTED = "ONV-DRV-001"
ERR_DRIVER_MISSING = "ONV-DRV-002"
ERR_QUERY_FAILED = "ONV-QRY-001"
ERR_QUERY_TIMEOUT = "ONV-QRY-002"
ERR_QUERY_CANCELED = "ONV-QRY-003"
ERR_SQL_SYNTAX = "ONV-SQL-001"
ERR_AI_FAILED = "ONV-AI-001"
ERR_AI_TRANSIENT = "ONV-AI-002"
ERR_PLUGIN_FAILED = "ONV-PLG-001"
ERR_PLUGIN_MANIFEST_INVALID = "ONV-PLG-002"
ERR_PLUGIN_SIGNATURE_INVALID = "ONV-PLG-003"
ERR_PLUGIN_PERMISSION_DENIED = "ONV-PLG-004"
ERR_PLUGIN_VERSION_INCOMPATIBLE = "ONV-PLG-005"
ERR_PLUGIN_PACKAGE_MALFORMED = "ONV-PLG-006"
ERR_PLUGIN_DEPENDENCY_CONFLICT = "ONV-PLG-007"
ERR_CONFIG_INVALID = "ONV-CFG-001"
#: A password stored in the local configuration database could not be decrypted.
ERR_PASSWORD_DECRYPT_FAILED = "ONV-CFG-002"
#: A password could not be encrypted for the local configuration database.
ERR_PASSWORD_ENCRYPT_FAILED = "ONV-CFG-003"
#: Legacy plaintext passwords could not be migrated to encrypted storage.
ERR_PASSWORD_MIGRATION_FAILED = "ONV-CFG-004"
#: The operation was refused by an access policy (MCP tiers, read-only mode).
ERR_POLICY_DENIED = "ONV-SEC-001"
#: The policy document itself is missing, malformed or names an unknown rule.
ERR_POLICY_INVALID = "ONV-SEC-002"
#: The operation needs a human approval before it may run.
ERR_APPROVAL_REQUIRED = "ONV-SEC-003"
#: An approval id is unknown, expired, already used, or bound to another request.
ERR_APPROVAL_INVALID = "ONV-SEC-004"
#: The audit log failed an integrity check.
ERR_AUDIT_INTEGRITY = "ONV-SEC-005"
ERR_UPDATE_MANIFEST = "ONV-UPD-001"
ERR_UPDATE_SIGNATURE = "ONV-UPD-002"
ERR_UPDATE_DOWNLOAD = "ONV-UPD-003"
ERR_UPDATE_INSTALL = "ONV-UPD-004"
ERR_BATCH_INVALID = "ONV-BAT-001"
ERR_BATCH_NOT_FOUND = "ONV-BAT-002"
ERR_BATCH_STATE = "ONV-BAT-003"
ERR_BATCH_GUARD = "ONV-BAT-004"

#: Human labels for the code catalog; used by ``opennavicat doctor``-style tooling.
ERROR_CATALOG: dict[str, str] = {
    ERR_CONNECTION_FAILED: "database connection could not be established",
    ERR_CONNECTION_CLOSED: "the connection is not open",
    ERR_SSH_TUNNEL_FAILED: "ssh tunnel could not be established",
    ERR_ENGINE_UNSUPPORTED: "engine is not supported by this build",
    ERR_DRIVER_MISSING: "driver package for this engine is not installed",
    ERR_QUERY_FAILED: "the query did not complete",
    ERR_QUERY_TIMEOUT: "the query exceeded its time budget",
    ERR_QUERY_CANCELED: "the query was canceled by the caller",
    ERR_SQL_SYNTAX: "the sql could not be parsed",
    ERR_AI_FAILED: "the ai provider rejected the request",
    ERR_AI_TRANSIENT: "the ai provider failed transiently",
    ERR_PLUGIN_FAILED: "a plugin raised an error",
    ERR_PLUGIN_MANIFEST_INVALID: "the plugin manifest is missing or invalid",
    ERR_PLUGIN_SIGNATURE_INVALID: "the plugin package signature could not be verified",
    ERR_PLUGIN_PERMISSION_DENIED: "the plugin lacks a permission it needs",
    ERR_PLUGIN_VERSION_INCOMPATIBLE: "the plugin is not compatible with this version",
    ERR_PLUGIN_PACKAGE_MALFORMED: "the plugin package is malformed",
    ERR_PLUGIN_DEPENDENCY_CONFLICT: "the plugin conflicts with an installed plugin",
    ERR_CONFIG_INVALID: "configuration value is invalid",
    ERR_PASSWORD_DECRYPT_FAILED: "a stored password could not be decrypted",
    ERR_PASSWORD_ENCRYPT_FAILED: "a password could not be encrypted for local storage",
    ERR_PASSWORD_MIGRATION_FAILED: (
        "legacy plaintext passwords could not be migrated to encrypted storage"
    ),
    ERR_POLICY_DENIED: "the operation is not permitted by the current access policy",
    ERR_POLICY_INVALID: "the access policy document is invalid",
    ERR_APPROVAL_REQUIRED: "the operation needs a human approval",
    ERR_APPROVAL_INVALID: "the approval is unknown, expired, used or bound elsewhere",
    ERR_AUDIT_INTEGRITY: "the audit log failed its integrity check",
    ERR_UPDATE_MANIFEST: "the update manifest is missing or invalid",
    ERR_UPDATE_SIGNATURE: "the update package signature could not be verified",
    ERR_UPDATE_DOWNLOAD: "the update package could not be downloaded or verified",
    ERR_UPDATE_INSTALL: "the update package could not be installed",
    ERR_BATCH_INVALID: "the batch recipe or input is invalid",
    ERR_BATCH_NOT_FOUND: "the batch plan could not be found",
    ERR_BATCH_STATE: "the batch plan is not in a state that allows this operation",
    ERR_BATCH_GUARD: "the batch plan violates its safety guard",
}

# ---- redaction -----------------------------------------------------------

# Key names that carry a secret.  An optional single ``prefix_`` segment is
# allowed so ``access_token`` / ``client_secret`` / ``refresh_token`` are
# covered, while ``max_tokens`` is not (``token`` must end on a word
# boundary).  ``auth`` matches a bare ``auth=`` pair only, not ``Authorization``
# (no boundary after ``auth``), which stays with the bearer rule below.
_REDACT_KEY = (
    r"(?:[a-z]+[_-])?"
    r"(?:password|passwd|pwd|passphrase|secret|token|"
    r"api[_-]?key|apikey|private[_-]?key|access[_-]?key|secret[_-]?key|auth)"
)
# ``key=value`` / ``key: value`` / JSON ``"key": "value"``.  The optional quote
# after the key name is what makes the JSON spelling redactable.
_REDACT_TOKEN = re.compile(rf"(?i)\b({_REDACT_KEY})\b(['\"]?)(\s*[:=]\s*)(['\"]?)([^\s'\"]+)\4?")
# ``scheme://user:password@host``.  The user part may be empty (``redis://:pw@h``)
# and the password may itself contain ``@`` (``mongodb://u:p@ss@host``), so the
# password is matched as one or more ``@``-separated segments up to the last
# ``@`` of the run; the final segment may not contain ``/`` so that a plain URL
# with an ``@`` in its path is left alone.
_REDACT_DSN = re.compile(r"(?i)(://[^@\s/]*):((?:[^\s@]+@)*[^\s@/]+)@")
_REDACT_BEARER = re.compile(r"(?i)\b(bearer)\s+\S+")
# A stored secret: the ciphertext of a local-config password.  The value is
# already encrypted, but it must not reach a log line either -- it is the
# live secret for that connection.
_REDACT_STORED = re.compile(r"(?i)\benc:v1:[A-Za-z0-9_\-=]+")
# ``user:password@host`` with no scheme, e.g. a bare DSN body or a JDBC URL
# fragment. Kept separate from _REDACT_DSN so both spellings are covered.
_REDACT_USERINFO = re.compile(r"(?<![\w@/:])([\w.+-]+):((?:[^\s@]+@)*[^\s@/]+)@")


def _redact_pair(match: re.Match[str]) -> str:
    """Rebuild a ``key=value`` match with the value replaced by ``***``."""
    key, key_quote, sep, value_quote, _value = match.groups()
    return f"{key}{key_quote}{sep}{value_quote}***{value_quote}"


def redact(text: str) -> str:
    """Strip credentials out of ``text`` so it is safe to log or display.

    Handles ``password=x`` / ``password: x`` / ``"password": "x"`` pairs,
    ``scheme://user:pass@host`` credentials (including an empty user name and
    passwords that contain ``@``) and ``Bearer <token>`` headers.  Returns an
    empty string for non-strings.
    """
    if not text:
        return ""
    out = str(text)
    out = _REDACT_TOKEN.sub(_redact_pair, out)
    out = _REDACT_DSN.sub(r"\1:***@", out)
    out = _REDACT_BEARER.sub(r"\1 ***", out)
    out = _REDACT_STORED.sub("enc:v1:***", out)
    out = _REDACT_USERINFO.sub(r"\1:***@", out)
    return out


class NavicatError(Exception):
    """Base class for every structured OpenNavicat error.

    Subclasses only need to set the class-level defaults below; they inherit
    ``to_dict`` / ``render`` / ``from_exception`` for free.
    """

    CODE: str = ERR_CONNECTION_FAILED
    MESSAGE_KEY: str = ""
    SOURCE: str = SOURCE_CONNECTION
    STAGE: str = STAGE_EXECUTE
    RECOVERABLE: bool = False
    RETRYABLE: bool = False

    def __init__(
        self,
        detail: str | None = None,
        code: str | None = None,
        *,
        message_key: str | None = None,
        source: str | None = None,
        stage: str | None = None,
        recoverable: bool | None = None,
        retryable: bool | None = None,
        from_exc: BaseException | None = None,
    ) -> None:
        self.code = code or self.CODE
        self.message_key = message_key or self.MESSAGE_KEY
        self.source = source or self.SOURCE
        self.stage = stage or self.STAGE
        self.recoverable = self.RECOVERABLE if recoverable is None else recoverable
        self.retryable = self.RETRYABLE if retryable is None else retryable
        self.detail = redact(detail or ERROR_CATALOG.get(self.code, ""))
        self.raw: BaseException | None = from_exc
        super().__init__(self.detail)

    # ---- rendering ----

    def __str__(self) -> str:  # noqa: D105 - keep plain text for log callers
        return self.detail

    def render(self) -> str:
        """Single-line, code-prefixed form for CLI output."""
        return f"[{self.code}] {self.detail}"

    def to_dict(self) -> dict[str, Any]:
        """Stable JSON payload shared by CLI / GUI / MCP."""
        payload: dict[str, Any] = {
            "version": ERROR_CONTRACT_VERSION,
            "code": self.code,
            "messageKey": self.message_key,
            "detail": self.detail,
            "source": self.source,
            "stage": self.stage,
            "recoverable": self.recoverable,
            "retryable": self.retryable,
        }
        if self.raw is not None:
            payload["rawType"] = type(self.raw).__name__
            raw = redact(str(self.raw))
            if raw and raw != self.detail:
                payload["raw"] = raw[:300]
        return payload

    def user_message(self) -> str:
        """Text safe to show verbatim in a UI."""
        return self.detail

    # ---- construction helpers ----

    @classmethod
    def from_exception(
        cls,
        exc: BaseException,
        *,
        source: str = SOURCE_QUERY,
        stage: str = STAGE_EXECUTE,
    ) -> NavicatError:
        """Best-effort conversion of an arbitrary exception into a typed error.

        Never raises: if ``exc`` is already a :class:`NavicatError` it is
        returned unchanged, otherwise it is wrapped in the narrowest matching
        subclass so callers can branch on ``code``.
        """
        if isinstance(exc, NavicatError):
            return exc
        if isinstance(exc, (asyncio.TimeoutError, TimeoutError)):
            return QueryTimeoutError(redact(str(exc)), source=source, stage=stage, from_exc=exc)
        if isinstance(exc, asyncio.CancelledError):
            return QueryCanceledError(redact(str(exc)), source=source, stage=stage, from_exc=exc)
        if isinstance(exc, ImportError):
            if isinstance(exc, ModuleNotFoundError):
                return DriverNotFoundError(
                    f"driver package missing: {redact(str(exc))}",
                    source=SOURCE_DRIVER,
                    stage=STAGE_IMPORT,
                    from_exc=exc,
                )
            return DriverNotFoundError(
                redact(str(exc)), source=SOURCE_DRIVER, stage=STAGE_IMPORT, from_exc=exc
            )
        if isinstance(exc, ConnectionError):
            return DatabaseConnectionError(
                redact(str(exc)), source=source, stage=STAGE_CONNECT, from_exc=exc
            )
        if isinstance(exc, OSError):
            return DatabaseConnectionError(
                redact(str(exc)), source=source, stage=STAGE_CONNECT, from_exc=exc
            )
        if isinstance(exc, SyntaxError):
            return SQLError(redact(str(exc)), source=SOURCE_SQL, stage=STAGE_PARSE, from_exc=exc)
        if stage == STAGE_CONNECT:
            return DatabaseConnectionError(
                redact(str(exc)), source=source, stage=STAGE_CONNECT, from_exc=exc
            )
        return QueryExecutionError(redact(str(exc)), source=source, stage=stage, from_exc=exc)


class DatabaseConnectionError(NavicatError):
    """The database connection could not be established."""

    CODE = ERR_CONNECTION_FAILED
    SOURCE = SOURCE_CONNECTION
    STAGE = STAGE_CONNECT


class ConnectionClosedError(NavicatError):
    """An operation asked for a connection that is not open."""

    CODE = ERR_CONNECTION_CLOSED
    MESSAGE_KEY = "connection.closed"
    SOURCE = SOURCE_CONNECTION
    STAGE = STAGE_CONNECT
    RECOVERABLE = True
    RETRYABLE = True


class SSHTunnelError(NavicatError):
    """The ssh tunnel in front of the database could not be opened."""

    CODE = ERR_SSH_TUNNEL_FAILED
    SOURCE = SOURCE_CONNECTION
    STAGE = STAGE_CONNECT


class EngineNotSupportedError(NavicatError):
    """The requested engine is not part of this build's registry."""

    CODE = ERR_ENGINE_UNSUPPORTED
    SOURCE = SOURCE_DRIVER
    STAGE = STAGE_RESOLVE


class DriverNotFoundError(NavicatError):
    """The optional driver package for a supported engine is not installed."""

    CODE = ERR_DRIVER_MISSING
    SOURCE = SOURCE_DRIVER
    STAGE = STAGE_IMPORT


class QueryExecutionError(NavicatError):
    """The query ran but did not complete successfully."""

    CODE = ERR_QUERY_FAILED
    SOURCE = SOURCE_QUERY
    STAGE = STAGE_EXECUTE


class QueryTimeoutError(NavicatError):
    """The query exceeded its time budget."""

    CODE = ERR_QUERY_TIMEOUT
    SOURCE = SOURCE_QUERY
    STAGE = STAGE_EXECUTE
    RETRYABLE = True


class QueryCanceledError(NavicatError):
    """The caller canceled the query before it finished."""

    CODE = ERR_QUERY_CANCELED
    SOURCE = SOURCE_QUERY
    STAGE = STAGE_EXECUTE
    RECOVERABLE = True
    RETRYABLE = True


class SQLError(NavicatError):
    """The SQL could not be parsed or is not valid for the target dialect."""

    CODE = ERR_SQL_SYNTAX
    SOURCE = SOURCE_SQL
    STAGE = STAGE_PARSE


class PluginError(NavicatError):
    """A plugin raised an error during load or execution."""

    CODE = ERR_PLUGIN_FAILED
    SOURCE = SOURCE_PLUGIN
    STAGE = STAGE_LOAD


class PluginManifestError(PluginError):
    """``plugin.json`` is missing, unparseable, or fails validation."""

    CODE = ERR_PLUGIN_MANIFEST_INVALID
    STAGE = STAGE_PARSE


class PluginSignatureError(PluginError):
    """A package signature did not verify, or the key material is unusable."""

    CODE = ERR_PLUGIN_SIGNATURE_INVALID
    SOURCE = SOURCE_SECURITY
    STAGE = STAGE_VERIFY


class PluginPermissionError(PluginError):
    """The plugin asked for a permission it was not granted."""

    CODE = ERR_PLUGIN_PERMISSION_DENIED
    SOURCE = SOURCE_SECURITY
    STAGE = STAGE_RESOLVE


class PluginVersionError(PluginError):
    """Host or dependency version constraints are not satisfied."""

    CODE = ERR_PLUGIN_VERSION_INCOMPATIBLE
    STAGE = STAGE_RESOLVE


class PluginPackageError(PluginError):
    """The ``.onvpkg`` archive is structurally unusable."""

    CODE = ERR_PLUGIN_PACKAGE_MALFORMED
    STAGE = STAGE_RESOLVE


class PluginConflictError(PluginError):
    """Two installed plugins cannot coexist."""

    CODE = ERR_PLUGIN_DEPENDENCY_CONFLICT
    STAGE = STAGE_RESOLVE


class ConfigError(NavicatError):
    """A configuration value is missing or invalid."""

    CODE = ERR_CONFIG_INVALID
    SOURCE = SOURCE_CONFIG


class UpdateError(NavicatError):
    """A program update check, download or install step failed."""

    CODE = ERR_UPDATE_MANIFEST
    SOURCE = SOURCE_UPDATE
    STAGE = STAGE_PARSE


class UpdateSignatureError(UpdateError):
    """An update manifest or package failed signature verification."""

    CODE = ERR_UPDATE_SIGNATURE
    SOURCE = SOURCE_SECURITY
    STAGE = STAGE_VERIFY


class UpdateDownloadError(UpdateError):
    """An update package could not be downloaded or did not verify."""

    CODE = ERR_UPDATE_DOWNLOAD
    STAGE = STAGE_REQUEST
    RETRYABLE = True


class UpdateInstallError(UpdateError):
    """An update package could not be staged or applied."""

    CODE = ERR_UPDATE_INSTALL
    STAGE = STAGE_EXECUTE


class PasswordDecryptionError(NavicatError):
    """A password kept in the local configuration database could not be read.

    Raised instead of handing back an empty password: the local encryption
    key is missing, unreadable or belongs to another machine, and silently
    returning ``""`` would turn a broken key into a failed authentication
    with no explanation.
    """

    CODE = ERR_PASSWORD_DECRYPT_FAILED
    MESSAGE_KEY = "config.passwordDecryptFailed"
    SOURCE = SOURCE_CONFIG
    STAGE = STAGE_LOAD


class PasswordEncryptionError(NavicatError):
    """A password could not be encrypted with the local encryption key."""

    CODE = ERR_PASSWORD_ENCRYPT_FAILED
    MESSAGE_KEY = "config.passwordEncryptFailed"
    SOURCE = SOURCE_CONFIG
    STAGE = STAGE_EXECUTE


class PasswordMigrationError(NavicatError):
    """Legacy plaintext passwords could not be migrated to encrypted storage.

    The migration never drops a password: when it cannot rewrite a row the
    original value stays untouched and this error reports which connection
    needs attention.
    """

    CODE = ERR_PASSWORD_MIGRATION_FAILED
    MESSAGE_KEY = "config.passwordMigrationFailed"
    SOURCE = SOURCE_CONFIG
    STAGE = STAGE_LOAD


class PolicyDeniedError(NavicatError):
    """The caller is not allowed to perform this operation.

    Raised by the access-policy layer (MCP permission tiers, read-only mode,
    destructive-operation guards) rather than by a driver.  It is *recoverable*:
    widening the policy or picking a different operation resolves it, so the UI
    can offer that as an action instead of treating it as a crash.
    """

    CODE = ERR_POLICY_DENIED
    MESSAGE_KEY = "security.policyDenied"
    SOURCE = SOURCE_SECURITY
    STAGE = STAGE_RESOLVE
    RECOVERABLE = True


class PolicyConfigError(NavicatError):
    """The policy document could not be read or does not make sense.

    Distinct from :class:`PolicyDeniedError`: nothing was decided, the rules
    themselves are unusable.  Loading fails rather than falling back to the
    default, because a broken policy that silently widens access is the worst
    possible outcome.
    """

    CODE = ERR_POLICY_INVALID
    MESSAGE_KEY = "security.policyInvalid"
    SOURCE = SOURCE_SECURITY
    STAGE = STAGE_LOAD


class ApprovalRequiredError(NavicatError):
    """A human must approve this operation before it can run.

    The message names the pending request so an agent can surface it instead of
    retrying the same call with a flag it is not allowed to set.
    """

    CODE = ERR_APPROVAL_REQUIRED
    MESSAGE_KEY = "security.approvalRequired"
    SOURCE = SOURCE_SECURITY
    STAGE = STAGE_RESOLVE
    RECOVERABLE = True


class ApprovalError(NavicatError):
    """An approval id could not be spent.

    Covers the whole lifecycle: unknown id, still pending, denied, expired,
    already consumed, or granted for a different connection/statement.
    """

    CODE = ERR_APPROVAL_INVALID
    MESSAGE_KEY = "security.approvalInvalid"
    SOURCE = SOURCE_SECURITY
    STAGE = STAGE_VERIFY
    RECOVERABLE = True


class AuditIntegrityError(NavicatError):
    """The audit trail does not verify."""

    CODE = ERR_AUDIT_INTEGRITY
    MESSAGE_KEY = "security.auditIntegrity"
    SOURCE = SOURCE_SECURITY
    STAGE = STAGE_VERIFY


class AIError(NavicatError):
    """The AI provider rejected the request (auth, unknown model, bad input)."""

    CODE = ERR_AI_FAILED
    SOURCE = SOURCE_AI
    STAGE = STAGE_REQUEST


class AITransientError(AIError):
    """Transient AI failure that may succeed on retry (timeout, rate limit)."""

    CODE = ERR_AI_TRANSIENT
    STAGE = STAGE_REQUEST
    RETRYABLE = True


__all__ = [
    "ERROR_CONTRACT_VERSION",
    "ERROR_CATALOG",
    "STAGE_CONNECT",
    "STAGE_EXECUTE",
    "STAGE_IMPORT",
    "STAGE_LOAD",
    "STAGE_PARSE",
    "STAGE_REQUEST",
    "STAGE_RESOLVE",
    "ERR_POLICY_DENIED",
    "ERR_POLICY_INVALID",
    "ERR_APPROVAL_REQUIRED",
    "ERR_APPROVAL_INVALID",
    "ERR_AUDIT_INTEGRITY",
    "SOURCE_AI",
    "SOURCE_CONFIG",
    "SOURCE_CONNECTION",
    "SOURCE_DRIVER",
    "SOURCE_PLUGIN",
    "SOURCE_QUERY",
    "SOURCE_SECURITY",
    "SOURCE_SQL",
    "ERR_CONNECTION_CLOSED",
    "ERR_CONNECTION_FAILED",
    "ERR_CONFIG_INVALID",
    "ERR_DRIVER_MISSING",
    "ERR_ENGINE_UNSUPPORTED",
    "ERR_PLUGIN_FAILED",
    "ERR_QUERY_CANCELED",
    "ERR_QUERY_FAILED",
    "ERR_QUERY_TIMEOUT",
    "ERR_SSH_TUNNEL_FAILED",
    "ERR_SQL_SYNTAX",
    "ERR_AI_FAILED",
    "ERR_AI_TRANSIENT",
    "ERR_PASSWORD_DECRYPT_FAILED",
    "ERR_PASSWORD_ENCRYPT_FAILED",
    "ERR_PASSWORD_MIGRATION_FAILED",
    "NavicatError",
    "AIError",
    "AITransientError",
    "ConfigError",
    "ConnectionClosedError",
    "DatabaseConnectionError",
    "DriverNotFoundError",
    "EngineNotSupportedError",
    "PluginError",
    "PolicyDeniedError",
    "PolicyConfigError",
    "ApprovalRequiredError",
    "ApprovalError",
    "AuditIntegrityError",
    "PasswordDecryptionError",
    "PasswordEncryptionError",
    "PasswordMigrationError",
    "QueryCanceledError",
    "QueryExecutionError",
    "QueryTimeoutError",
    "SQLError",
    "SSHTunnelError",
    "redact",
]
