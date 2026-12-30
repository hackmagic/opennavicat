from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from open_navicat.errors import (
    ERR_UPDATE_INSTALL,
    ERR_UPDATE_MANIFEST,
    ERR_UPDATE_SIGNATURE,
    UpdateDownloadError,
    UpdateError,
    UpdateInstallError,
    UpdateSignatureError,
)
from open_navicat.services import update_service as us
from open_navicat.services.update_service import (
    UpdateAsset,
    UpdateInfo,
    UpdateService,
    asset_signature_payload,
    current_target,
    format_bytes,
    is_newer_version,
    is_prerelease,
    parse_manifest,
    parse_version,
    update_interval_elapsed,
    verify_asset_signature,
    verify_update_info,
)


class FakeConfig:
    def __init__(self, values: dict[str, Any] | None = None) -> None:
        self.values = values or {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.values.get(key, default)


def _keypair() -> tuple[bytes, str]:
    key = Ed25519PrivateKey.generate()
    seed = key.private_bytes_raw()
    pub = key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)
    return seed, base64.b64encode(pub).decode("ascii")


def test_manifest_url_requires_https() -> None:
    service = UpdateService(
        current_version="0.11.0",
        manifest_url="http://example.test/latest.json",
        platform_name="Windows",
        machine="AMD64",
        flavor="gui",
    )
    with pytest.raises(UpdateError, match="https"):
        service.fetch_manifest()
    result = service.check()
    assert result.reason == "error"
    assert "https" in (result.error or "")


def _signed_manifest(
    version: str = "9.9.9",
    target: str = "windows-x64-gui",
    url: str = "https://example.test/OpenNavicat.exe",
    content: bytes = b"new-build",
    channel: str = "stable",
    notes: str = "Bug fixes",
) -> tuple[dict[str, Any], bytes, str]:
    seed, public_key = _keypair()
    digest = hashlib.sha256(content).hexdigest()
    asset = UpdateAsset(
        target=target,
        url=url,
        sha256=digest,
        size=len(content),
        signature="",
    )
    payload = asset_signature_payload(version, asset)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey as Key

    signature = base64.b64encode(Key.from_private_bytes(seed).sign(payload)).decode("ascii")
    manifest = {
        "version": version,
        "notes": notes,
        "pub_date": "2026-12-21T00:00:00Z",
        "channel": channel,
        "platforms": {
            target: {
                "url": url,
                "sha256": digest,
                "size": len(content),
                "signature": signature,
            }
        },
    }
    return manifest, content, public_key


def _client(handler):
    return lambda: httpx.Client(transport=httpx.MockTransport(handler))


def _service(
    tmp_path: Path, manifest: dict[str, Any], content: bytes, **kwargs: Any
) -> UpdateService:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith(".json"):
            return httpx.Response(200, json=manifest)
        return httpx.Response(200, content=content)

    defaults = {
        "current_version": "0.11.0",
        "manifest_url": "https://example.test/latest.json",
        "config_dir": tmp_path,
        "client_factory": _client(handler),
        "platform_name": "win32",
        "machine": "AMD64",
        "flavor": "gui",
        "config_obj": FakeConfig(),
    }
    defaults.update(kwargs)
    return UpdateService(**defaults)


# ---- versions --------------------------------------------------------------


def test_version_ordering_and_prerelease() -> None:
    assert parse_version("v1.2.3") == ((1, 2, 3, 0), 0, 0)
    assert parse_version("1.2") == parse_version("1.2.0.0")
    assert parse_version("1.0.0rc1") < parse_version("1.0.0")
    assert parse_version("1.0.0-beta.2") < parse_version("1.0.0-beta.10")
    assert parse_version("2.0.0") > parse_version("1.99.99")
    assert is_newer_version("0.12.0", "0.11.0")
    assert not is_newer_version("0.11.0", "0.11.0")
    assert is_prerelease("1.0.0rc1")
    assert not is_prerelease("1.0.0")
    with pytest.raises(ValueError):
        parse_version("not-a-version")
    with pytest.raises(ValueError):
        parse_version("1.2.3.4.5")


def test_current_target_variants() -> None:
    assert current_target(platform_name="win32", machine="AMD64", flavor="cli") == "windows-x64-cli"
    assert (
        current_target(platform_name="darwin", machine="arm64", flavor="gui") == "macos-arm64-gui"
    )
    assert current_target(platform_name="linux", machine="x86_64", flavor="cli") == "linux-x64-cli"


