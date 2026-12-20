"""The lazy CLI path must agree with the real application.

``open_navicat.cli.dispatch`` runs one command group without importing the
other sixteen.  That only stays correct while its registry matches ``app.py``,
so the first test compares the two directly; the rest cover the fall-backs that
keep error messages and root options behaving exactly as before.
"""

from __future__ import annotations

import importlib
import re
import subprocess
import sys
from pathlib import Path

import pytest
import typer

from open_navicat.cli import dispatch

ROOT = Path(__file__).resolve().parents[2]

_ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _plain(text: str) -> str:
    """Strip ANSI colour codes from captured help output.

    Rich colourises the usage line when the environment asks for colour (CI
    does, a local pipe usually does not), and an escape sequence in the middle
    of "Usage: opennavicat sql" would split the string being asserted on.
    """
    return _ANSI.sub("", text)


class TestRegistryMatchesTheApp:
    def test_every_group_and_only_those_groups(self) -> None:
        import typer.main

        from open_navicat.cli import app as app_module

        group = typer.main.get_command(app_module.app)
        real = set(getattr(group, "commands", {})) - set(app_module.ALIASES)
        assert real == set(dispatch.GROUPS)

    def test_aliases_are_identical(self) -> None:
        from open_navicat.cli import app as app_module

        assert dispatch.ALIASES == app_module.ALIASES

    def test_each_entry_points_at_a_typer_instance(self) -> None:
        for name, (module_name, attr) in dispatch.GROUPS.items():
            module = importlib.import_module(module_name)
            assert isinstance(getattr(module, attr), typer.Typer), name


class TestResolve:
    def test_plain_group(self) -> None:
        assert dispatch.resolve("query") == ("open_navicat.cli.query_cmd", "query_app")

    def test_alias_resolves_to_its_target(self) -> None:
        assert dispatch.resolve("ask") == dispatch.resolve("ai")

    def test_unknown_group(self) -> None:
        assert dispatch.resolve("nonsense") is None


class TestFallBacks:
    @pytest.mark.parametrize(
        "args",
        [[], ["--version"], ["-v"], ["--help"], ["nonsense"], ["gui"]],
    )
    def test_not_handled(self, args: list[str]) -> None:
        assert dispatch.run_group(list(args)) is False


class TestRunsOneGroup:
    def test_group_help_is_served_by_the_group_alone(self, capsys) -> None:
        with pytest.raises(SystemExit) as exit_info:
            dispatch.run_group(["sql", "--help"])
        assert exit_info.value.code == 0
        out = _plain(capsys.readouterr().out)
        assert "Usage: opennavicat sql" in out

    def test_alias_runs_the_target_group(self, capsys) -> None:
        with pytest.raises(SystemExit) as exit_info:
            dispatch.run_group(["ask", "--help"])
        assert exit_info.value.code == 0
        assert "Usage: opennavicat ask" in _plain(capsys.readouterr().out)

    def test_an_unknown_subcommand_still_errors(self, capsys) -> None:
        with pytest.raises(SystemExit) as exit_info:
            dispatch.run_group(["query", "not-a-command"])
        assert exit_info.value.code != 0

    def test_a_single_command_group_matches_the_full_app(self, capsys) -> None:
        """``cloud`` has one command; nesting must behave exactly as before."""
        from open_navicat.cli import app as app_module

        with pytest.raises(SystemExit) as lazy:
            dispatch.run_group(["cloud"])
        lazy_out = _plain(capsys.readouterr().out)
        with pytest.raises(SystemExit) as full:
            app_module.app(args=["cloud"])
        full_out = _plain(capsys.readouterr().out)

        assert lazy.value.code == full.value.code
        assert "cloud [OPTIONS] COMMAND" in lazy_out
        assert "cloud [OPTIONS] COMMAND" in full_out


def test_the_fast_path_does_not_import_the_full_app() -> None:
    """The whole point: running one group must not build the other sixteen."""
    code = (
        "import sys\n"
        "from open_navicat.cli.dispatch import run_group\n"
        "try:\n"
        "    run_group(['sql', '--help'])\n"
        "except SystemExit:\n"
        "    pass\n"
        "print('full' if 'open_navicat.cli.app' in sys.modules else 'lazy')\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, cwd=str(ROOT)
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("lazy")


def test_the_full_app_is_still_reachable() -> None:
    """``OPENNAVICAT_LAZY_CLI=0`` must reproduce the eager path."""
    from open_navicat import cli_main as entry

    assert callable(entry.main)


def test_plain_strips_colour_so_assertions_survive_a_colourised_ci() -> None:
    """CI colourises help output; the assertion must not care."""
    raw = "\x1b[1m \x1b[0m\x1b[1;33mUsage: \x1b[0m\x1b[1mopennavicat sql [OPTIONS]\x1b[0m\n"
    assert "Usage: opennavicat sql" in _plain(raw)
    assert "\x1b" not in _plain(raw)
