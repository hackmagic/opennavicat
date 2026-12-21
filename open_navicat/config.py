"""Global configuration management for OpenNavicat.

The settings file is small JSON, but two properties matter for reliability:

* writes are atomic (temp file in the same directory, fsync, ``os.replace``)
  so a crash or a full disk never truncates the user's settings;
* reads are resilient — a corrupt file is preserved next to the original and
  replaced with defaults, and known keys are validated against the defaults so
  a hand-edited typo cannot silently disable the application.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

from open_navicat.errors import ConfigError

_log = logging.getLogger(__name__)


def _get_config_dir() -> Path:
    """Return the platform-specific config directory."""
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    return base / "OpenNavicat"


CONFIG_DIR = _get_config_dir()
DATA_DIR = CONFIG_DIR / "data"
CONFIG_FILE = CONFIG_DIR / "settings.json"
CONNECTION_DB = DATA_DIR / "connections.sqlite"


def _defaults() -> dict[str, Any]:
    return {
        "language": "en_US",
        #: Must name a theme the UI actually registers (see
        #: open_navicat.ui.themes.THEME_ALIASES for the legacy spellings
        #: that keep working).
        "theme": "pro-dark",
        "editor": {
            "font_size": 13,
            "font_family": "Consolas",
            "tab_size": 4,
            "auto_complete": True,
        },
        "data_viewer": {
            "page_size": 500,
            "max_text_preview": 1024,
            "null_string": "(NULL)",
        },
        "ai": {
            "provider": "openai",
            "api_key": "",
            "api_base": "https://api.openai.com/v1",
            "model": "gpt-4o-mini",
        },
        "pool": {
            "min_size": 1,
            "max_size": 10,
        },
        "recent_connections": [],
        "window": {
            "x": 100,
            "y": 100,
            "width": 1280,
            "height": 800,
            "maximized": False,
        },
        "general": {
            "auto_update": True,
            "auto_download": False,
        },
        "update": {
            "ignored_version": "",
            "manifest_url": "",
        },
    }


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def _is_int(value: Any) -> bool:
    # bool is an int subclass; a boolean font size is never valid.
    return isinstance(value, int) and not isinstance(value, bool)


def validate_config(data: Any) -> tuple[dict[str, Any], list[str]]:
    """Merge ``data`` over defaults and coerce invalid known fields.

    Returns ``(normalized, problems)``; ``problems`` names every field that
    was replaced or clamped so the caller can surface it instead of silently
    discarding the user's edit.
    """
    problems: list[str] = []
    if not isinstance(data, dict):
        problems.append("config root is not a JSON object; using defaults")
        return _defaults(), problems
    merged = _deep_merge(_defaults(), data)

    defaults = _defaults()
    # Normalize container types first so leaf checks always write into dicts.
    for section in ("editor", "data_viewer", "ai", "pool", "window", "general", "update"):
        if not isinstance(merged.get(section), dict):
            merged[section] = copy.deepcopy(defaults[section])
            problems.append(f"{section}: expected an object; reset to defaults")

    def check(path: str, ok: bool, fallback: Any, message: str) -> None:
        if ok:
            return
        problems.append(f"{path}: {message}")
        _set_path(merged, path, copy.deepcopy(fallback))

    for path in (
        "language",
        "theme",
        "editor.font_family",
        "data_viewer.null_string",
        "ai.provider",
        "ai.api_key",
        "ai.api_base",
        "ai.model",
        "update.ignored_version",
        "update.manifest_url",
    ):
        value = _get_path(merged, path)
        if not isinstance(value, str) or (
            path in ("language", "theme", "ai.provider") and not value.strip()
        ):
            check(path, False, _get_path(defaults, path), "expected a non-empty string")

    for path, low, high in (
        ("editor.font_size", 6, 72),
        ("editor.tab_size", 1, 16),
        ("data_viewer.page_size", 1, 100000),
        ("data_viewer.max_text_preview", 0, 10_000_000),
        ("pool.min_size", 1, 100),
        ("pool.max_size", 1, 1000),
        ("window.x", -100_000, 100_000),
        ("window.y", -100_000, 100_000),
        ("window.width", 200, 100_000),
        ("window.height", 200, 100_000),
    ):
        value = _get_path(merged, path)
        if not _is_int(value):
            check(path, False, _get_path(defaults, path), "expected an integer")
        elif not (low <= value <= high):
            clamped = max(low, min(high, value))
            problems.append(f"{path}: {value} out of range [{low}, {high}]; clamped to {clamped}")
            _set_path(merged, path, clamped)

    for path in (
        "editor.auto_complete",
        "window.maximized",
        "general.auto_update",
        "general.auto_download",
    ):
        if not isinstance(_get_path(merged, path), bool):
            check(path, False, _get_path(defaults, path), "expected a boolean")

    manifest_url = merged["update"].get("manifest_url", "")
    if isinstance(manifest_url, str) and manifest_url.strip():
        if not manifest_url.startswith("https://"):
            check(
                "update.manifest_url",
                False,
                "",
                "expected an https:// URL; reset to the built-in release feed",
            )

    if not isinstance(merged.get("recent_connections"), list):
        check("recent_connections", False, [], "expected a list")

    min_size = merged["pool"].get("min_size")
    max_size = merged["pool"].get("max_size")
    if _is_int(min_size) and _is_int(max_size) and max_size < min_size:
        problems.append(f"pool.max_size: {max_size} < min_size {min_size}; raised to {min_size}")
        merged["pool"]["max_size"] = min_size
    return merged, problems


def _get_path(data: dict[str, Any], path: str) -> Any:
    value: Any = data
    for part in path.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


def _set_path(data: dict[str, Any], path: str, value: Any) -> None:
    parts = path.split(".")
    target = data
    for part in parts[:-1]:
        nxt = target.get(part)
        if not isinstance(nxt, dict):
            nxt = {}
            target[part] = nxt
        target = nxt
    target[parts[-1]] = value


class AppConfig:
    """Application-level configuration, persisted as JSON."""

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._lock = threading.RLock()
        self.validation_issues: list[str] = []
        self._load()

    # ---- persistence ----

    def _corrupt_backup_path(self) -> Path:
        candidate = CONFIG_FILE.with_name(CONFIG_FILE.name + ".corrupt")
        counter = 1
        while candidate.exists():
            candidate = CONFIG_FILE.with_name(f"{CONFIG_FILE.name}.corrupt-{counter}")
            counter += 1
        return candidate

    def _load(self) -> None:
        CONFIG_DIR.mkdir(parents=True, exist_ok=True)
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with self._lock:
            self.validation_issues = []
            if CONFIG_FILE.exists():
                raw = ""
                try:
                    raw = CONFIG_FILE.read_text(encoding="utf-8")
                    loaded = json.loads(raw)
                    if not isinstance(loaded, dict):
                        raise ValueError("config root must be a JSON object")
                except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
                    backup: Path | None = self._corrupt_backup_path()
                    try:
                        if raw and backup is not None:
                            backup.write_text(raw, encoding="utf-8")
                        else:
                            backup = None
                    except OSError:
                        backup = None
                    _log.warning(
                        "settings file %s is unreadable (%s); resetting to defaults%s",
                        CONFIG_FILE,
                        exc,
                        f" (backup: {backup})" if backup else "",
                    )
                    self._data = self._defaults()
                    self.validation_issues = [f"settings file was corrupt and reset: {exc}"]
                    self._save()
                    return

                normalized, problems = validate_config(loaded)
                self._data = normalized
                self.validation_issues = problems
                if problems:
                    _log.warning(
                        "settings file %s had invalid values: %s",
                        CONFIG_FILE,
                        "; ".join(problems),
                    )
                    self._save()
                elif normalized != loaded:
                    # Missing defaults were filled in (new version of the app).
                    self._save()
            else:
                self._data = self._defaults()
                self._save()

    def _save(self) -> None:
        text = json.dumps(self._data, indent=2, ensure_ascii=False) + "\n"
        with self._lock:
            CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                dir=str(CONFIG_FILE.parent), prefix=".settings.", suffix=".tmp"
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(text)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(tmp_name, CONFIG_FILE)
            except BaseException:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise

    @staticmethod
    def _defaults() -> dict[str, Any]:
        return _defaults()

    # ---- accessors ----

    def get(self, key: str, default: Any = None) -> Any:
        with self._lock:
            keys = key.split(".")
            val: Any = self._data
            for k in keys:
                if isinstance(val, dict):
                    val = val.get(k)
                else:
                    return default
            return val if val is not None else default

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            candidate = copy.deepcopy(self._data)
            _set_path(candidate, key, copy.deepcopy(value))
            normalized, problems = validate_config(candidate)
            relevant = [
                p
                for p in problems
                if p.startswith(key + ":")
                or p.startswith(key + ".")
                or key.startswith(p.split(":")[0] + ".")
            ]
            if relevant:
                raise ConfigError(f"invalid value for config key '{key}': {'; '.join(relevant)}")
            self._data = normalized
            self._save()

    @property
    def language(self) -> str:
        return self.get("language", "en_US")

    @language.setter
    def language(self, lang: str) -> None:
        self.set("language", lang)

    @property
    def theme(self) -> str:
        return self.get("theme", "pro-dark")

    @theme.setter
    def theme(self, t: str) -> None:
        self.set("theme", t)


# Module-level singleton
config = AppConfig()
