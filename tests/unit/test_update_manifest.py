from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat

from open_navicat.services.update_service import parse_manifest, verify_update_info
from scripts.build_update_manifest import (
    ARTIFACT_TARGETS,
    build_manifest,
    main,
    signature_payload,
)


def _seed() -> tuple[bytes, str]:
    key = Ed25519PrivateKey.generate()
    return (
        key.private_bytes_raw(),
        base64.b64encode(key.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw)).decode(
            "ascii"
        ),
    )


def test_build_manifest_signs_artifacts(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    # Mirror actions/download-artifact layout: artifacts/<artifact-name>/<file>.
    (artifacts / "opennavicat-windows-x64").mkdir(parents=True)
    (artifacts / "opennavicat-cli-linux-x64").mkdir(parents=True)
    (artifacts / "opennavicat-windows-x64" / "opennavicat-windows-x64.exe").write_bytes(
        b"gui-windows"
    )
    (artifacts / "opennavicat-cli-linux-x64" / "opennavicat-cli-linux-x64").write_bytes(
        b"cli-linux"
    )
    seed, public_key = _seed()

    manifest = build_manifest(
        artifacts_dir=artifacts,
        version="v0.12.0",
        tag="v0.12.0",
        notes="Fixes",
        repository="hackmagic/OpenNavicat",
        pub_date="2026-12-21T00:00:00Z",
        seed=seed,
    )
    assert manifest["version"] == "0.12.0"
    assert manifest["channel"] == "stable"
    assert set(manifest["platforms"]) == {"windows-x64-gui", "linux-x64-cli"}
    entry = manifest["platforms"]["windows-x64-gui"]
    assert entry["sha256"] == hashlib.sha256(b"gui-windows").hexdigest()
    assert entry["size"] == len(b"gui-windows")
    assert entry["url"] == (
        "https://github.com/hackmagic/OpenNavicat/releases/download/"
        "v0.12.0/opennavicat-windows-x64.exe"
    )
    assert entry["signature"]
    info = parse_manifest(manifest)
    verify_update_info(info, public_key)


def test_build_manifest_cli_requires_key(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "opennavicat-windows-x64.exe").write_bytes(b"x")
    with pytest.raises(SystemExit):
        main(
            [
                "--artifacts-dir",
                str(artifacts),
                "--version",
                "0.12.0",
                "--output",
                str(tmp_path / "latest.json"),
            ]
        )


def test_build_manifest_require_all_reports_missing(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "opennavicat-windows-x64.exe").write_bytes(b"x")
    with pytest.raises(SystemExit) as excinfo:
        build_manifest(
            artifacts_dir=artifacts,
            version="0.14.0",
            tag="v0.14.0",
            notes="",
            repository="hackmagic/OpenNavicat",
            pub_date="2026-12-30T00:00:00Z",
            require_all=True,
        )
    message = str(excinfo.value)
    assert "missing release artifacts" in message
    assert "opennavicat-cli-windows-x64.exe" in message
    assert "opennavicat-windows-x64.exe" not in message


def test_cli_require_all_accepts_complete_set(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    for filename in ARTIFACT_TARGETS:
        (artifacts / filename).write_bytes(filename.encode())
    out = tmp_path / "latest.json"
    code = main(
        [
            "--artifacts-dir",
            str(artifacts),
            "--version",
            "0.14.0",
            "--tag",
            "v0.14.0",
            "--output",
            str(out),
            "--allow-unsigned",
            "--require-all",
        ]
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert len(data["platforms"]) == len(ARTIFACT_TARGETS)


def test_cli_require_all_fails_on_partial_set(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "opennavicat-windows-x64.exe").write_bytes(b"x")
    with pytest.raises(SystemExit):
        main(
            [
                "--artifacts-dir",
                str(artifacts),
                "--version",
                "0.14.0",
                "--output",
                str(tmp_path / "latest.json"),
                "--allow-unsigned",
                "--require-all",
            ]
        )


def test_cli_unsigned_and_signed(tmp_path: Path) -> None:
    artifacts = tmp_path / "artifacts"
    artifacts.mkdir()
    (artifacts / "opennavicat-windows-x64.exe").write_bytes(b"x")
    out = tmp_path / "latest.json"
    code = main(
        [
            "--artifacts-dir",
            str(artifacts),
            "--version",
            "0.13.0-beta.1",
            "--tag",
            "v0.13.0-beta.1",
            "--notes",
            "Beta notes",
            "--output",
            str(out),
            "--allow-unsigned",
        ]
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["channel"] == "beta"
    assert data["notes"] == "Beta notes"
    assert "signature" not in data["platforms"]["windows-x64-gui"]

    seed, public_key = _seed()
    code = main(
        [
            "--artifacts-dir",
            str(artifacts),
            "--version",
            "0.12.0",
            "--signing-key",
            base64.b64encode(seed).decode("ascii"),
            "--output",
            str(out),
        ]
    )
    assert code == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    verify_update_info(parse_manifest(data), public_key)
    entry = data["platforms"]["windows-x64-gui"]
    assert entry["signature"]
    assert signature_payload(
        "0.12.0", "windows-x64-gui", entry["sha256"], entry["size"], entry["url"]
    ).startswith(b"opennavicat-update-v1\n0.12.0\n")
