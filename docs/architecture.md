# OpenNavicat Architecture Design

> Version: 0.13.0 | Updated: 2026-12-21

## 1. Design Philosophy

```
CLI-First + AI-Native + GUI-Optional
```

| Principle | Meaning |
|------|------|
| **CLI-First** | All functionality is exposed via CLI first; the GUI is a visual front-end for the CLI |
| **AI-Native** | LLMs are first-class citizens; natural language is the first query language |
| **API-Driven** | The Core Library is the public API; CLI / GUI / AI Agent all call the same interface |
| **Async by Default** | All database operations are asynchronous (aiomysql/asyncpg), blocking no interface |

## 2. Overall Architecture

```
                         ┌──────────────────────────┐
                         │     AI Agent / LLM       │
                         │  (natural language → ops) │
                         └──────────┬───────────────┘
                                    │ invokes CLI commands
                         ┌──────────▼───────────────┐
                         │        CLI (Typer)        │
                         │  core interface, 115 cmds  │
                         └──────────┬───────────────┘
                                    │
              ┌─────────────────────┼─────────────────────┐
              │                     │                     │
    ┌─────────▼──────┐   ┌─────────▼──────┐   ┌─────────▼──────┐
    │    GUI          │   │  Core Library  │   │  CI/CD / scripts│
    │  (PySide6)      │   │  (open_navicat)│   │  (GitHub Actions│
    │  optional UI    │   │  all business  │   │   /PyInstaller) │
    └─────────────────┘   └────────┬───────┘   └────────────────┘
                                   │
           ┌────────────────────────┼────────────────────────┐
           │                        │                        │
     ┌─────▼──────┐        ┌───────▼──────┐        ┌───────▼──────┐
     │ Services   │        │  DAL         │        │  Utils       │
     │ Connections │        │ MySQL conn   │        │ SQL build    │
     │ Query engine│        │ PostgreSQL   │        │ SQL format   │
     │ Metadata    │        │ MongoDB conn │        │ Password enc │
     │ AI service  │        │ Redis conn   │        │ Output fmt   │
     │ Backup      │        │ SSH tunnel   │        │              │
     │ Sync engine │        │ Local SQLite │        │              │
     │ Scheduler   │        │              │        │              │
     └────────────┘        └──────────────┘        └──────────────┘
```

## 3. Core Module Dependencies

```
main.py
  ├─ cli_main.py         (CLI entry: --version/gui short-circuit here)
  │   ├─ cli/dispatch.py (imports only the invoked group, see 4.2.1)
  │   └─ cli/app.py      (Typer CLI entry, for reflection/help/unknown)
  │       ├─ conn_cmd.py     ──→ services/connection_manager ──→ dal/connection_pool.py
  │       ├─ query_cmd.py    ──→ services/query_engine       ──→ dal/mysql_connector.py
  │       ├─ schema_cmd.py   ──→ services/metadata_service   ──→ dal/mysql_connector.py
  │       ├─ data_cmd.py     ──→ services/query_engine       ──→ dal/mysql_connector.py
  │       ├─ backup_cmd.py   ──→ services/backup_service      ──→ subprocess(mysqldump/pg_dump)
  │       ├─ ai_cmd.py       ──→ services/ai_service          ──→ httpx/OpenAI
  │       ├─ snippet_cmd.py  ──→ dal/local_config              (SQLite snippets table)
  │       └─ cloud_cmd.py    ──→ services/cloud_discovery      (cloud provider APIs)
  │
  └─ app.py              (QApplication, GUI entry)
      └─ ui/main_window.py
          ├─ ui/async_runner.py            (only channel: GUI thread ↔ coroutines/workers)
          ├─ ui/widgets/object_browser.py  ──→ services/metadata_service
          ├─ ui/widgets/sql_editor.py      ──→ services/query_engine
          ├─ ui/widgets/table_viewer.py    ──→ services/query_engine
          ├─ ui/dialogs/connection_dialog.py ──→ services/connection_manager
          └─ ui/dialogs/snippet_manager.py   ──→ dal/local_config
```

