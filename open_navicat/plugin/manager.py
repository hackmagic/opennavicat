"""Plugin discovery, lifecycle management and host-side hook wiring."""

from __future__ import annotations

import importlib
import logging
import pkgutil
import threading
from collections.abc import Callable
from functools import partial
from typing import Any

from open_navicat.plugin import loader
from open_navicat.plugin.base import BasePlugin
from open_navicat.plugin.permissions import (
    HOOK_PERMISSIONS,
    PluginPermissionError,
    check_hook_permissions,
)

logger = logging.getLogger("opennavicat.plugin")

#: Seconds a plugin's own code may run before the host stops waiting.  Plugin
#: code is third-party: a hook that blocks (a network call in ``on_load``, a
#: deadlock) must not freeze start-up or the UI thread.  A timed-out plugin is
#: recorded in :attr:`PluginManager.load_errors` and skipped, never retried.
HOOK_TIMEOUT_S = 5.0
#: Importing a plugin can legitimately be slower than running one of its hooks
#: (it may import numpy, a driver, ...), so imports get a longer budget.
IMPORT_TIMEOUT_S = 30.0

#: Returned by :meth:`PluginManager._guarded` when plugin code timed out.
TIMED_OUT: Any = object()

#: hook name -> the ``PluginManager`` attribute that collects its results.
#: This is the list of hooks the host actually wires; it must stay in step with
#: :data:`open_navicat.plugin.permissions.HOOK_PERMISSIONS`, the default methods
#: on :class:`BasePlugin`, and the table in ``docs/DEVELOPMENT.md``.
#: ``tests/unit/test_plugin_hooks_schema.py`` enforces that agreement.
WIRED_HOOKS: tuple[tuple[str, str], ...] = (
    ("get_export_formats", "_export_formats"),
    ("get_mask_rules", "_mask_rules"),
    ("get_notification_backends", "_notification_backends"),
)


