"""Static i18n catalog checks.

The catalog is a hand-maintained pair of JSON files, so two kinds of drift are
easy to introduce: a key added to one language only, or a ``t("literal")`` call
added to code without a matching entry (which silently renders the raw key).
Both are checked here without importing the whole UI (like the CLI drift gate,
this runs in CI and pre-commit via pytest).
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT / "open_navicat"
I18N = PKG / "i18n"
_PLACEHOLDER = re.compile(r"(?<!\{)\{([A-Za-z_][A-Za-z0-9_]*)\}(?!\})")


def _catalog(lang: str) -> dict[str, str]:
    return json.loads((I18N / f"{lang}.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def zh_cn() -> dict[str, str]:
    return _catalog("zh_CN")


@pytest.fixture(scope="module")
def en_us() -> dict[str, str]:
    return _catalog("en_US")


def _literal_t_keys() -> list[tuple[Path, int, str]]:
    """Every ``t("literal")`` call in the package, via the AST."""
    import open_navicat.i18n as i18n_module

    found: list[tuple[Path, int, str]] = []
    for path in sorted(PKG.rglob("*.py")):
        if path.parts[len(PKG.parts)] == "i18n":
            # The module defines ``t`` itself and its docstring examples.
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        t_names = {"t"}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module in (
                "open_navicat.i18n",
                "open_navicat.i18n.translator",
            ):
                for alias in node.names:
                    if alias.name == "t":
                        t_names.add(alias.asname or "t")
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            func = node.func
            is_t = (isinstance(func, ast.Name) and func.id in t_names) or (
                isinstance(func, ast.Attribute) and func.attr == "t"
            )
            if not is_t or not node.args:
                continue
            first = node.args[0]
            if isinstance(first, ast.Constant) and isinstance(first.value, str):
                found.append((path, node.lineno, first.value))
    assert found, "AST scan found no t() calls; did the helper break?"
    assert callable(i18n_module.t)
    return found


class TestCatalogSymmetry:
    def test_both_files_are_string_maps(self, zh_cn, en_us) -> None:
        assert zh_cn and en_us
        for catalog in (zh_cn, en_us):
            for key, value in catalog.items():
                assert isinstance(key, str) and key
                assert isinstance(value, str)

    def test_key_sets_are_identical(self, zh_cn, en_us) -> None:
        missing_zh = sorted(set(en_us) - set(zh_cn))
        missing_en = sorted(set(zh_cn) - set(en_us))
        assert not missing_zh, f"keys only in en_US: {missing_zh[:20]}"
        assert not missing_en, f"keys only in zh_CN: {missing_en[:20]}"

    def test_format_placeholders_match(self, zh_cn, en_us) -> None:
        mismatches: list[tuple[str, list[str], list[str]]] = []
        for key in sorted(set(zh_cn) & set(en_us)):
            zh_fields = sorted(_PLACEHOLDER.findall(zh_cn[key]))
            en_fields = sorted(_PLACEHOLDER.findall(en_us[key]))
            if zh_fields != en_fields:
                mismatches.append((key, zh_fields, en_fields))
        assert not mismatches, f"placeholder drift: {mismatches[:20]}"


class TestCodeReferences:
    def test_every_literal_t_key_exists_in_both_languages(
        self, zh_cn, en_us
    ) -> None:
        missing: list[tuple[str, int, str]] = []
        for path, lineno, key in _literal_t_keys():
            if key not in zh_cn or key not in en_us:
                missing.append((str(path.relative_to(ROOT)), lineno, key))
        assert not missing, f"missing translation keys: {missing[:30]}"


class TestRuntimeLookup:
    def test_literal_keys_resolve_to_translations(self, zh_cn, en_us) -> None:
        from open_navicat.i18n import set_language, t

        try:
            set_language("en_US")
            for key in list(en_us)[::137]:
                assert t(key) == en_us[key]
            set_language("zh_CN")
            for key in list(zh_cn)[::137]:
                assert t(key) == zh_cn[key]
        finally:
            set_language(None)

    def test_missing_key_echoes_itself_and_missing_format_var_is_safe(self) -> None:
        from open_navicat.i18n import set_language, t

        try:
            set_language("en_US")
            assert t("definitely.not.a.real.key") == "definitely.not.a.real.key"
            # Missing format kwargs must not crash the UI.
            assert isinstance(t("ai_copilot.role.user", unexpected="x"), str)
        finally:
            set_language(None)
