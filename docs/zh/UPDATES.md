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
  "version": "0.13.0",
  "notes": "What changed...",
  "pub_date": "2026-12-21T00:00:00Z",
  "channel": "stable",
  "platforms": {
    "windows-x64-gui": {
      "url": "https://github.com/hackmagic/OpenNavicat/releases/download/v0.13.0/opennavicat-windows-x64.exe",
      "sha256": "...",
      "size": 123456789,
      "signature": "..."
    }
  }
}
```

目标键格式为 `<os>-<arch>-<flavor>`：`windows-x64-gui`、`windows-x64-cli`、`macos-arm64-gui`、`macos-arm64-cli`、`linux-x64-gui`、`linux-x64-cli`。GUI 构建还可以退回通用的 `<os>-<arch>` 键。

## 校验

* 清单 URL 与所有产物 URL 必须使用 HTTPS。
* 下载上限 512 MB，流式下载时按声明大小校验，使用前再按清单中的 SHA-256 校验。
* 产物带 `signature` 时，必须是对 `opennavicat-update-v1\n{version}\n{target}\n{sha256}\n{size}\n{url}\n` 的有效 Ed25519 签名。
* 内置公钥位于 `open_navicat/services/update_service.py`（`UPDATE_PUBLIC_KEY`），私有构建可用 `OPENNAVICAT_UPDATE_PUBLIC_KEY` 覆盖。轮换签名密钥时，GitHub secret 与内置公钥都要同步更新。

发布清单由 CI 中的 `scripts/build_update_manifest.py` 在收集完六个平台可执行文件后构建。维护者需要把 base64 编码的 32 字节 Ed25519 seed 配置为仓库 secret `OPENNAVICAT_UPDATE_SIGNING_KEY`。未配置该 secret 时，工作流仍会发布未签名的清单并打印警告；客户端继续校验大小与 SHA-256，但无法校验签名。正式发布请务必配置。新密钥对可用 `cryptography` 生成，公钥部分替换进 `UPDATE_PUBLIC_KEY`。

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

1. 更新 `open_navicat/__init__.py` 并推送版本 tag。
2. 确认 GitHub secrets 中已配置 `OPENNAVICAT_UPDATE_SIGNING_KEY`。
3. 等发布工作流构建全部可执行文件；它会写出 `artifacts/latest.json` 并随发布资产上传。
4. 确认 `latest.json` 可从 `releases/latest/download/latest.json` 访问，且 `opennavicat update check --allow-prerelease` 能看到预期目标。
