"""Translate the CLI command tree into the active language.

The Typer app is built once from English source: every ``help=`` string on a
group, a command, or an option is a plain English literal.  Rather than
wrapping all ~370 of those literals in ``t()`` calls — which would couple
every command module to the catalog and make ``opennavicat --help`` disagree
with the generated reference — the translation is applied to the *built*
command tree, right before Click parses the arguments.

Keys are derived from the command path, never from the English text:

    cli.root.help                    the root app's own help
    cli.conn.help                    ``opennavicat conn`` group help
    cli.conn.list.help               ``opennavicat conn list`` command help
    cli.conn.list.param.format       that command's ``--format`` option help

Deriving from the path means a reworded English help line keeps its
translation slot (and a stale translation shows up as drift in
``scripts/gen_docs.py``), instead of silently dropping out of the catalog the
way a text-keyed lookup would.

Alias groups are folded onto their canonical name once past their own entry:
the alias owns its one-line help (``cli.ask.help``) but every command below it
shares the canonical keys, so ``opennavicat ask run`` is not a second
translation of ``opennavicat ai run``.

Missing keys fall back to the English the tree was built with, so an
incomplete catalog degrades to today's behaviour rather than to raw key names.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from open_navicat.i18n import current_language, t

__all__ = ["key_for", "translate_tree"]

#: Languages whose CLI text is translated.  Anything else leaves the tree in
#: the English it was authored in (the catalog simply has no keys for it).
_TRANSLATED = frozenset({"zh_CN"})


def key_for(path: tuple[str, ...], *, param: str | None = None) -> str:
    """Return the catalog key for one command path (and optional option name)."""
    base = "cli." + (".".join(path) if path else "root")
    return f"{base}.param.{param}" if param is not None else f"{base}.help"


def _translated(key: str, english: str) -> str:
    """Look ``key`` up, falling back to the English text on a miss."""
    value = t(key)
    # ``t`` echoes the key when it is not in the catalog.
    return english if value == key else value


def translate_tree(command: Any, aliases: Mapping[str, str] | None = None) -> None:
    """Rewrite every help string on ``command`` and its children, in place.

    Click builds a fresh command object per invocation, so mutating the tree
    here cannot leak into a later run in another language.  ``aliases`` maps a
    top-level alias to its canonical group so both spellings share keys.
    """
    if current_language() not in _TRANSLATED:
        return

    canon = dict(aliases or {})

    def canonical(path: tuple[str, ...]) -> tuple[str, ...]:
        # The alias keeps its own one-line help; only what hangs below it is
        # shared with the canonical group.
        if len(path) == 1 and path[0] in canon:
            return path
        if path and path[0] in canon:
            return (canon[path[0]], *path[1:])
        return path

    def walk(node: Any, path: tuple[str, ...]) -> None:
        key_path = canonical(path)
        help_text = getattr(node, "help", None)
        if isinstance(help_text, str) and help_text.strip():
            node.help = _translated(key_for(key_path), help_text)
        for param in getattr(node, "params", []) or []:
            name = getattr(param, "name", None)
            param_help = getattr(param, "help", None)
            if isinstance(param_help, str) and param_help.strip() and name:
                param.help = _translated(key_for(key_path, param=name), param_help)
        for child_name, child in (getattr(node, "commands", None) or {}).items():
            walk(child, (*path, child_name))

    walk(command, ())