# ---- manifest / signatures -------------------------------------------------


def test_parse_manifest_normalizes_targets_and_version() -> None:
    info = parse_manifest(
        {
            "version": "v1.2.0",
            "notes": "hello",
            "platforms": {
                "Windows_X86_64": {
                    "url": "https://example.test/a.exe",
                    "sha256": "A" * 64,
                    "size": 3,
                }
            },
        }
    )
    assert info.version == "1.2.0"
    assert "windows-x64" in info.assets
    assert info.assets["windows-x64"].sha256 == "a" * 64


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"version": "", "platforms": {}},
        {"version": "1.0.0", "platforms": {}},
        {"version": "1.0.0", "platforms": {"win": {"url": "http://x", "sha256": "a" * 64}}},
        {"version": "1.0.0", "platforms": {"win": {"url": "https://x", "sha256": "bad"}}},
        {
            "version": "1.0.0",
            "platforms": {"win": {"url": "https://x", "sha256": "a" * 64, "size": -1}},
        },
        {
            "version": "1.0.0",
            "platforms": {"win": {"url": "https://x", "sha256": "a" * 64, "signature": "***"}},
        },
        {
            "version": "1.0.0",
            "channel": "nightly",
            "platforms": {"win": {"url": "https://x", "sha256": "a" * 64}},
        },
    ],
)
def test_parse_manifest_rejects_malformed(payload: Any) -> None:
    with pytest.raises(UpdateError) as excinfo:
        parse_manifest(payload)
    assert excinfo.value.code == ERR_UPDATE_MANIFEST


def test_signature_verification() -> None:
    manifest, _, public_key = _signed_manifest()
    info = parse_manifest(manifest)
    asset = info.assets["windows-x64-gui"]
    assert verify_asset_signature(info.version, asset, public_key)
    assert not verify_asset_signature(info.version, asset, "A" * 43 + "=")
    tampered = UpdateAsset(
        target=asset.target,
        url=asset.url,
        sha256="b" * 64,
        size=asset.size,
        signature=asset.signature,
    )
    assert not verify_asset_signature(info.version, tampered, public_key)
    verify_update_info(info, public_key)
    with pytest.raises(UpdateSignatureError) as excinfo:
        verify_update_info(info, "A" * 43 + "=")
    assert excinfo.value.code == ERR_UPDATE_SIGNATURE


def test_unsigned_asset_is_tolerated_but_not_verified() -> None:
    info = parse_manifest(
        {
            "version": "1.0.0",
            "platforms": {"win": {"url": "https://x/a", "sha256": "a" * 64}},
        }
    )
    verify_update_info(info, "A" * 43 + "=")
    assert not verify_asset_signature("1.0.0", next(iter(info.assets.values())), "A" * 43 + "=")


# ---- check -----------------------------------------------------------------


def test_check_available_and_records_state(tmp_path: Path) -> None:
    manifest, content, public_key = _signed_manifest(version="0.12.0")
    service = _service(tmp_path, manifest, content, public_key=public_key)
    result = service.check()
    assert result.reason == "available"
    assert result.available and result.latest_version == "0.12.0"
    assert result.info is not None and result.info.notes == "Bug fixes"
    state = service.state()
    assert state["last_check"]
    assert state["latest_version"] == "0.12.0"
    assert result.to_dict()["reason"] == "available"


def test_check_up_to_date_prerelease_ignored_and_fallback(tmp_path: Path) -> None:
    manifest, content, public_key = _signed_manifest(version="0.11.0")
    assert (
        _service(tmp_path, manifest, content, public_key=public_key).check().reason == "up_to_date"
    )

    beta, content, public_key = _signed_manifest(version="0.13.0-beta.1", channel="beta")
    service = _service(tmp_path / "beta", beta, content, public_key=public_key)
    result = service.check()
    assert result.reason == "prerelease"
    assert service.check(allow_prerelease=True).reason == "available"

    newer, content, public_key = _signed_manifest(version="0.12.0")
    cfg = FakeConfig({"update.ignored_version": "0.12.0"})
    service = _service(tmp_path / "ignored", newer, content, public_key=public_key, config_obj=cfg)
    assert service.check().reason == "ignored"
    assert service.check().ignored is True
    assert service.check(respect_ignored=False).reason == "available"

    generic = {
        "version": "0.12.0",
        "platforms": {
            "windows-x64": {
                "url": "https://example.test/app.exe",
                "sha256": hashlib.sha256(content).hexdigest(),
                "size": len(content),
            }
        },
    }
    service = _service(tmp_path / "generic", generic, content, public_key=public_key)
    result = service.check()
    assert result.reason == "available"
    assert service.resolve_asset(result.info).target == "windows-x64"


