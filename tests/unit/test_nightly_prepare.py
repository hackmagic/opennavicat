from __future__ import annotations

from pathlib import Path

import pytest

from open_navicat.services.update_service import is_newer_version, is_prerelease, parse_version
from scripts import nightly_prepare


def _write_tree(root: Path, version: str = "0.14.0") -> None:
    (root / "open_navicat").mkdir(parents=True)
    (root / "open_navicat" / "__init__.py").write_text(
        f'"""OpenNavicat."""\n\n__version__ = "{version}"\n', encoding="utf-8"
    )
    (root / "pyproject.toml").write_text(
        f'[tool.poetry]\nname = "open-navicat"\nversion = "{version}"\n', encoding="utf-8"
    )


def test_nightly_version_bumps_released_base() -> None:
    version = nightly_prepare.nightly_version("0.14.0", {"v0.14.0"}, "20261230")
    assert version == "0.14.1-dev.2026123000"
    assert is_prerelease(version)
    parse_version(version)


def test_nightly_version_keeps_unreleased_base() -> None:
    version = nightly_prepare.nightly_version("0.14.0", set(), "20261230")
    assert version == "0.14.0-dev.2026123000"


def test_nightly_version_continues_from_prerelease_tree() -> None:
    version = nightly_prepare.nightly_version("0.14.1-dev.2026123000", {"v0.14.0"}, "20261231")
    assert version == "0.14.1-dev.2026123100"


def test_nightly_version_bumps_after_stable_release() -> None:
    version = nightly_prepare.nightly_version(
        "0.14.1-dev.2026123000", {"v0.14.0", "v0.14.1"}, "20261231"
    )
    assert version == "0.14.2-dev.2026123100"


def test_nightly_version_sequence_keeps_ordering() -> None:
    tags = {"v0.14.0", "v0.14.1-dev.2026123000"}
    first = nightly_prepare.nightly_version("0.14.0", tags, "20261230")
    assert first == "0.14.1-dev.2026123001"
    next_night = nightly_prepare.nightly_version("0.14.0", tags, "20261231")
    assert is_newer_version(next_night, first)


def test_nightly_version_rejects_bad_date() -> None:
    with pytest.raises(ValueError):
        nightly_prepare.nightly_version("0.14.0", set(), "2026-12-30")


def test_update_files_rewrites_both_versions(tmp_path: Path) -> None:
    _write_tree(tmp_path)
    nightly_prepare.update_files(tmp_path, "0.14.1-dev.2026123000")
    init = (tmp_path / "open_navicat" / "__init__.py").read_text(encoding="utf-8")
    pyproject = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert '__version__ = "0.14.1-dev.2026123000"' in init
    assert 'version = "0.14.1-dev.2026123000"' in pyproject
    assert 'name = "open-navicat"' in pyproject
    assert nightly_prepare.read_version(tmp_path) == "0.14.1-dev.2026123000"


def test_main_prints_and_applies_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _write_tree(tmp_path)
    monkeypatch.setattr(nightly_prepare, "collect_tags", lambda _root: {"v0.14.0"})
    code = nightly_prepare.main(["--root", str(tmp_path), "--date", "20261230"])
    assert code == 0
    assert capsys.readouterr().out.strip() == "0.14.1-dev.2026123000"
    assert nightly_prepare.read_version(tmp_path) == "0.14.1-dev.2026123000"
