"""``opennavicat migrate`` — plan, review and apply checked-in changes.

The point of this command group is that a database change becomes a file you can
read in a pull request.  ``plan`` writes it, ``review`` shows what a person is
approving, and ``apply`` refuses to run if the file changed after that review.
"""

from __future__ import annotations

import getpass
import json
import os
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from open_navicat.errors import ConfigError, NavicatError
from open_navicat.security import context as security
from open_navicat.services.migration_service import (
    STATUS_APPLIED,
    STATUS_PLANNED,
    STATUS_ROLLED_BACK,
    Migration,
    MigrationStore,
    migrations,
)

migrate_app = typer.Typer(
    name="migrate",
    help="Reviewable database changes: plan, review, apply, roll back",
    no_args_is_help=True,
)
console = Console()

_STATUSES = (STATUS_PLANNED, STATUS_APPLIED, STATUS_ROLLED_BACK)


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


def _store(directory: str) -> MigrationStore:
    return migrations(directory=Path(directory).expanduser() if directory else None)


def _read_sql(file: str, sql: str) -> str:
    """The script from ``--file``, ``--sql`` or stdin, in that order."""
    if not file and not sql and _stdin_is_tty():
        raise typer.BadParameter("pass --file, --sql or pipe a script on stdin")
    if file:
        path = Path(file).expanduser()
        if not path.is_file():
            raise typer.BadParameter(f"{path} does not exist")
        return path.read_text(encoding="utf-8")
    if sql:
        return sql
    return sys.stdin.read()


def _stdin_is_tty() -> bool:
    try:
        return sys.stdin.isatty()
    except (AttributeError, ValueError):  # pragma: no cover - closed stdin
        return True


def _resolve_connection(name: str) -> str:
    """Map a connection name or id to an open session, opening it if needed."""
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


def _when(ts: float | None) -> str:
    from datetime import datetime

    return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M") if ts else "-"


def _print_migration(migration: Migration, store: MigrationStore) -> None:
    drift = store.drift(migration)
    lines = [
        f"[bold]{migration.name}[/bold]",
        f"target: {migration.engine or '?'} / {migration.database or '-'}"
        f" on {migration.connection_id or '-'}",
        f"status: {migration.status}   risk: {migration.risk}" f"   {migration.summary_line()}",
        f"checksum: {migration.checksum[:16]}"
        + ("" if not drift else "   [red]changed since review[/red]"),
    ]
    if migration.notes:
        lines.append(f"notes: {migration.notes}")
    console.print(Panel("\n".join(lines), title=migration.id, expand=False))
    if drift:
        console.print(f"[red]{drift}[/red]")

    table = Table(show_header=True, header_style="bold cyan")
    for column in ("#", "verb", "risk", "table", "statement"):
        table.add_column(column, overflow="fold")
    for index, change in enumerate(migration.statements, start=1):
        table.add_row(
            str(index),
            change.verb,
            f"[red]{change.risk}[/red]" if change.is_destructive else change.risk,
            change.table or "-",
            change.sql.replace("\n", " ")[:110],
        )
    console.print(table)


# ---- commands --------------------------------------------------------------


