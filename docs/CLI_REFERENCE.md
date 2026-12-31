# OpenNavicat CLI Reference

> Auto-generated from `open_navicat/cli/app.py` by `scripts/gen_docs.py`. Do not edit by hand — run `poetry run python scripts/gen_docs.py`.
> Version: 0.15.0 | Executable commands: 115 | Command groups: 19

Every executable subcommand exposed by the `opennavicat` CLI is listed below. Top-level aliases are documented once: `ask` is an alias for `ai`.

## Top-level options

| Option | Type | Description |
|---|---|---|
| `--version`, `-v` | bool | Show version and exit |
| `--fun` | bool | Show a random database fact |
| `--install-completion` | bool | Install completion for the current shell. |
| `--show-completion` | bool | Show completion for the current shell, to copy it or customize the installation. |

## Command groups at a glance

| Group | Commands | Description |
|---|---:|---|
| `ai` | 15 | AI-powered database assistant |
| `audit` | 4 | Read, verify and export the audit trail |
| `backup` | 9 | Backup, restore & scheduling |
| `batch` | 7 | Guarded data batches: templates, plan, preview, apply, status |
| `cloud` | 1 | Cloud database discovery |
| `conn` | 14 | Connection management |
| `data` | 6 | Data browse, export, import & sync |
| `init` | 1 | Interactive setup wizard |
| `mcp` | 6 | Serve these databases to an AI client over MCP |
| `migrate` | 6 | Reviewable changes: plan, review, apply, roll back |
| `plugin` | 12 | Plugin install, trust & lifecycle |
| `policy` | 4 | Show, validate and create the access policy |
| `query` | 6 | SQL query execution & natural-language query |
| `schema` | 8 | Database schema management & design |
| `snippet` | 4 | Manage reusable SQL snippets |
| `sql` | 2 | SQL dialect translation & optimization |
| `template` | 2 | Community templates & starter projects |
| `update` | 6 | Check for, download and install updates |
| `workspace` | 2 | The .opennavicat directory a repository commits: policy and migrations |
| **Total** | **115** | 19 command groups |

## `opennavicat ai`

AI-powered database assistant

### `opennavicat ai agent`

ReAct agent — reasons, generates SQL, executes, and iterates.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `request` | string | yes | Natural language request for the agent to execute |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |
| `--db`, `-d` | string | no | Database name |
| `--steps` | int | no | Max reasoning steps |

### `opennavicat ai anomaly`

Detect anomalies in table data.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `table` | string | yes | Table name |
| `column` | string | yes | Column name |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |

### `opennavicat ai ask`

Ask AI questions about your database schema and data.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `question` | string | yes | Ask anything about your database |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name (for context) |

### `opennavicat ai build`

Conversational query builder — describe what you need, iteratively refine the SQL.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `description` | string | no | Describe the query you want to build |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name (for schema context) |
| `--show-schema`, `-s` | bool | no | Show loaded schema context |

### `opennavicat ai chat`

Interactive AI chat — have a conversation about your database.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name for live context |
| `--prompt`, `-p` | string | no | Optional initial prompt |
| `--interactive`, `--once` | bool | no | Start interactive session |

### `opennavicat ai chat-history`

View or clear persisted chat history.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `action` | string | no | Action: show, clear |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--session`, `-s` | string | no | Session ID |

### `opennavicat ai config`

Configure AI provider settings.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--provider`, `-p` | string | no | AI provider: openai\|deepseek\|ollama\|custom |
| `--api-key`, `-k` | string | no | API key |
| `--api-base`, `-b` | string | no | API base URL |
| `--model`, `-m` | string | no | Model name |
| `--show`, `-s` | bool | no | Show current config |

### `opennavicat ai data-quality`

Analyze data quality issues in a table.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `table` | string | yes | Table name |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |

### `opennavicat ai explain`

Explain what a SQL query does in plain language.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `sql` | string | yes | SQL query to explain |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |

### `opennavicat ai fix`

Fix a broken SQL query — provide the query and optional error message.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `sql` | string | yes | SQL query with error |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--error`, `-e` | string | no | Error message from the database |

### `opennavicat ai optimize`

Analyze a SQL query and suggest optimizations.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `sql` | string | yes | SQL query to optimize |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name (for schema context) |
| `--explain`, `--no-explain` | bool | no | Include EXPLAIN data |

### `opennavicat ai review`

Review SQL for security and performance issues.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `sql` | string | yes | SQL query to review |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name (for schema context) |

### `opennavicat ai schema`

Interactive multi-round schema design — iteratively refine your database schema.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `description` | string | no | Initial description to design schema (or use --ddl) |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--ddl` | string | no | Start from existing DDL |
| `--deploy`, `-d` | bool | no | Deploy final DDL to database |
| `--conn`, `-c` | string | no | Connection name for deploy |

