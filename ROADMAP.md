# OpenNavicat Roadmap

> Last updated: 2026-12-31 | Current: v0.15.0

## Vision

**CLI-First, AI-Native** database management tool that makes database operations as natural as conversation and as scriptable as code.

---

## ✅ Released (v0.13.0)

- [x] Guarded batch operations: 9 templates, immutable checksummed plans,
      preview, human approval, before-image snapshots, row-level errors and
      cancellation across CLI, MCP and the AI agent
- [x] Signed program updates for CLI and GUI: Ed25519 + SHA-256 verified feed,
      cached downloads, atomic binary replacement with backup, Windows restart
      helper, update dialog and settings, and manifest generation in releases
- [x] 15 database engines: MySQL/MariaDB, PostgreSQL, SQLite, DuckDB,
      SQL Server, ClickHouse, Oracle, MongoDB, Redis, TiDB, StarRocks,
      Apache Doris, CockroachDB, YugabyteDB, Qdrant
- [x] 115 CLI commands across 19 command groups (plus the `ask` alias for `ai`),
      with a generated CLI reference checked in CI
- [x] Lazy CLI start-up: one group imported per run (`--version` in 0.04 s),
      switched by `OPENNAVICAT_LAZY_CLI`
- [x] Policy-as-code, human approval queue and hash-chained audit trail shared
      by CLI, GUI and MCP
- [x] The AI agent's SQL goes through the same gated MCP tool layer (policy,
      approval, audit) instead of the query engine
- [x] Reviewable migrations (`migrate plan|review|apply|rollback`) and
      Git-native workspaces
- [x] Shared MCP/OpenAI tool contracts generated from the tool signatures, MCP
      server behind the `[mcp]` extra
- [x] Schema versioning (`PRAGMA user_version`) for every local SQLite store,
      atomic settings writes and corrupt-settings recovery
- [x] Provider-agnostic AI layer: OpenAI-compatible / DeepSeek / Ollama
      adapters with retry, streaming, cancellation and journaled agent runs
- [x] Versioned plugin API (`plugin_api_version`) with timeout-isolated loading
- [x] Full GUI (PySide6) with 19 widgets + 7 dialogs, including the Security &
      Governance panel, and a single coroutine bridge for the GUI thread
- [x] AI: NL2SQL, query optimization, explain, fix, data generation
- [x] AI: ReAct agent with Schema RAG + chat persistence
- [x] Schema sync & data sync, backup/restore (mysqldump/pg_dump), scheduled
      automation
- [x] BI Dashboard, ER Model Designer, Object Designer
- [x] Streaming import (CSV, TSV, JSON, JSONL, XLSX, Parquet) and export
      (CSV, TSV, JSON, Markdown, XLSX, SQL)
- [x] Plugin platform MVP with signed `.onvpkg` packages
- [x] i18n (zh_CN / en_US, 1478 keys)
- [x] 2400+ unit tests + 16 integration tests + CI/CD on Python 3.11–3.14,
      with adversarial SQL/Redis corpora, property tests, LLM cassette replay,
      in-process SQLite/DuckDB runs and docs/i18n drift gates
- [x] Multi-platform builds (Win/Mac/Linux, CLI + GUI)

### Earlier releases

- v0.12.0 — signed program updates for CLI and GUI, update dialog and settings
- v0.11.0 — MCP/OpenAI tool contracts, human approval, policy-as-code,
  hash-chained audit trail, reviewable migrations, Git-native workspaces
- v0.10.2 — MCP human approval, policy-as-code, audit trail, reviewable
  migrations, Git-native workspaces, desktop security panel
- v0.9.0 — 79 CLI commands, AI agent, MCP server, policy/audit foundation
- v0.8.0 — Phase 6 core experience: filter panel, transactions, cell editor,
  SQL editor folding, extra import formats, data generator, auto-recovery
- v0.7.0 — 3 engines, 59+ CLI commands, AI features, BI/ER/object designers

---

## 🔜 Phase 1 — Community Infrastructure (1-2 weeks)

- [ ] Public roadmap + changelog
- [ ] pre-commit hooks for contributors
- [x] Docker image (automatic push to GHCR/Docker Hub)
- [ ] Feature comparison table vs Navicat/DBeaver/DataGrip

## 🔜 Phase 2 — CLI Experience (2-4 weeks)

- [x] `opennavicat init` — interactive setup wizard
- [x] AI API error handling: retry, friendly messages, logging
- [x] Data masking before LLM submission, Ollama-first privacy docs
- [ ] More install methods (brew, scoop, one-liner)

## 🔜 Phase 3 — GUI ↔ CLI Bridge (4-6 weeks)

- [ ] GUI command panel — real-time CLI command preview for every action
- [ ] Export operation history as `.sh` / `.ps1` scripts
- [ ] End-to-end tutorial: "AI analyze ecommerce DB → generate report"
- [ ] GUI table virtual scrolling (QTableView + custom model)

## 🔜 Phase 4 — AI Deepening (6-8 weeks)

- [ ] Schema RAG v2: vector/keyword retrieval for 5-10 relevant tables
- [x] Agent safety: dry-run + Y-confirm for DDL/non-SELECT DML
- [x] sqlglot integration: cross-dialect SQL, AST-level optimization
- [ ] Multi-agent collaboration (Schema Agent / SQL Agent / Report Agent)

---

## 🔮 Future (Long-term)

- [x] Plugin system (Python extension interface)
- [x] DuckDB support (local analytics)
- [ ] Git integration (schema versioning, Database as Code)
- [ ] Nuitka compilation (smaller binaries, faster startup)

---

## How to influence the roadmap

- [Open an issue](https://github.com/hackmagic/OpenNavicat/issues) with the `enhancement` label
- Vote on existing issues with 👍 reactions
- Submit a PR — see [CONTRIBUTING.md](CONTRIBUTING.md)
