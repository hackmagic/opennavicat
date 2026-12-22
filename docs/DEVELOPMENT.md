# Development Guide

> Version: 0.10.2 | Updated: 2026-12-20

## 1. Setting Up the Development Environment

### 1.1 Prerequisites

| Tool | Version | How to Obtain |
|------|------|----------|
| Python | 3.10+ | python.org or winget install Python.Python.3.11 |
| Poetry | 1.7+ | `pip install poetry` |
| Git | 2.30+ | git-scm.com |
| MySQL Client | 8.0+ | (optional, for backup and restore) |

### 1.2 One-Step Setup

```bash
# Windows
scripts\setup_dev.sh

# or manually
poetry install
poetry run pytest tests/ -v
```

### 1.3 Recommended IDE Configuration (VS Code)

```json
{
  "python.defaultInterpreterPath": ".venv/Scripts/python.exe",
  "python.terminal.activateEnvironment": true,
  "python.testing.pytestArgs": ["tests"],
  "python.testing.unittestEnabled": false,
  "python.testing.pytestEnabled": true,
  "[python]": {
    "editor.formatOnSave": true,
    "editor.codeActionsOnSave": {
      "source.organizeImports": true
    }
  }
}
```

## 2. Project Conventions

### 2.1 Code Style

- **Formatting**: Ruff (Black-compatible style), line width 100
- **Type annotations**: all functions use `from __future__ import annotations` + full type annotations
- **Import sorting**: Ruff I (isort compatible)
- **Naming conventions**:
  - Classes: `PascalCase`
  - Functions/variables: `snake_case`
  - Constants: `UPPER_SNAKE_CASE`
  - Private: `_prefix`

Run checks:
```bash
poetry run ruff check open_navicat/
poetry run mypy open_navicat/
```

### 2.2 Testing Conventions

```bash
poetry run pytest tests/ -v                       # all tests
poetry run pytest tests/unit/ -v                   # unit tests only
poetry run pytest tests/ -v --cov=open_navicat    # with coverage
```

Test file naming: `test_<module>.py`
Test class naming: `Test<Module>`
Test function naming: `test_<scenario>`

### 2.3 Git Commit Conventions

```
<type>(<scope>): <description>

<optional body>

Co-Authored-By: AtomCode <noreply@atomgit.com>
```

| Type | Scenario |
|------|------|
| `feat` | New feature |
| `fix` | Bug fix |
| `docs` | Documentation |
| `refactor` | Refactoring |
| `test` | Tests |
| `chore` | Build/tooling |

### 2.4 Branching Strategy

```
main          — stable version
  ├── develop  — development mainline
  │    ├── feat/xxx  — feature branches
  │    ├── fix/xxx   — fix branches
  │    └── docs/xxx  — documentation branches
  └── release/x.x — release branches
```

## 3. Module Development Workflow

### 3.1 Adding a New Service

1. Create `<name>_service.py` under `open_navicat/services/`
2. Implement the class using the singleton pattern
3. Export it in `services/__init__.py`
4. Create the corresponding CLI command under `cli/`
5. Write tests `tests/unit/test_<name>_service.py`
6. Write docs `docs/modules/<name>.md`

### 3.2 Adding a New CLI Command

```python
# examples/cli/example_cmd.py
import typer
from rich.console import Console

example_app = typer.Typer(help="Example commands")
console = Console()

@example_app.command("hello")
def say_hello(
    name: str = typer.Argument(..., help="Your name"),
    uppercase: bool = typer.Option(False, "--uppercase", "-u"),
):
    """Say hello to someone."""
    msg = f"Hello, {name}!"
    if uppercase:
        msg = msg.upper()
    console.print(f"[green]{msg}[/green]")
```

Then register it in `cli/app.py`:
```python
from open_navicat.cli.example_cmd import example_app
app.add_typer(example_app, name="example", help="Example commands")
```

### 3.3 Adding New Database Support

1. Create `xxx_connector.py` under `open_navicat/drivers/`, inheriting from `BaseConnector`
2. Add one row to `DRIVER_REGISTRY` in `open_navicat/drivers/registry.py` (engine key, default port, module name, class name, optional dependencies); the connection pool, CLI, and GUI all pick it up automatically
3. Regenerate the dependency matrix with `poetry run python scripts/build_dependency_matrix.py` and confirm there are no layering violations

