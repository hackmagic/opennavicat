"""Policy, approval and audit CLI commands.

These are the human side of the MCP contract: the agent asks, a person reads the
statement and approves it here, and the same process can prove afterwards what
ran.  Everything reads the same files the MCP server does, so approving in one
terminal takes effect in the other without a restart.
"""

from __future__ import annotations

import getpass
import json
import os
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from open_navicat.errors import NavicatError
from open_navicat.security import context as security
from open_navicat.security import policy as policy_module
from open_navicat.security.approvals import STATUSES, Approval

policy_app = typer.Typer(
    name="policy",
    help="Show, validate and create the access policy every surface reads",
    no_args_is_help=True,
)
audit_app = typer.Typer(
    name="audit",
    help="Read, verify and export the audit trail",
    no_args_is_help=True,
)
console = Console()


def _fail(err: BaseException) -> None:
    if isinstance(err, NavicatError):
        console.print(f"[red]{err.render()}[/red]")
    else:
        console.print(f"[red]{err}[/red]")
    raise typer.Exit(1)


def _approver(value: str) -> str:
    """Who is approving: the flag, the environment, or the OS user."""
    chosen = (value or "").strip() or os.environ.get("OPENNAVICAT_APPROVER", "").strip()
    if chosen:
        return chosen
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - identity is cosmetic, not a gate
        return "human"


def _when(ts: float | None) -> str:
    if ts is None:
        return "-"
    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")


def _load(path: str) -> policy_module.Policy:
    return policy_module.load_policy(path or None, start=Path.cwd())


# ---- policy ----------------------------------------------------------------


@policy_app.command("show")
def policy_show(
    path: str = typer.Option("", "--path", help="Policy file (default: discovered)"),
) -> None:
    """Print the policy in force as JSON, including where it came from."""
    try:
        doc = _load(path)
    except NavicatError as err:
        _fail(err)
        return
    console.print_json(json.dumps(doc.to_dict()))


@policy_app.command("explain")
def policy_explain(
    path: str = typer.Option("", "--path", help="Policy file (default: discovered)"),
) -> None:
    """Explain what the policy allows, in plain language."""
    try:
        doc = _load(path)
    except NavicatError as err:
        _fail(err)
        return
    console.print(Panel("\n".join(doc.describe()), title="policy in force", expand=False))
    console.print(
        "[dim]Every surface reads this document: the MCP server, the CLI and the GUI. "
        "A write inside the allowed tier still needs a human approval.[/dim]"
    )


@policy_app.command("validate")
def policy_validate(
    path: str = typer.Option("", "--path", help="Policy file (default: discovered)"),
) -> None:
    """Parse the policy and exit non-zero if it is unusable."""
    try:
        doc = _load(path)
    except NavicatError as err:
        _fail(err)
        return
    console.print(f"[green]✓ policy is valid[/green] ({doc.source})")


@policy_app.command("init")
def policy_init(
    path: str = typer.Option(
        "", "--path", help=f"Where to write it (default: ./{policy_module.WORKSPACE_DIR})"
    ),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite an existing file"),
) -> None:
    """Write a commented starter policy for this repository."""
    target = (
        Path(path).expanduser()
        if path
        else Path.cwd() / policy_module.WORKSPACE_DIR / policy_module.POLICY_FILENAME
    )
    try:
        written = policy_module.write_template(target, force=force)
    except NavicatError as err:
        _fail(err)
        return
    console.print(f"[green]✓ wrote {written}[/green]")
    console.print("[dim]Review it, then commit it with the schema it protects.[/dim]")


# ---- approvals -------------------------------------------------------------


def _approval_table(approvals: list[Approval]) -> Table:
    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("id")
    table.add_column("status")
    table.add_column("risk")
    table.add_column("connection")
    table.add_column("database")
    table.add_column("requested")
    table.add_column("expires")
    table.add_column("statement", overflow="fold")
    for approval in approvals:
        table.add_row(
            approval.id,
            approval.status,
            approval.risk,
            approval.connection_id or "-",
            approval.database or "-",
            _when(approval.created_at),
            _when(approval.expires_at),
            (approval.sql_text or "").replace("\n", " ")[:90],
        )
    return table


def _print_approval(approval: Approval) -> None:
    payload = approval.to_dict()
    console.print(
        Panel(
            f"[bold]{approval.risk}[/bold] on connection [cyan]{approval.connection_id or '-'}"
            f"[/cyan] ({approval.engine or '?'}, {approval.database or '-'})\n\n"
            f"{approval.sql_text}\n\n"
            f"status: {approval.status}  requested by: {approval.requested_by}\n"
            f"expires: {payload['expiresAt']}  ({payload['expiresInSeconds']}s left)\n"
            + ("reasons: " + "; ".join(approval.reasons) if approval.reasons else ""),
            title=approval.id,
            expand=False,
        )
    )


def list_approvals(
    status: str = typer.Option(
        "pending", "--status", "-s", help=f"one of {', '.join(STATUSES)} or 'all'"
    ),
    limit: int = typer.Option(20, "--limit", "-n"),
    as_json: bool = typer.Option(False, "--json", help="Machine-readable output"),
) -> None:
    """List approval requests (the default is the pending queue)."""
    store = security.get_approvals()
    chosen = None if status in ("", "all") else status
    approvals = store.list(status=chosen, limit=limit)
    if as_json:
        console.print_json(json.dumps([a.to_dict() for a in approvals]))
        return
    if not approvals:
        console.print("[dim]no approval requests[/dim]")
        return
    console.print(_approval_table(approvals))