def _run_with_timeout(fn: Callable[[], Any], timeout: float) -> tuple[bool, Any]:
    """Run ``fn`` in a daemon thread.

    Returns ``(finished, value)``; a ``False`` first element means the call was
    still running when the budget expired.  Exceptions raised by ``fn`` are
    re-raised here, in the caller's thread, so existing error handling keeps
    working.
    """
    outcome: dict[str, Any] = {}

    def runner() -> None:
        try:
            outcome["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - re-raised in the caller
            outcome["error"] = exc

    thread = threading.Thread(target=runner, name="opennavicat-plugin", daemon=True)
    thread.start()
    thread.join(timeout)
    if thread.is_alive():
        return False, None
    if "error" in outcome:
        raise outcome["error"]
    return True, outcome.get("value")


class PluginManager:
    """Discovers and manages plugins from entry_points, bundled plugins and
    installed ``.onvpkg`` packages."""

    def __init__(self) -> None:
        self._plugins: dict[str, BasePlugin] = {}
        self._export_formats: dict[str, Callable[..., Any]] = {}
        self._mask_rules: dict[str, Callable[..., Any]] = {}
        self._notification_backends: dict[str, Callable[..., Any]] = {}
        #: plugin id -> permissions it was granted.  Entry-point and bundled
        #: plugins are trusted by construction and get every hook permission.
        self._granted: dict[str, list[str]] = {}
        self._errors: list[str] = []

    @property
    def plugins(self) -> dict[str, BasePlugin]:
        return dict(self._plugins)

    @property
    def load_errors(self) -> list[str]:
        """Failures from the most recent ``discover_and_load`` call."""
        return list(self._errors)

    def discover_and_load(self) -> None:
        """Discover plugins from every source and wire up their hooks."""
        self._errors = []
        self._load_entry_point_plugins()
        self._load_bundled_plugins()
        self._load_installed_plugins()
        for p in self._plugins.values():
            label = f"{getattr(p, 'name', '?')}: on_ready"
            try:
                self._guarded(label, p.on_ready)
            except Exception as e:
                self._note(f"{label} failed ({e})")

    def _note(self, message: str) -> None:
        logger.warning(message)
        self._errors.append(message)

    def _guarded(
        self, label: str, fn: Callable[[], Any], timeout: float | None = None
    ) -> Any:
        """Run plugin code with a timeout, recording a skip on expiry."""
        budget = HOOK_TIMEOUT_S if timeout is None else timeout
        finished, value = _run_with_timeout(fn, budget)
        if not finished:
            self._note(f"{label}: timed out after {budget:g}s; skipped")
            return TIMED_OUT
        return value

    def _load_entry_point_plugins(self) -> None:
        """Load plugins registered via 'opennavicat.plugins' entry point."""
        try:
            import importlib.metadata as met

            for ep in met.entry_points(group="opennavicat.plugins"):
                try:
                    cls = self._guarded(
                        f"entry point {ep.name}", ep.load, IMPORT_TIMEOUT_S
                    )
                    if cls is TIMED_OUT:
                        continue
                    plugin = self._guarded(f"entry point {ep.name}", cls, IMPORT_TIMEOUT_S)
                    if plugin is TIMED_OUT:
                        continue
                    self._register(plugin, _all_permissions=True)
                except Exception as e:
                    self._note(f"entry point {ep.name}: {e}")
        except Exception as e:
            logger.debug("Entry-point discovery skipped: %s", e)

    def _load_bundled_plugins(self) -> None:
        """Auto-discover plugin modules under open_navicat.plugins."""
        try:
            import open_navicat.plugins as pkg

            for _, mod_name, _ in pkgutil.iter_modules(pkg.__path__):
                if mod_name.startswith("_"):
                    continue
                try:
                    mod = self._guarded(
                        f"bundled plugin {mod_name}",
                        partial(importlib.import_module, f"open_navicat.plugins.{mod_name}"),
                        IMPORT_TIMEOUT_S,
                    )
                    if mod is TIMED_OUT:
                        continue
                    for attr in dir(mod):
                        obj = getattr(mod, attr)
                        if (
                            isinstance(obj, type)
                            and issubclass(obj, BasePlugin)
                            and obj is not BasePlugin
                        ):
                            plugin = self._guarded(
                                f"bundled plugin {mod_name}",
                                obj,
                                IMPORT_TIMEOUT_S,
                            )
                            if plugin is TIMED_OUT:
                                continue
                            self._register(plugin, _all_permissions=True)
                except Exception as e:
                    self._note(f"bundled plugin {mod_name}: {e}")
        except ImportError:
            pass

    def _load_installed_plugins(self) -> None:
        """Load installed ``.onvpkg`` plugins that are enabled.

        Each plugin is imported under its own mangled top-level package so
        two plugins cannot shadow each other (or the host).
        """
        try:
            installed = loader.read_installed()
        except Exception as e:
            self._note(f"cannot read installed plugins: {e}")
            return
        for plugin_id, entry in sorted(installed.items()):
            if not entry.enabled:
                logger.debug("Plugin %s is disabled, skipping", plugin_id)
                continue
            try:
                cls = self._guarded(
                    plugin_id, partial(loader.import_plugin_class, entry),
                    IMPORT_TIMEOUT_S,
                )
                if cls is TIMED_OUT:
                    continue
                plugin = self._guarded(plugin_id, cls, IMPORT_TIMEOUT_S)
                if plugin is TIMED_OUT:
                    continue
            except Exception as e:
                self._note(str(e))
                continue
            self._register(plugin, _all_permissions=False, manifest=entry.manifest)

    def _register(
        self,
        plugin: BasePlugin,
        *,
        _all_permissions: bool = False,
        manifest: Any = None,
    ) -> None:
        granted: list[str]
        if _all_permissions:
            granted = sorted({p for names in HOOK_PERMISSIONS.values() for p in names})
        else:
            granted = list(getattr(manifest, "permissions", []) or [])
        raw_name = getattr(plugin, "name", None) or getattr(manifest, "id", type(plugin).__name__)
        name = str(raw_name)
        if name in self._plugins:
            logger.debug("Plugin %s already loaded, skipping", name)
            return
        try:
            if self._guarded(f"{name}: on_load", plugin.on_load) is TIMED_OUT:
                return
            self._plugins[name] = plugin
            self._granted[name] = granted
            self._wire_hooks(plugin, granted, name)
            logger.info(
                "Loaded plugin: %s v%s%s",
                name,
                getattr(plugin, "version", "?"),
                f" (permissions: {', '.join(granted)})" if granted else "",
            )
        except Exception as e:
            self._note(f"{name}: {e}")

    def _wire_hooks(self, plugin: BasePlugin, granted: list[str], plugin_id: str) -> None:
        """Register hook results, refusing hooks whose permission is missing.

        Only hooks the plugin actually overrides are called: asking a plugin
        that declared no permissions about ``get_notification_backends`` it
        never implemented would report a permission problem that does not
        exist.  A missing permission on a real override drops only that hook;
        the plugin still loads so a single over-broad plugin cannot take the
        whole host down.
        """
        for hook_name, target_name in WIRED_HOOKS:
            target: dict[str, Callable[..., Any]] = getattr(self, target_name)
            hook = getattr(plugin, hook_name, None)
            if not callable(hook):
                continue
            if getattr(hook, "__func__", None) is getattr(BasePlugin, hook_name, None):
                continue  # inherited no-op default: nothing to wire
            try:
                check_hook_permissions(hook_name, tuple(granted), plugin_id)
            except PluginPermissionError as problem:
                self._note(f"{plugin_id}: {problem}")
                continue
            try:
                produced = self._guarded(f"{plugin_id}: {hook_name}", hook)
            except Exception as e:
                self._note(f"{plugin_id}: {hook_name} raised {type(e).__name__}: {e}")
                continue
            if produced is TIMED_OUT:
                continue
            if produced is None:
                produced = {}
            if not isinstance(produced, dict):
                self._note(
                    f"{plugin_id}: {hook_name} returned {type(produced).__name__}, "
                    "expected a mapping of name -> callable"
                )
                continue
            for key, value in produced.items():
                if key in target and target[key] is not value:
                    self._note(
                        f"{plugin_id}: hook {hook_name} wants to override {key!r}, "
                        "which is already registered -- keeping the first plugin"
                    )
                    continue
                target[key] = value

    def granted_permissions(self, plugin_id: str) -> list[str]:
        return list(self._granted.get(plugin_id, []))

    def unload_all(self) -> None:
        for name, p in self._plugins.items():
            try:
                p.on_unload()
            except Exception as e:
                logger.warning("Error unloading plugin %s: %s", name, e)
        self._plugins.clear()
        self._granted.clear()
        self._export_formats.clear()
        self._mask_rules.clear()
        self._notification_backends.clear()

    def reload_installed(self) -> int:
        """Re-scan installed packages.  Returns the number of new plugins."""
        before = set(self._plugins)
        self._load_installed_plugins()
        return len(set(self._plugins) - before)

    # ---- Hook accessors ----

    def get_export_formats(self) -> dict[str, Callable[..., Any]]:
        return dict(self._export_formats)

    def get_mask_rules(self) -> dict[str, Callable[..., Any]]:
        return dict(self._mask_rules)

    def get_notification_backends(self) -> dict[str, Callable[..., Any]]:
        return dict(self._notification_backends)


plugin_manager = PluginManager()
