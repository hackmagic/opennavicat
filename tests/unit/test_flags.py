"""Feature-flag parsing (``open_navicat.flags``).

One rule for every switch: unset means the documented default, a recognised
truthy/falsy word means what it says, and anything else is a typo that must not
silently change behaviour.
"""

from __future__ import annotations

import logging

import pytest

from open_navicat import flags


class TestEnvFlag:
    @pytest.mark.parametrize("raw", ["1", "true", "TRUE", " yes ", "on", "On"])
    def test_truthy_spellings(self, monkeypatch, raw: str) -> None:
        monkeypatch.setenv("OPENNAVICAT_TEST_FLAG", raw)
        assert flags.env_flag("OPENNAVICAT_TEST_FLAG") is True

    @pytest.mark.parametrize("raw", ["0", "false", "NO", " off ", ""])
    def test_falsy_spellings(self, monkeypatch, raw: str) -> None:
        monkeypatch.setenv("OPENNAVICAT_TEST_FLAG", raw)
        assert flags.env_flag("OPENNAVICAT_TEST_FLAG", default=True) is False

    def test_unset_returns_the_default(self, monkeypatch) -> None:
        monkeypatch.delenv("OPENNAVICAT_TEST_FLAG", raising=False)
        assert flags.env_flag("OPENNAVICAT_TEST_FLAG") is False
        assert flags.env_flag("OPENNAVICAT_TEST_FLAG", default=True) is True

    def test_an_unrecognised_value_keeps_the_default_and_warns(
        self, monkeypatch, caplog
    ) -> None:
        monkeypatch.setenv("OPENNAVICAT_TEST_FLAG", "maybe")
        with caplog.at_level(logging.WARNING, logger="open_navicat.flags"):
            assert flags.env_flag("OPENNAVICAT_TEST_FLAG", default=True) is True
        assert any("maybe" in record.message for record in caplog.records)


class TestNamedFlags:
    def test_ai_debug_is_off_by_default(self, monkeypatch) -> None:
        monkeypatch.delenv(flags.AI_DEBUG, raising=False)
        assert flags.ai_debug_enabled() is False

    def test_ai_debug_follows_its_variable(self, monkeypatch) -> None:
        monkeypatch.setenv(flags.AI_DEBUG, "1")
        assert flags.ai_debug_enabled() is True

    def test_lazy_cli_is_on_by_default(self, monkeypatch) -> None:
        monkeypatch.delenv(flags.LAZY_CLI, raising=False)
        assert flags.lazy_cli_enabled() is True

    def test_lazy_cli_can_be_switched_off(self, monkeypatch) -> None:
        monkeypatch.setenv(flags.LAZY_CLI, "0")
        assert flags.lazy_cli_enabled() is False

    def test_the_ai_service_reads_the_same_variable(self, monkeypatch) -> None:
        """The service must not grow a second parser for the same switch."""
        import importlib

        service_module = importlib.import_module("open_navicat.services.ai_service")

        monkeypatch.setenv(flags.AI_DEBUG, "1")
        assert service_module._debug_enabled() is True
        monkeypatch.setenv(flags.AI_DEBUG, "0")
        assert service_module._debug_enabled() is False
        assert service_module._DEBUG_ENV == flags.AI_DEBUG