def show_approval(
    approval_id: str = typer.Argument(..., help="Approval id, e.g. apr_1a2b3c"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show one request in full."""
    approval = security.get_approvals().get(approval_id)
    if approval is None:
        console.print(f"[red]unknown approval '{approval_id}'[/red]")
        raise typer.Exit(1)
    if as_json:
        console.print_json(json.dumps(approval.to_dict()))
        return
    _print_approval(approval)


def approve_request(
    approval_id: str = typer.Argument(..., help="Approval id"),
    by: str = typer.Option("", "--by", help="Approver name (default: OS user)"),
    note: str = typer.Option("", "--note", help="Why this is safe"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt"),
) -> None:
    """Approve one pending request after reading its statement."""
    store = security.get_approvals()
    approval = store.get(approval_id)
    if approval is None:
        console.print(f"[red]unknown approval '{approval_id}'[/red]")
        raise typer.Exit(1)
    _print_approval(approval)
    if not yes:
        console.print(
            "[yellow]Read the statement above. It runs exactly once, on that connection.[/yellow]"
        )
        if not typer.confirm("Approve it?", default=False):
            console.print("[dim]left pending[/dim]")
            raise typer.Exit(1)
    try:
        approved = store.approve(approval_id, by=_approver(by), note=note)
    except NavicatError as err:
        _fail(err)
        return
    console.print(f"[green]✓ approved {approved.id}[/green] (by {approved.decided_by})")
    console.print(
        f"[dim]The agent can now repeat its call with approval_id='{approved.id}'. "
        f"It expires at {_when(approved.expires_at)}.[/dim]"
    )


def deny_request(
    approval_id: str = typer.Argument(..., help="Approval id"),
    by: str = typer.Option("", "--by", help="Approver name (default: OS user)"),
    note: str = typer.Option("", "--note", help="Why it was refused"),
) -> None:
    """Refuse one pending request."""
    try:
        denied = security.get_approvals().deny(approval_id, by=_approver(by), note=note)
    except NavicatError as err:
        _fail(err)
        return
    console.print(f"[yellow]✗ denied {denied.id}[/yellow] (by {denied.decided_by})")


def watch_approvals(
    interval: float = typer.Option(2.0, "--interval", min=0.5, help="Poll every N seconds"),
) -> None:
    """Watch the queue and print new pending requests as they arrive."""
    store = security.get_approvals()
    seen: set[str] = set()
    console.print(
        "[dim]watching for approval requests; approve them with "
        "'opennavicat mcp approvals approve <id>' (Ctrl-C to stop)[/dim]"
    )
    try:
        while True:
            for approval in store.list(status="pending", limit=50):
                if approval.id not in seen:
                    seen.add(approval.id)
                    _print_approval(approval)
            time.sleep(interval)
    except KeyboardInterrupt:  # pragma: no cover - interactive
        console.print("[dim]stopped[/dim]")


# ---- audit -----------------------------------------------------------------


@audit_app.command("list")
def audit_list(
    action: str = typer.Option("", "--action", help="Filter by tool/command name"),
    decision: str = typer.Option("", "--decision", help="Filter by decision"),
    outcome: str = typer.Option("", "--outcome", help="Filter by outcome"),
    limit: int = typer.Option(20, "--limit", "-n"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """List the most recent audited actions, newest first."""
    events = security.get_audit().list_events(
        action=action or None,
        decision=decision or None,
        outcome=outcome or None,
        limit=limit,
    )
    if as_json:
        console.print_json(json.dumps([event.to_dict() for event in events]))
        return
    if not events:
        console.print("[dim]no audit events[/dim]")
        return
    table = Table(show_header=True, header_style="bold cyan")
    for column in ("seq", "when", "action", "decision", "conn", "risk", "outcome", "rows"):
        table.add_column(column)
    for event in events:
        table.add_row(
            str(event.seq),
            _when(event.ts),
            event.action,
            event.decision,
            event.connection_id or "-",
            event.risk or "-",
            event.outcome,
            "-" if event.row_count is None else str(event.row_count),
        )
    console.print(table)


@audit_app.command("show")
def audit_show(
    event_id: str = typer.Argument(..., help="Event id, e.g. evt_1a2b3c"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Show one audit event in full."""
    event = security.get_audit().get(event_id)
    if event is None:
        console.print(f"[red]unknown audit event '{event_id}'[/red]")
        raise typer.Exit(1)
    if as_json:
        console.print_json(json.dumps(event.to_dict()))
        return
    payload: dict[str, Any] = event.to_dict()
    console.print_json(json.dumps(payload))


@audit_app.command("verify")
def audit_verify() -> None:
    """Recompute the hash chain and report the first bad event."""
    result = security.get_audit().verify()
    if result.ok:
        console.print(f"[green]✓ audit chain intact[/green] ({result.checked} events)")
        return
    console.print(
        f"[red]✗ audit chain broken at seq {result.first_bad_seq}: {result.reason}[/red]"
    )
    raise typer.Exit(1)


@audit_app.command("export")
def audit_export(
    path: str = typer.Argument(..., help="Destination file"),
    fmt: str = typer.Option("jsonl", "--format", "-f", help="jsonl or json"),
    limit: int = typer.Option(0, "--limit", "-n", help="0 exports everything"),
) -> None:
    """Write the audit trail to a file, without any result rows."""
    try:
        written = security.get_audit().export(
            path, fmt=fmt, limit=None if limit <= 0 else limit
        )
    except (NavicatError, ValueError, OSError) as err:
        _fail(err)
        return
    console.print(f"[green]✓ exported {written} events to {path}[/green]")


__all__ = [
    "approve_request",
    "audit_app",
    "audit_export",
    "audit_list",
    "audit_show",
    "audit_verify",
    "deny_request",
    "list_approvals",
    "policy_app",
    "policy_explain",
    "policy_init",
    "policy_show",
    "policy_validate",
    "show_approval",
    "watch_approvals",
]