### `opennavicat ai tables`

AI schema design — describe your data model in plain language, get DDL.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `description` | string | yes | Describe what tables you need |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name (optional for deploy) |
| `--deploy`, `-d` | bool | no | Deploy DDL to database |

### `opennavicat ai test`

Test AI connection with current or provided config.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--provider`, `-p` | string | no | Provider to test |
| `--api-key`, `-k` | string | no | API key |
| `--api-base`, `-b` | string | no | API base URL |
| `--model`, `-m` | string | no | Model name |

---

## `opennavicat audit`

Read, verify and export the audit trail

### `opennavicat audit export`

Write the audit trail to a file, without any result rows.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `path` | string | yes | Destination file |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--format`, `-f` | string | no | jsonl or json |
| `--limit`, `-n` | int | no | 0 exports everything |

### `opennavicat audit list`

List the most recent audited actions, newest first.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--action` | string | no | Filter by tool/command name |
| `--decision` | string | no | Filter by decision |
| `--outcome` | string | no | Filter by outcome |
| `--limit`, `-n` | int | no | - |
| `--json` | bool | no | - |

### `opennavicat audit show`

Show one audit event in full.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `event_id` | string | yes | Event id, e.g. evt_1a2b3c |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--json` | bool | no | - |

### `opennavicat audit verify`

Recompute the hash chain and report the first bad event.

_Takes no arguments or options._

---

## `opennavicat backup`

Backup, restore & scheduling

### `opennavicat backup create`

Backup a database to SQL file.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `database` | string | yes | Database name |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--output`, `-o` | string | no | Output file (default: {db}_{date}.sql) |
| `--conn`, `-c` | string | no | Connection name |
| `--compress`, `-z`, `--no-compress`, `-Z` | bool | no | Gzip compress |

### `opennavicat backup delete`

Delete a backup file.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `file_path` | string | yes | Backup file path to delete |

### `opennavicat backup history`

Show backup history.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--limit`, `-n` | int | no | Number of records |

### `opennavicat backup job-remove`

Remove a scheduled job.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `job_id` | string | yes | Job ID to remove |

### `opennavicat backup job-toggle`

Enable or disable a scheduled job.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `job_id` | string | yes | Job ID to enable/disable |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--enable`, `--disable` | bool | no | Enable or disable |

### `opennavicat backup jobs`

List all scheduled backup jobs.

_Takes no arguments or options._

### `opennavicat backup list`

List backup files.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--path`, `-p` | string | no | Directory to scan (default: ./backups) |

### `opennavicat backup restore`

Restore a database from a backup file.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `database` | string | yes | Database name |
| `input_file` | string | yes | Backup file to restore |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |
| `--create-db`, `--no-create-db` | bool | no | Create database if not exists |

### `opennavicat backup schedule`

Schedule periodic backups using cron expression.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `database` | string | yes | Database name |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--cron` | string | no | Cron expression (default: daily at 2am) |
| `--conn`, `-c` | string | no | Connection name |
| `--output-dir`, `-o` | string | no | Backup output directory |
| `--compress`, `-z`, `--no-compress`, `-Z` | bool | no | Compress backup |

---

## `opennavicat batch`

Guarded data batches: templates, plan, preview, apply, status

### `opennavicat batch apply`

Apply a plan. A plan that needs approval prints a pending request id.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `plan_id` | string | yes | Plan id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--approval-id` | string | no | Approved request id |
| `--approver` | string | no | Human approver identity |
| `--detach` | bool | no | Return after queueing the job |
| `--json` | bool | no | Print JSON |

### `opennavicat batch cancel`

Request cancellation of a queued or running plan.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `plan_id` | string | yes | Plan id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--json` | bool | no | Print JSON |

### `opennavicat batch plan`

Validate a recipe and write an immutable, reviewable plan.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--file`, `-f` | string | no | Recipe JSON/YAML file |
| `--recipe`, `-r` | string | no | Inline recipe JSON/YAML |
| `--param`, `-p` | string | no | Template parameter KEY=VALUE |
| `--conn`, `-c` | string | no | Saved connection name or id |
| `--database`, `-d` | string | no | Override database |
| `--actor` | string | no | Who is requesting the plan |
| `--json` | bool | no | Print JSON |

