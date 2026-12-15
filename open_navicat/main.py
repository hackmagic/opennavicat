"""Entry point for OpenNavicat — supports both CLI and GUI modes.

Usage:
    opennavicat <command>    # CLI mode (default)
    opennavicat gui          # Launch GUI
    opennavicat --version    # Show version
"""

from __future__ import annotations

import os
import sys


def _init_plugins() -> None:
    from open_navicat.plugin.manager import plugin_manager

    plugin_manager.discover_and_load()


def cli_main() -> None:
    """Entry point for CLI mode (default)."""
    # If user passes "gui" as the first arg, launch GUI instead
    if len(sys.argv) > 1 and sys.argv[1] == "gui":
        sys.argv.pop(1)  # Remove "gui" from args
        main()
        return

    # Support: --version
    if len(sys.argv) > 1 and sys.argv[1] in ("--version", "-v"):
        from open_navicat import __version__

        print(f"OpenNavicat v{__version__}")
        sys.exit(0)

    _init_plugins()
    from open_navicat.cli.app import cli_main as _cli

    # Re-export for the pyproject.toml entry point
    _cli()


def main() -> int:
    """Launch the OpenNavicat GUI application."""
    _init_plugins()
    from open_navicat.app import Application

    app = Application(sys.argv)
    return app.run()


if __name__ == "__main__":
    if len(sys.argv) > 1:
        cli_main()
    else:
        sys.exit(main())
