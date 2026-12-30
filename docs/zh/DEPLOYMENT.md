# 部署与打包指南

> 更新: 2026-07-03

## 1. 快速安装 (终端用户)

### 1.1 通过 pip (推荐 — 包含 CLI 和 GUI)

```bash
pip install open-navicat

# CLI 模式
opennavicat conn list

# GUI 模式
opennavicat gui
```

### 1.2 通过 Poetry (开发版)

```bash
git clone https://github.com/hackmagic/OpenNavicat.git
cd OpenNavicat
pip install poetry
poetry install

# CLI 模式
poetry run opennavicat conn list

# GUI 模式
poetry run opennavicat gui
```

### 1.3 直接下载可执行文件

从 [GitHub Releases](https://github.com/hackmagic/OpenNavicat/releases) 下载最新版。每个平台提供两个包：

| 包 | 说明 | 体积 |
|----|------|------|
| `opennavicat-cli-windows-x64.exe` | 纯 CLI，不含 Qt | 50.6 MB |
| `opennavicat-cli-macos-arm64` | 纯 CLI，不含 Qt | 51.3 MB |
| `opennavicat-cli-linux-x64` | 纯 CLI，不含 Qt | 86.0 MB |
| `opennavicat-windows-x64.exe` | 完整 GUI，含 PySide6 | 90.6 MB |
| `opennavicat-macos-arm64` | 完整 GUI，含 PySide6 | 79.8 MB |
| `opennavicat-linux-x64` | 完整 GUI，含 PySide6 | 146.9 MB |

> 体积为 v0.9.0 发布产物实测值：Python 3.12 构建的单文件可执行程序，启动时自解压到临时目录，占用约为自身的两倍。Linux 版本显著大于 Windows 与 macOS——仅 DuckDB 的 manylinux wheel 就有 20 MB，其他平台为 12 MB。

```bash
# 下载 CLI 版
curl -LO https://github.com/hackmagic/OpenNavicat/releases/download/v0.9.0/opennavicat-cli-linux-x64
chmod +x opennavicat-cli-linux-x64
./opennavicat-cli-linux-x64 --version
```

## 2. 构建指南

### 2.1 构建 Python Wheel

```bash
poetry build
ls dist/
# open_navicat-0.9.0-py3-none-any.whl
# open_navicat-0.9.0.tar.gz
```

### 2.2 构建单文件可执行文件

使用 PyInstaller spec 文件构建：

```bash
pip install pyinstaller

# CLI 包 (不含 Qt，Windows x64 为 50.6MB)
pyinstaller opennavicat-cli.spec

# GUI 包 (含 PySide6，Windows x64 为 90.6MB)
pyinstaller opennavicat-gui.spec
```

> 上述体积为 v0.9.0 发布产物实测值。Linux 包明显更大（CLI 86.0 MB / GUI 146.9 MB），macOS arm64 介于两者之间（CLI 51.3 MB / GUI 79.8 MB），差异主要来自 DuckDB 的 manylinux wheel。

产物在 `dist/` 目录：
- `dist/opennavicat-cli` (或 `.exe`)
- `dist/opennavicat` (或 `.exe`)

### 2.3 Docker 镜像

项目管理一个 [Dockerfile](../../Dockerfile) 用于构建轻量级 CLI 镜像。

```bash
# 从 GitHub Packages 拉取
docker pull ghcr.io/hackmagic/opennavicat:latest

# 运行 CLI
docker run --rm ghcr.io/hackmagic/opennavicat conn list

# 带 AI 支持 (配合 Ollama)
docker run --rm \
  -e OPENNAVICAT_AI_PROVIDER=ollama \
  -e OPENNAVICAT_AI_API_BASE=http://host.docker.internal:11434 \
  ghcr.io/hackmagic/opennavicat ai ask "show me all databases"
```

本地构建:
```bash
docker build -t opennavicat .
docker run --rm opennavicat conn list
```

## 3. CI/CD 流水线

### GitHub Actions

项目使用以下 workflow 文件：

- **`release.yml`** — 推送 `v*` tag、手动触发或由 `nightly.yml` 调用；校验 tag 与 `__version__` 一致，创建带自动生成说明的草稿发布，调用 `release-build.yml`，构建严格的更新清单，最后才正式发布。稳定版还会发布到 PyPI 并推送 GHCR 镜像。
- **`release-build.yml`** — 可复用的构建工作流：为 Windows x64、macOS ARM64、Linux x64 构建 CLI 与 GUI 可执行文件，每个文件附带 `.sha256` 校验，直接上传到草稿发布。
- **`nightly.yml`** — 每天 UTC 18:00（北京时间 02:00）运行；把版本升为 `<base>-dev.<YYYYMMDD><seq>`、推送 tag、构建预发布，并更新滚动的 `nightly` 更新源，仅保留最新的 14 个夜间发布。
- **`publish.yml`** — 手动兜底：为已有 tag 重新发布 PyPI 与 Docker 镜像，无需新开 release。
- **`ci.yml`** — 每次 push/PR 运行测试、lint、类型检查与文档漂移门禁。

详见 [`.github/workflows/`](https://github.com/hackmagic/OpenNavicat/tree/master/.github/workflows)。

## 4. 配置指南

### 4.1 配置文件位置

| 平台 | 配置目录 |
|------|----------|
| Windows | `%APPDATA%/OpenNavicat/` |
| macOS | `~/Library/Application Support/OpenNavicat/` |
| Linux | `~/.config/OpenNavicat/` |

结构:
```
OpenNavicat/
├── settings.json           # 应用设置
├── data/
│   ├── connections.sqlite  # 连接配置 (密码加密)
│   └── .machine_key        # 加密密钥 (自动生成)
└── logs/                   # 日志文件
```

### 4.2 环境变量

| 变量 | 说明 | 默认值 |
|------|------|--------|
| `OPENNAVICAT_AI_PROVIDER` | AI 提供商 | openai |
| `OPENNAVICAT_AI_API_KEY` | API 密钥 | — |
| `OPENNAVICAT_AI_API_BASE` | API 地址 | 按提供商 |
| `OPENNAVICAT_AI_MODEL` | 模型名 | gpt-4o-mini |
| `OPENNAVICAT_MODE` | 启动模式: cli/gui | cli |
| `OPENNAVICAT_CONFIG_DIR` | 配置目录 | 按平台默认 |
| `OPENNAVICAT_AI_DEBUG` | AI 调试日志 | false |

## 5. 系统要求

| 要求 | 最小 | 推荐 |
|------|------|------|
| Python | 3.10 | 3.11+ |
| 内存 (CLI) | 128MB | 512MB |
| 内存 (GUI) | 512MB | 1GB+ |
| 内存 (AI 本地) | — | 8GB+ (Ollama) |
| 磁盘空间 | 200MB | 500MB |
| MySQL Client | 8.0 (可选) | 8.0+ |

## 6. 升级指南

```bash
# pip 安装
pip install --upgrade open-navicat

# Poetry 开发版
git pull
poetry install

# 可执行文件
# 下载新版本替换旧文件即可
# 配置和数据自动保留在 %APPDATA%/OpenNavicat/
```

## 7. 卸载

```bash
# pip 安装
pip uninstall open-navicat

# Poetry
poetry env remove

# 清理数据 (可选)
rm -rf ~/.config/OpenNavicat/   # Linux
rm -rf ~/Library/Application\ Support/OpenNavicat/  # macOS
rm -rf %APPDATA%/OpenNavicat/   # Windows

# 可执行文件
# 直接删除文件即可
```
