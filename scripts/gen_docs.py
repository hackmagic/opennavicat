"""Generate ``docs/CLI_REFERENCE.md`` from the Typer application.

The command tree is the single source of truth: this script walks the Click
objects Typer builds from ``open_navicat.cli.app.app`` and writes one reference
section per command.  ``--check`` compares the generated text with the file on
disk and fails when they differ, so CI and pre-commit reject a PR that adds or
renames a command without regenerating the documentation.

Usage::

    python scripts/gen_docs.py            # rewrite docs/CLI_REFERENCE.md
    python scripts/gen_docs.py --check    # exit 1 if the file is stale
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_OUTPUT = ROOT / "docs" / "CLI_REFERENCE.md"


@dataclass(frozen=True)
class LeafCommand:
    """One executable command, addressed by its path below the root."""

    path: tuple[str, ...]
    command: Any

    @property
    def dotted(self) -> str:
        return " ".join(self.path)

    @property
    def invocation(self) -> str:
        return "opennavicat " + " ".join(self.path)


def _clean(text: Any) -> str:
    """Collapse a help string into one Markdown-table-safe line."""
    if not text:
        return ""
    words = str(text).split()
    return " ".join(words).replace("|", "\\|")


def _children(command: Any) -> dict[str, Any]:
    children = getattr(command, "commands", None)
    return dict(children) if isinstance(children, dict) else {}


def collect_leaves(root: Any, aliases: dict[str, str]) -> list[LeafCommand]:
    """Walk the Click command tree, skipping alias groups."""
    leaves: list[LeafCommand] = []

    def walk(command: Any, prefix: tuple[str, ...]) -> None:
        children = _children(command)
        if not children:
            if prefix:
                leaves.append(LeafCommand(prefix, command))
            return
        for name, child in children.items():
            if not prefix and name in aliases:
                continue
            walk(child, (*prefix, name))

    walk(root, ())
    leaves.sort(key=lambda leaf: leaf.path)
    return leaves


def collect_groups(root: Any, aliases: dict[str, str]) -> dict[str, str]:
    """Top-level group name -> help text, excluding aliases."""
    groups: dict[str, str] = {}
    for name, child in _children(root).items():
        if name in aliases:
            continue
        groups[name] = _clean(getattr(child, "help", "")) or "(no description)"
    return dict(sorted(groups.items()))


def _describe_param(param: Any) -> tuple[str, str, str, str]:
    """Return ``(label, type, required, description)`` for one Click param."""
    kind = getattr(param, "param_type_name", "option")
    if kind == "argument":
        metavar = getattr(param, "metavar", None) or getattr(param, "name", "")
        label = f"`{metavar}`"
    else:
        opts = list(getattr(param, "opts", ()) or ())
        secondary = list(getattr(param, "secondary_opts", ()) or ())
        names = [*opts, *secondary]
        label = ", ".join(f"`{n}`" for n in names) if names else str(param.name)
    type_name = str(getattr(param, "type", "") or "text").lower()
    required = "yes" if getattr(param, "required", False) else "no"
    description = _clean(getattr(param, "help", "")) or "-"
    return label, type_name, required, description


def _render_command(leaf: LeafCommand) -> list[str]:
    cmd = leaf.command
    help_text = (getattr(cmd, "help", "") or "").strip()
    out: list[str] = [f"### `{leaf.invocation}`", ""]
    if help_text:
        # Keep paragraph breaks but drop trailing indentation from docstrings.
        paragraphs = [
            " ".join(p.split()) for p in help_text.replace("\r\n", "\n").split("\n\n") if p.strip()
        ]
        out.extend(paragraphs)
        out.append("")
    params = list(getattr(cmd, "params", []) or [])
    arguments = [p for p in params if getattr(p, "param_type_name", "") == "argument"]
    options = [p for p in params if getattr(p, "param_type_name", "") != "argument"]
    if arguments:
        out.extend(
            [
                "**Arguments**",
                "",
                "| Argument | Type | Required | Description |",
                "|---|---|---|---|",
            ]
        )
        for p in arguments:
            label, type_name, required, description = _describe_param(p)
            out.append(f"| {label} | {type_name} | {required} | {description} |")
        out.append("")
    if options:
        out.extend(
            ["**Options**", "", "| Option | Type | Required | Description |", "|---|---|---|---|"]
        )
        for p in options:
            label, type_name, required, description = _describe_param(p)
            out.append(f"| {label} | {type_name} | {required} | {description} |")
        out.append("")
    if not arguments and not options:
        out.extend(["_Takes no arguments or options._", ""])
    return out


def build_document() -> str:
    """Render the full CLI reference from the live Typer app."""
    import typer.main

    import open_navicat
    from open_navicat.cli.app import ALIASES, app

    root = typer.main.get_command(app)
    leaves = collect_leaves(root, ALIASES)
    groups = collect_groups(root, ALIASES)
    counts = Counter(leaf.path[0] for leaf in leaves)
    alias_notes = ", ".join(
        f"`{alias}` is an alias for `{canon}`" for alias, canon in sorted(ALIASES.items())
    )

    out: list[str] = [
        "# OpenNavicat CLI Reference",
        "",
        "> Auto-generated from `open_navicat/cli/app.py` by `scripts/gen_docs.py`. "
        "Do not edit by hand — run `poetry run python scripts/gen_docs.py`.",
        f"> Version: {open_navicat.__version__} | "
        f"Executable commands: {len(leaves)} | "
        f"Command groups: {len(groups)}",
        "",
        "Every executable subcommand exposed by the `opennavicat` CLI is listed below. "
        f"Top-level aliases are documented once: {alias_notes}.",
        "",
        "## Top-level options",
        "",
        "| Option | Type | Description |",
        "|---|---|---|",
    ]
    root_params = list(getattr(root, "params", []) or [])
    if root_params:
        for p in root_params:
            label, type_name, _required, description = _describe_param(p)
            out.append(f"| {label} | {type_name} | {description} |")
    else:
        out.append("| - | - | - |")
    out.extend(
        [
            "",
            "## Command groups at a glance",
            "",
            "| Group | Commands | Description |",
            "|---|---:|---|",
        ]
    )
    for name, help_text in groups.items():
        out.append(f"| `{name}` | {counts.get(name, 0)} | {help_text} |")
    out.append(f"| **Total** | **{len(leaves)}** | {len(groups)} command groups |")
    out.append("")

    by_group: dict[str, list[LeafCommand]] = {}
    for leaf in leaves:
        by_group.setdefault(leaf.path[0], []).append(leaf)

    for group_name in sorted(by_group):
        out.extend(
            [
                f"## `opennavicat {group_name}`",
                "",
                groups.get(group_name, "(no description)"),
                "",
            ]
        )
        for leaf in by_group[group_name]:
            out.extend(_render_command(leaf))
        out.append("---")
        out.append("")

    out.extend(
        [
            "_Generated by `scripts/gen_docs.py`; CI fails when this file is stale._",
            "",
        ]
    )
    return "\n".join(out)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="fail if the docs file is stale")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help="path of the generated Markdown file",
    )
    args = parser.parse_args(argv)
    document = build_document()
    output: Path = args.output
    if args.check:
        if not output.is_file():
            print(
                f"{output} is missing; run: poetry run python scripts/gen_docs.py", file=sys.stderr
            )
            return 1
        existing = output.read_text(encoding="utf-8")
        if existing != document:
            print(
                f"{output} is stale; regenerate it with: poetry run python scripts/gen_docs.py",
                file=sys.stderr,
            )
            return 1
        print(f"{output} is up to date", file=sys.stdout)
        return 0
    output.parent.mkdir(parents=True, exist_ok=True)
    if not output.exists() or output.read_text(encoding="utf-8") != document:
        output.write_text(document, encoding="utf-8", newline="\n")
        print(f"wrote {output}")
    else:
        print(f"{output} is already up to date")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