@migrate_app.command("plan")
def migrate_plan(
    file: str = typer.Option("", "--file", "-f", help="SQL script to plan"),
    sql: str = typer.Option("", "--sql", "-s", help="SQL text to plan"),
    name: str = typer.Option("", "--name", "-n", help="Short slug for the migration id"),
    conn: str = typer.Option("", "--conn", "-c", help="Connection this change targets"),
    database: str = typer.Option("", "--database", "-d", help="Database this change targets"),
    down_file: str = typer.Option("", "--down-file", help="Rollback script to store alongside"),
    notes: str = typer.Option("", "--notes", help="Why this change is being made"),
    directory: str = typer.Option("", "--dir", help="Override the migrations directory"),
    by: str = typer.Option("", "--by", help="Author (default: OS user)"),
) -> None:
    """Write a migration file plus the sidecar a reviewer will see."""
    try:
        script = _read_sql(file, sql)
        down_sql = ""
        if down_file:
            down_path = Path(down_file).expanduser()
            if not down_path.is_file():
                raise typer.BadParameter(f"{down_path} does not exist")
            down_sql = down_path.read_text(encoding="utf-8")
        engine = ""
        connection_id = ""
        if conn:
            from open_navicat.services.connection_manager import connection_manager

            connection_id = _resolve_connection(conn)
            connector = connection_manager.get_connector(connection_id)
            info = getattr(connector, "_info", None)
            engine = getattr(info, "engine", "") if info else ""
            database = database or (getattr(info, "database", "") if info else "")
        target = _store(directory).plan(
            script,
            name=name,
            engine=engine,
            connection_id=connection_id,
            database=database,
            notes=notes,
            created_by=_actor(by),
            down_sql=down_sql,
        )
    except NavicatError as err:
        _fail(err)
        return
    console.print(f"[green]✓ planned {target.id}[/green]")
    console.print(
        f"  {target.summary_line()} · risk {target.risk} · " f"checksum {target.checksum[:16]}"
    )
    console.print(
        "[dim]Commit the file, have someone review it with "
        f"'opennavicat migrate review {target.id}', then apply it.[/dim]"
    )


