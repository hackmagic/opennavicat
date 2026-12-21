from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner

from open_navicat.cli import update_cmd
from open_navicat.cli.update_cmd import update_app
from open_navicat.services.update_service import (
    InstallResult,
    UpdateAsset,
    UpdateCheck,
    UpdateInfo,
)

runner = CliRunner()


def _info(version: str = "0.12.0") -> UpdateInfo:
    return UpdateInfo(
        version=version,
        notes="Release notes here",
        pub_date="2026-12-21T00:00:00Z",
        channel="stable",
        assets={
            "windows-x64-gui": UpdateAsset(
                target="windows-x64-gui",
                url="https://example.test/OpenNavicat.exe",
                sha256="a" * 64,
                size=10,
                signature="sig",
            )
        },
    )


def _available(version: str = "0.12.0") -> UpdateCheck:
    return UpdateCheck(
        current_version="0.11.0",
        latest_version=version,
        available=True,
        reason="available",
        info=_info(version),
    )


class FakeService:
    def __init__(
        self,
        result: UpdateCheck | None = None,
        *,
        install_result: InstallResult | None = None,
        tmp_path: Path | None = None,
    ) -> None:
        self.result = result or _available()
        self.install_result = install_result or InstallResult(
            applied=True, restart_required=True, restarted=True, message="installed"
        )
        self.target = "windows-x64-gui"
        self.manifest_url = "https://example.test/latest.json"
        self.update_dir = tmp_path or Path("updates")
        self.calls: list[dict[str, Any]] = []
        self.downloaded: list[UpdateInfo] = []
        self.installed: list[tuple[UpdateInfo, Path, bool]] = []
        self.download_path = (tmp_path or Path(".")) / "OpenNavicat.exe"

    def check(self, **kwargs: Any) -> UpdateCheck:
        self.calls.append(kwargs)
        return self.result

    def resolve_asset(self, info: UpdateInfo) -> UpdateAsset | None:
        return info.asset_for(self.target)

    def download(self, info: UpdateInfo, **kwargs: Any) -> Path:
        self.downloaded.append(info)
        return self.download_path

    def install_downloaded(
        self, info: UpdateInfo, path: Path, *, restart: bool = False
    ) -> InstallResult:
        self.installed.append((info, path, restart))
        return self.install_result

    def state(self) -> dict[str, Any]:
        return {
            "last_check": "2026-12-21T00:00:00+00:00",
            "latest_version": "0.12.0",
            "downloaded_version": "0.12.0",
            "downloaded_path": str(self.download_path),
        }


def test_check_json_available(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    service = FakeService(tmp_path=tmp_path)
    monkeypatch.setattr(update_cmd, "_service", lambda: service)
    result = runner.invoke(update_app, ["check", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["available"] is True
    assert payload["latest_version"] == "0.12.0"
    assert payload["target"] == "windows-x64-gui"
    assert payload["asset"]["signed"] is True
    assert service.calls == [{"allow_prerelease": False, "respect_ignored": True}]


@pytest.mark.parametrize(
    ("result", "expected"),
    [
        (UpdateCheck("0.11.0", "0.11.0", reason="up_to_date"), "up to date"),
        (UpdateCheck("0.11.0", "0.12.0", ignored=True, reason="ignored"), "ignored"),
        (UpdateCheck("0.11.0", "0.12.0", reason="prerelease"), "prerelease"),
        (UpdateCheck("0.11.0", reason="error", error="boom"), "boom"),
    ],
)
def test_check_text_reasons(
    monkeypatch: pytest.MonkeyPatch, result: UpdateCheck, expected: str
) -> None:
    monkeypatch.setattr(update_cmd, "_service", lambda: FakeService(result))
    invoked = runner.invoke(update_app, ["check"])
    assert expected in invoked.output
    assert invoked.exit_code == (1 if result.reason == "error" else 0)


def test_download_and_install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    service = FakeService(tmp_path=tmp_path)
    monkeypatch.setattr(update_cmd, "_service", lambda: service)
    result = runner.invoke(update_app, ["download", "--output", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert "Downloaded and verified" in result.output
    assert len(service.downloaded) == 1

    result = runner.invoke(update_app, ["install", "--yes", "--restart"])
    assert result.exit_code == 0, result.output
    assert service.installed and service.installed[0][2] is True
    assert "installed" in result.output


def test_install_up_to_date_and_failure(monkeypatch: pytest.MonkeyPatch) -> None:
    up_to_date = UpdateCheck("0.11.0", "0.11.0", reason="up_to_date")
    monkeypatch.setattr(update_cmd, "_service", lambda: FakeService(up_to_date))
    result = runner.invoke(update_app, ["install", "--yes"])
    assert result.exit_code == 0
    assert "up to date" in result.output

    failing = FakeService(_available())
    failing.download = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("disk full"))
    monkeypatch.setattr(update_cmd, "_service", lambda: failing)
    result = runner.invoke(update_app, ["install", "--yes"])
    assert result.exit_code == 1
    assert "disk full" in result.output


def test_status_json(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    service = FakeService(tmp_path=tmp_path)
    monkeypatch.setattr(update_cmd, "_service", lambda: service)
    monkeypatch.setattr(
        update_cmd.config,
        "get",
        lambda key, default=None: {
            "general.auto_update": True,
            "general.auto_download": False,
            "update.ignored_version": "",
        }.get(key, default),
    )
    result = runner.invoke(update_app, ["status", "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.stdout)
    assert payload["target"] == "windows-x64-gui"
    assert payload["latest_version"] == "0.12.0"
    assert payload["auto_check"] is True


def test_ignore_and_config(monkeypatch: pytest.MonkeyPatch) -> None:
    store: dict[str, Any] = {}
    monkeypatch.setattr(update_cmd.config, "get", lambda key, default=None: store.get(key, default))

    def fake_set(key: str, value: Any) -> None:
        store[key] = value

    monkeypatch.setattr(update_cmd.config, "set", fake_set)
    monkeypatch.setattr(update_cmd, "_service", lambda: FakeService())
    result = runner.invoke(update_app, ["ignore"])
    assert result.exit_code == 0, result.output
    assert store["update.ignored_version"] == "0.12.0"
    result = runner.invoke(update_app, ["ignore", "--clear"])
    assert result.exit_code == 0
    assert store["update.ignored_version"] == ""
    result = runner.invoke(
        update_app,
        [
            "config",
            "--auto-check",
            "--auto-download",
            "--manifest-url",
            "https://u.test/latest.json",
        ],
    )
    assert result.exit_code == 0, result.output
    assert store["general.auto_update"] is True
    assert store["general.auto_download"] is True
    assert store["update.manifest_url"] == "https://u.test/latest.json"
