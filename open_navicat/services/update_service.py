"""Program update check, download and self-replacement.

The update feed is a small JSON document published with each GitHub release::

    {
      "version": "0.12.0",
      "notes": "...",
      "pub_date": "2026-12-21T00:00:00Z",
      "platforms": {
        "windows-x64":   {"url": "...", "sha256": "...", "size": 1, "signature": "..."},
        "windows-x64-cli": {"url": "...", "sha256": "...", "size": 1, "signature": "..."}
      }
    }

The portable executables are plain files, so an update is downloaded into the
local cache, checked against its SHA-256 (and optional Ed25519 signature), and
then swapped in atomically.  Windows cannot replace a running executable, so a
small PowerShell helper waits for this process to exit, swaps the files and
optionally relaunches the new build.  POSIX replaces the executable in place.

Source (``pip``) installations cannot replace their own interpreter entry
points safely; :meth:`UpdateService.install_downloaded` returns instructions
instead of touching site-packages.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from open_navicat import __version__
from open_navicat.config import CONFIG_DIR, config
from open_navicat.errors import (
    ERR_UPDATE_DOWNLOAD,
    ERR_UPDATE_INSTALL,
    ERR_UPDATE_MANIFEST,
    ERR_UPDATE_SIGNATURE,
    UpdateDownloadError,
    UpdateError,
    UpdateInstallError,
    UpdateSignatureError,
)

_log = logging.getLogger(__name__)

#: Public key used to verify signed update assets.  Replace it through the
#: ``OPENNAVICAT_UPDATE_PUBLIC_KEY`` environment variable for a private build.
UPDATE_PUBLIC_KEY = "Gdj5uPbfiYZblKdK0yu+o5L7YOyFE6LnpRu7vNSOS3U="

DEFAULT_MANIFEST_URL = (
    "https://github.com/hackmagic/OpenNavicat/releases/latest/download/latest.json"
)
#: Rolling feed written by the nightly workflow.  Nightly (prerelease) builds
#: follow it by default so they can update to the next nightly build; stable
#: builds keep using ``DEFAULT_MANIFEST_URL``.
NIGHTLY_MANIFEST_URL = (
    "https://github.com/hackmagic/OpenNavicat/releases/download/nightly/latest.json"
)
MANIFEST_URL_ENV = "OPENNAVICAT_UPDATE_URL"
PUBLIC_KEY_ENV = "OPENNAVICAT_UPDATE_PUBLIC_KEY"
SIGNATURE_PREFIX = "opennavicat-update-v1"

#: A stalled transfer is treated as a failure after this many seconds, matching
#: the desktop updater's "no data received" guard.
READ_TIMEOUT_SECONDS = 15.0
CONNECT_TIMEOUT_SECONDS = 10.0
MAX_DOWNLOAD_BYTES = 512 * 1024 * 1024

_ASSET_HASH_RE = re.compile(r"^[0-9a-f]{64}$")
_VERSION_RE = re.compile(
    r"^v?(?P<release>\d+(?:\.\d+)*)(?:[-._]?(?P<stage>a|alpha|b|beta|rc|c|pre|preview|dev|post)"
    r"[.-]?(?P<stage_num>\d*))?(?:\+[0-9A-Za-z.-]+)?$",
    re.IGNORECASE,
)
_STAGE_RANK = {
    "dev": -4,
    "a": -3,
    "alpha": -3,
    "b": -2,
    "beta": -2,
    "c": -1,
    "rc": -1,
    "pre": -1,
    "preview": -1,
    "post": 1,
}


# ---- versions -------------------------------------------------------------


def _normalize_stage(stage: str) -> str:
    return stage.lower()


def parse_version(version: str) -> tuple[tuple[int, int, int, int], int, int]:
    """Return a sortable key for a semantic / PEP 440 version string.

    ``1.2`` and ``1.2.0`` compare equal (the release tuple is padded to four
    components), and prereleases sort before the corresponding final release:
    ``1.0.0rc1 < 1.0.0``.  Invalid strings raise ``ValueError`` so a malformed
    feed cannot silently look "newer".
    """

    text = str(version or "").strip()
    match = _VERSION_RE.match(text)
    if match is None:
        raise ValueError(f"invalid version: {version!r}")
    release_parts = [int(part) for part in match.group("release").split(".")]
    if len(release_parts) > 4:
        raise ValueError(f"version has too many numeric components: {version!r}")
    padded = release_parts + [0, 0, 0, 0]
    release: tuple[int, int, int, int] = (padded[0], padded[1], padded[2], padded[3])
    stage = match.group("stage")
    if stage is None:
        return release, 0, 0
    rank = _STAGE_RANK[_normalize_stage(stage)]
    stage_num = int(match.group("stage_num") or 0)
    return release, rank, stage_num


def is_newer_version(candidate: str, current: str) -> bool:
    """True when ``candidate`` is strictly newer than ``current``."""

    return parse_version(candidate) > parse_version(current)


def is_prerelease(version: str) -> bool:
    """True for alpha/beta/rc/dev builds that a stable channel skips."""

    return parse_version(version)[1] < 0


# ---- data model -----------------------------------------------------------


@dataclass(frozen=True)
class UpdateAsset:
    target: str
    url: str
    sha256: str
    size: int = 0
    signature: str = ""


@dataclass(frozen=True)
class UpdateInfo:
    version: str
    notes: str = ""
    pub_date: str = ""
    channel: str = "stable"
    assets: dict[str, UpdateAsset] = field(default_factory=dict)

    def asset_for(self, target: str) -> UpdateAsset | None:
        canonical = normalize_target_key(target)
        return self.assets.get(canonical)


@dataclass(frozen=True)
class UpdateCheck:
    current_version: str
    latest_version: str = ""
    available: bool = False
    ignored: bool = False
    reason: str = ""
    info: UpdateInfo | None = None
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.reason != "error"

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "current_version": self.current_version,
            "latest_version": self.latest_version,
            "available": self.available,
            "ignored": self.ignored,
            "reason": self.reason,
            "error": self.error,
        }
        if self.info is not None:
            payload["notes"] = self.info.notes
            payload["pub_date"] = self.info.pub_date
        return payload


@dataclass(frozen=True)
class InstallResult:
    applied: bool
    restart_required: bool = False
    restarted: bool = False
    message: str = ""
    helper_pid: int = 0


# ---- platform / target detection -----------------------------------------


def normalize_target_key(key: str) -> str:
    """Normalize common architecture spellings used by release manifests."""

    text = key.strip().lower().replace("_", "-")
    text = text.replace("x86-64", "x64").replace("x86_64", "x64")
    text = text.replace("amd64", "x64").replace("aarch64", "arm64")
    return text


def platform_key(platform_name: str | None = None) -> str:
    name = (platform_name or sys.platform).lower()
    if name.startswith("win"):
        return "windows"
    if name.startswith("darwin") or name == "macos":
        return "macos"
    if name.startswith("linux"):
        return "linux"
    return name


def arch_key(machine: str | None = None) -> str:
    value = (machine or platform.machine()).lower()
    if value in ("x86_64", "amd64", "x64"):
        return "x64"
    if value in ("aarch64", "arm64"):
        return "arm64"
    return value


def detect_flavor() -> str:
    """Return ``cli`` or ``gui`` for the running entry point."""

    override = os.environ.get("OPENNAVICAT_UPDATE_FLAVOR", "").strip().lower()
    if override in ("cli", "gui"):
        return override
    name = Path(
        sys.executable if getattr(sys, "frozen", False) else (sys.argv[0] or "")
    ).stem.lower()
    return "cli" if "cli" in name else "gui"


def current_target(
    *,
    platform_name: str | None = None,
    machine: str | None = None,
    flavor: str | None = None,
) -> str:
    """Build the manifest key for this platform, e.g. ``windows-x64-cli``."""

    chosen = (flavor or detect_flavor()).lower()
    return f"{platform_key(platform_name)}-{arch_key(machine)}-{chosen}"


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def _is_windows() -> bool:
    return os.name == "nt"


# ---- manifest parsing / signatures ---------------------------------------


def asset_signature_payload(version: str, asset: UpdateAsset) -> bytes:
    """Canonical bytes signed by the release key for one asset."""

    return (
        f"{SIGNATURE_PREFIX}\n{version}\n{asset.target}\n"
        f"{asset.sha256}\n{asset.size}\n{asset.url}\n"
    ).encode("utf-8")


def resolve_public_key(public_key: str | None = None) -> str:
    return (
        public_key
        if public_key is not None
        else os.environ.get(PUBLIC_KEY_ENV, "").strip() or UPDATE_PUBLIC_KEY
    )


def verify_asset_signature(
    version: str,
    asset: UpdateAsset,
    public_key: str | None = None,
) -> bool:
    """Verify an asset's Ed25519 signature over its canonical payload."""

    if not asset.signature:
        return False
    key_text = resolve_public_key(public_key)
    if not key_text:
        return False
    try:
        raw_key = base64.b64decode(key_text, validate=True)
        raw_sig = base64.b64decode(asset.signature, validate=True)
        Ed25519PublicKey.from_public_bytes(raw_key).verify(
            raw_sig, asset_signature_payload(version, asset)
        )
    except (InvalidSignature, ValueError):
        return False
    return True


