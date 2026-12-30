# Deployment and Packaging Guide

> Updated: 2026-07-03

## 1. Quick Installation (End Users)

### 1.1 Via pip (Recommended — Includes CLI and GUI)

```bash
pip install open-navicat

# CLI mode
opennavicat conn list

# GUI mode
opennavicat gui
```

### 1.2 Via Poetry (Development Version)

```bash
git clone https://github.com/hackmagic/OpenNavicat.git
cd OpenNavicat
pip install poetry
poetry install

# CLI mode
poetry run opennavicat conn list

# GUI mode
poetry run opennavicat gui
```

### 1.3 Direct Download of Executables

Download the latest version from [GitHub Releases](https://github.com/hackmagic/OpenNavicat/releases). Two packages are provided for each platform:

| Package | Description | Size |
|----|------|------|
| `opennavicat-cli-windows-x64.exe` | CLI only, no Qt | 50.6 MB |
| `opennavicat-cli-macos-arm64` | CLI only, no Qt | 51.3 MB |
| `opennavicat-cli-linux-x64` | CLI only, no Qt | 86.0 MB |
| `opennavicat-windows-x64.exe` | Full GUI with PySide6 | 90.6 MB |
| `opennavicat-macos-arm64` | Full GUI with PySide6 | 79.8 MB |
| `opennavicat-linux-x64` | Full GUI with PySide6 | 146.9 MB |

> Sizes are measured values of the v0.9.0 release artifacts: onefile executables built with Python 3.12 that self-extract into a temporary directory at startup, occupying about twice their own size. The Linux build is significantly larger than Windows and macOS — the DuckDB manylinux wheel alone is 20 MB, versus 12 MB on other platforms.

```bash
# Download the CLI version
curl -LO https://github.com/hackmagic/OpenNavicat/releases/download/v0.9.0/opennavicat-cli-linux-x64
chmod +x opennavicat-cli-linux-x64
./opennavicat-cli-linux-x64 --version
```

## 2. Build Guide

### 2.1 Building the Python Wheel

```bash
poetry build
ls dist/
# open_navicat-0.9.0-py3-none-any.whl
# open_navicat-0.9.0.tar.gz
```

### 2.2 Building the Onefile Executables

Build using the PyInstaller spec files:

```bash
pip install pyinstaller

# CLI package (no Qt, 50.6MB on Windows x64)
pyinstaller opennavicat-cli.spec

# GUI package (with PySide6, 90.6MB on Windows x64)
pyinstaller opennavicat-gui.spec
```

> The sizes above are measured values of the v0.9.0 release artifacts. The Linux packages are noticeably larger (CLI 86.0 MB / GUI 146.9 MB), and macOS arm64 sits in between (CLI 51.3 MB / GUI 79.8 MB), with the difference mainly coming from the DuckDB manylinux wheel.

The artifacts are in the `dist/` directory:
- `dist/opennavicat-cli` (or `.exe`)
- `dist/opennavicat` (or `.exe`)

### 2.3 Docker Image

The project maintains a [Dockerfile](../Dockerfile) for building a lightweight CLI image.

```bash
# Pull from GitHub Packages
docker pull ghcr.io/hackmagic/opennavicat:latest

# Run the CLI
docker run --rm ghcr.io/hackmagic/opennavicat conn list

# With AI support (together with Ollama)
docker run --rm \
  -e OPENNAVICAT_AI_PROVIDER=ollama \
  -e OPENNAVICAT_AI_API_BASE=http://host.docker.internal:11434 \
  ghcr.io/hackmagic/opennavicat ai ask "show me all databases"
```

Local build:
```bash
docker build -t opennavicat .
docker run --rm opennavicat conn list
```

## 3. CI/CD Pipeline

### GitHub Actions

The project uses these workflow files:

- **`release.yml`** — triggered when a `v*` tag is pushed, on manual dispatch, or called by `nightly.yml`; verifies the tag matches `__version__`, creates a draft release with generated notes, calls `release-build.yml`, builds the strict update manifest, then publishes the release. Stable releases also publish to PyPI and push the GHCR image.
- **`release-build.yml`** — reusable build workflow: CLI + GUI executables for Windows x64, macOS ARM64 and Linux x64, each with a `.sha256` checksum, uploaded straight into the draft release.
- **`nightly.yml`** — daily at 18:00 UTC (02:00 Asia/Shanghai); bumps the version to `<base>-dev.<YYYYMMDD><seq>`, pushes a tag, builds a prerelease and moves the rolling `nightly` update feed, keeping the newest 14 nightlies.
- **`publish.yml`** — manual escape hatch to re-publish PyPI and the Docker image for an existing tag without cutting a new release.
- **`ci.yml`** — tests, lint, type checks and doc drift gates on every push and pull request.

See [`.github/workflows/`](https://github.com/hackmagic/OpenNavicat/tree/master/.github/workflows) for details.

## 4. Configuration Guide

### 4.1 Configuration File Locations

| Platform | Configuration Directory |
|------|----------|
| Windows | `%APPDATA%/OpenNavicat/` |
| macOS | `~/Library/Application Support/OpenNavicat/` |
| Linux | `~/.config/OpenNavicat/` |

Structure:
```
OpenNavicat/
├── settings.json           # Application settings
├── data/
│   ├── connections.sqlite  # Connection configs (passwords encrypted)
│   └── .machine_key        # Encryption key (auto-generated)
└── logs/                   # Log files
```

### 4.2 Environment Variables

| Variable | Description | Default |
|------|------|--------|
| `OPENNAVICAT_AI_PROVIDER` | AI provider | openai |
| `OPENNAVICAT_AI_API_KEY` | API key | — |
| `OPENNAVICAT_AI_API_BASE` | API URL | per provider |
| `OPENNAVICAT_AI_MODEL` | Model name | gpt-4o-mini |
| `OPENNAVICAT_MODE` | Startup mode: cli/gui | cli |
| `OPENNAVICAT_CONFIG_DIR` | Config directory | platform default |
| `OPENNAVICAT_AI_DEBUG` | AI debug logging | false |

## 5. System Requirements

| Requirement | Minimum | Recommended |
|------|------|------|
| Python | 3.10 | 3.11+ |
| Memory (CLI) | 128MB | 512MB |
| Memory (GUI) | 512MB | 1GB+ |
| Memory (local AI) | — | 8GB+ (Ollama) |
| Disk space | 200MB | 500MB |
| MySQL Client | 8.0 (optional) | 8.0+ |

## 6. Upgrade Guide

```bash
# pip installation
pip install --upgrade open-navicat

# Poetry development version
git pull
poetry install

# Executables
# Just download the new version and replace the old file
# Configs and data are automatically kept in %APPDATA%/OpenNavicat/
```

## 7. Uninstallation

```bash
# pip installation
pip uninstall open-navicat

# Poetry
poetry env remove

# Clean up data (optional)
rm -rf ~/.config/OpenNavicat/   # Linux
rm -rf ~/Library/Application\ Support/OpenNavicat/  # macOS
rm -rf %APPDATA%/OpenNavicat/   # Windows

# Executables
# Just delete the files directly
```
