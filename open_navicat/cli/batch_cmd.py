"""``opennavicat batch`` — prepare, inspect and apply guarded data plans."""

from __future__ import annotations

import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from open_navicat.errors import NavicatError
from open_navicat.services.batch_service import TEMPLATES, batch_service

batch_app = typer.Typer(
    name="batch",
    help="Guarded data batches: templates, plan, preview, apply, status, cancel",
    no_args_is_help=True,
)
console = Console()


def _fail(err: BaseException) -> None:
    if isinstance(err, NavicatError):
        console.print(f"[red]{err.render()}[/red]")
    else:
        console.print(f"[red]{err}[/red]")
    raise typer.Exit(1)


def _actor(value: str) -> str:
    chosen = (value or "").strip() or os.environ.get("OPENNAVICAT_APPROVER", "").strip()
    if chosen:
        return chosen
    try:
        return getpass.getuser()
    except Exception:  # noqa: BLE001 - identity is a label, not a gate
        return "human"


def _resolve_connection(name: str) -> str:
    from open_navicat.services.connection_manager import connection_manager

    manager = connection_manager
    if not name:
        active = list(manager.active_ids)
        if len(active) == 1:
            return active[0]
        if not active:
            raise typer.BadParameter(
                "no open session: pass --conn NAME or run 'opennavicat conn open NAME'"
            )
        raise typer.BadParameter(
            f"{len(active)} sessions are open ({', '.join(active)}); pass --conn"
        )
    if manager.get_connector(name) is not None:
        return name
    saved = next((c for c in manager.list_saved() if c.name == name or c.id == name), None)
    if saved is None:
        raise typer.BadParameter(f"unknown connection '{name}'")
    if manager.get_connector(saved.id) is None and not manager.connect(saved, persist=False):
        raise (manager.last_error or typer.BadParameter(f"could not open '{name}'"))
    return saved.id


def _read_recipe(file: str, recipe: str) -> str:
    if recipe:
        return recipe
    if file:
        path = Path(file).expanduser()
        if not path.is_file():
            raise typer.BadParameter(f"{path} does not exist")
        return str(path)
    if not sys.stdin.isatty():
        text = sys.stdin.read().strip()
        if text:
            return text
    raise typer.BadParameter("pass --file, --recipe JSON or pipe a recipe on stdin")


def _parse_params(values: list[str] | None) -> dict[str, Any]:
    params: dict[str, Any] = {}
    for item in values or []:
        key, sep, value = item.partition("=")
        if not sep or not key.strip():
            raise typer.BadParameter(f"invalid --param '{item}'; use KEY=VALUE")
        params[key.strip()] = value
    return params


def _print_plan(plan: dict[str, Any]) -> None:
    lines = [
        f"[bold]{plan.get('template')}[/bold]  {plan.get('status')}",
        f"target: {plan.get('engine')} / {plan.get('database') or '-'} on {plan.get('connectionId')}",
        f"checksum: {str(plan.get('checksum', ''))[:16]}   requires approval: {plan.get('requiresApproval')}",
        f"rows: read={plan.get('stats', {}).get('rowsRead', 0)} "
        f"valid={plan.get('stats', {}).get('rowsValid', 0)} "
        f"failed={plan.get('stats', {}).get('rowsFailed', 0)}",
    ]
    console.print(Panel("\n".join(lines), title=str(plan.get("id")), expand=False))
    ops = plan.get("preparedOps") or []
    if ops:
        table = Table(show_header=True, header_style="bold cyan")
        for column in ("#", "action", "table", "rows", "valid", "failed", "keys"):
            table.add_column(column, overflow="fold")
        for index, op in enumerate(ops, start=1):
            table.add_row(
                str(index),
                str(op.get("action", "")),
                str(op.get("table", "")),
                str(op.get("row_count", 0)),
                str(op.get("valid_rows", 0)),
                str(op.get("error_count", 0)),
                ", ".join(op.get("keys") or []) or "-",
            )
        console.print(table)
    if plan.get("errors"):
        console.print("[yellow]row errors:[/yellow]")
        for item in plan["errors"][:10]:
            console.print(f"  - {item}")


def _print_status(payload: dict[str, Any]) -> None:
    plan = payload.get("plan", {})
    _print_plan(plan)
    result = payload.get("result") or plan.get("result") or {}
    totals = result.get("totals") if isinstance(result, dict) else None
    if totals:
        table = Table(show_header=True, header_style="bold cyan")
        for column, value in totals.items():
            table.add_row(str(column), str(value))
        console.print(table)
    for op in (result.get("ops") if isinstance(result, dict) else []) or []:
        errors = op.get("errors") or []
        if errors:
            console.print(f"[yellow]op {op.get('index')} errors:[/yellow]")
            for item in errors[:5]:
                console.print(f"  - {item}")


@batch_app.command("templates")
def templates(
    template: str = typer.Option("", "--template", help="Show one template's details"),
    json_output: bool = typer.Option(False, "--json", help="Print JSON"),
) -> None:
    """List built-in batch templates, or one template's schema and example."""
    try:
        if template:
            payload: Any = batch_service.template_schema(template)
        else:
            payload = batch_service.templates()
    except Exception as err:  # noqa: BLE001
        _fail(err)
        return
    if json_output:
        console.print_json(json.dumps(payload, ensure_ascii=False, default=str))
        return
    if template:
        console.print(Panel(json.dumps(payload, ensure_ascii=False, indent=2), title=template))
        return
    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("template")
    table.add_column("risk")
    table.add_column("description", overflow="fold")
    for item in payload:
        table.add_row(item["name"], item["risk"], item["description"])
    console.print(table)
    console.print(f"[dim]{len(TEMPLATES)} templates[/dim]")