def verify_update_info(info: UpdateInfo, public_key: str | None = None) -> None:
    """Raise :class:`UpdateSignatureError` when a supplied signature is bad.

    ''Missing'' signatures are tolerated here because the manifest itself is
    fetched over HTTPS and every artifact is still SHA-256 checked; a release
    that supplies a signature must supply a valid one.
    """

    for asset in info.assets.values():
        if asset.signature and not verify_asset_signature(info.version, asset, public_key):
            raise UpdateSignatureError(
                f"update asset {asset.target} failed Ed25519 signature verification"
            )


def parse_manifest(data: Any) -> UpdateInfo:
    """Validate and normalize a ``latest.json`` payload."""

    if not isinstance(data, dict):
        raise UpdateError("update manifest root is not a JSON object", code=ERR_UPDATE_MANIFEST)
    version = data.get("version")
    if not isinstance(version, str) or not version.strip():
        raise UpdateError("update manifest has no version", code=ERR_UPDATE_MANIFEST)
    try:
        parse_version(version)
    except ValueError as exc:
        raise UpdateError(str(exc), code=ERR_UPDATE_MANIFEST, from_exc=exc) from exc

    platforms_raw = data.get("platforms")
    if not isinstance(platforms_raw, dict) or not platforms_raw:
        raise UpdateError("update manifest has no platforms mapping", code=ERR_UPDATE_MANIFEST)
    assets: dict[str, UpdateAsset] = {}
    for raw_target, raw_asset in platforms_raw.items():
        target = normalize_target_key(str(raw_target))
        if not isinstance(raw_asset, dict):
            raise UpdateError(
                f"update asset for {raw_target!r} is not an object", code=ERR_UPDATE_MANIFEST
            )
        url = raw_asset.get("url")
        if not isinstance(url, str) or not url.startswith("https://"):
            raise UpdateError(
                f"update asset for {raw_target!r} needs an https:// URL",
                code=ERR_UPDATE_MANIFEST,
            )
        sha256 = str(raw_asset.get("sha256", "")).lower()
        if not _ASSET_HASH_RE.match(sha256):
            raise UpdateError(
                f"update asset for {raw_target!r} has no valid sha256",
                code=ERR_UPDATE_MANIFEST,
            )
        size_raw = raw_asset.get("size", 0)
        if isinstance(size_raw, bool) or not isinstance(size_raw, int) or size_raw < 0:
            raise UpdateError(
                f"update asset for {raw_target!r} has an invalid size",
                code=ERR_UPDATE_MANIFEST,
            )
        signature = str(raw_asset.get("signature", "") or "")
        if signature:
            try:
                base64.b64decode(signature, validate=True)
            except ValueError as exc:
                raise UpdateError(
                    f"update asset for {raw_target!r} has a malformed signature",
                    code=ERR_UPDATE_MANIFEST,
                    from_exc=exc,
                ) from exc
        assets[target] = UpdateAsset(
            target=target,
            url=url,
            sha256=sha256,
            size=size_raw,
            signature=signature,
        )

    raw_channel = str(data.get("channel", "stable") or "stable").lower()
    if raw_channel not in ("stable", "beta"):
        raise UpdateError(
            f"update manifest has unknown channel {raw_channel!r}", code=ERR_UPDATE_MANIFEST
        )
    notes = data.get("notes", "")
    if notes is None:
        notes = ""
    if not isinstance(notes, str):
        raise UpdateError("update manifest notes must be a string", code=ERR_UPDATE_MANIFEST)
    pub_date = str(data.get("pub_date", "") or "")
    return UpdateInfo(
        version=version.strip().lstrip("v")
        if version.strip().lower().startswith("v")
        else version.strip(),
        notes=notes,
        pub_date=pub_date,
        channel=raw_channel,
        assets=assets,
    )