`open_navicat/flags.py` sits at L0: read-only environment variables, referenceable from any layer,
and the parsing rules for switches such as `OPENNAVICAT_AI_DEBUG` and `OPENNAVICAT_LAZY_CLI` are written only once.

## 4. Layered Responsibilities

### 4.1 UI Layer (open_navicat/ui/)

| Component | Responsibility | Services Called |
|------|------|----------|
| `MainWindow` | Main window frame, menus, Tab workspace | — |
| `ObjectBrowser` | Connection tree (grouping/search/drag-and-drop), database object browsing, context menu (tables/views/stored procedures/queries + table list panel) | `MetadataService`, `local_db` |
| `SQLEditorWidget` | SQL editing, execution, result viewing | `QueryEngine` |
| `TableViewerWidget` | Data grid/form view, pagination, editing, filtering, BLOB viewing | `QueryEngine` |
| `ConnectionDialog` | Connection editing form | `ConnectionManager` |
| `SnippetManagerDialog` | Snippet editing/management (CRUD + variable substitution) | `local_db` |
| `BlobViewerDialog` | BLOB image/text/hexadecimal viewing | — |
| `QueryBuilderWidget` | Visual drag-and-drop SQL query builder | `metadata_service` |
| `QueryCompareDialog` | Side-by-side SQL comparison | — |
| `ui/async_runner.py` | The sole channel between the GUI thread and coroutines/worker threads: `run_sync` (connection-pool coroutine), `AsyncCall` (signals back to the main thread), `call_async` | `dal.connection_pool` |

### 4.2 CLI Layer (open_navicat/cli/)

| Command Group | Entry File | Subcommand Count | Description |
|--------|----------|----------|------|
| `init` | `init_cmd.py` | 1 | Interactive initialization wizard (top-level command) |
| `conn` | `conn_cmd.py` | 14 | list/add/edit/remove/test/open/close/engines/export/import/import-from + group list/rename/delete |
| `query` | `query_cmd.py` | 6 | run/file/explain/nl/history/stream |
| `plugin` | `plugin_cmd.py` | 12 | list/info/verify/inspect/install/uninstall/enable/disable/keygen/key-list/key-add/key-remove |
| `schema` | `schema_cmd.py` | 8 | databases/list/show/create/diff/sync/design/snapshot |
| `data` | `data_cmd.py` | 6 | browse/export/import/generate/sync/compare |
| `backup` | `backup_cmd.py` | 9 | create/restore/list/delete/history/schedule/jobs/job-remove/job-toggle |
| `ai` | `ai_cmd.py` | 15 | ask/optimize/explain/fix/chat/tables/agent/config/test/chat-history/schema/build/data-quality/anomaly/review (there is also a top-level `ask` alias, not counted twice) |
| `snippet` | `snippet_cmd.py` | 4 | list/add/remove/show |
| `cloud` | `cloud_cmd.py` | 1 | discover |
| `sql` | `sql_cmd.py` | 2 | translate/optimize |
| `template` | `template_cmd.py` | 2 | list/generate |
| `mcp` | `mcp_cmd.py` | 6 | serve + approvals list/show/approve/deny/watch |
| `migrate` | `migrate_cmd.py` | 6 | plan/list/show/review/apply/rollback |
| `policy` | `security_cmd.py` | 4 | show/explain/validate/init |
| `audit` | `security_cmd.py` | 4 | list/show/verify/export |
| `workspace` | `workspace_cmd.py` | 2 | init/status |
| `update` | `update_cmd.py` | 6 | check/download/install/status/ignore/config |

In total there are 19 command groups and 115 executable subcommands; `docs/CLI_REFERENCE.md` is
generated by `scripts/gen_docs.py` via reflection over the Typer app, and CI uses `--check` to prevent documentation drift.

#### 4.2.1 Single-Group Import (Lazy Loading)

