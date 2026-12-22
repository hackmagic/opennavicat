"""The CLI command tree is translated from the catalog, not from literals.

Two things must hold for ``opennavicat --help`` and the generated reference to
agree: every help string in the live tree needs a key in *both* catalogs, and
applying the tree must not change the commands themselves — only their prose.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import typer.main

from open_navicat.cli.app import ALIASES, app
from open_navicat.cli.i18n_cli import key_for, translate_tree
from open_navicat.i18n import set_language

ROOT = Path(__file__).resolve().parents[2]
CATALOGS = ROOT / "open_navicat" / "i18n"


def _catalog(lang: str) -> dict[str, str]:
    return json.loads((CATALOGS / f"{lang}.json").read_text(encoding="utf-8"))


def _walk(node: Any, path: tuple[str, ...] = ()) -> list[tuple[str, str]]:
    """Yield ``(catalog key, english help)`` for the tree as built.

    Below an alias the path is canonicalized through ``ALIASES`` so ``ask``
    reports the same keys as ``ai``; the alias group itself keeps its own key.
    """
    keys: list[tuple[str, str]] = []
    if len(path) == 1 and path[0] in ALIASES:
        canon = path
    elif path and path[0] in ALIASES:
        canon = (ALIASES[path[0]], *path[1:])
    else:
        canon = path
    help_text = getattr(node, "help", None)
    if isinstance(help_text, str) and help_text.strip():
        keys.append((key_for(canon), help_text))
    for param in getattr(node, "params", []) or []:
        param_help = getattr(param, "help", None)
        if isinstance(param_help, str) and param_help.strip():
            keys.append((key_for(canon, param=param.name), param_help))
    for name, child in (getattr(node, "commands", None) or {}).items():
        keys.extend(_walk(child, (*path, name)))
    return keys


@pytest.fixture(scope="module")
def live_keys() -> dict[str, str]:
    return dict(_walk(typer.main.get_command(app)))


class TestKeyDerivation:
    def test_root_and_command_keys_are_path_derived(self) -> None:
        assert key_for(()) == "cli.root.help"
        assert key_for(("conn",)) == "cli.conn.help"
        assert key_for(("conn", "list")) == "cli.conn.list.help"
        assert key_for(("conn", "list"), param="format") == "cli.conn.list.param.format"

    def test_key_is_not_the_english_text(self) -> None:
        # Rewording a help line must not orphan its translation.
        assert key_for(("conn", "list")) != "List all saved connections."

    def test_alias_group_keeps_its_own_key(self) -> None:
        # ``key_for`` is a pure path mapping; folding happens when the tree is
        # walked, so the alias can be looked up directly here.
        assert key_for(("ask",)) == "cli.ask.help"
        assert key_for(("ask", "run")) == "cli.ask.run.help"


class TestCatalogCoverage:
    def test_every_help_string_has_a_key_in_both_catalogs(self, live_keys) -> None:
        zh = _catalog("zh_CN")
        en = _catalog("en_US")
        missing_zh = sorted(key for key in live_keys if key not in zh)
        missing_en = sorted(key for key in live_keys if key not in en)
        assert not missing_zh, f"no zh_CN translation for: {missing_zh[:10]}"
        assert not missing_en, f"no en_US entry for: {missing_en[:10]}"

    def test_english_catalog_matches_the_built_tree(self, live_keys) -> None:
        # en_US is generated from the tree, so drift here means a help line was
        # edited without regenerating the catalog.
        en = _catalog("en_US")
        stale = {
            key: text for key, text in live_keys.items() if en.get(key) != " ".join(text.split())
        }
        assert not stale, f"en_US out of date for: {sorted(stale)[:10]}"

    def test_chinese_catalog_is_actually_chinese(self, live_keys) -> None:
        zh = _catalog("zh_CN")
        translated = [key for key in live_keys if any("\u4e00" <= ch <= "\u9fff" for ch in zh[key])]
        # Every command description carries prose, so all but a handful of
        # pure-flag options should have been translated.
        assert len(translated) >= len(live_keys) * 0.95


class TestTranslateTree:
    def test_zh_tree_carries_chinese_help(self) -> None:
        root = typer.main.get_command(app)
        set_language("zh_CN")
        try:
            translate_tree(root, ALIASES)
        finally:
            set_language(None)
        conn = root.commands["conn"]
        assert conn.help == "连接管理"
        backup = root.commands["backup"]
        assert "备份" in backup.help

    def test_translation_does_not_change_the_command_shape(self) -> None:
        before = typer.main.get_command(app)
        after = typer.main.get_command(app)
        set_language("zh_CN")
        try:
            translate_tree(after, ALIASES)
        finally:
            set_language(None)
        assert sorted(before.commands) == sorted(after.commands)
        for name, cmd in before.commands.items():
            assert [p.name for p in cmd.params] == [p.name for p in after.commands[name].params]

    def test_english_run_is_left_untouched(self) -> None:
        root = typer.main.get_command(app)
        expected = {name: cmd.help for name, cmd in root.commands.items()}
        set_language("en_US")
        try:
            translate_tree(root, ALIASES)
        finally:
            set_language(None)
        assert {name: cmd.help for name, cmd in root.commands.items()} == expected

    def test_alias_children_share_the_canonical_translation(self) -> None:
        root = typer.main.get_command(app)
        ask_help = root.commands["ask"].help
        set_language("zh_CN")
        try:
            translate_tree(root, ALIASES)
        finally:
            set_language(None)
        ask = root.commands["ask"]
        ai = root.commands["ai"]
        # The alias line is its own entry ...
        assert ask.help != ai.help
        assert ask.help.startswith("快捷入口")
        # ... while everything below it is the canonical group's text.
        assert sorted(ask.commands) == sorted(ai.commands)
        for name in ask.commands:
            assert ask.commands[name].help == ai.commands[name].help
        assert ask_help != ask.help

    def test_missing_key_falls_back_to_english(self) -> None:
        import typer as typer_mod

        tree = typer_mod.Typer()
        tree.command("ghost")(lambda: None)
        tree.command("filler")(lambda: None)
        command = typer.main.get_command(tree)
        # Give the command a help string with no catalog entry behind it.
        command.commands["ghost"].help = "Untranslated sentence."
        set_language("zh_CN")
        try:
            translate_tree(command)
        finally:
            set_language(None)
        assert command.commands["ghost"].help == "Untranslated sentence."


class TestCliEntryPoint:
    def test_help_renders_in_the_selected_language(self) -> None:
        script = (
            "import sys\n"
            "sys.argv = ['opennavicat', 'conn', '--help']\n"
            "from open_navicat.i18n import set_language\n"
            "set_language('zh_CN')\n"
            "from open_navicat.cli.app import cli_main\n"
            "try:\n"
            "    cli_main()\n"
            "except SystemExit:\n"
            "    pass\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            capture_output=True,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "COLUMNS": "100"},
            cwd=str(ROOT),
            timeout=180,
        )
        assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
        text = result.stdout.decode("utf-8", "replace")
        assert "连接管理" in text
        assert "Connection management" not in text
