"""Environment-driven feature flags, in one place.

A switch that is read inline (``os.environ.get("OPENNAVICAT_X") == "1"``) is
easy to miss, easy to spell three different ways, and impossible to enumerate.
Every host-level switch lives here instead, with one parsing rule:

* unset            -> the documented default,
* ``1/true/yes/on``  -> on,
* ``0/false/no/off`` -> off,
* anything else    -> the default, plus a warning (a typo is not a decision).

Flags are *not* a second configuration system: they are process-level switches
an operator sets for one run (CI, a debugging session, a constrained
environment).  Persistent settings belong in :mod:`open_navicat.config`.
"""

from __future__ import annotations

import logging
import os

__all__ = [
    "AI_DEBUG",
    "LAZY_CLI",
    "ai_debug_enabled",
    "env_flag",
    "lazy_cli_enabled",
]

_log = logging.getLogger(__name__)

#: Dump the full prompt sent to the LLM (secrets redacted).  Off by default:
#: it is verbose and only useful while debugging a provider integration.
AI_DEBUG = "OPENNAVICAT_AI_DEBUG"

#: Import only the command group being run instead of the whole CLI.  On by
#: default; set ``OPENNAVICAT_LAZY_CLI=0`` to reproduce the eager import graph
#: (useful when profiling, or if a plugin monkey-patches the app at import).
LAZY_CLI = "OPENNAVICAT_LAZY_CLI"

_TRUE = frozenset({"1", "true", "yes", "on"})
_FALSE = frozenset({"0", "false", "no", "off", ""})


def env_flag(name: str, default: bool = False) -> bool:
    """Read a boolean environment flag with a single, predictable rule."""
    raw = os.environ.get(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    _log.warning(
        "ignoring %s=%r (expected one of 1/0, true/false, yes/no, on/off); using %s",
        name,
        raw,
        "on" if default else "off",
    )
    return default


def ai_debug_enabled() -> bool:
    """True when ``OPENNAVICAT_AI_DEBUG`` asks for the prompt dump."""
    return env_flag(AI_DEBUG)


def lazy_cli_enabled() -> bool:
    """True when the CLI should import only the group being invoked."""
    return env_flag(LAZY_CLI, default=True)
