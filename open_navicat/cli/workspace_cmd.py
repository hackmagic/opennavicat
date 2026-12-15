"""``opennavicat workspace`` — the Git-native database workspace.

``.opennavicat/`` is what makes OpenNavicat "a database you can review in a pull
request".  Everything in it is meant to be committed: the access policy and the
migration files.  The live approval queue and audit trail deliberately live in
the user config directory instead, so approving something never writes a row
into your repository.
"""

from __future__ import annotations

from pathlib import Path

import typer
from rich.console import Console
from rich.panel import Panel

from open_navicat.errors import NavicatError
from open_navicat.security import context as security
from open_navicat.security import policy as policy_module
from open_navicat.services.migration_service import MIGRATION_DIRNAME, migrations

workspace_app = typer.Typer(
    name="workspace",
    help="The .opennavicat directory a repository commits: policy and migrations",
    no_args_is_help=True,
)
console = Console()

_README = """# .opennavicat

This directory is the part of OpenNavicat a repository **should commit**.

## What belongs here

- `policy.json` — the access policy shared by the CLI, the GUI and the MCP
  server.  Change it in a review, not by hand on a server.
- `migrations/<id>.sql` + `<id>.json` — reviewable database changes.  The JSON
  sidecar records the checksum, the per-statement risk classification and the
  target, so `opennavicat migrate review` shows exactly what a person approves
  and `apply` refuses to run a file that changed afterwards.

## What never lives here

- `approvals.sqlite` / `audit.sqlite` — the live approval queue and audit trail
  live in the user config directory (`%APPDATA%/OpenNavicat` on Windows,
  `~/.config/OpenNavicat` on Linux/macOS).  Approving a change or auditing a run
  must not write into the repository.

## Workflow

```bash
opennavicat workspace init                    # once per repository
opennavicat policy validate                   # in CI: fail the build on a bad policy
opennavicat migrate plan --file change.sql --name my-change --down-file change.down.sql
opennavicat migrate review <id>               # human reads what will run
opennavicat migrate apply <id> --dry-run      # CI: is it even allowed under the policy?
opennavicat migrate apply <id>                # only after review
opennavicat audit verify                      # prove nothing was rewritten
```
"""


def _target(directory: str) -> Path:
    return (
        Path(directory).expanduser()
        if directory
        else policy_module.workspace_dir()
    )


@workspace_app.command("init")
def workspace_init(
    directory: str = typer.Option("", "--dir", help="Directory (default: nearest .opennavicat)"),
    force: bool = typer.Option(False, "--force", "-f", help="Overwrite an existing policy"),
) -> None:
    """Scaffold the committable workspace: policy + migrations + this README."""
    target = _target(directory)
    try:
        target.mkdir(parents=True, exist_ok=True)
        (target / MIGRATION_DIRNAME).mkdir(parents=True, exist_ok=True)
        readme = target / "README.md"
        if not readme.exists() or force:
            readme.write_text(_README, encoding="utf-8")
        policy_path = target / policy_module.POLICY_FILENAME
        if not policy_path.exists():
            policy_module.write_template(policy_path)
            console.print(f"[green]✓ wrote {policy_path}[/green]")
        elif force:
            policy_module.write_template(policy_path, force=True)
            console.print(f"[green]✓ overwrote {policy_path}[/green]")
        else:
            console.print(f"[dim]policy already exists: {policy_path} (use --force)[/dim]")
    except NavicatError as err:
        console.print(f"[red]{err.render()}[/red]")
        raise typer.Exit(1) from err
    console.print(f"[green]✓ workspace ready at {target}[/green]")
    console.print(
        "[dim]Commit it. 'opennavicat policy validate' in CI keeps the policy honest, "
        "and 'opennavicat migrate review <id>' is where a human approves a change.[/dim]"
    )


@workspace_app.command("status")
def workspace_status(
    directory: str = typer.Option("", "--dir", help="Directory (default: nearest .opennavicat)"),
) -> None:
    """Report what the workspace holds and whether the audit chain is intact."""
    target = _target(directory)
    policy_path = target / policy_module.POLICY_FILENAME
    store = migrations(directory=target / MIGRATION_DIRNAME)
    lines = [
        f"workspace: {target}",
        f"policy:   {'present' if policy_path.is_file() else 'MISSING'} "
        f"({policy_path if policy_path.is_file() else 'run: opennavicat workspace init'})",
        f"migrations: {len(store.list(status=None, limit=10_000))} "
        f"({target / MIGRATION_DIRNAME})",
    ]
    try:
        approvals = security.get_approvals()
        lines.append(f"pending approvals: {approvals.pending_count()}")
    except Exception:  # noqa: BLE001 - status must not fail on a missing store
        lines.append("pending approvals: ?")
    try:
        verified = security.get_audit().verify()
        lines.append(
            "audit chain: "
            + ("intact" if verified.ok else f"BROKEN at seq {verified.first_bad_seq}")
        )
    except Exception:  # noqa: BLE001 - status must not fail on a missing store
        lines.append("audit chain: ?")
    console.print(Panel("\n".join(lines), title="workspace status", expand=False))
    console.print(
        "[dim]approvals and audit live in the user config directory, not here: they are "
        "not part of the commit.[/dim]"
    )


__all__ = ["workspace_app"]