def test_check_unsupported_and_network_error(tmp_path: Path) -> None:
    manifest, content, public_key = _signed_manifest(target="linux-x64-cli")
    service = _service(tmp_path, manifest, content, public_key=public_key)
    result = service.check()
    assert result.reason == "unsupported"
    assert "windows-x64-gui" in result.error

    def failing(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    service = _service(tmp_path / "err", manifest, content, client_factory=_client(failing))
    result = service.check()
    assert result.reason == "error"
    assert result.ok is False
    assert "could not fetch update manifest" in result.error


def test_manifest_url_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    cfg = FakeConfig({"update.manifest_url": "https://configured.test/latest.json"})
    service = UpdateService(
        config_dir=tmp_path, config_obj=cfg, platform_name="win32", machine="AMD64", flavor="gui"
    )
    assert service.manifest_url == "https://configured.test/latest.json"
    monkeypatch.setenv("OPENNAVICAT_UPDATE_URL", "https://env.test/latest.json")
    service = UpdateService(
        config_dir=tmp_path,
        config_obj=FakeConfig(),
        platform_name="win32",
        machine="AMD64",
        flavor="gui",
    )
    assert service.manifest_url == "https://env.test/latest.json"
    service = UpdateService(
        config_dir=tmp_path,
        manifest_url="https://explicit.test/latest.json",
        config_obj=cfg,
        platform_name="win32",
        machine="AMD64",
        flavor="gui",
    )
    assert service.manifest_url == "https://explicit.test/latest.json"


def test_manifest_url_defaults_by_version_channel(tmp_path: Path) -> None:
    stable = UpdateService(
        config_dir=tmp_path,
        config_obj=FakeConfig(),
        current_version="0.14.0",
        platform_name="win32",
        machine="AMD64",
        flavor="gui",
    )
    assert stable.manifest_url == us.DEFAULT_MANIFEST_URL
    nightly = UpdateService(
        config_dir=tmp_path,
        config_obj=FakeConfig(),
        current_version="0.14.1-dev.2026123000",
        platform_name="win32",
        machine="AMD64",
        flavor="gui",
    )
    assert nightly.manifest_url == us.NIGHTLY_MANIFEST_URL


# ---- download --------------------------------------------------------------


def test_download_verifies_and_caches(tmp_path: Path) -> None:
    manifest, content, public_key = _signed_manifest(version="0.12.0")
    requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(str(request.url))
        if request.url.path.endswith(".json"):
            return httpx.Response(200, json=manifest)
        return httpx.Response(200, content=content)

    service = _service(
        tmp_path, manifest, content, public_key=public_key, client_factory=_client(handler)
    )
    info = service.check().info
    progress: list[tuple[int, int]] = []
    path = service.download(info, progress=lambda done, total: progress.append((done, total)))
    assert path.read_bytes() == content
    assert progress and progress[-1] == (len(content), len(content))
    state = service.state()
    assert state["downloaded_version"] == "0.12.0"
    assert state["downloaded_path"] == str(path)
    before = len(requests)
    assert service.download(info) == path
    assert len(requests) == before  # cache hit: no extra HTTP request


def test_download_rejects_hash_size_and_cancel(tmp_path: Path) -> None:
    manifest, content, public_key = _signed_manifest(version="0.12.0")
    service = _service(tmp_path, manifest, content, public_key=public_key)
    info = service.check().info

    # Same length, different bytes: size check passes and SHA-256 catches it.
    bad_service = _service(tmp_path / "bad", manifest, b"otherdata", public_key=public_key)
    with pytest.raises(UpdateDownloadError) as excinfo:
        bad_service.download(bad_service.check().info)
    assert "SHA-256" in str(excinfo.value)
    assert not list(bad_service.downloads_dir.glob("*.part"))

    big = dict(manifest)
    big_asset = dict(manifest["platforms"]["windows-x64-gui"])
    big_asset["size"] = len(content) + 1
    big_asset.pop("signature", None)
    big["platforms"] = {"windows-x64-gui": big_asset}
    size_service = _service(tmp_path / "size", big, content)
    with pytest.raises(UpdateDownloadError):
        size_service.download(size_service.check().info)

    with pytest.raises(UpdateDownloadError):
        service.download(info, cancel=lambda: True)


def test_download_rejects_tampered_signature_before_request(tmp_path: Path) -> None:
    manifest, content, public_key = _signed_manifest(version="0.12.0")
    manifest["platforms"]["windows-x64-gui"]["sha256"] = "0" * 64
    service = _service(tmp_path, manifest, content, public_key=public_key)
    with pytest.raises(UpdateSignatureError):
        service.fetch_manifest()


# ---- install ---------------------------------------------------------------


def test_install_source_returns_instructions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, content, public_key = _signed_manifest(version="0.12.0")
    service = _service(tmp_path, manifest, content, public_key=public_key)
    info = service.check().info
    path = service.download(info)
    monkeypatch.setattr(us, "is_frozen", lambda: False)
    result = service.install_downloaded(info, path)
    assert result.applied is False
    assert "pip install --upgrade open-navicat==0.12.0" in result.message

    path.write_bytes(b"tampered")
    with pytest.raises(UpdateDownloadError):
        service.install_downloaded(info, path)
    missing = tmp_path / "missing"
    with pytest.raises(UpdateInstallError) as excinfo:
        service.install_downloaded(info, missing)
    assert excinfo.value.code == ERR_UPDATE_INSTALL


def test_install_posix_replaces_and_restarts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manifest, content, public_key = _signed_manifest(version="0.12.0")
    service = _service(tmp_path / "cfg", manifest, content, public_key=public_key)
    info = service.check().info
    asset_path = service.download(info)
    exe = tmp_path / "bin" / "opennavicat"
    exe.parent.mkdir()
    exe.write_bytes(b"old")
    monkeypatch.setattr(us, "is_frozen", lambda: True)
    monkeypatch.setattr(us, "_is_windows", lambda: False)
    monkeypatch.setattr(us.sys, "executable", str(exe))
    spawned: list[list[str]] = []

    def fake_popen(args, **kwargs):
        spawned.append(list(args))
        return SimpleNamespace(pid=1234)

    monkeypatch.setattr(us.subprocess, "Popen", fake_popen)
    result = service.install_downloaded(info, asset_path, restart=True)
    assert result.applied and result.restart_required and result.restarted
    assert exe.read_bytes() == content
    assert exe.with_name(exe.name + ".bak").read_bytes() == b"old"
    assert spawned and spawned[0][0] == str(exe)
    assert not (exe.parent / f".opennavicat-update-{os.getpid()}").exists()


def test_install_windows_stages_helper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    manifest, content, public_key = _signed_manifest(version="0.12.0")
    service = _service(tmp_path / "cfg", manifest, content, public_key=public_key)
    info = service.check().info
    asset_path = service.download(info)
    exe = tmp_path / "bin" / "OpenNavicat.exe"
    exe.parent.mkdir()
    exe.write_bytes(b"old")
    monkeypatch.setattr(us, "is_frozen", lambda: True)
    monkeypatch.setattr(us, "_is_windows", lambda: True)
    monkeypatch.setattr(us.sys, "executable", str(exe))
    captured: list[list[str]] = []

    def fake_popen(args, **kwargs):
        captured.append(list(args))
        return SimpleNamespace(pid=4321)

    monkeypatch.setattr(us.subprocess, "Popen", fake_popen)
    result = service.install_downloaded(info, asset_path, restart=True)
    assert result.applied and result.helper_pid == 4321
    assert result.restarted is True
    assert captured and captured[0][0] == "powershell.exe"
    args = captured[0]
    assert "-ParentProcessId" in args and str(os.getpid()) in args
    assert "-Relaunch" in args and "true" in args
    staging = exe.parent / f".opennavicat-update-{os.getpid()}"
    assert (staging / "apply_update.ps1").is_file()
    assert (staging / "OpenNavicat.exe").read_bytes() == content
    state = service.state()
    assert state["pending_install"]["version"] == "0.12.0"


# ---- utilities -------------------------------------------------------------


def test_format_bytes_and_interval() -> None:
    assert format_bytes(0) == "0 B"
    assert format_bytes(1536) == "1.5 KB"
    assert format_bytes(2 * 1024 * 1024) == "2.0 MB"
    assert update_interval_elapsed("", 24)
    assert update_interval_elapsed(
        (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat(), 24
    )
    assert not update_interval_elapsed(datetime.now(timezone.utc).isoformat(), 24)
    assert update_interval_elapsed("not-a-date", 24)