`cli/app.py` imports all 19 command groups, and each group brings its own service layer along, so every command has to pay for the entire
command surface. `cli/dispatch.py` maintains a "group name → module/attribute" mapping; under `OPENNAVICAT_LAZY_CLI` (on by default), `cli_main.py` imports only the
group being invoked, then rebuilds an isomorphic click command tree from a temporary Typer root containing only that group —
usage, help, and error codes therefore match the full application exactly (groups that have only
one subcommand, such as `cloud`, still show help rather than executing directly).

Unknown group names, root-level options (`--version`/`--fun`), and `gui` still go through the full application, and error messages stay unchanged.
`tests/unit/test_cli_dispatch.py` compares the registry directly against the real Typer app to prevent the two sides from drifting;
the same test asserts via a subprocess that `open_navicat.cli.app` is not imported after single-group execution.

Measured (`python -m open_navicat.cli_main ...`, best of 3 runs): `--version` 0.04s;
`sql/query/ai/conn --help` about 0.25s; full application `--help` about 0.39s. The command-group modules themselves still
import their service layers (`sql_dialect` ~90ms and `ai_service` ~60ms have already been moved into function bodies); pushing down further
is a matter for future optimization.

`policy`, `audit`, and `mcp approvals` share the singleton context of `open_navicat/security/`
(`context.get_policy/get_approvals/get_audit`), so the MCP process and the CLI process see the same
policy file, the same approval queue, and the same audit chain.

### 4.3 Service Layer (open_navicat/services/)

| Service | Responsibility | Key Classes/Methods |
|------|------|-------------|
| `ConnectionManager` | Connection lifecycle | `connect()`, `disconnect()`, `list_saved()` |
| `QueryEngine` | SQL execution and explanation + query result caching | `execute()`, `explain()`, `explain_format_json()` |
| `QueryCache` | LRU query result cache (TTL 60s, max 256) | `get()`, `set()`, `invalidate()` |
| `QueryCache` | LRU query result cache (TTL 60s, max 256) | `get()`, `set()`, `invalidate()` |
| `MetadataService` | Schema information | `list_databases()`, `get_table_info()`, `list_tables()` |
| `AIService` | LLM integration (incl. Function Calling + multi-turn Schema design + data quality/anomaly detection/SQL Review) | `nl2sql()`, `optimize()`, `agent()`, `design_schema_iterative()`, `chat()`, `data_quality()`, `anomaly_detection()`, `sql_review()` |
| `BackupService` | Backup/restore | `backup()`, `restore()`, `schedule_backup()` (mysqldump + pg_dump) |
| `SyncEngine` | Structure comparison and synchronization | `compare_schemas()`, `sync_schema()`, `generate_sync_sql()` (MySQL/PostgreSQL) |
| `DataSyncEngine` | Data comparison and synchronization (incl. incremental sync) | `compare_tables()`, `sync_data()`, `generate_sync_script()` (MySQL/PostgreSQL) |
| `AutomationService` | Scheduled job scheduling | `add_job()`, `remove_job()`, `list_jobs()` (APScheduler, backup/query/sync) |
| `CloudDiscoveryService` | Cloud database discovery (AWS stub) | `discover_aws()`, `discover_all()` |
| `MigrationStore` | Reviewable change files (plan/review/apply/rollback) | `plan()`, `drift()`, `apply()`, `rollback()` |

### 4.2.1 Security Layer (open_navicat/security/)

An L1 package, depended upon jointly by `mcp` (L2), `services` (L2), and `cli` (L3), while itself depending only on
`errors` / `config` / `utils`:

| Module | Responsibility |
|------|------|
| `tiers.py` | tier / risk vocabulary and `normalize_tier` / `clamp_tier` (fail closed) |
| `policy.py` | Discovery, parsing, matching, and templating of `.opennavicat/policy.json` |
| `approvals.py` | SQLite approval queue: pending → approved → consumed, bound to connection + SQL fingerprint + TTL |
| `audit.py` | SQLite hash-chain audit: `record` / `list_events` / `verify` / `export` |
| `store.py` | Thread-safe SQLite wrapper (MCP tools execute in a dedicated thread) |
| `context.py` | Process-level singleton; `configure` / `reset` allow tests and embedders to swap it out |

