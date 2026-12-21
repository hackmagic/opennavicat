"""Program update checks, downloads and self-installation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, NoReturn

import typer
from rich.console import Console

from open_navicat import __version__
from open_navicat.config import config
from open_navicat.errors import NavicatError
from open_navicat.services.update_service import (
    UpdateError,
    UpdateService,
    format_bytes,
    is_frozen,
)

update_app = typer.Typer(
    name="update",
    help="Check for, download and install OpenNavicat updates",
    no_args_is_help=True,
)
console = Console()


def _service() -> UpdateService:
    return UpdateService(flavor="cli")


def _print_json(payload: Any) -> None:
    typer.echo(json.dumps(payload, ensure_ascii=False, indent=2))


def _fail(err: BaseException) -> NoReturn:
    if isinstance(err, NavicatError):
        console.print(err.render(), style="red")
    else:
        console.print(str(err), style="red")
    raise typer.Exit(1)


@update_app.command("check")
def update_check(
    check_json: bool = typer.Option(False, "--json", help="Print machine-readable JSON"),
    allow_prerelease: bool = typer.Option(
        False, "--allow-prerelease", help="Accept beta / release-candidate builds"
    ),
    ignore_skipped: bool = typer.Option(
        True, "--skip-ignored/--include-ignored", help="Honor the ignored version setting"
    ),
) -> None:
    """Check the release feed for a newer version."""

    service = _service()
    result = service.check(allow_prerelease=allow_prerelease, respect_ignored=ignore_skipped)
    if check_json:
        payload = result.to_dict()
        payload["target"] = service.target
        payload["manifest_url"] = service.manifest_url
        if result.info is not None:
            try:
                asset = service.resolve_asset(result.info)
            except UpdateError:
                asset = None
            if asset is not None:
                payload["asset"] = {
                    "target": asset.target,
                    "url": asset.url,
                    "size": asset.size,
                    "signed": bool(asset.signature),
                }
        _print_json(payload)
    elif result.reason == "error":
        console.print(f"[red]{result.error}[/red]")
    elif result.reason == "available":
        console.print(
            f"[green]Update available:[/green] v{result.latest_version} "
            f"(current v{result.current_version})"
        )
        if result.info and result.info.notes:
            console.print(result.info.notes)
        console.print("Run [bold]opennavicat update install[/bold] to install it.")
    elif result.reason == "ignored":
        console.print(
            f"[yellow]v{result.latest_version} is available but ignored.[/yellow] "
            "Run 'opennavicat update ignore --clear' to stop ignoring it."
        )
    elif result.reason == "prerelease":
        console.print(
            f"[yellow]v{result.latest_version} is a prerelease and was skipped.[/yellow] "
            "Pass --allow-prerelease to accept it."
        )
    elif result.reason == "unsupported":
        console.print(f"[yellow]{result.error}[/yellow]")
    else:
        console.print(
            f"[green]OpenNavicat is up to date[/green] (v{result.current_version})."
        )
    if result.reason in ("error", "unsupported"):
        raise typer.Exit(1)


@update_app.command("download")
def update_download(
    output: str = typer.Option("", "--output", "-o", help="Directory for the downloaded file"),
    allow_prerelease: bool = typer.Option(
        False, "--allow-prerelease", help="Accept beta / release-candidate builds"
    ),
) -> None:
    """Download and verify the update asset for this platform."""

    service = _service()
    result = service.check(allow_prerelease=allow_prerelease, respect_ignored=False)
    if result.reason == "error":
        console.print(f"[red]{result.error}[/red]")
        raise typer.Exit(1)
    if not result.available or result.info is None:
        console.print(f"[green]OpenNavicat is up to date[/green] (v{result.current_version}).")
        return
    console.print(f"Downloading OpenNavicat v{result.info.version} for {service.target}...")
    try:
        path = service.download(
            result.info,
            output_dir=Path(output) if output else None,
        )
    except Exception as exc:
        _fail(exc)
    console.print(f"[green]Downloaded and verified:[/green] {path}")


@update_app.command("install")
def update_install(
    yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask for confirmation"),
    restart: bool = typer.Option(
        False, "--restart", help="Relaunch OpenNavicat after replacing the executable"
    ),
    allow_prerelease: bool = typer.Option(
        False, "--allow-prerelease", help="Accept beta / release-candidate builds"
    ),
) -> None:
    """Download, verify and install the newest release."""

    service = _service()
    result = service.check(allow_prerelease=allow_prerelease, respect_ignored=False)
    if result.reason == "error":
        console.print(f"[red]{result.error}[/red]")
        raise typer.Exit(1)
    if not result.available or result.info is None:
        console.print(f"[green]OpenNavicat is up to date[/green] (v{result.current_version}).")
        return
    if not yes:
        typer.confirm(
            f"Install OpenNavicat v{result.info.version} (current v{result.current_version})?",
            abort=True,
        )
    try:
        path = service.download(result.info)
        install = service.install_downloaded(result.info, path, restart=restart)
    except Exception as exc:
        _fail(exc)
    console.print(install.message)
    if not install.applied:
        # Source installs deliberately do not touch site-packages.
        return
    if install.restart_required and not install.restarted:
        console.print(
            "Close this process to let the replacement finish, then start OpenNavicat again."
        )


@update_app.command("status")
def update_status(
    as_json: bool = typer.Option(False, "--json", help="Print machine-readable JSON"),
) -> None:
    """Show update configuration, last check and cached download."""

    service = _service()
    state = service.state()
    payload: dict[str, Any] = {
        "current_version": __version__,
        "target": service.target,
        "frozen": is_frozen(),
        "manifest_url": service.manifest_url,
        "auto_check": bool(config.get("general.auto_update", True)),
        "auto_download": bool(config.get("general.auto_download", False)),
        "ignored_version": str(config.get("update.ignored_version", "") or ""),
        "last_check": str(state.get("last_check", "") or ""),
        "latest_version": str(state.get("latest_version", "") or ""),
        "downloaded_version": str(state.get("downloaded_version", "") or ""),
        "downloaded_path": str(state.get("downloaded_path", "") or ""),
        "update_dir": str(service.update_dir),
    }
    if as_json:
        _print_json(payload)
        return
    console.print(f"Current version : {payload['current_version']}")
    console.print(f"Platform target : {payload['target']}")
    console.print(f"Binary build    : {'yes' if payload['frozen'] else 'no (source install)'}")
    console.print(f"Manifest URL    : {payload['manifest_url']}")
    console.print(f"Auto check      : {'on' if payload['auto_check'] else 'off'}")
    console.print(f"Auto download   : {'on' if payload['auto_download'] else 'off'}")
    console.print(f"Ignored version : {payload['ignored_version'] or '-'}")
    console.print(f"Last check      : {payload['last_check'] or 'never'}")
    console.print(f"Latest seen     : {payload['latest_version'] or '-'}")
    if payload["downloaded_path"]:
        downloaded = Path(payload["downloaded_path"])
        size = downloaded.stat().st_size if downloaded.exists() else 0
        console.print(
            f"Cached download : v{payload['downloaded_version']} "
            f"({format_bytes(size)}) {downloaded}"
        )


@update_app.command("ignore")
def update_ignore(
    version: str = typer.Option(
        "", "--version", help="Version to ignore (default: newest on the release feed)"
    ),
    clear: bool = typer.Option(False, "--clear", help="Stop ignoring any version"),
) -> None:
    """Skip a release in update checks until it is cleared."""

    if clear:
        config.set("update.ignored_version", "")
        console.print("[green]Ignored update version cleared.[/green]")
        return
    chosen = version.strip().lstrip("v")
    if not chosen:
        result = _service().check(respect_ignored=False)
        if result.reason == "error":
            console.print(f"[red]{result.error}[/red]")
            raise typer.Exit(1)
        if not result.available or not result.latest_version:
            console.print("[green]No newer release to ignore.[/green]")
            return
        chosen = result.latest_version
    config.set("update.ignored_version", chosen)
    console.print(f"[yellow]Ignoring OpenNavicat v{chosen}.[/yellow]")


@update_app.command("config")
def update_config(
    auto_check: bool | None = typer.Option(
        None,
        "--auto-check/--no-auto-check",
        help="Check for updates when the GUI starts",
    ),
    auto_download: bool | None = typer.Option(
        None,
        "--auto-download/--no-auto-download",
        help="Download an available update in the background",
    ),
    manifest_url: str | None = typer.Option(
        None, "--manifest-url", help="Use a private HTTPS update feed (empty restores default)"
    ),
) -> None:
    """Show or change program update preferences."""

    changed = False
    try:
        if auto_check is not None:
            config.set("general.auto_update", auto_check)
            changed = True
        if auto_download is not None:
            config.set("general.auto_download", auto_download)
            changed = True
        if manifest_url is not None:
            config.set("update.manifest_url", manifest_url.strip())
            changed = True
    except Exception as exc:
        _fail(exc)
    state = "updated" if changed else "current"
    console.print(f"Update configuration ({state}):")
    console.print(f"  auto_check    = {config.get('general.auto_update', True)}")
    console.print(f"  auto_download = {config.get('general.auto_download', False)}")
    console.print(
        f"  manifest_url  = {config.get('update.manifest_url', '') or '(built-in)'}"
    )
    console.print(f"  ignored       = {config.get('update.ignored_version', '') or '-'}")
