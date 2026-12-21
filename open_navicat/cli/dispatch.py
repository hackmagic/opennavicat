"""Import only the command group a run actually needs.

``opennavicat.cli.app`` imports all seventeen command groups, and each of those
imports the service layer it drives, so *every* invocation paid for the whole
surface: ``opennavicat --version`` and ``opennavicat conn list`` cost the same
~0.35 s of imports.  This module maps a group name to its module so the entry
point can import just that one and build a minimal root around it.

The registry is deliberately dumb data.  ``tests/unit/test_cli_dispatch.py``
compares it with the real Typer app, so a group added to ``app.py`` and not here
(or the reverse) fails the build instead of silently running the slow path.

A shim root is used rather than invoking the group's Typer directly: for a
group with a single command (``cloud``), ``get_command(sub_app)`` would return
that command, and ``opennavicat cloud`` would *run* it, whereas the real app
nests it and shows help.  Building the same one-group root keeps the observable
behaviour identical.
"""

from __future__ import annotations

import importlib
from typing import Any

__all__ = ["ALIASES", "GROUPS", "resolve", "run_group"]

#: group name -> (module that defines it, attribute holding the Typer).
GROUPS: dict[str, tuple[str, str]] = {
    "ai": ("open_navicat.cli.ai_cmd", "ai_app"),
    "audit": ("open_navicat.cli.security_cmd", "audit_app"),
    "backup": ("open_navicat.cli.backup_cmd", "backup_app"),
    "batch": ("open_navicat.cli.batch_cmd", "batch_app"),
    "cloud": ("open_navicat.cli.cloud_cmd", "cloud_app"),
    "conn": ("open_navicat.cli.conn_cmd", "conn_app"),
    "data": ("open_navicat.cli.data_cmd", "data_app"),
    "init": ("open_navicat.cli.init_cmd", "init_app"),
    "mcp": ("open_navicat.cli.mcp_cmd", "mcp_app"),
    "migrate": ("open_navicat.cli.migrate_cmd", "migrate_app"),
    "plugin": ("open_navicat.cli.plugin_cmd", "plugin_app"),
    "policy": ("open_navicat.cli.security_cmd", "policy_app"),
    "query": ("open_navicat.cli.query_cmd", "query_app"),
    "schema": ("open_navicat.cli.schema_cmd", "schema_app"),
    "snippet": ("open_navicat.cli.snippet_cmd", "snippet_app"),
    "sql": ("open_navicat.cli.sql_cmd", "sql_app"),
    "template": ("open_navicat.cli.template_cmd", "template_app"),
    "update": ("open_navicat.cli.update_cmd", "update_app"),
    "workspace": ("open_navicat.cli.workspace_cmd", "workspace_app"),
}

#: alias -> canonical group.  Kept equal to ``open_navicat.cli.app.ALIASES`` by
#: a test; importing ``app`` here would defeat the whole point.
ALIASES: dict[str, str] = {"ask": "ai"}


def resolve(name: str) -> tuple[str, str] | None:
    """``ask`` -> ``("open_navicat.cli.ai_cmd", "ai_app")``; unknown -> None."""
    canonical = ALIASES.get(name, name)
    return GROUPS.get(canonical)


def run_group(args: list[str]) -> bool:
    """Run ``args`` (``[group, ...]``) by importing only that group.

    Returns ``False`` when the first argument is not a known group, so the
    caller can fall back to the full application (which prints the proper
    "no such command" message and handles root options such as ``--version``).
    """
    if not args or args[0].startswith("-"):
        return False
    name = args[0]
    target = resolve(name)
    if target is None:
        return False

    module_name, attr = target
    sub_app: Any = getattr(importlib.import_module(module_name), attr)

    import typer
    from typer.main import get_command

    shim = typer.Typer(name="opennavicat", no_args_is_help=True, rich_markup_mode="rich")
    shim.add_typer(sub_app, name=name)
    get_command(shim).main(args=args, prog_name="opennavicat", standalone_mode=True)
    return True