### `opennavicat batch preview`

Regenerate the first rows and exact SQL a plan would run.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `plan_id` | string | yes | Plan id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--limit`, `-n` | <intrange 1<=x<=50> | no | Rows to show |
| `--json` | bool | no | Print JSON |

### `opennavicat batch show`

Show a plan, including prepared operations and checksum.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `plan_id` | string | yes | Plan id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--json` | bool | no | Print JSON |

### `opennavicat batch status`

Show plan status, progress and per-row result.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `plan_id` | string | yes | Plan id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--json` | bool | no | Print JSON |

### `opennavicat batch templates`

List built-in batch templates, or one template's schema and example.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--template` | string | no | Show one template's details |
| `--json` | bool | no | Print JSON |

---

## `opennavicat cloud`

Cloud database discovery

### `opennavicat cloud discover`

Discover database instances from cloud providers.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--provider`, `-p` | string | no | Cloud provider |
| `--region`, `-r` | string | no | AWS region |

---

## `opennavicat conn`

Connection management

### `opennavicat conn add`

Add and save a new connection, from a DSN or from individual flags.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--name`, `-n` | string | yes | Connection name |
| `--dsn` | string | no | Connection string, e.g. postgresql://user:pw@host:5432/db |
| `--engine`, `-e` | string | no | Database engine: mysql\|postgresql\|sqlite\|duckdb\|mongodb\|redis\|sqlserver\|clickhouse\|oracle\|tidb\|starrocks\|doris\|cockroachdb\|yugabytedb\|qdrant |
| `--host`, `-h` | string | no | Host (file path for sqlite/duckdb) |
| `--port`, `-p` | int | no | Port (0 = engine default) |
| `--user`, `-u` | string | no | Database user |
| `--password`, `-P` | string | no | Database password |
| `--database`, `-d` | string | no | Default database (file path for sqlite/duckdb) |
| `--charset`, `-c` | string | no | Connection charset |
| `--ssh-host` | string | no | SSH tunnel host |
| `--ssh-port` | int | no | SSH tunnel port |
| `--ssh-user` | string | no | SSH tunnel user |
| `--ssh-password` | string | no | SSH tunnel password |
| `--ssh-key` | string | no | SSH private key file path |
| `--test`, `-t` | bool | no | Test connection before saving |
| `--ssl` | bool | no | Enable TLS for this connection |
| `--ssl-mode` | string | no | TLS verification mode: require, verify-ca, or verify-full |
| `--ssl-ca` | string | no | Path to the CA certificate |
| `--ssl-cert` | string | no | Path to the client certificate |
| `--ssl-key` | string | no | Path to the client private key |

### `opennavicat conn close`

Close an active connection.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `name` | string | no | Connection name to close (default: active connection) |

### `opennavicat conn edit`

Edit an existing connection.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Connection name to edit |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--name`, `-n` | string | no | New connection name |
| `--host`, `-h` | string | no | New host |
| `--port`, `-p` | int | no | New port |
| `--user`, `-u` | string | no | New user |
| `--password`, `-P` | string | no | New password |
| `--database`, `-d` | string | no | New default database |

### `opennavicat conn engines`

List supported database engines and whether their driver is installed.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--format`, `-f` | string | no | Output format: table\|json\|csv |

### `opennavicat conn export`

Export a connection to JSON.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Connection name to export |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--output`, `-o` | string | no | Output file path (default: {name}.json) |

### `opennavicat conn group delete`

Delete a connection group (connections become ungrouped).

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Group name to delete |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--force`, `-f` | bool | no | Delete without confirmation |

### `opennavicat conn group list`

List all connection groups.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--format`, `-f` | string | no | Output format: table\|json\|csv |

### `opennavicat conn group rename`

Rename a connection group.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Current group name |
| `new_name` | string | yes | New group name |

### `opennavicat conn import`

Import a connection from JSON.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `file` | string | yes | JSON file path to import |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--test`, `-t` | bool | no | Test connection before saving |

### `opennavicat conn import-from`

