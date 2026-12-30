#!/usr/bin/env python3
"""Prepare the version for an automated nightly build.

Nightly builds are cut from ``master`` without touching the branch: this
script bumps the version in the working tree, the workflow commits it on a
detached commit, tags it and pushes only the tag.

The version scheme is ``<base>-dev.<YYYYMMDD><NN>`` (for example
``0.14.1-dev.2026123000``).  It stays parseable by
``open_navicat.services.update_service`` and sorts chronologically across
nights and re-runs: the two-digit sequence suffix allows several builds on
the same day without breaking the ordering of later nights.
"""

from __future__ import annotations

import argparse
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

_VERSION_RE = re.compile(
    r"^v?(?P<release>\d+\.\d+\.\d+)"
    r"(?:[-._]?(?P<stage>a|alpha|b|beta|rc|c|pre|preview|dev|post)[.-]?\d*)?"
    r"(?:\+[0-9A-Za-z.-]+)?$",
    re.IGNORECASE,
)
_INIT_VERSION_RE = re.compile(r'(?m)^__version__\s*=\s*"[^"]+"')
_PYPROJECT_VERSION_RE = re.compile(r'(?m)^version\s*=\s*"[^"]+"')
_INIT_VERSION_VALUE_RE = re.compile(r'(?m)^__version__\s*=\s*"([^"]+)"')


def parse_version(version: str) -> tuple[tuple[int, int, int], str]:
    """Split a version into its release tuple and prerelease stage ("" if stable)."""

    match = _VERSION_RE.match(version.strip())
    if match is None:
        raise ValueError(f"invalid version: {version!r}")
    release_parts = match.group("release").split(".")
    release = (int(release_parts[0]), int(release_parts[1]), int(release_parts[2]))
    return release, (match.group("stage") or "").lower()


def _bump_patch(release: tuple[int, int, int]) -> tuple[int, int, int]:
    return release[0], release[1], release[2] + 1


def nightly_version(current: str, tags: set[str] | list[str], date: str) -> str:
    """Return the next nightly version for ``current`` and the existing ``tags``."""

    if not re.fullmatch(r"\d{8}", date):
        raise ValueError(f"date must be YYYYMMDD: {date!r}")
    tag_set = set(tags)
    release, _stage = parse_version(current)
    stable_tag = f"v{release[0]}.{release[1]}.{release[2]}"
    # A nightly source tree already carries the next patch's prerelease
    # version; keep that base unless the stable release has since shipped.
    base = _bump_patch(release) if stable_tag in tag_set else release
    prefix = f"v{base[0]}.{base[1]}.{base[2]}-dev.{date}"
    sequence = 0
    for tag in tag_set:
        if tag.startswith(prefix):
            suffix = tag[len(prefix) :]
            if suffix.isdigit():
                sequence = max(sequence, int(suffix) + 1)
    if sequence > 99:
        raise ValueError(f"too many nightly builds for {date}: {sequence}")
    return f"{base[0]}.{base[1]}.{base[2]}-dev.{date}{sequence:02d}"


def read_version(root: Path) -> str:
    text = (root / "open_navicat" / "__init__.py").read_text(encoding="utf-8")
    match = _INIT_VERSION_VALUE_RE.search(text)
    if match is None:
        raise ValueError(f"__version__ not found in {root / 'open_navicat' / '__init__.py'}")
    return match.group(1)


def update_files(root: Path, version: str) -> None:
    """Rewrite ``__version__`` and the Poetry package version in ``root``."""

    targets = (
        (root / "open_navicat" / "__init__.py", _INIT_VERSION_RE, f'__version__ = "{version}"'),
        (root / "pyproject.toml", _PYPROJECT_VERSION_RE, f'version = "{version}"'),
    )
    for path, pattern, replacement in targets:
        text = path.read_text(encoding="utf-8")
        updated, count = pattern.subn(replacement, text, count=1)
        if count != 1:
            raise ValueError(f"version line not found in {path}")
        path.write_text(updated, encoding="utf-8")


def collect_tags(root: Path) -> set[str]:
    result = subprocess.run(
        ["git", "-C", str(root), "tag", "--list"],
        check=True,
        capture_output=True,
        text=True,
    )
    return {line.strip() for line in result.stdout.splitlines() if line.strip()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", default="", help="Build date as YYYYMMDD (default: today in UTC)")
    parser.add_argument("--root", default="", help="Repository root (default: parent of scripts/)")
    args = parser.parse_args(argv)
    root = Path(args.root).resolve() if args.root else ROOT
    date = args.date or datetime.now(timezone.utc).strftime("%Y%m%d")
    version = nightly_version(read_version(root), collect_tags(root), date)
    update_files(root, version)
    print(version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
