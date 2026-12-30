#!/usr/bin/env python3
"""Build (and optionally sign) ``latest.json`` for the in-app updater.

The manifest is published as a GitHub release asset.  Each artifact entry is
covered by an Ed25519 signature over this exact byte string::

    opennavicat-update-v1\n
    {version}\n
    {target}\n
    {sha256}\n
    {size}\n
    {url}\n

The private key is a base64-encoded 32-byte Ed25519 seed supplied through
``--signing-key`` or ``OPENNAVICAT_UPDATE_SIGNING_KEY``.  The matching public
key is embedded in ``open_navicat/services/update_service.py``.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SIGNATURE_PREFIX = "opennavicat-update-v1"
DEFAULT_REPOSITORY = "hackmagic/OpenNavicat"

#: release asset filename -> manifest platform key
ARTIFACT_TARGETS: dict[str, str] = {
    "opennavicat-cli-windows-x64.exe": "windows-x64-cli",
    "opennavicat-windows-x64.exe": "windows-x64-gui",
    "opennavicat-cli-macos-arm64": "macos-arm64-cli",
    "opennavicat-macos-arm64": "macos-arm64-gui",
    "opennavicat-cli-linux-x64": "linux-x64-cli",
    "opennavicat-linux-x64": "linux-x64-gui",
}


def signature_payload(version: str, target: str, sha256: str, size: int, url: str) -> bytes:
    return (f"{SIGNATURE_PREFIX}\n{version}\n{target}\n{sha256}\n{size}\n{url}\n").encode("utf-8")


def is_prerelease(version: str) -> bool:
    lowered = version.strip().lower().lstrip("v").split("+", 1)[0]
    return bool(re.search(r"(?:alpha|beta|preview|dev|rc|pre|a|b|c)[._-]?\d*$", lowered))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sign_asset(seed: bytes, version: str, target: str, sha256: str, size: int, url: str) -> str:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.from_private_bytes(seed)
    signature = key.sign(signature_payload(version, target, sha256, size, url))
    return base64.b64encode(signature).decode("ascii")


def build_manifest(
    *,
    artifacts_dir: Path,
    version: str,
    tag: str,
    notes: str,
    repository: str,
    pub_date: str | None = None,
    seed: bytes | None = None,
    require_all: bool = False,
) -> dict[str, Any]:
    version = version.lstrip("v")
    tag = tag or f"v{version}"
    platforms: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for filename, target in ARTIFACT_TARGETS.items():
        path = artifacts_dir / filename
        if not path.is_file():
            # ``actions/download-artifact`` nests each artifact in a directory
            # named after it, so accept one matching file below the root too.
            matches = [p for p in sorted(artifacts_dir.rglob(filename)) if p.is_file()]
            path = matches[0] if matches else path
        if not path.is_file():
            missing.append(filename)
            continue
        digest = sha256_file(path)
        size = path.stat().st_size
        url = f"https://github.com/{repository}/releases/download/{tag}/{filename}"
        entry: dict[str, Any] = {"url": url, "sha256": digest, "size": size}
        if seed is not None:
            entry["signature"] = sign_asset(seed, version, target, digest, size, url)
        platforms[target] = entry
    if require_all and missing:
        raise SystemExit(f"missing release artifacts: {', '.join(missing)}")
    if not platforms:
        raise SystemExit(f"no release artifacts found in {artifacts_dir}")
    return {
        "version": version,
        "notes": notes,
        "pub_date": pub_date or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "channel": "beta" if is_prerelease(version) else "stable",
        "platforms": platforms,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts-dir", default="artifacts")
    parser.add_argument("--version", required=True, help="Release version without leading v")
    parser.add_argument(
        "--tag", default="", help="Git tag used in download URLs (default: v<version>)"
    )
    parser.add_argument("--notes-file", default="", help="File with release notes")
    parser.add_argument("--notes", default="", help="Inline release notes")
    parser.add_argument(
        "--repository", default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPOSITORY)
    )
    parser.add_argument("--pub-date", default="", help="ISO-8601 publication timestamp")
    parser.add_argument("--signing-key", default="", help="Base64 Ed25519 seed")
    parser.add_argument("--output", default="", help="Defaults to <artifacts-dir>/latest.json")
    parser.add_argument(
        "--allow-unsigned",
        action="store_true",
        help="Publish without signatures when no signing key is configured",
    )
    parser.add_argument(
        "--require-all",
        action="store_true",
        help="Fail unless every supported platform artifact is present",
    )
    args = parser.parse_args(argv)

    artifacts_dir = Path(args.artifacts_dir)
    notes = args.notes
    if args.notes_file:
        notes = Path(args.notes_file).read_text(encoding="utf-8").strip()

    raw_seed = args.signing_key or os.environ.get("OPENNAVICAT_UPDATE_SIGNING_KEY", "")
    seed: bytes | None = None
    if raw_seed.strip():
        try:
            seed = base64.b64decode(raw_seed.strip(), validate=True)
        except Exception as exc:  # noqa: BLE001
            raise SystemExit(f"signing key is not valid base64: {exc}") from exc
        if len(seed) != 32:
            raise SystemExit("signing key must decode to a 32-byte Ed25519 seed")
    elif not args.allow_unsigned:
        raise SystemExit(
            "no signing key configured (set OPENNAVICAT_UPDATE_SIGNING_KEY or pass --allow-unsigned)"
        )

    manifest = build_manifest(
        artifacts_dir=artifacts_dir,
        version=args.version,
        tag=args.tag,
        notes=notes,
        repository=args.repository,
        pub_date=args.pub_date or None,
        seed=seed,
        require_all=args.require_all,
    )
    output = Path(args.output) if args.output else artifacts_dir / "latest.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    signed = sum(1 for item in manifest["platforms"].values() if item.get("signature"))
    print(f"wrote {output} ({len(manifest['platforms'])} platforms, {signed} signed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