### 4.4 Data Access Layer (open_navicat/dal/)

| Module | Technology | Responsibility |
|------|------|------|
| `MySQLConnector` | aiomysql | MySQL/MariaDB async connection, queries, metadata |
| `PostgreSQLConnector` | asyncpg | PostgreSQL async connection, queries, metadata |
| `MongoConnector` | motor | MongoDB async connection, schema inferred from documents |
| `RedisConnector` | redis.asyncio | Redis async connection, key browsing + basic commands |
| `DuckDBConnector` | duckdb | Embedded analytical database, local files |
| `SQLiteConnector` | aiosqlite | SQLite async connection |
| `SSHTunnel` | asyncssh | Async SSH tunnel |
| `ConnectionPool` | In-memory | Connection pool management and reuse |
| `LocalConfigDB` | SQLite | Connection configuration, settings, snippet persistence |

### 4.5 Utilities Layer (open_navicat/utils/)

| Module | Responsibility |
|------|------|
| `sql_formatter.py` | SQL beautification, minification, parsing, classification |
| `sql_generator.py` | DDL/DML code generation |
| `safe_password.py` | Password Fernet-encrypted storage (password columns marked with `enc:v1:`) |
| `output_formatter.py` | CLI output formatting (table/json/csv/markdown) |
| `query_cache.py` | LRU query result cache (TTL 60s, max 256) |
| `cloud_discovery.py` | Cloud database discovery service |

## 5. Technology Stack

| Dimension | Technology | Version |
|------|------|------|
| Language | Python | 3.10+ |
| CLI framework | Typer | 0.12+ |
| Terminal rendering | Rich | 13.7+ |
| GUI framework | PySide6 (Qt) | 6.5+ |
| MySQL driver | aiomysql + pymysql | 0.2+ / 1.1+ |
| PostgreSQL driver | asyncpg | 0.30+ (optional) |
| MongoDB driver | motor | 3.6+ (optional) |
| Redis driver | redis.asyncio | 5.0+ (optional) |
| SSH tunnel | asyncssh | 2.17+ |
| SQL parsing | sqlparse | 0.6+ |
| Encryption | cryptography (Fernet) | 42+ |
| Job scheduling | APScheduler | 3.10+ |
| LLM backend | openai + httpx | 1.12+ / 0.27+ |
| HTTP client | httpx | 0.27+ |
| Packaging | PyInstaller | — |
| Testing | pytest + pytest-asyncio | 8.0+ / 0.24+ |
| Integration testing | testcontainers | 4.9+ |

## 6. Design Patterns

| Pattern | Use Case | Implementation |
|------|----------|------|
| **Singleton** | Global service objects | `connection_pool`, `connection_manager`, `ai_service` and other module-level instances |
| **Abstract Factory** | Database connectors | `BaseConnector` → `MySQLConnector` / `PostgreSQLConnector` / `MongoConnector` / `RedisConnector` |
| **Strategy** | AI provider switching | `AIService._call_llm()` routes to different backends according to `provider` |
| **Facade** | Service-layer encapsulation | `ConnectionManager` wraps `ConnectionPool` + `LocalConfigDB` |
| **Adapter** | Output formats | `format_output()` adapts table/json/csv/markdown |
| **Command** | CLI commands | Each Typer subcommand is independently encapsulated |
| **Template Method** | Connector abstraction | `BaseConnector` defines the `connect()/execute()/get_metadata()` interface |

## 7. Extensibility Design

```
Database engines:  open_navicat/dal/base_connector.py ← SQLiteConnector, MariaDBConnector, MongoConnector, RedisConnector
AI providers:      open_navicat/services/ai_service.py ← _call_openai(), _call_ollama(), _call_custom()
Output formats:    open_navicat/utils/output_formatter.py ← _print_html(), _print_yaml()
Storage backends:  open_navicat/dal/local_config.py ← RedisConfigDB, FileConfigDB
Backup backends:   open_navicat/services/backup_service.py ← xtrabackup, pg_basebackup
Sync engines:      open_navicat/services/sync_engine.py ← MariaDB-specific syntax
```