Import connections from another database tool's export.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `file` | string | no | DBX .dbx, Navicat .ncx, DBeaver data-sources.json, DataGrip dataSources.xml, RedisDesktopManager JSON or Another Redis Desktop Manager .ano export |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--format`, `-f` | string | no | Source format: auto\|dbx\|navicat\|dbeaver\|datagrip\|rdm\|another_rdm |
| `--passphrase` | string | no | Passphrase for a passphrase-encrypted DBX export |
| `--registry`, `-r` | bool | no | Read Navicat connections from the Windows registry |
| `--dry-run`, `-n` | bool | no | Show what would be imported without saving |

### `opennavicat conn list`

List all saved connections.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--format`, `-f` | string | no | Output format: table\|json\|csv |

### `opennavicat conn open`

Open (activate) a connection for use by other commands.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `target` | string | yes | Saved connection name, or a connection string |

### `opennavicat conn remove`

Remove a saved connection.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Connection name to remove |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--force`, `-f` | bool | no | Force remove without confirmation |

### `opennavicat conn test`

Test a saved connection, or an ad-hoc DSN without saving it.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `target` | string | yes | Saved connection name, or a connection string |

---

## `opennavicat data`

Data browse, export, import & sync

### `opennavicat data browse`

Browse table data with pagination and filtering.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `table` | string | yes | Table name (format: db.table) |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |
| `--limit`, `-l` | int | no | Maximum rows |
| `--offset`, `-o` | int | no | Row offset |
| `--where`, `-w` | string | no | WHERE clause (SQL) |
| `--order` | string | no | ORDER BY clause |
| `--format`, `-f` | string | no | Output format: table\|json\|csv |

### `opennavicat data compare`

Compare row-level data between two tables (same or different connections).

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `source` | string | yes | Source table (format: conn:db.table) |
| `target` | string | yes | Target table (format: conn:db.table) |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--output`, `-o` | string | no | Save sync SQL to file |

### `opennavicat data export`

Export table data to a file, one page at a time.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `table` | string | yes | Table name (format: db.table) |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--output`, `-o` | string | no | Output file path |
| `--format`, `-f` | string | no | Export format: csv\|tsv\|json\|markdown\|xlsx\|sql |
| `--conn`, `-c` | string | no | Connection name |
| `--where`, `-w` | string | no | WHERE clause (raw SQL) |
| `--limit`, `-l` | int | no | Maximum rows (0 = all) |
| `--batch-size`, `-b` | int | no | Rows per page |

### `opennavicat data generate`

Generate test data — pattern-based (no AI) or AI-powered.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `table` | string | yes | Target table (format: db.table) |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--count`, `-n` | int | no | Number of rows to generate |
| `--conn`, `-c` | string | no | Connection name |
| `--prompt`, `-p` | string | no | AI prompt: describe realistic data rules (AI mode only) |
| `--method`, `-m` | string | no | Generation method: auto\|ai\|pattern |
| `--preview`, `--yes` | bool | no | Preview before inserting |

### `opennavicat data import`

Import a file into a table: streamed, type-coerced, transactional.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `table` | string | yes | Target table (format: db.table) |
| `file` | string | yes | Input file path |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |
| `--batch-size`, `-b` | int | no | Rows per batch insert |
| `--no-header` | bool | no | The file has no header row |
| `--columns` | string | no | Comma-separated names (implies --no-header) |
| `--delimiter` | string | no | Force the CSV delimiter |
| `--sheet` | string | no | Worksheet for workbooks |
| `--encoding` | string | no | File encoding (default utf-8-sig) |
| `--dry-run` | bool | no | Preview the mapping without writing |

### `opennavicat data sync`

Execute data sync: apply INSERT/UPDATE/DELETE to make target match source.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `source` | string | yes | Source table (format: conn:db.table) |
| `target` | string | yes | Target table (format: conn:db.table) |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--dry-run`, `--execute` | bool | no | Preview only (default: dry-run) |

---

## `opennavicat init`

Interactive setup wizard

### `opennavicat init`

Interactive setup wizard

_Takes no arguments or options._

---

## `opennavicat mcp`

Serve these databases to an AI client over MCP

### `opennavicat mcp approvals approve`

Approve one pending request after reading its statement.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `approval_id` | string | yes | Approval id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--by` | string | no | Approver name (default: OS user) |
| `--note` | string | no | Why this is safe |
| `--yes`, `-y` | bool | no | Skip the confirmation prompt |

### `opennavicat mcp approvals deny`

Refuse one pending request.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `approval_id` | string | yes | Approval id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--by` | string | no | Approver name (default: OS user) |
| `--note` | string | no | Why it was refused |