@migrate_app.command("list")
def migrate_list(
    status: str = typer.Option("", "--status", "-s", help=f"one of {', '.join(_STATUSES)}"),
    limit: int = typer.Option(20, "--limit", "-n"),
    directory: str = typer.Option("", "--dir"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """List planned, applied and rolled-back migrations."""
    found = _store(directory).list(status=status or None, limit=limit)
    if as_json:
        console.print_json(json.dumps([m.to_dict() for m in found]))
        return
    if not found:
        console.print("[dim]no migrations[/dim]")
        return
    table = Table(show_header=True, header_style="bold cyan")
    # Kept narrow on purpose: an 80-column terminal must still show the whole
    # id, because that is the argument the next command needs.
    for column in ("id", "status", "risk", "count", "created"):
        table.add_column(column, no_wrap=True)
    for migration in found:
        table.add_row(
            migration.id,
            migration.status,
            migration.risk,
            str(len(migration.statements)),
            _when(migration.created_at),
        )
    console.print(table)


@migrate_app.command("show")
def migrate_show(
    migration_id: str = typer.Argument(..., help="Migration id"),
    directory: str = typer.Option("", "--dir"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Print one migration and its review record."""
    store = _store(directory)
    migration = store.get(migration_id)
    if migration is None:
        console.print(f"[red]unknown migration '{migration_id}'[/red]")
        raise typer.Exit(1)
    if as_json:
        console.print_json(json.dumps(migration.to_dict()))
        return
    _print_migration(migration, store)


@migrate_app.command("review")
def migrate_review(
    migration_id: str = typer.Argument(..., help="Migration id"),
    directory: str = typer.Option("", "--dir"),
) -> None:
    """Show the change statement by statement, and whether it still matches."""
    store = _store(directory)
    migration = store.get(migration_id)
    if migration is None:
        console.print(f"[red]unknown migration '{migration_id}'[/red]")
        raise typer.Exit(1)
    _print_migration(migration, store)

    drift = store.drift(migration)
    if drift:
        raise typer.Exit(1)
    if migration.status == STATUS_APPLIED:
        console.print(
            f"[yellow]already applied {_when(migration.applied_at)} by "
            f"{migration.applied_by or '?'}[/yellow]"
        )
    elif migration.status == STATUS_PLANNED:
        console.print(
            "[green]✓ the file matches what was planned; "
            f"'opennavicat migrate apply {migration.id}' will run exactly this.[/green]"
        )
    try:
        rules = security.get_policy()
    except NavicatError as err:
        _fail(err)
        return
    blocked = [
        change
        for change in migration.statements
        if rules.table_is_denied(migration.database, change.table)
    ]
    if blocked:
        console.print(
            "[red]the policy denies these tables, so apply will refuse:[/red] "
            + ", ".join(sorted({c.table for c in blocked}))
        )
        raise typer.Exit(1)


@migrate_app.command("apply")
def migrate_apply(
    migration_id: str = typer.Argument(..., help="Migration id"),
    conn: str = typer.Option("", "--conn", "-c", help="Connection to run against"),
    directory: str = typer.Option("", "--dir"),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the plan, run nothing"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Skip the confirmation prompt"),
    by: str = typer.Option("", "--by", help="Who is applying (default: OS user)"),
    as_json: bool = typer.Option(False, "--json"),
) -> None:
    """Run a reviewed migration, one statement at a time, stopping on failure."""
    store = _store(directory)
    migration = store.get(migration_id)
    if migration is None:
        console.print(f"[red]unknown migration '{migration_id}'[/red]")
        raise typer.Exit(1)
    _print_migration(migration, store)
    # Report drift and re-applies before asking for a connection: the reviewer
    # needs the real problem, not "no session open".
    problem = store.drift(migration)
    if problem:
        _fail(ConfigError(problem, recoverable=True))
        return
    if migration.status == STATUS_APPLIED:
        console.print(
            f"[yellow]already applied at {_when(migration.applied_at)} by "
            f"{migration.applied_by or '?'}; plan a new migration instead[/yellow]"
        )
        raise typer.Exit(1)
    if not dry_run and not yes:
        console.print(
            "[yellow]Statements run in order and stop at the first failure. DDL on some "
            "engines commits implicitly, so a partial apply is possible.[/yellow]"
        )
        if not typer.confirm("Apply this migration?", default=False):
            console.print("[dim]nothing ran[/dim]")
            raise typer.Exit(1)
    try:
        if dry_run:
            target = ""
        else:
            target = migration.connection_id or _resolve_connection(conn)
        outcome = store.apply(
            migration_id,
            actor=_actor(by),
            connection_id=target,
            dry_run=dry_run,
        )
    except NavicatError as err:
        _fail(err)
        return

    if as_json:
        console.print_json(json.dumps(outcome))
        return
    for result in outcome["results"]:
        mark = "[green]ok[/green]" if result.get("ok") else "[red]failed[/red]"
        console.print(f"  {result['index']}. {mark} {result['verb']} {result['sql'][:80]}")
    if outcome["ok"]:
        counted = outcome["attempted"] if dry_run else outcome["executed"]
        console.print(
            f"[green]✓ {('dry run: ' if dry_run else '')}"
            f"{counted} statement(s) {'would run' if dry_run else 'applied'}"
            f"[/green] ({migration_id})"
        )
        return
    console.print(
        f"[red]✗ stopped at statement {outcome['attempted']} of "
        f"{len(migration.statements)}; {outcome['executed']} applied[/red]"
    )
    raise typer.Exit(1)


@migrate_app.command("rollback")
def migrate_rollback(
    migration_id: str = typer.Argument(..., help="Migration id"),
    conn: str = typer.Option("", "--conn", "-c"),
    directory: str = typer.Option("", "--dir"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    yes: bool = typer.Option(False, "--yes", "-y"),
    by: str = typer.Option("", "--by"),
) -> None:
    """Run the down script that was written when the change was planned."""
    store = _store(directory)
    migration = store.get(migration_id)
    if migration is None:
        console.print(f"[red]unknown migration '{migration_id}'[/red]")
        raise typer.Exit(1)
    down = store.down_path(migration_id)
    console.print(
        Panel(
            down.read_text(encoding="utf-8") if down.is_file() else "(none)",
            title=f"{migration_id} ↓",
            expand=False,
        )
    )
    if not dry_run and not yes and not typer.confirm("Run this rollback?", default=False):
        console.print("[dim]nothing ran[/dim]")
        raise typer.Exit(1)
    try:
        target = "" if dry_run else (migration.connection_id or _resolve_connection(conn))
        outcome = store.rollback(
            migration_id, actor=_actor(by), connection_id=target, dry_run=dry_run
        )
    except NavicatError as err:
        _fail(err)
        return
    if outcome["ok"]:
        console.print(
            f"[green]✓ {('dry run' if dry_run else 'rolled back')} {migration_id}[/green]"
        )
        return
    console.print(f"[red]✗ rollback failed[/red] {outcome['error']}")
    raise typer.Exit(1)


__all__ = ["migrate_app"]