def _default_client() -> httpx.Client:
    return httpx.Client(
        timeout=httpx.Timeout(
            READ_TIMEOUT_SECONDS,
            connect=CONNECT_TIMEOUT_SECONDS,
            write=CONNECT_TIMEOUT_SECONDS,
            pool=CONNECT_TIMEOUT_SECONDS,
        ),
        follow_redirects=True,
        headers={"User-Agent": f"OpenNavicat/{__version__}"},
    )


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _safe_filename(url: str, fallback: str) -> str:
    name = Path(urlparse(url).path).name
    if not name or name in (".", "..") or "/" in name or "\\" in name:
        return fallback
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", name)
    return cleaned or fallback


class UpdateService:
    """Check, download and install OpenNavicat updates."""

    def __init__(
        self,
        *,
        current_version: str | None = None,
        manifest_url: str | None = None,
        config_dir: Path | None = None,
        client_factory: Callable[[], httpx.Client] | None = None,
        platform_name: str | None = None,
        machine: str | None = None,
        flavor: str | None = None,
        config_obj: Any = None,
        public_key: str | None = None,
    ) -> None:
        self.current_version = current_version or __version__
        self._manifest_url = manifest_url
        self._config_dir = Path(config_dir) if config_dir is not None else CONFIG_DIR
        self._client_factory = client_factory or _default_client
        self._platform_name = platform_name
        self._machine = machine
        self._flavor = flavor or detect_flavor()
        self._config = config_obj if config_obj is not None else config
        self._public_key = public_key

    # ---- paths / config ---------------------------------------------------

    @property
    def update_dir(self) -> Path:
        return self._config_dir / "updates"

    @property
    def downloads_dir(self) -> Path:
        return self.update_dir / "downloads"

    @property
    def state_path(self) -> Path:
        return self.update_dir / "state.json"

    @property
    def target(self) -> str:
        return current_target(
            platform_name=self._platform_name,
            machine=self._machine,
            flavor=self._flavor,
        )

    @property
    def manifest_url(self) -> str:
        if self._manifest_url:
            return self._manifest_url
        configured = self._config.get("update.manifest_url", "") if self._config else ""
        if configured:
            return str(configured)
        override = os.environ.get(MANIFEST_URL_ENV, "").strip()
        if override:
            return override
        try:
            default = (
                NIGHTLY_MANIFEST_URL
                if is_prerelease(self.current_version)
                else DEFAULT_MANIFEST_URL
            )
        except ValueError:
            default = DEFAULT_MANIFEST_URL
        return default

    def state(self) -> dict[str, Any]:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _write_state(self, data: dict[str, Any]) -> None:
        try:
            self.update_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            os.replace(tmp, self.state_path)
        except OSError as exc:
            _log.warning("could not write update state: %s", exc)

    def record_check(self, info: UpdateInfo | None = None) -> None:
        state = self.state()
        state["last_check"] = _now_iso()
        if info is not None:
            state["latest_version"] = info.version
        self._write_state(state)

    # ---- network ----------------------------------------------------------

    def fetch_manifest(self, url: str | None = None) -> UpdateInfo:
        endpoint = url or self.manifest_url
        if not endpoint.startswith("https://"):
            raise UpdateError(
                f"update manifest URL must use https://: {endpoint}"
                if endpoint
                else "update manifest URL is empty",
                code=ERR_UPDATE_MANIFEST,
            )
        try:
            with self._client_factory() as client:
                response = client.get(
                    endpoint,
                    timeout=httpx.Timeout(
                        READ_TIMEOUT_SECONDS,
                        connect=CONNECT_TIMEOUT_SECONDS,
                        write=CONNECT_TIMEOUT_SECONDS,
                        pool=CONNECT_TIMEOUT_SECONDS,
                    ),
                )
                response.raise_for_status()
                data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise UpdateError(
                f"could not fetch update manifest from {endpoint}: {exc}",
                code=ERR_UPDATE_MANIFEST,
                from_exc=exc,
            ) from exc
        info = parse_manifest(data)
        verify_update_info(info, self._public_key)
        return info

    def check(
        self,
        *,
        allow_prerelease: bool = False,
        respect_ignored: bool = True,
        record: bool = True,
    ) -> UpdateCheck:
        """Fetch the feed and classify it against the running version.

        Network/parse failures are returned as ``reason="error"`` so a
        startup check never raises into the GUI event loop.
        """

        try:
            info = self.fetch_manifest()
        except UpdateError as exc:
            return UpdateCheck(
                current_version=self.current_version,
                reason="error",
                error=exc.render(),
            )
        if record:
            self.record_check(info)
        if not allow_prerelease and (info.channel == "beta" or is_prerelease(info.version)):
            return UpdateCheck(
                current_version=self.current_version,
                latest_version=info.version,
                reason="prerelease",
                info=info,
            )
        try:
            newer = is_newer_version(info.version, self.current_version)
        except ValueError as exc:
            return UpdateCheck(
                current_version=self.current_version,
                latest_version=info.version,
                reason="error",
                error=str(exc),
                info=info,
            )
        if not newer:
            return UpdateCheck(
                current_version=self.current_version,
                latest_version=info.version,
                reason="up_to_date",
                info=info,
            )
        ignored_version = (
            str(self._config.get("update.ignored_version", "") or "")
            if self._config is not None
            else ""
        )
        if respect_ignored and ignored_version and ignored_version == info.version:
            return UpdateCheck(
                current_version=self.current_version,
                latest_version=info.version,
                ignored=True,
                reason="ignored",
                info=info,
            )
        try:
            self.resolve_asset(info)
        except UpdateError:
            return UpdateCheck(
                current_version=self.current_version,
                latest_version=info.version,
                reason="unsupported",
                error=f"no update asset for target {self.target}",
                info=info,
            )
        return UpdateCheck(
            current_version=self.current_version,
            latest_version=info.version,
            available=True,
            reason="available",
            info=info,
        )

    def resolve_asset(self, info: UpdateInfo, target: str | None = None) -> UpdateAsset:
        wanted = normalize_target_key(target or self.target)
        asset = info.asset_for(wanted)
        if asset is None and wanted.endswith("-gui"):
            # Older manifests may only publish the generic (GUI) asset.
            asset = info.asset_for(wanted[: -len("-gui")])
        if asset is None:
            raise UpdateError(
                f"update {info.version} does not provide an asset for {wanted}",
                code=ERR_UPDATE_MANIFEST,
            )
        return asset

    # ---- download ---------------------------------------------------------

    def download(
        self,
        info: UpdateInfo,
        *,
        target: str | None = None,
        progress: Callable[[int, int], None] | None = None,
        cancel: Callable[[], bool] | None = None,
        output_dir: Path | None = None,
    ) -> Path:
        """Download and verify an update asset; returns the cached file path."""

        asset = self.resolve_asset(info, target)
        verify_update_info(info, self._public_key)
        destination_dir = Path(output_dir) if output_dir is not None else self.downloads_dir
        destination_dir.mkdir(parents=True, exist_ok=True)
        suffix = ".exe" if asset.target.startswith("windows-") else ""
        filename = _safe_filename(asset.url, f"opennavicat-{info.version}-{asset.target}{suffix}")
        if suffix and not filename.lower().endswith(suffix):
            filename += suffix
        destination = destination_dir / filename
        if destination.exists() and self._file_sha256(destination) == asset.sha256:
            if progress:
                progress(destination.stat().st_size, destination.stat().st_size)
            return destination

        part = destination.with_name(destination.name + ".part")
        downloaded = 0
        digest = hashlib.sha256()
        try:
            with self._client_factory() as client:
                with client.stream(
                    "GET",
                    asset.url,
                    timeout=httpx.Timeout(
                        READ_TIMEOUT_SECONDS,
                        connect=CONNECT_TIMEOUT_SECONDS,
                        write=CONNECT_TIMEOUT_SECONDS,
                        pool=CONNECT_TIMEOUT_SECONDS,
                    ),
                ) as response:
                    response.raise_for_status()
                    content_length = int(response.headers.get("content-length", "0") or 0)
                    expected_total = asset.size or content_length
                    if expected_total > MAX_DOWNLOAD_BYTES:
                        raise UpdateDownloadError(
                            f"update package is too large ({expected_total} bytes)",
                            code=ERR_UPDATE_DOWNLOAD,
                        )
                    with part.open("wb") as handle:
                        for chunk in response.iter_bytes(64 * 1024):
                            if cancel and cancel():
                                raise UpdateDownloadError(
                                    "update download was cancelled", code=ERR_UPDATE_DOWNLOAD
                                )
                            if not chunk:
                                continue
                            downloaded += len(chunk)
                            if downloaded > MAX_DOWNLOAD_BYTES:
                                raise UpdateDownloadError(
                                    "update package exceeds the maximum download size",
                                    code=ERR_UPDATE_DOWNLOAD,
                                )
                            if asset.size and downloaded > asset.size:
                                raise UpdateDownloadError(
                                    "update package is larger than the manifest declares",
                                    code=ERR_UPDATE_DOWNLOAD,
                                )
                            digest.update(chunk)
                            handle.write(chunk)
                            if progress:
                                progress(downloaded, expected_total)
                        handle.flush()
                        os.fsync(handle.fileno())
        except UpdateError:
            part.unlink(missing_ok=True)
            raise
        except (httpx.HTTPError, OSError) as exc:
            part.unlink(missing_ok=True)
            raise UpdateDownloadError(
                f"update download failed: {exc}", code=ERR_UPDATE_DOWNLOAD, from_exc=exc
            ) from exc
        if cancel and cancel():
            part.unlink(missing_ok=True)
            raise UpdateDownloadError("update download was cancelled", code=ERR_UPDATE_DOWNLOAD)
        if asset.size and downloaded != asset.size:
            part.unlink(missing_ok=True)
            raise UpdateDownloadError(
                f"update size mismatch: expected {asset.size}, got {downloaded}",
                code=ERR_UPDATE_DOWNLOAD,
            )
        actual = digest.hexdigest()
        if actual != asset.sha256:
            part.unlink(missing_ok=True)
            raise UpdateDownloadError(
                f"update SHA-256 mismatch: expected {asset.sha256}, got {actual}",
                code=ERR_UPDATE_DOWNLOAD,
            )
        os.replace(part, destination)
        state = self.state()
        state["downloaded_version"] = info.version
        state["downloaded_path"] = str(destination)
        state["downloaded_at"] = _now_iso()
        self._write_state(state)
        return destination

    @staticmethod
    def _file_sha256(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    # ---- installation -----------------------------------------------------

    def install_downloaded(
        self,
        info: UpdateInfo,
        asset_path: Path,
        *,
        target: str | None = None,
        restart: bool = False,
    ) -> InstallResult:
        """Install a downloaded file, or return pip instructions for source runs."""

        asset = self.resolve_asset(info, target)
        path = Path(asset_path)
        if not path.is_file():
            raise UpdateInstallError(f"update file does not exist: {path}", code=ERR_UPDATE_INSTALL)
        actual = self._file_sha256(path)
        if actual != asset.sha256:
            raise UpdateDownloadError(
                f"update file changed after download (expected {asset.sha256}, got {actual})",
                code=ERR_UPDATE_INSTALL,
            )
        if not is_frozen():
            return InstallResult(
                applied=False,
                message=self.source_install_instructions(info.version),
            )
        executable = Path(sys.executable)
        if _is_windows():
            return self._install_windows(info, asset, path, executable, restart=restart)
        return self._install_posix(info, path, executable, restart=restart)

    @staticmethod
    def source_install_instructions(version: str) -> str:
        return (
            "OpenNavicat is running from a source installation; replace it with:\n"
            f"  pip install --upgrade open-navicat=={version}\n"
            "or download the release from "
            "https://github.com/hackmagic/OpenNavicat/releases"
        )

    def _install_posix(
        self,
        info: UpdateInfo,
        asset_path: Path,
        executable: Path,
        *,
        restart: bool,
    ) -> InstallResult:
        target_dir = executable.parent
        staging = target_dir / f".opennavicat-update-{os.getpid()}"
        backup = executable.with_name(executable.name + ".bak")
        staged = staging / executable.name
        try:
            staging.mkdir(parents=True, exist_ok=True)
            shutil.copy2(asset_path, staged)
            staged.chmod(staged.stat().st_mode | 0o111)
            if backup.exists():
                backup.unlink()
            os.replace(executable, backup)
            try:
                os.replace(staged, executable)
            except BaseException:
                # Put the original back before reporting the failure.
                os.replace(backup, executable)
                raise
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise UpdateInstallError(
                f"could not replace {executable}: {exc}", code=ERR_UPDATE_INSTALL, from_exc=exc
            ) from exc
        restarted = False
        if restart:
            try:
                subprocess.Popen(
                    [str(executable), *sys.argv[1:]],
                    cwd=os.getcwd(),
                    start_new_session=True,
                    close_fds=True,
                )
                restarted = True
            except OSError as exc:
                self._write_state(
                    {**self.state(), "last_install_error": f"could not restart: {exc}"}
                )
        shutil.rmtree(staging, ignore_errors=True)
        return InstallResult(
            applied=True,
            restart_required=True,
            restarted=restarted,
            message=f"Updated to {info.version}; restart OpenNavicat to use the new version.",
        )

    def _install_windows(
        self,
        info: UpdateInfo,
        asset: UpdateAsset,
        asset_path: Path,
        executable: Path,
        *,
        restart: bool,
    ) -> InstallResult:
        target_dir = executable.parent
        staging = target_dir / f".opennavicat-update-{os.getpid()}"
        staged = staging / executable.name
        backup = executable.with_name(executable.name + ".bak")
        script = staging / "apply_update.ps1"
        helper_cmd = [
            "powershell.exe",
            "-NoProfile",
            "-ExecutionPolicy",
            "Bypass",
            "-WindowStyle",
            "Hidden",
            "-File",
            str(script),
            "-ParentProcessId",
            str(os.getpid()),
            "-SourceExe",
            str(staged),
            "-TargetExe",
            str(executable),
            "-BackupExe",
            str(backup),
            "-StagingDir",
            str(staging),
            "-Relaunch",
            "true" if restart else "false",
        ]
        try:
            staging.mkdir(parents=True, exist_ok=True)
            shutil.copy2(asset_path, staged)
            script.write_text(_WINDOWS_HELPER_SCRIPT, encoding="utf-8")
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.Popen(
                helper_cmd,
                cwd=str(target_dir),
                creationflags=creationflags,
                close_fds=True,
            )
        except OSError as exc:
            shutil.rmtree(staging, ignore_errors=True)
            raise UpdateInstallError(
                f"could not stage update for {executable}: {exc}",
                code=ERR_UPDATE_INSTALL,
                from_exc=exc,
            ) from exc
        self._write_state(
            {
                **self.state(),
                "pending_install": {
                    "version": info.version,
                    "target": asset.target,
                    "applied_when_exit": True,
                    "helper_pid": proc.pid,
                },
            }
        )
        return InstallResult(
            applied=True,
            restart_required=True,
            restarted=restart,
            helper_pid=proc.pid,
            message=(
                f"Update {info.version} will be applied after OpenNavicat exits."
                + (" The new version will start automatically." if restart else "")
            ),
        )


_WINDOWS_HELPER_SCRIPT = r"""param(
    [int]$ParentProcessId,
    [string]$SourceExe,
    [string]$TargetExe,
    [string]$BackupExe,
    [string]$StagingDir,
    [bool]$Relaunch
)
$ErrorActionPreference = 'Stop'
$deadline = (Get-Date).AddMinutes(10)
while ((Get-Date) -lt $deadline) {
    $running = Get-Process -Id $ParentProcessId -ErrorAction SilentlyContinue
    if (-not $running) { break }
    Start-Sleep -Milliseconds 400
}
try {
    if (Test-Path -LiteralPath $BackupExe) {
        Remove-Item -LiteralPath $BackupExe -Force -ErrorAction SilentlyContinue
    }
    if (Test-Path -LiteralPath $TargetExe) {
        Move-Item -LiteralPath $TargetExe -Destination $BackupExe -Force
    }
    Move-Item -LiteralPath $SourceExe -Destination $TargetExe -Force
    if ($Relaunch) {
        Start-Process -FilePath $TargetExe | Out-Null
    }
    Remove-Item -LiteralPath $StagingDir -Recurse -Force -ErrorAction SilentlyContinue
} catch {
    try {
        if (-not (Test-Path -LiteralPath $TargetExe) -and (Test-Path -LiteralPath $BackupExe)) {
            Move-Item -LiteralPath $BackupExe -Destination $TargetExe -Force
        }
    } catch {
        # Nothing else can be done from a detached helper; leave the backup
        # next to the executable so a user can restore it manually.
    }
    exit 1
}
"""


def format_bytes(value: int | float) -> str:
    """Human-readable size for CLI/GUI status text."""

    units = ("B", "KB", "MB", "GB")
    size = float(value)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def update_interval_elapsed(last_check: str, minimum_hours: float) -> bool:
    """Whether enough time passed since an ISO timestamp for a cached check."""

    if not last_check:
        return True
    try:
        parsed = datetime.fromisoformat(last_check.replace("Z", "+00:00"))
    except ValueError:
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - parsed).total_seconds() >= minimum_hours * 3600


__all__ = [
    "DEFAULT_MANIFEST_URL",
    "NIGHTLY_MANIFEST_URL",
    "InstallResult",
    "UpdateAsset",
    "UpdateCheck",
    "UpdateInfo",
    "UpdateService",
    "asset_signature_payload",
    "current_target",
    "format_bytes",
    "is_frozen",
    "is_newer_version",
    "is_prerelease",
    "normalize_target_key",
    "parse_manifest",
    "parse_version",
    "update_interval_elapsed",
    "verify_asset_signature",
    "verify_update_info",
]