### `opennavicat mcp approvals list`

List approval requests (the default is the pending queue).

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--status`, `-s` | string | no | one of pending, approved, denied, expired, consumed or 'all' |
| `--limit`, `-n` | int | no | - |
| `--json` | bool | no | Machine-readable output |

### `opennavicat mcp approvals show`

Show one request in full.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `approval_id` | string | yes | Approval id, e.g. apr_1a2b3c |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--json` | bool | no | - |

### `opennavicat mcp approvals watch`

Watch the queue and print new pending requests as they arrive.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--interval` | <floatrange x>=0.5> | no | Poll every N seconds |

### `opennavicat mcp serve`

Serve the MCP tools over stdio until the client disconnects.
The server holds no connections of its own: a client opens sessions with the ``open_session`` tool, and those sessions live for this process. Writes are not executed on the client's word — they create an approval request that a human decides with ``opennavicat mcp approvals``.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--access` | string | no | Widest access a client may ask for: 'read' runs queries only, 'safe-write' adds row-scoped writes, 'full' adds destructive ones. A client cannot widen this, and neither can this flag: the policy's maxTier is applied on top. |
| `--transport` | string | no | stdio (the only one in v1) |
| `--policy` | string | no | Policy file to enforce (default: discover .opennavicat/policy.json upward from the current directory, then the user config directory) |

---

## `opennavicat migrate`

Reviewable changes: plan, review, apply, roll back

### `opennavicat migrate apply`

Run a reviewed migration, one statement at a time, stopping on failure.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `migration_id` | string | yes | Migration id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection to run against |
| `--dir` | string | no | - |
| `--dry-run` | bool | no | Show the plan, run nothing |
| `--yes`, `-y` | bool | no | Skip the confirmation prompt |
| `--by` | string | no | Who is applying (default: OS user) |
| `--json` | bool | no | - |

### `opennavicat migrate list`

List planned, applied and rolled-back migrations.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--status`, `-s` | string | no | one of planned, applied, rolled-back |
| `--limit`, `-n` | int | no | - |
| `--dir` | string | no | - |
| `--json` | bool | no | - |

### `opennavicat migrate plan`

Write a migration file plus the sidecar a reviewer will see.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--file`, `-f` | string | no | SQL script to plan |
| `--sql`, `-s` | string | no | SQL text to plan |
| `--name`, `-n` | string | no | Short slug for the migration id |
| `--conn`, `-c` | string | no | Connection this change targets |
| `--database`, `-d` | string | no | Database this change targets |
| `--down-file` | string | no | Rollback script to store alongside |
| `--notes` | string | no | Why this change is being made |
| `--dir` | string | no | Override the migrations directory |
| `--by` | string | no | Author (default: OS user) |

### `opennavicat migrate review`

Show the change statement by statement, and whether it still matches.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `migration_id` | string | yes | Migration id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--dir` | string | no | - |

### `opennavicat migrate rollback`

Run the down script that was written when the change was planned.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `migration_id` | string | yes | Migration id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | - |
| `--dir` | string | no | - |
| `--dry-run` | bool | no | - |
| `--yes`, `-y` | bool | no | - |
| `--by` | string | no | - |

### `opennavicat migrate show`

Print one migration and its review record.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `migration_id` | string | yes | Migration id |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--dir` | string | no | - |
| `--json` | bool | no | - |

---

## `opennavicat plugin`

Plugin install, trust & lifecycle

### `opennavicat plugin disable`

Disable a plugin without uninstalling it.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `plugin_id` | string | yes | Plugin id |

### `opennavicat plugin enable`

Enable a disabled plugin.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `plugin_id` | string | yes | Plugin id |

### `opennavicat plugin info`

Show manifest, permissions and trust record of an installed plugin.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `plugin_id` | string | yes | Plugin id, e.g. com.example.demo |

### `opennavicat plugin inspect`

Show a package's manifest and permissions WITHOUT trusting it.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `package` | string | yes | Path to a .onvpkg file |

### `opennavicat plugin install`

Verify and install a signed plugin package.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `package` | string | yes | Path to a .onvpkg file |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--dry-run` | bool | no | Verify only, write nothing |

### `opennavicat plugin key-add`

Trust a plugin-signing public key.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `public_key` | string | yes | Base64 Ed25519 public key |

### `opennavicat plugin key-list`

List trusted plugin-signing public keys.

_Takes no arguments or options._

### `opennavicat plugin key-remove`

Stop trusting a public key (installed plugins stay installed).

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `fingerprint` | string | yes | Fingerprint to forget |

### `opennavicat plugin keygen`

Generate a new Ed25519 keypair for signing plugins.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--output`, `-o` | string | no | Write the keypair here |

