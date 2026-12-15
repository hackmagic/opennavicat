"""MCP server command — expose OpenNavicat as tools for an AI client."""

from __future__ import annotations

import typer
from rich.console import Console

from open_navicat.cli.security_cmd import (
    approve_request,
    deny_request,
    list_approvals,
    show_approval,
    watch_approvals,
)
from open_navicat.errors import NavicatError
from open_navicat.mcp import safety
from open_navicat.security import context as security
from open_navicat.security import policy as policy_module

mcp_app = typer.Typer(
    name="mcp",
    help="Run the MCP server that lets AI clients use these databases",
    no_args_is_help=True,
)
console = Console()

_ACCESS_HELP = (
    "Widest access a client may ask for: 'read' runs queries only, "
    "'safe-write' adds row-scoped writes, 'full' adds destructive ones.  A "
    "client cannot widen this, and neither can this flag: the policy's "
    "maxTier is applied on top."
)

_POLICY_HELP = (
    "Policy file to enforce (default: discover .opennavicat/policy.json upward "
    "from the current directory, then the user config directory)"
)


# ``opennavicat mcp approvals ...`` — the human half of the approval contract.
# The commands live in ``cli/security_cmd.py`` because ``opennavicat audit`` and
# ``opennavicat policy`` share the same helpers.
approvals_app = typer.Typer(
    name="approvals",
    help="Review and decide the change requests an AI client is waiting on",
    no_args_is_help=True,
)
approvals_app.command("list")(list_approvals)
approvals_app.command("show")(show_approval)
approvals_app.command("approve")(approve_request)
approvals_app.command("deny")(deny_request)
approvals_app.command("watch")(watch_approvals)
mcp_app.add_typer(approvals_app, name="approvals", help="Review pending change requests")


@mcp_app.command("serve")
def serve(
    access: str = typer.Option(safety.TIER_READ, "--access", help=_ACCESS_HELP),
    transport: str = typer.Option("stdio", "--transport", help="stdio (the only one in v1)"),
    policy_file: str = typer.Option("", "--policy", help=_POLICY_HELP),
) -> None:
    """Serve the MCP tools over stdio until the client disconnects.

    The server holds no connections of its own: a client opens sessions with the
    ``open_session`` tool, and those sessions live for this process.  Writes are
    not executed on the client's word — they create an approval request that a
    human decides with ``opennavicat mcp approvals``.
    """
    from open_navicat.mcp import server as mcp_server

    try:
        ceiling = safety.normalize_tier(access)
        document = policy_module.load_policy(policy_file or None)
        ceiling = safety.clamp_tier(ceiling, document.max_tier)
    except NavicatError as err:
        console.print(f"[red]x {err.detail}[/red]")
        raise typer.Exit(2) from err

    security.configure(policy=document)
    try:
        mcp_server.serve(access=ceiling, transport=transport)
    except ImportError as err:
        console.print(f"[red]x {err}[/red]")
        raise typer.Exit(1) from err
    except KeyboardInterrupt:  # pragma: no cover - the client decides when to stop
        console.print("[yellow]! mcp server interrupted[/yellow]")