```python
class PostgreSQLConnector(BaseConnector):
    """PostgreSQL connector implementation."""
    async def connect(self) -> bool: ...
    async def list_databases(self) -> list[DatabaseInfo]: ...
    # ... implement all abstract methods
```

### 3.4 Adding Plugin Hooks

Plugins register extension points with the host through the `get_*` hooks of `BasePlugin`. Adding a new hook requires changing four places at once, and `tests/unit/test_plugin_hooks_schema.py` checks that they stay consistent:

1. `open_navicat/plugin/base.py`: provide the default implementation (returns `{}`; plugins only override the hooks they use)
2. `open_navicat/plugin/manager.py`: register the hook name and the attribute that collects results in `WIRED_HOOKS`
3. `open_navicat/plugin/permissions.py`: spell out the required permissions in `HOOK_PERMISSIONS` (use an empty tuple when no permission is needed)
4. The corresponding row in the table below

| Hook | Required permissions | Where results go |
| --- | --- | --- |
| `get_export_formats` | `filesystem.write` | Export format list |
| `get_mask_rules` | — | Result masking rules |
| `get_notification_backends` | `notification.send` | Notification backends |

Plugins are third-party code, so `plugin.json` must declare `plugin_api_version` (e.g. `"1.0"`); when its major version does not match the host's `PLUGIN_API_VERSION`, installation is rejected outright, preventing the plugin from hanging on some random hook after import. `on_load`, each hook, and `on_ready` all run in separate threads; when one exceeds `HOOK_TIMEOUT_S` (imported as `IMPORT_TIMEOUT_S`), it is skipped and recorded in `PluginManager.load_errors`, so startup and the GUI thread are never blocked.

## 4. Debugging Guide

### 4.1 Debugging the CLI Locally

```bash
# Run directly
poetry run opennavicat conn list

# Python debugging
python -m open_navicat.main conn list

# Verbose logging
export LOG_LEVEL=DEBUG
poetry run opennavicat query run "SELECT 1"
```

### 4.2 Debugging the GUI Locally

```bash
poetry run opennavicat gui
# or
export OPENNAVICAT_MODE=gui
poetry run opennavicat
```

### 4.3 Debugging the AI Module

```bash
# Print the full prompt sent to the LLM
export OPENNAVICAT_AI_DEBUG=true

# Test different AI providers
export OPENNAVICAT_AI_PROVIDER=openai
export OPENNAVICAT_AI_PROVIDER=ollama
```

## 5. Build and Release

### 5.1 Building the Python Package

```bash
poetry build                    # build sdist + wheel
poetry publish --dry-run       # test publishing
```

### 5.2 Building Standalone Executables

The project provides two PyInstaller spec files that build the CLI and GUI packages respectively:

```bash
pip install pyinstaller

# CLI package (50.6 MB on Windows x64, without Qt)
pyinstaller opennavicat-cli.spec

# GUI package (90.6 MB on Windows x64, with PySide6)
pyinstaller opennavicat-gui.spec
```

> The sizes are measured values from the v0.9.0 release artifacts. Linux packages are noticeably larger (CLI 86.0 MB / GUI 146.9 MB), and macOS arm64 falls in between (CLI 51.3 MB / GUI 79.8 MB); the difference mainly comes from the DuckDB manylinux wheel.

Artifacts are in the `dist/` directory:
- `dist/opennavicat-cli` (or `.exe`) — CLI only
- `dist/opennavicat` (or `.exe`) — full GUI

## 6. CI/CD

```yaml
# .github/workflows/ci.yml (reference)
name: CI
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with: { python-version: "3.11" }
      - run: pip install poetry && poetry install
      - run: poetry run ruff check open_navicat/
      - run: poetry run pytest tests/ -v
```

## 7. FAQ

### Q: Does `aiomysql` error on Windows?

A: Make sure you are on Python 3.10+ and install the `asyncio` event loop policy:
```python
import asyncio
asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
```

### Q: mysqldump command not found?

A: Install the MySQL Client tools:
- Windows: download the MySQL Installer → check "MySQL Command Line Client"
- or use `choco install mysql` (requires a MySQL server)

### Q: How to use AI features on a machine without a GPU?

A: Use a remote API (OpenAI / DeepSeek) or local ollama (CPU inference):
```bash
export OPENNAVICAT_AI_PROVIDER=ollama
export OPENNAVICAT_AI_API_BASE=http://localhost:11434
export OPENNAVICAT_AI_MODEL=llama3:8b
```