@batch_app.command("plan")
def plan(
    file: str = typer.Option("", "--file", "-f", help="Recipe JSON/YAML file"),
    recipe: str = typer.Option("", "--recipe", "-r", help="Inline recipe JSON/YAML"),
    params: list[str] | None = typer.Option(
        None, "--param", "-p", help="Template parameter KEY=VALUE"
    ),
    conn: str = typer.Option("", "--conn", "-c", help="Saved connection name or id"),
    database: str = typer.Option("", "--database", "-d", help="Override database"),
    actor: str = typer.Option("", "--actor", help="Who is requesting the plan"),
    json_output: bool = typer.Option(False, "--json", help="Print JSON"),
) -> None:
    """Validate a recipe and write an immutable, reviewable plan."""
    try:
        connection_id = _resolve_connection(conn)
        text = _read_recipe(file, recipe)
        doc = batch_service.plan(
            text,
            params=_parse_params(params),
            connection_id=connection_id,
            database=database,
            actor=_actor(actor),
        )
    except typer.BadParameter:
        raise
    except Exception as err:  # noqa: BLE001
        _fail(err)
        return
    if json_output:
        console.print_json(json.dumps(doc.to_dict(), ensure_ascii=False, default=str))
    else:
        _print_plan(doc.to_dict())
        console.print(f"[dim]next: opennavicat batch preview {doc.id}[/dim]")


@batch_app.command("show")
def show(
    plan_id: str = typer.Argument(..., help="Plan id"),
    json_output: bool = typer.Option(False, "--json", help="Print JSON"),
) -> None:
    """Show a plan, including prepared operations and checksum."""
    try:
        payload = batch_service.show(plan_id)
    except Exception as err:  # noqa: BLE001
        _fail(err)
        return
    if json_output:
        console.print_json(json.dumps(payload, ensure_ascii=False, default=str))
    else:
        _print_plan(payload)


@batch_app.command("preview")
def preview(
    plan_id: str = typer.Argument(..., help="Plan id"),
    limit: int = typer.Option(10, "--limit", "-n", min=1, max=50, help="Rows to show"),
    json_output: bool = typer.Option(False, "--json", help="Print JSON"),
) -> None:
    """Regenerate the first rows and exact SQL a plan would run."""
    try:
        payload = batch_service.preview(plan_id, limit=limit)
    except Exception as err:  # noqa: BLE001
        _fail(err)
        return
    if json_output:
        console.print_json(json.dumps(payload, ensure_ascii=False, default=str))
        return
    _print_plan(payload["plan"])
    table = Table(show_header=True, header_style="bold cyan")
    table.add_column("#")
    table.add_column("sql", overflow="fold")
    for item in payload["preview"]:
        table.add_row(str(item.get("row", "?")), str(item.get("sql") or item.get("error", "")))
    console.print(table)


@batch_app.command("apply")
def apply(
    plan_id: str = typer.Argument(..., help="Plan id"),
    approval_id: str = typer.Option("", "--approval-id", help="Approved request id"),
    approver: str = typer.Option("", "--approver", help="Human approver identity"),
    detach: bool = typer.Option(False, "--detach", help="Return after queueing the job"),
    json_output: bool = typer.Option(False, "--json", help="Print JSON"),
) -> None:
    """Apply a plan.  A plan that needs approval prints a pending request id."""
    try:
        plan = batch_service.store.require(plan_id)
        if plan.requires_approval and not approval_id:
            pending = batch_service.request_approval(plan_id, _actor(""))
            console.print(
                Panel(
                    f"This plan needs human approval.\n"
                    f"request: [bold]{pending.id}[/bold]\n"
                    f"approve: opennavicat mcp approvals approve {pending.id}\n"
                    f"then:    opennavicat batch apply {plan_id} --approval-id {pending.id}",
                    title="approval required",
                    expand=False,
                )
            )
            raise typer.Exit(1)
        result = batch_service.start_apply(
            plan_id,
            actor=_actor(""),
            approval_id=approval_id,
            approver=approver,
            wait=not detach,
        )
    except typer.Exit:
        raise
    except Exception as err:  # noqa: BLE001
        _fail(err)
        return
    payload = batch_service.status(result.id)
    if json_output:
        console.print_json(json.dumps(payload, ensure_ascii=False, default=str))
    else:
        _print_status(payload)


@batch_app.command("status")
def status(
    plan_id: str = typer.Argument(..., help="Plan id"),
    json_output: bool = typer.Option(False, "--json", help="Print JSON"),
) -> None:
    """Show plan status, progress and per-row result."""
    try:
        payload = batch_service.status(plan_id)
    except Exception as err:  # noqa: BLE001
        _fail(err)
        return
    if json_output:
        console.print_json(json.dumps(payload, ensure_ascii=False, default=str))
    else:
        _print_status(payload)


@batch_app.command("cancel")
def cancel(
    plan_id: str = typer.Argument(..., help="Plan id"),
    json_output: bool = typer.Option(False, "--json", help="Print JSON"),
) -> None:
    """Request cancellation of a queued or running plan."""
    try:
        payload = batch_service.cancel(plan_id)
    except Exception as err:  # noqa: BLE001
        _fail(err)
        return
    if json_output:
        console.print_json(json.dumps(payload, ensure_ascii=False, default=str))
    else:
        console.print(payload.get("message", "cancelled"))
        _print_status({"plan": payload["plan"]})


__all__ = ["batch_app"]
