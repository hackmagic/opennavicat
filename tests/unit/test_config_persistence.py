"""Reliability tests for the global JSON settings file.

The settings file is the one piece of state a user can edit by hand, so a bad
edit or a crash mid-write must never leave the application unable to start:
writes are atomic, corrupt files are preserved and replaced with defaults, and
invalid known values are clamped or reset with a report in
``validation_issues``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from open_navicat import config as config_mod
from open_navicat.config import AppConfig, validate_config
from open_navicat.errors import ConfigError


@pytest.fixture()
def isolated_config(tmp_path, monkeypatch):
    """Point the config module at a temp directory for each test."""
    cfg_dir = tmp_path / "cfg"
    data_dir = cfg_dir / "data"
    monkeypatch.setattr(config_mod, "CONFIG_DIR", cfg_dir)
    monkeypatch.setattr(config_mod, "DATA_DIR", data_dir)
    monkeypatch.setattr(config_mod, "CONFIG_FILE", cfg_dir / "settings.json")
    return cfg_dir / "settings.json"


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class TestFreshAndRoundtrip:
    def test_first_run_writes_defaults(self, isolated_config) -> None:
        cfg = AppConfig()
        assert isolated_config.exists()
        saved = _read(isolated_config)
        assert saved["language"] == "en_US"
        assert saved["theme"] == "pro-dark"
        assert saved["ai"]["model"] == "gpt-4o-mini"
        assert saved["window"]["width"] == 1280
        assert cfg.validation_issues == []
        assert cfg.get("missing.path", "fallback") == "fallback"
        assert isolated_config.parent.joinpath("data").is_dir()

    def test_set_persists_and_reloads(self, isolated_config) -> None:
        cfg = AppConfig()
        cfg.set("editor.font_size", 16)
        cfg.set("ai.model", "qwen2.5")
        cfg.language = "zh_CN"
        reloaded = AppConfig()
        assert reloaded.get("editor.font_size") == 16
        assert reloaded.get("ai.model") == "qwen2.5"
        assert reloaded.language == "zh_CN"
        assert reloaded.validation_issues == []

    def test_missing_new_defaults_are_filled_in_and_saved(self, isolated_config) -> None:
        isolated_config.parent.mkdir(parents=True)
        isolated_config.write_text(json.dumps({"language": "zh_CN"}), encoding="utf-8")
        cfg = AppConfig()
        assert cfg.language == "zh_CN"
        assert cfg.get("editor.font_size") == 13
        assert _read(isolated_config)["editor"]["tab_size"] == 4
        assert cfg.validation_issues == []

    def test_unknown_keys_are_preserved(self, isolated_config) -> None:
        isolated_config.parent.mkdir(parents=True)
        isolated_config.write_text(
            json.dumps({"future_feature": {"enabled": True}, "language": "en_US"}),
            encoding="utf-8",
        )
        cfg = AppConfig()
        assert cfg.get("future_feature.enabled") is True
        assert _read(isolated_config)["future_feature"] == {"enabled": True}


class TestCorruptionRecovery:
    def test_invalid_json_is_backed_up_and_reset(self, isolated_config) -> None:
        isolated_config.parent.mkdir(parents=True)
        isolated_config.write_text("{not json!!", encoding="utf-8")
        cfg = AppConfig()
        backup = isolated_config.with_name("settings.json.corrupt")
        assert backup.read_text(encoding="utf-8") == "{not json!!"
        assert cfg.get("language") == "en_US"
        assert cfg.validation_issues and "corrupt" in cfg.validation_issues[0]
        # The live file is rewritten as valid JSON.
        assert _read(isolated_config)["editor"]["font_size"] == 13

    def test_second_corruption_does_not_overwrite_the_first_backup(
        self, isolated_config
    ) -> None:
        isolated_config.parent.mkdir(parents=True)
        isolated_config.write_text("[1, 2, 3]", encoding="utf-8")
        AppConfig()
        isolated_config.write_text("{bad", encoding="utf-8")
        AppConfig()
        first = isolated_config.with_name("settings.json.corrupt")
        second = isolated_config.with_name("settings.json.corrupt-1")
        assert first.read_text(encoding="utf-8") == "[1, 2, 3]"
        assert second.read_text(encoding="utf-8") == "{bad"

    def test_non_object_root_is_treated_as_corrupt(self, isolated_config) -> None:
        isolated_config.parent.mkdir(parents=True)
        isolated_config.write_text('"just a string"', encoding="utf-8")
        cfg = AppConfig()
        assert cfg.get("theme") == "pro-dark"
        assert isolated_config.with_name("settings.json.corrupt").exists()

    def test_empty_file_resets_without_blank_backup(self, isolated_config) -> None:
        isolated_config.parent.mkdir(parents=True)
        isolated_config.write_text("", encoding="utf-8")
        cfg = AppConfig()
        assert cfg.get("theme") == "pro-dark"
        assert not isolated_config.with_name("settings.json.corrupt").exists()
        assert _read(isolated_config)["language"] == "en_US"


class TestValidation:
    def test_out_of_range_int_is_clamped(self) -> None:
        normalized, problems = validate_config({"editor": {"font_size": 200}})
        assert normalized["editor"]["font_size"] == 72
        assert any("out of range" in p for p in problems)

    def test_wrong_leaf_types_reset_to_defaults(self) -> None:
        normalized, problems = validate_config(
            {
                "editor": {"font_size": "big", "auto_complete": "yes", "font_family": 5},
                "window": {"width": True},
                "recent_connections": "nope",
                "ai": "not-an-object",
            }
        )
        assert normalized["editor"]["font_size"] == 13
        assert normalized["editor"]["auto_complete"] is True
        assert normalized["editor"]["font_family"] == "Consolas"
        assert normalized["window"]["width"] == 1280
        assert normalized["recent_connections"] == []
        assert isinstance(normalized["ai"], dict)
        assert len(problems) >= 6

    def test_non_string_empty_identity_fields_reset(self) -> None:
        normalized, problems = validate_config(
            {"language": "  ", "theme": 1, "ai": {"provider": ""}}
        )
        assert normalized["language"] == "en_US"
        assert normalized["theme"] == "pro-dark"
        assert normalized["ai"]["provider"] == "openai"
        assert len(problems) == 3

    def test_pool_max_below_min_is_raised(self) -> None:
        normalized, problems = validate_config({"pool": {"min_size": 5, "max_size": 2}})
        assert normalized["pool"] == {"min_size": 5, "max_size": 5}
        assert any("pool.max_size" in p for p in problems)

    def test_non_object_root_returns_defaults_and_problem(self) -> None:
        normalized, problems = validate_config([1, 2])
        assert normalized["language"] == "en_US"
        assert problems == ["config root is not a JSON object; using defaults"]

    def test_load_clamps_and_rewrites_invalid_values(self, isolated_config) -> None:
        isolated_config.parent.mkdir(parents=True)
        isolated_config.write_text(
            json.dumps({"editor": {"font_size": 999}, "pool": {"min_size": 0}}),
            encoding="utf-8",
        )
        cfg = AppConfig()
        assert cfg.get("editor.font_size") == 72
        assert cfg.get("pool.min_size") == 1
        assert cfg.validation_issues
        # The normalized values are written back so the warning does not repeat.
        assert _read(isolated_config)["editor"]["font_size"] == 72


class TestSetRejectsInvalidValues:
    def test_invalid_value_raises_without_touching_disk(self, isolated_config) -> None:
        cfg = AppConfig()
        before = isolated_config.read_text(encoding="utf-8")
        with pytest.raises(ConfigError):
            cfg.set("editor.font_size", 0)
        with pytest.raises(ConfigError):
            cfg.set("editor.auto_complete", "yes")
        with pytest.raises(ConfigError):
            cfg.set("language", "")
        with pytest.raises(ConfigError):
            cfg.set("pool.max_size", -3)
        assert isolated_config.read_text(encoding="utf-8") == before
        assert cfg.get("editor.font_size") == 13

    def test_out_of_range_valid_type_is_rejected_not_clamped(self, isolated_config) -> None:
        cfg = AppConfig()
        with pytest.raises(ConfigError, match="font_size"):
            cfg.set("editor.font_size", 500)
        assert cfg.get("editor.font_size") == 13

    def test_related_pool_change_keeps_invariant(self, isolated_config) -> None:
        cfg = AppConfig()
        cfg.set("pool.min_size", 5)
        with pytest.raises(ConfigError, match="max_size"):
            cfg.set("pool.max_size", 2)
        assert cfg.get("pool") == {"min_size": 5, "max_size": 10}


class TestAtomicWrite:
    def test_failed_replace_keeps_previous_file_and_cleans_temp(
        self, isolated_config, monkeypatch
    ) -> None:
        cfg = AppConfig()
        cfg.set("editor.font_size", 14)
        before = isolated_config.read_text(encoding="utf-8")

        def boom(src: str, dst: str) -> None:
            raise OSError("disk full")

        monkeypatch.setattr(config_mod.os, "replace", boom)
        with pytest.raises(OSError):
            cfg.set("editor.font_size", 20)
        assert isolated_config.read_text(encoding="utf-8") == before
        leftovers = list(isolated_config.parent.glob(".settings.*.tmp"))
        assert leftovers == []

    def test_save_writes_through_temp_file_and_fsync(self, isolated_config, monkeypatch) -> None:
        seen: list[str] = []
        real_fsync = config_mod.os.fsync

        def spy_fsync(fd: int) -> None:
            seen.append("fsync")
            real_fsync(fd)

        real_replace = config_mod.os.replace

        def spy_replace(src: str, dst: str) -> None:
            seen.append("replace")
            assert Path(src).parent == isolated_config.parent
            assert Path(src) != isolated_config
            real_replace(src, dst)

        monkeypatch.setattr(config_mod.os, "fsync", spy_fsync)
        monkeypatch.setattr(config_mod.os, "replace", spy_replace)
        AppConfig()
        assert seen == ["fsync", "replace"]
        # No temp files survive a successful save.
        assert list(isolated_config.parent.glob(".settings.*.tmp")) == []
