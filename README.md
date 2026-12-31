<div align="center">

# OpenNavicat

**CLI-First, AI-Native Database Management Tool**

A free, open-source alternative to Navicat Premium, built with Python.

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue?logo=python&logoColor=white)](https://python.org)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![PRs Welcome](https://img.shields.io/badge/PRs-welcome-brightgreen)](CONTRIBUTING.md)
[![Issues](https://img.shields.io/github/issues/hackmagic/OpenNavicat)](https://github.com/hackmagic/OpenNavicat/issues)
[![pre-commit](https://img.shields.io/badge/pre--commit-enabled-brightgreen?logo=pre-commit)](https://github.com/pre-commit/pre-commit)

[English](#english) | [简体中文](#简体中文)

</div>

---

## English

### What is OpenNavicat?

OpenNavicat is a full-featured database management tool inspired by [Navicat Premium](https://www.navicat.com/). It provides both a **CLI-first** interface and an optional **GUI** (PySide6/Qt), with built-in **AI capabilities** for natural language queries, SQL optimization, and schema design.

### Highlights

- **CLI-First** — Every operation has a CLI command: 115 executable commands across 19 command groups, all listed in the [CLI reference](docs/CLI_REFERENCE.md). AI (LLM) can call CLI directly.
- **AI-Native** — Natural language to SQL, query optimization, auto-fix broken SQL, intelligent data generation.
- **Full GUI** — Navicat-like graphical interface with object browser, SQL editor, table designer, data viewer, BI dashboard, and more.
- **Multi-Database** — MySQL/MariaDB + PostgreSQL + SQLite + DuckDB + SQL Server + ClickHouse + Oracle + MongoDB + Redis, plus TiDB, StarRocks, Apache Doris, CockroachDB, YugabyteDB and Qdrant (vector search). New engines are one registry row plus one connector module.
- **Streaming I/O** — batched import (CSV, TSV, JSON, JSONL, XLSX, Parquet) and export (CSV, TSV, JSON, Markdown, XLSX, SQL), so a large table never has to fit in memory.
- **Guarded Batch Operations** — recipes become immutable, checksummed plans with preview, human approval for high-risk writes, before-image snapshots, row-level errors, and cancellation. See the [batch guide](docs/BATCH_OPERATIONS.md).
- **Privacy-First** — Data masking for AI requests. Full offline mode with Ollama. Encrypted credential storage.
- **Open Source** — MIT License. Free for personal and commercial use.

Current release: **v0.15.0**.

### Comparison

| Feature | OpenNavicat | Navicat Premium | DBeaver EE | DataGrip |
|---------|:-----------:|:---------------:|:----------:|:--------:|
| **Price** | **Free** (MIT) | $599/yr | $299/yr | $199/yr |
| **CLI-First** | ✅ Native | ❌ | ❌ (`dbeaver-cli` limited) | ❌ |
| **AI-Native** (NL2SQL, optimize, fix) | ✅ Built-in | ✅ (paid add-on) | ❌ | 🟡 (AI Assistant) |
| **ReAct Agent** | ✅ Multi-step | ❌ | ❌ | ❌ |
| **Schema RAG** | ✅ Vector/keyword | ❌ | ❌ | ❌ |
| **Cross-Platform** | ✅ Win/Mac/Linux | ✅ Win/Mac | ✅ Win/Mac/Linux | ✅ Win/Mac/Linux |
| **MySQL / PG / SQLite** | ✅ | ✅ | ✅ | ✅ |
| **MongoDB / Redis** | ✅ | ✅ | ✅ | ✅ |
| **DuckDB / SQL Server** | ✅ | ✅ | ✅ | 🟡 |
| **ClickHouse / Oracle** | ✅ | 🟡 (Oracle) | ✅ | ✅ |
| **BI Dashboard** | ✅ Built-in (no ext libs) | ✅ | ❌ | ❌ |
| **ER Model Designer** | ✅ Conceptual/Logical/Physical | ✅ | ✅ | ✅ |
| **Schema & Data Sync** | ✅ MySQL↔PG | ✅ | ✅ | ❌ |
| **Scheduled Automation** | ✅ (APScheduler) | ✅ | ❌ | ❌ |
| **SSH Tunnel** | ✅ (asyncssh) | ✅ | ✅ | ✅ |
| **i18n** | ✅ zh_CN / en_US | ✅ 10+ langs | ✅ 20+ langs | ✅ 15+ langs |
| **CLI ↔ GUI Bridge** | 🚧 Planned | ❌ | ❌ | ❌ |
| **Plugin System** | ✅ Signed plugin packages (MVP) | ❌ | ✅ | ✅ |
| **MCP Server** | ✅ `opennavicat mcp serve` | ❌ | ❌ | ❌ |
| **Open Source** | ✅ MIT | ❌ Proprietary | 🟡 (Community edition) | ❌ Proprietary |
| **Docker Image** | ✅ ghcr.io | ❌ | ❌ | ❌ |

### Quick Start

**One-liner** (auto-downloads latest CLI for your platform):

```bash
# Linux/macOS
curl -fsSL https://github.com/hackmagic/OpenNavicat/releases/latest/download/install.sh | bash

# Windows (PowerShell)
iwr -Uri https://github.com/hackmagic/OpenNavicat/releases/latest/download/install.ps1 | iex
```

**Install via pip** (recommended — includes both CLI and GUI):

```bash
pip install open-navicat
```

**Or use Docker** (CLI only, lightweight):

```bash
docker run --rm ghcr.io/hackmagic/opennavicat:latest conn list
```

**Or download standalone executables** from [Releases](https://github.com/hackmagic/OpenNavicat/releases):

| Package | Platform | Description | Size |
|---------|----------|-------------|------|
| `opennavicat-cli-windows-x64.exe` | Windows x64 | CLI only (no Qt) | 50.6 MB |
| `opennavicat-cli-macos-arm64` | macOS arm64 | CLI only (no Qt) | 51.3 MB |
| `opennavicat-cli-linux-x64` | Linux x64 | CLI only (no Qt) | 86.0 MB |
| `opennavicat-windows-x64.exe` | Windows x64 | Full GUI with PySide6 | 90.6 MB |
| `opennavicat-macos-arm64` | macOS arm64 | Full GUI with PySide6 | 79.8 MB |
| `opennavicat-linux-x64` | Linux x64 | Full GUI with PySide6 | 146.9 MB |

> Sizes are the v0.9.0 release assets: onefile executables built with Python 3.12, self-extracting at startup to roughly twice their size in a temp directory. Linux builds are much larger than Windows and macOS because the DuckDB manylinux wheel alone is 20 MB versus 12 MB elsewhere.

> **Package managers:** If you'd like to see OpenNavicat on [Homebrew](https://brew.sh), [Scoop](https://scoop.sh), or [Chocolatey](https://chocolatey.org), upvote or open an issue on GitHub!

```bash
# Add a connection
opennavicat conn add --name prod --host db.example.com --user root --test

# Activate connection
opennavicat conn open prod

# Natural language query
opennavicat query nl "show me the top 10 customers by revenue"

# Execute SQL
opennavicat query run "SELECT COUNT(*) FROM users"

# Launch GUI
opennavicat gui
```

### AI Features

| Command | Description | Example |
|---------|-------------|---------|
| `query nl` | Natural language → SQL → Execute | `query nl "users registered last 7 days"` |
| `ai optimize` | SQL performance analysis | `ai optimize "SELECT * FROM t WHERE YEAR(d)=2026"` |
| `ai explain` | Plain language SQL explanation | `ai explain "SELECT ... LEFT JOIN ..."` |
| `ai fix` | Fix broken SQL queries | `ai fix "SELCT * FORM users"` |
| `ai chat` | Interactive data analysis | `ai chat --conn prod` |
| `ai agent` | ReAct multi-step reasoning | `ai agent "query all active users" --db mydb` |
| `ai config` | Configure AI provider | `ai config --provider deepseek --api-key sk-xxx` |
| `ai test` | Test AI connection | `ai test` |
| `ai chat-history` | View/clear chat history | `ai chat-history show` |
| `schema design` | AI schema design | `schema design "blog: users, posts, comments" --deploy` |
| `data generate` | Intelligent test data | `data generate mydb.users --count 1000` |

### CLI Commands

```
opennavicat
├── init             Interactive setup wizard
├── conn             Connection management (14)
│   ├── list / add / edit / remove / test / open / close / engines
│   ├── export / import / import-from
│   └── group        list / rename / delete
│
├── query            SQL queries (6)
│   ├── run / file / explain / nl / history / stream
│
├── plugin           Plugin install, trust & lifecycle (12)
│   ├── list / info / verify / inspect / install / uninstall
│   ├── enable / disable / keygen / key-list / key-add / key-remove
│
├── schema           Schema management (8)
│   ├── databases / list / show / create / diff / sync / design / snapshot
│
├── data             Data operations (6)
│   ├── browse / export / import / generate / sync / compare
│
├── backup           Backup & restore (9)
│   ├── create / restore / list / delete / history / schedule
│   ├── jobs / job-remove / job-toggle
│
├── ai               AI assistant (15; top-level alias: ask)
│   ├── ask / optimize / explain / fix / chat / tables
│   ├── agent / config / test / chat-history / schema / build
│   ├── data-quality / anomaly / review
│
├── snippet          Reusable SQL snippets (list / add / remove / show)
├── cloud            Cloud database discovery (discover)
├── sql              Dialect translation & optimization (translate / optimize)
├── template         Community templates (list / generate)
├── mcp              Serve these databases to an AI client (6)
│   ├── serve
│   └── approvals    list / show / approve / deny / watch
├── policy           Access policy shared by CLI, GUI and MCP (4)
│   ├── show / explain / validate / init
│
├── audit            Audit trail (list / show / verify / export)
│
├── migrate          Reviewable changes committed with the schema (6)
│   ├── plan / list / show / review / apply / rollback
│
├── workspace        The .opennavicat directory a repository commits (2)
│   ├── init / status
│
└── gui              Launch GUI (entry-point dispatch; not a Click subcommand)
```

### AI Agent Safety

MCP writes are never approved by the model that wrote them:

```bash
opennavicat policy init                     # commit .opennavicat/policy.json with your schema
opennavicat mcp serve --access safe-write   # the agent can now ask
opennavicat mcp approvals watch             # you read each statement and decide
opennavicat audit verify                    # prove afterwards what actually ran
```

- **Read-only by default.** A session starts at `read`; `dry_run` is always free.
- **Human approval.** A write returns `ONV-SEC-003` with a pending request id. A
  person approves it in their own terminal; the approval is bound to the
  connection, the SQL's SHA-256 fingerprint, and an expiry, and is single-use.
  The same queue is in the GUI under *Tools → Security & Governance*.
- **Policy as code.** `maxTier`, read-only databases, denied tables, row limits
  and masking live in one JSON file shared by CLI, GUI and MCP.
- **Tamper-evident audit.** Every call — including refusals — lands in a
  hash-chained SQLite log with actor, decision, approver, row counts and timing.

### Reviewable Migrations

A change is a file you can read in a pull request, not a statement an agent ran:

```bash
opennavicat workspace init                      # one .opennavicat/ to commit
opennavicat policy validate                     # CI: fail the build on a bad policy
opennavicat migrate plan --file widen_email.sql --down-file widen_email.down.sql --name widen-email
opennavicat migrate review 20261215-101500-widen-email   # what a human is approving
opennavicat migrate apply  20261215-101500-widen-email --dry-run
opennavicat migrate apply  20261215-101500-widen-email
opennavicat migrate rollback 20261215-101500-widen-email
```

`plan` writes `.opennavicat/migrations/<id>.sql` next to a JSON sidecar holding
the checksum and the per-statement risk classification. `apply` recomputes the
checksum first, so editing an approved file refuses to run, and it obeys the
same policy as MCP. Statements run in order and stop at the first failure —
atomicity is not promised, because DDL on MySQL and Oracle commits implicitly,
which is exactly why the rollback script is written up front.


### Tech Stack

| Component | Technology |
|-----------|-----------|
| CLI Framework | Typer + Rich |
| GUI Framework | PySide6 (Qt 6) |
| Database Driver | aiomysql + asyncpg + aiosqlite + motor + redis.asyncio (async) |
| SSH Tunnel | asyncssh |
| SQL Parser | sqlparse |
| Password Encryption | cryptography (AES-GCM) |
| AI Engine | OpenAI / DeepSeek / Ollama |
| Scheduler | APScheduler |
| Packaging | PyInstaller |

### Documentation

| Document | For | Description |
|----------|-----|-------------|
| [CLI Reference](docs/CLI_REFERENCE.md) | All users | Complete generated CLI command reference (115 commands) |
| [Guarded Batch Operations](docs/BATCH_OPERATIONS.md) | All users | Reviewed imports, bulk updates, approvals, snapshots, CLI/MCP control |
| [AI Module](docs/AI_MODULE.md) | Developers | AI architecture, prompts, provider config |
| [Architecture](docs/architecture.md) | Developers | System architecture, module design |
| [Security](docs/SECURITY.md) | Ops/Security | Encryption, transport security |
| [Privacy](docs/PRIVACY.md) | All users | Data sent to AI, data masking, Ollama offline setup |
| [Tutorials](docs/tutorials/README.md) | All users | End-to-end walkthroughs |
| [Development Guide](docs/DEVELOPMENT.md) | Contributors | Setup, code standards, testing |
| [Data Flow](docs/DATA_FLOW.md) | Developers | Data flow diagrams |
| [Deployment](docs/DEPLOYMENT.md) | Ops | Packaging, CI/CD, Docker |

### Contributing

We welcome contributions! Please read [CONTRIBUTING.md](CONTRIBUTING.md) first.

### License

[MIT License](LICENSE) — Free for personal and commercial use.

---

## 简体中文

### 什么是 OpenNavicat？

OpenNavicat 是一款功能齐全的数据库管理工具，灵感来源于 [Navicat Premium](https://www.navicat.com/)。它提供 **CLI 优先** 的操作方式和可选的 **图形界面**（PySide6/Qt），内置 **AI 能力**，支持自然语言查询、SQL 优化和结构设计。

当前版本：**v0.15.0**。

### 核心特性

- **CLI 优先** — 每个操作都有对应的 CLI 命令：19 个命令组、115 条可执行命令（完整列表见 [CLI 参考手册](docs/zh/CLI_REFERENCE.md)），AI (LLM) 可直接调用。
- **AI 原生** — 自然语言转 SQL、查询优化、自动修复错误 SQL、智能数据生成。
- **完整 GUI** — 类 Navicat 图形界面，包含对象浏览器、SQL 编辑器、表设计器、数据查看器、BI 看板等。
- **多数据库** — MySQL/MariaDB + PostgreSQL + SQLite + DuckDB + SQL Server + ClickHouse + Oracle + MongoDB + Redis，另支持 TiDB、StarRocks、Apache Doris、CockroachDB、YugabyteDB 与 Qdrant（向量检索）。
  新增引擎只需在注册表加一行 + 写一个 connector 模块。
- **流式导入导出** — 导入支持 CSV、TSV、JSON、JSONL、XLSX、Parquet，导出支持 CSV、TSV、JSON、Markdown、XLSX、SQL，均分批读写，大表不必一次性读进内存。
- **受保护的批量操作** — 配方先生成不可变、带校验和的计划，支持预览、高风险写入人工审批、操作前快照、行级错误与取消。详见[批量操作指南](docs/zh/BATCH_OPERATIONS.md)。
- **隐私优先** — AI 请求自动脱敏，支持 Ollama 全离线模式，凭据加密存储。
- **开源免费** — MIT 许可证，个人和商业用途均可免费使用。

### 功能对比

| 特性 | OpenNavicat | Navicat Premium | DBeaver EE | DataGrip |
|------|:-----------:|:---------------:|:----------:|:--------:|
| **价格** | **免费** (MIT) | $599/年 | $299/年 | $199/年 |
| **CLI 优先** | ✅ 原生支持 | ❌ | ❌ (`dbeaver-cli` 有限) | ❌ |
| **AI 原生** (NL2SQL、优化、修复) | ✅ 内置 | ✅ (付费附加) | ❌ | 🟡 (AI Assistant) |
| **ReAct Agent** | ✅ 多步推理 | ❌ | ❌ | ❌ |
| **Schema RAG** | ✅ 向量/关键词 | ❌ | ❌ | ❌ |
| **跨平台** | ✅ Win/Mac/Linux | ✅ Win/Mac | ✅ Win/Mac/Linux | ✅ Win/Mac/Linux |
| **MySQL / PG / SQLite** | ✅ | ✅ | ✅ | ✅ |
| **MongoDB / Redis** | ✅ | ✅ | ✅ | ✅ |
| **DuckDB / SQL Server** | ✅ | ✅ | ✅ | 🟡 |
| **ClickHouse / Oracle** | ✅ | 🟡 (Oracle) | ✅ | ✅ |
| **BI 看板** | ✅ 内置 (零外部库) | ✅ | ❌ | ❌ |
| **ER 模型设计器** | ✅ 概念/逻辑/物理 | ✅ | ✅ | ✅ |
| **结构 & 数据同步** | ✅ MySQL↔PG | ✅ | ✅ | ❌ |
| **定时自动化** | ✅ (APScheduler) | ✅ | ❌ | ❌ |
| **SSH 隧道** | ✅ (asyncssh) | ✅ | ✅ | ✅ |
| **国际化** | ✅ 中/英 | ✅ 10+ 语言 | ✅ 20+ 语言 | ✅ 15+ 语言 |
| **CLI ↔ GUI 联动** | 🚧 规划中 | ❌ | ❌ | ❌ |
| **插件系统** | ✅ 签名插件包 (MVP) | ❌ | ✅ | ✅ |
| **MCP 服务** | ✅ `opennavicat mcp serve` | ❌ | ❌ | ❌ |
| **开源** | ✅ MIT | ❌ 专有 | 🟡 (社区版) | ❌ 专有 |
| **Docker 镜像** | ✅ ghcr.io | ❌ | ❌ | ❌ |

### 快速上手

**一行命令安装**（自动下载最新版 CLI）：

```bash
# Linux/macOS
curl -fsSL https://github.com/hackmagic/OpenNavicat/releases/latest/download/install.sh | bash

# Windows (PowerShell)
iwr -Uri https://github.com/hackmagic/OpenNavicat/releases/latest/download/install.ps1 | iex
```

**pip 安装**（推荐，包含 CLI 和 GUI）：

```bash
pip install open-navicat
```

**或用 Docker**（纯 CLI，轻量）：

```bash
docker run --rm ghcr.io/hackmagic/opennavicat:latest conn list
```

**或下载独立可执行文件** — 从 [Releases](https://github.com/hackmagic/OpenNavicat/releases) 获取：

| 包 | 平台 | 说明 | 体积 |
|----|------|------|------|
| `opennavicat-cli-windows-x64.exe` | Windows x64 | 纯 CLI，不含 Qt | 50.6 MB |
| `opennavicat-cli-macos-arm64` | macOS arm64 | 纯 CLI，不含 Qt | 51.3 MB |
| `opennavicat-cli-linux-x64` | Linux x64 | 纯 CLI，不含 Qt | 86.0 MB |
| `opennavicat-windows-x64.exe` | Windows x64 | 完整 GUI + PySide6 | 90.6 MB |
| `opennavicat-macos-arm64` | macOS arm64 | 完整 GUI + PySide6 | 79.8 MB |
| `opennavicat-linux-x64` | Linux x64 | 完整 GUI + PySide6 | 146.9 MB |

> 体积为 v0.9.0 发布产物实测值：Python 3.12 构建的单文件可执行程序，启动时自解压到临时目录，占用约为自身的两倍。Linux 版本显著大于 Windows 与 macOS——仅 DuckDB 的 manylinux wheel 就有 20 MB，其他平台为 12 MB。

```bash
# 添加连接
pip install open-navicat

# 添加连接
opennavicat conn add --name prod --host db.example.com --user root --test

# 激活连接
opennavicat conn open prod

# 自然语言查询
opennavicat query nl "上个月每个品类的销售额趋势"

# 执行 SQL
opennavicat query run "SELECT COUNT(*) FROM users"

# 启动图形界面
opennavicat gui
```

### AI 功能

| 命令 | 功能 | 示例 |
|------|------|------|
| `query nl` | 自然语言 → SQL → 执行 | `query nl "最近7天注册用户"` |
| `ai optimize` | SQL 性能分析 | `ai optimize "SELECT * FROM t WHERE YEAR(d)=2026"` |
| `ai explain` | SQL 作用解释 | `ai explain "SELECT ... LEFT JOIN ..."` |
| `ai fix` | 修复报错 SQL | `ai fix "SELCT * FORM users"` |
| `ai chat` | 交互式数据分析 | `ai chat --conn prod` |
| `ai agent` | ReAct 多步推理代理 | `ai agent "查询所有活跃用户" --db mydb` |
| `ai config` | 配置 AI 提供商 | `ai config --provider deepseek --api-key sk-xxx` |
| `ai test` | 测试 AI 连接 | `ai test` |
| `ai chat-history` | 查看/清除聊天历史 | `ai chat-history show` |
| `schema design` | AI 设计表结构 | `schema design "博客系统: 用户、文章、评论" --deploy` |
| `data generate` | 智能生成测试数据 | `data generate mydb.users --count 1000` |

### AI Agent 安全

MCP 的写操作不由写它的模型自己批准：

```bash
opennavicat policy init                     # 生成 .opennavicat/policy.json，随 schema 一起提交
opennavicat mcp serve --access safe-write   # 允许 Agent 发起请求
opennavicat mcp approvals watch             # 人在这里逐条读 SQL 并决定
opennavicat audit verify                    # 事后证明到底执行了什么
```

- **默认只读**：会话从 `read` 开始，`dry_run` 永远免费。
- **人工审批**：写操作返回 `ONV-SEC-003` 和一个待审批 id。人用自己的终端批准；
  审批绑定连接、SQL 的 SHA-256 指纹和有效期，且只能使用一次。
- **策略即代码**：`maxTier`、只读库、禁访表、行数上限、脱敏开关写在同一个 JSON，
  CLI / GUI / MCP 共用，未知字段直接报错而不是放行。
- **可验证审计**：每次调用（包括被拒绝的）都写入哈希链 SQLite，记录发起者、
  策略判决、实际执行、批准人、行数与耗时；`audit verify` 能定位被改动的历史行。

### 可审阅的数据库变更

变更是一个能在 PR 里读的文件，而不是 Agent 已经执行过的语句：

```bash
opennavicat workspace init
opennavicat migrate plan     --file widen_email.sql --name widen-email \
                             --down-file widen_email.down.sql
opennavicat migrate review   20261215-101500-widen-email   # 人在这里确认要跑什么
opennavicat migrate apply    20261215-101500-widen-email --dry-run
opennavicat migrate apply    20261215-101500-widen-email
opennavicat migrate rollback 20261215-101500-widen-email
```

`plan` 在 `.opennavicat/migrations/` 写下 `<id>.sql` 和记录校验和、逐条风险的
JSON；`apply` 先重算校验和，文件在 review 之后被改过就拒绝执行，并且和 MCP
共用同一份访问策略。语句按顺序执行，遇到第一个失败即停止——**不承诺原子性**，
因为 MySQL / Oracle 的部分 DDL 会隐式提交，这正是回滚脚本要在计划阶段就写好的原因。

### 文档

| 文档 | 适合 | 内容 |
|------|------|------|
| [CLI 参考手册](docs/zh/CLI_REFERENCE.md) | 所有用户 | 完整的 CLI 命令参考（115 条命令，自动生成） |
| [受保护批量操作](docs/zh/BATCH_OPERATIONS.md) | 所有用户 | 可审核导入、批量更新、审批、快照与 CLI/MCP 控制 |
| [AI 模块设计](docs/zh/AI_MODULE.md) | 开发者 | AI 架构、Prompt、提供商配置 |
| [架构设计](docs/zh/architecture.md) | 开发者 | 系统架构 |
| [安全设计](docs/zh/SECURITY.md) | 运维/安全 | 加密、传输安全 |
| [隐私保护](docs/zh/PRIVACY.md) | 所有用户 | AI 数据范围、脱敏、Ollama 离线方案 |
| [教程](docs/zh/tutorials/README.md) | 所有用户 | 端到端实战示例 |
| [开发指南](docs/zh/DEVELOPMENT.md) | 贡献者 | 环境搭建、代码规范、测试 |
| [数据流设计](docs/zh/DATA_FLOW.md) | 开发者 | 数据流图 |
| [部署指南](docs/zh/DEPLOYMENT.md) | 运维 | 安装、打包、CI/CD、Docker |

### 技术栈

| 组件 | 技术 |
|------|------|
| CLI 框架 | Typer + Rich |
| GUI 框架 | PySide6 (Qt 6) |
| 数据库驱动 | aiomysql + asyncpg + aiosqlite + motor + redis.asyncio（异步） |
| SSH 隧道 | asyncssh |
| SQL 解析 | sqlparse |
| 密码加密 | cryptography (AES-GCM) |
| AI 引擎 | OpenAI / DeepSeek / Ollama |
| 定时任务 | APScheduler |
| 打包 | PyInstaller |

> **⚠️ Windows 用户请注意**
> OpenNavicat 是开源免费软件，暂未购买 EV 代码签名证书。首次运行 GUI 时 Windows SmartScreen 可能弹出 **"Windows 已保护你的电脑"** 警告。请点击 **"更多信息" → "仍要运行"** 放行。源码完全公开，请放心使用。

### 贡献

欢迎贡献！请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md)（贡献指南）。

### 许可证

[MIT 许可证](LICENSE) — 个人和商业用途均可免费使用。