### `opennavicat plugin list`

List installed plugins.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--format`, `-f` | string | no | Output format: table\|json\|csv |

### `opennavicat plugin uninstall`

Uninstall a plugin (refuses while other plugins depend on it).

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `plugin_id` | string | yes | Plugin id to remove |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--force` | bool | no | Also remove dependents |

### `opennavicat plugin verify`

Re-check installed files against the signed manifest digests.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `plugin_id` | string | yes | Plugin id to verify |

---

## `opennavicat policy`

Show, validate and create the access policy

### `opennavicat policy explain`

Explain what the policy allows, in plain language.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--path` | string | no | Policy file (default: discovered) |

### `opennavicat policy init`

Write a commented starter policy for this repository.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--path` | string | no | Where to write it (default: ./.opennavicat) |
| `--force`, `-f` | bool | no | Overwrite an existing file |

### `opennavicat policy show`

Print the policy in force as JSON, including where it came from.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--path` | string | no | Policy file (default: discovered) |

### `opennavicat policy validate`

Parse the policy and exit non-zero if it is unusable.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--path` | string | no | Policy file (default: discovered) |

---

## `opennavicat query`

SQL query execution & natural-language query

### `opennavicat query explain`

Show EXPLAIN plan for a SQL query.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `sql` | string | yes | SQL to explain |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |
| `--format`, `-f` | string | no | Explain format: text\|json |

### `opennavicat query file`

Execute a .sql file.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `path` | string | yes | Path to SQL file |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |

### `opennavicat query history`

Show recent query history.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--limit`, `-l` | int | no | Number of recent queries |

### `opennavicat query nl`

Natural language → SQL → Execute — describe what you want in plain language.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `description` | string | yes | Describe what data you want in natural language |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |
| `--format`, `-f` | string | no | Output format: table\|json\|csv |
| `--show-sql`, `-s`, `--hide-sql`, `-S` | bool | no | Show generated SQL |

### `opennavicat query run`

Execute a SQL statement and display results.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `sql` | string | yes | SQL statement to execute |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name (omit for active) |
| `--format`, `-f` | string | no | Output format: table\|json\|csv |
| `--limit`, `-l` | int | no | Limit result rows (0 = no limit) |
| `--show-sql`, `-s` | bool | no | Show executed SQL |

### `opennavicat query stream`

Execute a query and display results page by page (streaming for large datasets).

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `sql` | string | yes | SQL statement to execute |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name (omit for active) |
| `--chunk-size`, `-n` | int | no | Rows per chunk |

---

## `opennavicat schema`

Database schema management & design

### `opennavicat schema create`

Create a new table from DDL.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Table name (format: db.table) |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--ddl`, `-d` | string | no | CREATE TABLE DDL statement (or use --file) |
| `--file`, `-f` | string | no | SQL file containing DDL |
| `--conn`, `-c` | string | no | Connection name |
| `--preview`, `-p` | bool | no | Only preview, don't execute |

### `opennavicat schema databases`

List all databases on the server.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |
| `--format`, `-f` | string | no | Output format: table\|json\|csv |

### `opennavicat schema design`

AI-powered database schema design — describe requirements, get DDL.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `description` | string | yes | Describe your database requirements in plain language |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name (optional, for deploy) |
| `--deploy`, `-d` | bool | no | Deploy to database after design |
| `--preview`, `--no-preview` | bool | no | Preview before deploy |

### `opennavicat schema diff`

Compare schema between two databases (full structural diff).

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `source` | string | yes | Source database (format: db.table or db) |
| `target` | string | yes | Target database |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name (for both source and target) |
| `--target-conn` | string | no | Connection name for target (default: same as source) |
| `--detail`, `-d` | bool | no | Show column/index/FK level details |

### `opennavicat schema list`

List all tables, views and routines in a database.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `database` | string | yes | Database name |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |
| `--format`, `-f` | string | no | Output format: table\|json\|csv |

### `opennavicat schema show`

Show table/view schema details.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `table` | string | yes | Table name (format: db.table) |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |
| `--ddl`, `-d` | bool | no | Show CREATE TABLE statement |

