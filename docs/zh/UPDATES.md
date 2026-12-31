# 程序更新

OpenNavicat 会检查一份小型的签名更新源（release feed），并可下载替换自身的打包可执行文件。设计沿用 DBX 的桌面更新器模式：JSON 清单、按平台划分的产物、下载缓存、签名与哈希校验，以及 Windows 上的延迟替换辅助进程。

## 更新源

默认更新源：

```text
https://github.com/hackmagic/OpenNavicat/releases/latest/download/latest.json
```

`latest.json` 列出版本、发布说明、发布时间、渠道（`stable` 或 `beta`）与 `platforms` 映射：

```json
{
  "version": "0.14.0",
  "notes": "What changed...",
  "pub_date": "2026-12-30T00:00:00Z",
  "channel": "stable",
  "platforms": {
    "windows-x64-gui": {
      "url": "https://github.com/hackmagic/OpenNavicat/releases/download/v0.14.0/opennavicat-windows-x64.exe",
      "sha256": "...",
      "size": 123456789,
      "signature": "..."
    }
  }
}
```

目标键格式为 `<os>-<arch>-<flavor>`：`windows-x64-gui`、`windows-x64-cli`、`macos-arm64-gui`、`macos-arm64-cli`、`linux-x64-gui`、`linux-x64-cli`。GUI 构建还可以退回通用的 `<os>-<arch>` 键。

预发布构建（例如夜间版 `0.14.1-dev.2026123000`）默认读取滚动夜间更新源，而不是 `releases/latest`；`update.manifest_url` 或 `OPENNAVICAT_UPDATE_URL` 显式设置时仍优先：

```text
https://github.com/hackmagic/OpenNavicat/releases/download/nightly/latest.json
```

## 发布流程

发布先以草稿组装，确认全部产物齐全后才公开（`release.yml`）：

1. `create-release` 校验 tag 与 `__version__` 一致，基于上一个稳定版本生成发布说明，并创建（或复用）草稿发布。发布说明为中英双语：章节标题与安装/可执行文件表格同时提供两种语言，GitHub 生成的提交列表保留英文。若该 tag 已有已发布的 release，任务直接失败。
2. `binaries` 调用可复用的 `release-build.yml`，在 Windows x64、macOS ARM64、Linux x64 上构建 CLI 与 GUI 可执行文件，每个资产同时上传 `.sha256` 校验文件。
3. `updater-manifest` 下载这些资产，用 `--require-all` 构建 `latest.json`（缺任一平台就失败，避免静默发布残缺清单）并上传。
4. `publish` 将草稿转为正式发布。此时发布才可见，更新源才生效。
5. 仅稳定版：`pypi` 发布到 PyPI，`docker` 推送多架构镜像到 GHCR。夜间版与预发布 tag 均跳过这两步。

## 夜间构建

`nightly.yml` 每天 UTC 18:00（北京时间 02:00）运行，也支持手动触发（`force` 可在没有新提交时强制构建）：

* prepare 任务将补丁版本升为 `<base>-dev.<YYYYMMDD><seq>`，把改动提交到 `open_navicat/__init__.py` 与 `pyproject.toml`，只推送 tag（不推分支）。
* release 任务以 `nightly: true` 调用 `release.yml`，产出带可执行文件、校验和与 `latest.json` 的预发布。
* channel 任务把 `latest.json` 复制到滚动 `nightly` 预发布（夜间构建默认读取的更新源），并只保留最新的 14 个夜间发布，删除更早的发布及其 tag。

夜间 tag 会被解析为预发布版本，因此清单渠道为 `beta`，夜间构建默认读取 `nightly` 发布的清单。

## 校验

* 清单 URL 与所有产物 URL 必须使用 HTTPS。
* 下载上限 512 MB，流式下载时按声明大小校验，使用前再按清单中的 SHA-256 校验。
* 产物带 `signature` 时，必须是对 `opennavicat-update-v1\n{version}\n{target}\n{sha256}\n{size}\n{url}\n` 的有效 Ed25519 签名。
* 内置公钥位于 `open_navicat/services/update_service.py`（`UPDATE_PUBLIC_KEY`），私有构建可用 `OPENNAVICAT_UPDATE_PUBLIC_KEY` 覆盖。轮换签名密钥时，GitHub secret 与内置公钥都要同步更新。

发布清单由 CI 中的 `scripts/build_update_manifest.py` 在收集完六个平台可执行文件后构建；工作流传入 `--require-all`，缺少任一产物即失败。维护者需要把 base64 编码的 32 字节 Ed25519 seed 配置为仓库 secret `OPENNAVICAT_UPDATE_SIGNING_KEY`。未配置该 secret 时，工作流仍会发布未签名的清单并打印警告；客户端继续校验大小与 SHA-256，但无法校验签名。正式发布请务必配置。新密钥对可用 `cryptography` 生成，公钥部分替换进 `UPDATE_PUBLIC_KEY`。

## 用户控制

`open_navicat.config` 存储以下键：

| 键 | 默认值 | 含义 |
|----|--------|------|
| `general.auto_update` | `true` | GUI 启动时检查更新（每 24 小时最多一次） |
| `general.auto_download` | `false` | 自动下载可用更新 |
| `update.manifest_url` | 空 | 私有 HTTPS 更新源；留空使用内置地址 |
| `update.ignored_version` | 空 | 更新检查时跳过的版本 |

环境变量覆盖：`OPENNAVICAT_UPDATE_URL`（更新源地址）与 `OPENNAVICAT_UPDATE_PUBLIC_KEY`（校验公钥）。

CLI：

```bash
opennavicat update check [--json] [--allow-prerelease]
opennavicat update download [-o DIR]
opennavicat update install [--yes] [--restart] [--allow-prerelease]
opennavicat update status [--json]
opennavicat update ignore [--version X | --clear]
opennavicat update config [--auto-check/--no-auto-check]
                              [--auto-download/--no-auto-download]
                              [--manifest-url URL]
```

GUI 通过「帮助 → 检查更新」使用同一服务。启动时的自动检查会跳过被忽略的版本；预发布版本只有当当前构建本身是预发布时才会提示。自动检查失败只记录日志，绝不阻塞启动。

## 安装方式

* **Windows 打包版**：校验通过的可执行文件先暂存在运行中程序的旁边；一个隐藏的 PowerShell 辅助进程等待父进程退出（最多 10 分钟），换入新文件并保留 `.bak`，可选择重新启动，最后清理暂存目录。
* **macOS/Linux 打包版**：当前可执行文件改名为 `.bak`，校验通过的新文件原子地改名到位，进程可以用原参数重新启动。
* **源码 / pip 安装**：OpenNavicat 不会修改 site-packages，而是打印对应的 `pip install --upgrade open-navicat==<version>` 命令和 releases 页面链接。

## 发布清单

1. 更新 `open_navicat/__init__.py`（以及 `pyproject.toml`）并推送版本 tag。
2. 确认 GitHub secrets 中已配置 `OPENNAVICAT_UPDATE_SIGNING_KEY`。
3. 等发布工作流运行：创建草稿发布、上传六个可执行文件及 `.sha256` 校验、构建严格的 `latest.json`，最后才正式发布。任一平台失败时草稿保持草稿状态，更新源不受影响。
4. 确认正式发布中附带了产物与 `.sha256` 文件、`latest.json` 可从 `releases/latest/download/latest.json` 访问，且 `opennavicat update check --allow-prerelease` 能看到预期目标。
5. 夜间构建无需手动操作：`nightly.yml` 会创建预发布并把滚动 `nightly` 发布更新到最新清单。
