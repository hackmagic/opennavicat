"""Documentation drift gates.

``docs/CLI_REFERENCE.md`` is generated from the Typer app by
``scripts/gen_docs.py``.  If someone adds or renames a CLI command without
regenerating the reference, or bumps the version without updating the docs
headers, these tests fail before the change reaches a release.
"""

from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path
from types import ModuleType

import open_navicat

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "gen_docs.py"


def _load_gen_docs() -> ModuleType:
    spec = importlib.util.spec_from_file_location("_gen_docs_under_test", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


gen_docs = _load_gen_docs()


def _live_command_stats() -> tuple[int, int]:
    import typer.main

    from open_navicat.cli.app import ALIASES, app

    root = typer.main.get_command(app)
    leaves = gen_docs.collect_leaves(root, ALIASES)
    groups = gen_docs.collect_groups(root, ALIASES)
    return len(leaves), len(groups)


class TestCliReference:
    def test_checked_in_reference_matches_generator(self, capsys) -> None:
        path = ROOT / "docs" / "CLI_REFERENCE.md"
        assert path.read_text(encoding="utf-8") == gen_docs.build_document()
        assert gen_docs.main(["--check"]) == 0
        assert "up to date" in capsys.readouterr().out

    def test_check_fails_for_missing_or_stale_file(self, tmp_path, capsys) -> None:
        missing = tmp_path / "missing.md"
        assert gen_docs.main(["--check", "--output", str(missing)]) == 1
        assert "missing" in capsys.readouterr().err

        stale = tmp_path / "stale.md"
        stale.write_text("# old reference\n", encoding="utf-8")
        assert gen_docs.main(["--check", "--output", str(stale)]) == 1
        assert "stale" in capsys.readouterr().err

    def test_generator_rewrites_and_is_idempotent(self, tmp_path, capsys) -> None:
        out = tmp_path / "out.md"
        assert gen_docs.main(["--output", str(out)]) == 0
        first = out.read_text(encoding="utf-8")
        assert gen_docs.main(["--check", "--output", str(out)]) == 0
        assert gen_docs.main(["--output", str(out)]) == 0
        assert "already up to date" in capsys.readouterr().out
        assert out.read_text(encoding="utf-8") == first

    def test_reference_header_reports_live_version_and_count(self) -> None:
        text = (ROOT / "docs" / "CLI_REFERENCE.md").read_text(encoding="utf-8")
        commands, groups = _live_command_stats()
        header = next(line for line in text.splitlines() if line.startswith("> Version:"))
        assert f"Version: {open_navicat.__version__}" in header
        assert f"Executable commands: {commands}" in header
        assert f"Command groups: {groups}" in header
        assert f"| **Total** | **{commands}** | {groups} command groups |" in text
        headings = re.findall(r"^### `opennavicat (.+)`$", text, flags=re.MULTILINE)
        assert len(headings) == commands

    def test_alias_is_documented_but_not_counted_twice(self) -> None:
        text = (ROOT / "docs" / "CLI_REFERENCE.md").read_text(encoding="utf-8")
        assert "`ask` is an alias for `ai`" in text
        assert "### `opennavicat ask " not in text
        assert "### `opennavicat ai ask`" in text


class TestDocHeaders:
    def test_top_level_docs_match_release_version(self) -> None:
        version = open_navicat.__version__
        commands, groups = _live_command_stats()
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        assert f"Current release: **v{version}**" in readme
        assert f"v{version}" in readme
        assert f"{commands} executable commands across {groups} command groups" in readme
        index = (ROOT / "docs" / "INDEX.md").read_text(encoding="utf-8")
        assert f"Version: {version}" in index
        assert f"版本: {version}" in index
        assert f"{commands} 条" in index
        roadmap = (ROOT / "ROADMAP.md").read_text(encoding="utf-8")
        assert f"Current: v{version}" in roadmap
        assert f"{commands} CLI commands" in roadmap
        architecture = (ROOT / "docs" / "zh" / "architecture.md").read_text(encoding="utf-8")
        assert f"版本: {version}" in architecture
        assert f"{commands} 条子命令" in architecture

    def test_module_dependency_matrix_is_fresh(self) -> None:
        import subprocess

        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "build_dependency_matrix.py"), "--check"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert result.returncode == 0, result.stdout + result.stderr