### `opennavicat schema snapshot`

Dump full schema DDL — useful for git versioning (Database as Code).

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `database` | string | yes | Database name |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn` | string | no | Connection name |
| `--output` | string | no | Output file |

### `opennavicat schema sync`

Synchronize schema from source to target (full structural diff).

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `source` | string | yes | Source database (format: db.table or db) |
| `target` | string | yes | Target database |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--conn`, `-c` | string | no | Connection name |
| `--target-conn` | string | no | Connection name for target (default: same as source) |
| `--apply`, `-a` | bool | no | Apply changes to target |
| `--preview`, `--no-preview` | bool | no | Preview changes before applying |

---

## `opennavicat snippet`

Manage reusable SQL snippets

### `opennavicat snippet add`

Add a new SQL snippet.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Snippet name |
| `sql` | string | yes | SQL text |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--desc`, `-d` | string | no | Optional description |

### `opennavicat snippet list`

List all saved SQL snippets.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--format`, `-f` | string | no | Output format: table\|json\|csv |

### `opennavicat snippet remove`

Remove a SQL snippet by ID.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `snippet_id` | int | yes | Snippet ID to remove |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--force`, `-f` | bool | no | Remove without confirmation |

### `opennavicat snippet show`

Show full content of a snippet by ID.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `snippet_id` | int | yes | Snippet ID |

---

## `opennavicat sql`

SQL dialect translation & optimization

### `opennavicat sql optimize`

Optimize SQL using AST-level transformations.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `sql` | string | yes | SQL statement to optimize |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--dialect`, `-d` | string | no | Database dialect |

### `opennavicat sql translate`

Translate SQL between MySQL and PostgreSQL dialects.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `sql` | string | yes | SQL statement to translate |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--from`, `-f` | string | no | Source dialect (mysql, postgresql) |
| `--to`, `-t` | string | no | Target dialect (mysql, postgresql) |

---

## `opennavicat template`

Community templates & starter projects

### `opennavicat template generate`

Generate a community template file.

**Arguments**

| Argument | Type | Required | Description |
|---|---|---|---|
| `name` | string | yes | Template name (see 'template list') |

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--output`, `-o` | string | no | Output directory |

### `opennavicat template list`

List available community templates.

_Takes no arguments or options._

---

## `opennavicat update`

Check for, download and install updates

### `opennavicat update check`

Check the release feed for a newer version.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--json` | bool | no | Print machine-readable JSON |
| `--allow-prerelease` | bool | no | Accept beta / release-candidate builds |
| `--skip-ignored`, `--include-ignored` | bool | no | Honor the ignored version setting |

### `opennavicat update config`

Show or change program update preferences.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--auto-check`, `--no-auto-check` | bool | no | Check for updates when the GUI starts |
| `--auto-download`, `--no-auto-download` | bool | no | Download an available update in the background |
| `--manifest-url` | string | no | Use a private HTTPS update feed (empty restores default) |

### `opennavicat update download`

Download and verify the update asset for this platform.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--output`, `-o` | string | no | Directory for the downloaded file |
| `--allow-prerelease` | bool | no | Accept beta / release-candidate builds |

### `opennavicat update ignore`

Skip a release in update checks until it is cleared.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--version` | string | no | Version to ignore (default: newest on the release feed) |
| `--clear` | bool | no | Stop ignoring any version |

### `opennavicat update install`

Download, verify and install the newest release.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--yes`, `-y` | bool | no | Do not ask for confirmation |
| `--restart` | bool | no | Relaunch OpenNavicat after replacing the executable |
| `--allow-prerelease` | bool | no | Accept beta / release-candidate builds |

### `opennavicat update status`

Show update configuration, last check and cached download.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--json` | bool | no | Print machine-readable JSON |

---

## `opennavicat workspace`

The .opennavicat directory a repository commits: policy and migrations

### `opennavicat workspace init`

Scaffold the committable workspace: policy + migrations + this README.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--dir` | string | no | Directory (default: nearest .opennavicat) |
| `--force`, `-f` | bool | no | Overwrite an existing policy |

### `opennavicat workspace status`

Report what the workspace holds and whether the audit chain is intact.

**Options**

| Option | Type | Required | Description |
|---|---|---|---|
| `--dir` | string | no | Directory (default: nearest .opennavicat) |

---

_Generated by `scripts/gen_docs.py`; CI fails when this file is stale._
