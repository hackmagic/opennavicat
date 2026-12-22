# OpenNavicat Documentation

> Version: 0.13.0 | Updated: 2026-12-21 | GitHub: https://github.com/hackmagic/OpenNavicat

## User Guide

| Document | For | Description |
|----------|-----|-------------|
| [README](../README.md) | Everyone | Project introduction, quick start ([EN](../README.md#english) / [中文](../README.md#简体中文)) |
| [CLI Reference](CLI_REFERENCE.md) | All users | Complete generated CLI command reference (115 commands) |
| [Guarded Batch Operations](BATCH_OPERATIONS.md) | All users | Reviewed data imports, bulk updates, approvals, snapshots, CLI/MCP control |
| [Program Updates](UPDATES.md) | All users | Update feed, verification, CLI/GUI controls, release signing |
| [Security](SECURITY.md) | Ops/Security | Encryption, transport security |
| [Privacy](PRIVACY.md) | All users | Data sent to AI, data masking, Ollama offline setup |
| [Tutorials](tutorials/README.md) | All users | End-to-end walkthroughs |
| [Deployment](DEPLOYMENT.md) | Ops | Packaging, CI/CD, Docker |

## Developer Guide

| Document | For | Description |
|----------|-----|-------------|
| [Architecture](architecture.md) | Developers | System architecture, module design |
| [AI Module](AI_MODULE.md) | AI developers | AI architecture, prompts, provider config |
| [Development Guide](DEVELOPMENT.md) | Contributors | Setup, code standards, testing |
| [Data Flow](DATA_FLOW.md) | Developers | Data flow diagrams |
| [Contributing](../CONTRIBUTING.md) | Contributors | How to contribute |

## Module Documentation

| Module | Document |
|--------|----------|
| Connection | [modules/connection.md](modules/connection.md) |
| SQL Editor | [modules/query_editor.md](modules/query_editor.md) |
| Data Viewer | [modules/data_viewer.md](modules/data_viewer.md) |
| Object Designer | [modules/object_designer.md](modules/object_designer.md) |
| Sync Engine | [modules/sync_engine.md](modules/sync_engine.md) |
| Model Designer | [modules/model_designer.md](modules/model_designer.md) |
| Automation | [modules/automation.md](modules/automation.md) |

---

# OpenNavicat 文档目录

> 版本: 0.13.0 | 更新: 2026-12-21 | 开源地址: https://github.com/hackmagic/OpenNavicat

## 用户文档

| 文档 | 适合 | 内容 |
|------|------|------|
| [README](../README.md) | 所有人 | 项目介绍、快速上手 ([EN](../README.md#english) / [中文](../README.md#简体中文)) |
| [CLI 参考手册（英文）](CLI_REFERENCE.md) | 所有用户 | 全部 115 条 CLI 命令完整参考（自动生成，英文） |
| [受保护批量操作](zh/BATCH_OPERATIONS.md) | 所有用户 | 可审核的数据导入、批量更新、审批、快照与 CLI/MCP 控制 |
| [程序更新](zh/UPDATES.md) | 所有用户 | 更新源、校验机制、CLI/GUI 控制与发布签名 |
| [安全设计](zh/SECURITY.md) | 运维/安全 | 加密方案、传输安全 |
| [隐私保护](zh/PRIVACY.md) | 所有用户 | AI 数据发送范围、数据脱敏、Ollama 离线方案 |
| [教程](zh/tutorials/README.md) | 所有用户 | 端到端实战示例 |
| [部署指南](zh/DEPLOYMENT.md) | 运维 | 安装、打包、CI/CD、Docker |
| [贡献指南](../CONTRIBUTING.md) | 贡献者 | 如何参与贡献 |

## 开发者文档

| 文档 | 适合 | 内容 |
|------|------|------|
| [架构设计](zh/architecture.md) | 所有开发者 | 整体架构、模块依赖、技术栈 |
| [AI 模块设计](zh/AI_MODULE.md) | AI 开发者 | AI 架构、Prompt 设计、提供商配置 |
| [开发指南](zh/DEVELOPMENT.md) | 贡献者 | 环境搭建、代码规范、测试 |
| [数据流设计](zh/DATA_FLOW.md) | 后端开发者 | 所有操作的数据流图 |

## 模块文档

| 模块 | 文档 |
|------|------|
| 连接管理 | [modules/connection.md](zh/modules/connection.md) |
| SQL 查询编辑器 | [modules/query_editor.md](zh/modules/query_editor.md) |
| 数据查看器 | [modules/data_viewer.md](zh/modules/data_viewer.md) |
| 对象设计器 | [modules/object_designer.md](zh/modules/object_designer.md) |
| 同步引擎 | [modules/sync_engine.md](zh/modules/sync_engine.md) |
| 模型设计器 | [modules/model_designer.md](zh/modules/model_designer.md) |
| 自动化调度 | [modules/automation.md](zh/modules/automation.md) |

## 文档统计

| 指标 | 数值 |
|------|------|
| 总文档数 | **32 篇**（`docs/` + `docs/zh/` 中英双语） |
| 总行数 | **~5,200 行** |
| CLI 命令覆盖 | **115 条**（19 个命令组，`ask` 为 `ai` 别名） |
| 语言支持 | **中文 / English** |
