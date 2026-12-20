"""The plugin hook contract must agree with itself, and with the docs.

A hook is declared in three places (the base class, the manager's wiring table,
the permission table) and described in a fourth (``docs/DEVELOPMENT.md``).  Any
one of them can drift silently: the plugin loads, the hook runs, and nothing
happens.  This test makes that a failure.
"""

from __future__ import annotations

import inspect
import re
from pathlib import Path
from typing import Any

import pytest

from open_navicat.plugin.base import BasePlugin
from open_navicat.plugin.manager import WIRED_HOOKS, PluginManager
from open_navicat.plugin.permissions import (
    HOOK_PERMISSIONS,
    PERMISSION_CATALOG,
    check_hook_permissions,
)

DOC = Path(__file__).resolve().parents[2] / "docs" / "DEVELOPMENT.md"
_ROW = re.compile(r"^\|\s*`(?P<hook>get_[a-z_]+)`\s*\|\s*(?P<perms>[^|]*)\|", re.MULTILINE)


def _base_hooks() -> set[str]:
    return {
        name
        for name, member in inspect.getmembers(BasePlugin, predicate=callable)
        if name.startswith("get_")
    }


class TestHookSchema:
    def test_base_class_manager_and_permissions_agree(self) -> None:
        assert _base_hooks() == set(HOOK_PERMISSIONS) == {name for name, _ in WIRED_HOOKS}

    def test_every_hook_default_returns_a_mapping(self) -> None:
        class Bare(BasePlugin):
            name = "bare"

        plugin = Bare()
        for hook in sorted(HOOK_PERMISSIONS):
            produced = getattr(plugin, hook)()
            assert isinstance(produced, dict), hook

    def test_wiring_targets_exist_and_are_dicts(self) -> None:
        manager = PluginManager()
        for _hook, attr in WIRED_HOOKS:
            assert isinstance(getattr(manager, attr), dict), attr

    @pytest.mark.parametrize("hook", sorted(HOOK_PERMISSIONS))
    def test_required_permissions_are_real(self, hook: str) -> None:
        for permission in HOOK_PERMISSIONS[hook]:
            assert permission in PERMISSION_CATALOG, (hook, permission)

    def test_permission_free_hooks_are_wired_without_a_grant(self) -> None:
        class Free(BasePlugin):
            name = "free"

            def get_mask_rules(self):
                return {"emails": lambda v: "***"}

        manager = PluginManager()
        manager._register(Free(), _all_permissions=False)
        assert "free" in manager.plugins
        assert set(manager.get_mask_rules()) == {"emails"}
        assert manager.load_errors == []

    def test_a_gated_hook_is_dropped_without_its_permission(self) -> None:
        class Gated(BasePlugin):
            name = "gated"

            def get_notification_backends(self):
                return {"slack": lambda *a: None}

        manager = PluginManager()
        manager._register(Gated(), _all_permissions=False)
        assert "gated" in manager.plugins
        assert manager.get_notification_backends() == {}
        assert any("notification.send" in e for e in manager.load_errors)

    def test_check_hook_permissions_names_the_missing_grant(self) -> None:
        from open_navicat.plugin.permissions import PluginPermissionError

        with pytest.raises(PluginPermissionError, match="notification.send"):
            check_hook_permissions("get_notification_backends", (), "com.example.x")
        # An unknown hook is not silently gated (it cannot be wired at all).
        check_hook_permissions("get_not_a_hook", (), "com.example.x")


class TestDocumentationDrift:
    def test_the_doc_table_lists_every_hook_and_nothing_else(self) -> None:
        rows = {
            m.group("hook"): m.group("perms").strip()
            for m in _ROW.finditer(DOC.read_text(encoding="utf-8"))
        }
        assert set(rows) == set(HOOK_PERMISSIONS)

    def test_the_doc_table_states_the_same_permissions(self) -> None:
        text = DOC.read_text(encoding="utf-8")
        rows = {
            m.group("hook"): m.group("perms").strip() for m in _ROW.finditer(text)
        }
        for hook, cell in rows.items():
            documented = set(re.findall(r"`([a-z]+\.[a-z]+)`", cell))
            assert documented == set(HOOK_PERMISSIONS[hook]), (hook, cell)

    def test_the_doc_mentions_the_api_version_and_timeout_knobs(self) -> None:
        text = DOC.read_text(encoding="utf-8")
        for needle in ("plugin_api_version", "HOOK_TIMEOUT_S", "IMPORT_TIMEOUT_S"):
            assert needle in text, needle


def test_manifest_api_version_is_the_host_version() -> None:
    from open_navicat.plugin.manifest import PLUGIN_API_MAJOR, PLUGIN_API_VERSION

    major = PLUGIN_API_VERSION.split(".")[0]
    assert int(major) == PLUGIN_API_MAJOR


def test_hook_results_never_override_an_existing_key() -> None:
    """First registration wins, so load order cannot silently swap a renderer."""

    class One(BasePlugin):
        name = "one"

        def get_export_formats(self):
            return {"csv": "first"}

    class Two(BasePlugin):
        name = "two"

        def get_export_formats(self):
            return {"csv": "second"}

    manager = PluginManager()
    manager._register(One(), _all_permissions=True)
    manager._register(Two(), _all_permissions=True)
    assert manager.get_export_formats() == {"csv": "first"}
    assert any("already registered" in e for e in manager.load_errors)


def test_hook_payload_type_is_checked_loosely() -> None:
    """A hook returning a non-mapping is a plugin bug, not a host crash."""

    class Bad(BasePlugin):
        name = "bad"

        def get_export_formats(self) -> Any:
            return ["not", "a", "mapping"]

    manager = PluginManager()
    manager._register(Bad(), _all_permissions=True)
    # ``list.items`` raises AttributeError, which the manager records.
    assert manager.get_export_formats() == {}
    assert any("get_export_formats" in e for e in manager.load_errors)
