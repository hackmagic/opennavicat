# Changelog

All notable changes to OpenNavicat are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/) and this project adheres to [Semantic Versioning](https://semver.org/).

---

## [0.15.0] - 2026-12-31

### Added

- **Six new database engines** (9 → 15): TiDB, StarRocks and Apache Doris
  (MySQL wire protocol, reusing the MySQL connector), CockroachDB and
  YugabyteDB (PostgreSQL wire protocol, reusing the PostgreSQL connector)
  and Qdrant (a new REST connector for vector databases). All are selectable
  in `conn add --engine`, `conn engines`, DSN parsing and the GUI connection
  dialog through the driver registry.
- **Qdrant connector.** Collections/tables, schema inspection (vector size,
  distance, payload schema), scroll-paginated `SELECT`, vector `SEARCH`,
  `SHOW COLLECTIONS/TABLES`, `DESCRIBE`, and point insert/update/delete by
  id or `WHERE` filter over the Qdrant REST API.
- **Dialect families and connection import.** SQL quoting, schema diff and
  LIMIT/OFFSET handling resolve through dialect families so the new
  MySQL/PostgreSQL-compatible engines inherit their SQL syntax. The Navicat,
  NCX, DataGrip, JDBC, DBX and dbt import mappings understand the new engines,
  and Valkey/Dragonfly/KeyDB/Garnet map to Redis.
- **Extras** `cockroachdb` and `yugabytedb` for `asyncpg`.

### Changed

- README, ROADMAP, driver documentation, CLI reference (English/Chinese) and
  both i18n catalogs updated; dependency matrix regenerated.
## [0.14.0] - 2026-12-30

### Added

- **TLS verification modes.** MySQL and PostgreSQL connections now accept an
  explicit `ssl_mode` (`require`, `verify-ca`, `verify-full`) in the model,
  local SQLite schema (v3 migration), CLI (`--ssl`, `--ssl-mode`, `--ssl-ca`,
  `--ssl-cert`, `--ssl-key`), connection import/export and the GUI connection
  dialog. Profiles using `require` surface a security warning while
  `verify-full` validates both the certificate chain and hostname.
- **Server advisory checks.** New offline rules table for MySQL, PostgreSQL,
  SQLite, Redis and ClickHouse; MCP exposes `check_server_advisories` and
  `server_diagnostics` now reports version advisories. Backup and restore also
  warn when the local `mysqldump`/`pg_dump`/`pg_restore`/`psql`/`mysql`
  client version matches a known advisory.

### Changed

- Raised dependency lower bounds for security fixes: `pymysql` 1.2.4,
  `sqlparse` 0.6.1, `asyncpg` 0.32.0, `duckdb` 1.5.4, and added `pymongo`
  4.18.2 to the `mongodb` extra; `poetry.lock` regenerated.
- Documentation, dependency matrix and version metadata updated to 0.14.0.

## [0.13.0] - 2026-12-21

### Added

- **Guarded batch operations.** New `opennavicat batch` command group
  (`templates`, `plan`, `show`, `preview`, `apply`, `status`, `cancel`) builds
  immutable, checksummed plans for 9 built-in templates: data import/upsert,
  user import with password hashing, parent/student relations, notice and
  agenda add/remove, course-plan lesson sync, library book import, library
  stock cancellation, and checklist payment reconciliation.
- **Plan safety and audit.** Plans validate source SHA-256 digests, row limits,
  tenant guards and workspace policy; high-risk writes require human approval
  bound to the plan checksum. Updates/deletes can capture before-image
  snapshots; execution records progress, row-level errors, cancellation and
  audit entries.
- **MCP and AI-agent surfaces.** MCP adds `batch_templates`, `batch_plan`,
  `batch_preview`, `batch_apply`, `batch_status` and `batch_cancel`; the AI
  agent gets the three planning/read-only tools and cannot execute writes.
- **Batch documentation.** Added `docs/BATCH_OPERATIONS.md` and regenerated the
  CLI reference.

### Changed

- CLI now exposes 19 command groups and 115 executable commands.
- Documentation, dependency matrix and version metadata updated to 0.13.0.

## [0.12.0] - 2026-12-21

### Added

- **Signed program updates for CLI and GUI.** `opennavicat update check|download|install|status|ignore|config`
  reads a signed `latest.json` feed, verifies Ed25519 signatures and SHA-256
  digests, downloads platform binaries with progress and cancellation, and
  replaces frozen executables in place (with a backup and safe restart helper on
  Windows). Source installs receive the matching upgrade instructions instead
  of a binary overwrite.
- **GUI update experience.** Help → Check for Updates opens the update dialog
  with release notes, download progress, install and ignore-version actions;
  startup performs a silent check at most once per 24 hours. Settings expose
  automatic checks and downloads.
- **Update configuration.** `general.auto_update`, `general.auto_download`,
  `update.manifest_url` and `update.ignored_version`, plus the
  `OPENNAVICAT_UPDATE_PUBLIC_KEY` override and documented `OPENNAVICAT_UPDATE_SIGNING_KEY`
  release secret.
- **Release feed automation.** The release workflow generates and signs
  `latest.json` for all six platform assets and publishes it with the GitHub
  Release; `scripts/build_update_manifest.py` supports local verification and
  unsigned development builds.

### Changed

- CLI now exposes 18 command groups and 108 executable commands.
- Documentation adds the update guide and regenerates the CLI reference and
  module dependency matrix.

### Fixed

- Update checks validate manifest URLs as HTTPS and reject malformed or
  downgraded prerelease versions.

## [0.11.0] - 2026-12-20

### Added

- **One tool contract for the MCP server and the AI agent.**
  `open_navicat/mcp/contract.py` derives a JSON Schema from each tool function's
  signature and docstring, so the protocol handshake, the OpenAI `tools` array
  and the docs cannot describe the same tool differently; `contract_errors()`
  fails the build when a tool is missing from one of them.

- **Human approval for AI-initiated writes.** `execute_query` / `execute_command`
  no longer take a `confirm` flag. A write that the tier allows returns
  `ONV-SEC-003` with a pending request id instead of running; a person approves
  it with `opennavicat mcp approvals approve`, and the call only executes when
  repeated with that `approval_id`. An approval is bound to the connection, the
  statement's SHA-256 fingerprint and an expiry, and is single-use.

- **Policy as code, shared by CLI, GUI and MCP.** `.opennavicat/policy.json`
  (discovered upward, or `$OPENNAVICAT_POLICY`) sets the default and maximum
  tier, read-only databases, denied tables, which risks need approval, row and
  timeout limits and result masking. Unknown keys, tiers or versions fail closed
  with `ONV-SEC-002`. Manage it with `opennavicat policy show|explain|validate|init`
  and validate it in CI.

- **Tamper-evident audit trail.** Every tool call, including refusals, is written
  to a hash-chained SQLite log with the actor, policy decision, approver, row
  counts, duration and redacted error. Read it with
  `opennavicat audit list|show|verify|export`; `verify` reports the first event
  whose hash or predecessor link no longer matches.

- **Tools for understanding a database before writing SQL**: `search_schema`,
  `describe_relationships`, `explain_query` (read-only statements only, since
  `EXPLAIN ANALYZE` really executes) and `server_diagnostics` (sessions, lock
  waits, version — one failing section does not hide the others).

- **Denied tables stay invisible.** `list_tables` and `describe_table` omit or
  refuse tables the policy denies, so a denied name cannot leak through metadata.

- **Reviewable migrations.** `opennavicat migrate plan` writes
  `.opennavicat/migrations/<id>.sql` plus a JSON sidecar carrying the checksum and
  a per-statement risk classification. `review` shows exactly what a person is
  approving; `apply` recomputes the checksum and refuses to run a file that
  changed since, refuses a second apply, obeys the same policy as MCP, stops at
  the first failing statement and records what it managed to do. `rollback` runs
  the `--down-file` written at plan time.

- **Git-native workspace.** `opennavicat workspace init` scaffolds
  `.opennavicat/` (policy template, `migrations/`, and a README explaining what
  is committable), and `workspace status` reports the policy, migration count,
  pending approvals and whether the audit chain is intact. The live approval
  queue and audit trail stay in the user config directory, so they never become
  part of a commit.

- **Desktop security panel.** The GUI's *Tools → Security & Governance* panel
  adds the human side of the contract as tabs: approve or deny pending requests
  (with the statement, risk, reasons and expiry in front of you), read the
  policy in force, verify and export the audit chain, and apply or roll back a
  reviewed migration against the open connection.

- **The AI agent runs SQL through the gate, not around it.** `execute_sql` is
  executed by the same MCP tool layer an external client uses, so a statement
  the agent writes is rated by the policy, needs a human approval when the risk
  requires one, and lands in the audit trail. Reads run at the default tier; a
  statement that needs confirmation escalates to `full` only after the caller
  confirms, and a refusal comes back as data the model can react to.

- **Journaled agent runs and chat history.** Agent runs, their tool calls,
  results and answers are written to `ai_agent_runs` / `ai_agent_events`; a run
  left `running` by a killed process is marked interrupted on the next start,
  and chat history lives in the same database instead of the settings file.

- **Provider-agnostic LLM transport.** `services/ai_llm.py` splits the
  OpenAI-compatible SDK path, native Ollama `/api/chat` and an arbitrary
  OpenAI-compatible URL into adapters that share error classification
  (auth / rate limit / timeout / server), exponential backoff with
  `Retry-After`, streaming and a cancellation token. DeepSeek falls back to its
  own endpoint and `DEEPSEEK_API_KEY` when the settings still name OpenAI.

- **Versioned local stores.** The approval queue, audit log, AI journal and
  settings database now carry `PRAGMA user_version` and run migrations, so a
  future schema change upgrades in place instead of failing on an old file; a
  database written by a newer build is refused with a clear message.

- **Atomic settings writes and corrupt-file recovery.** Settings are written to
  a temporary file and renamed, the document is validated against a schema of
  defaults, and an unreadable file is copied aside before defaults are restored
  instead of being silently discarded.

- **A versioned plugin API.** `plugin.json` declares `plugin_api_version`
  (`"1.0"`); a plugin built for another major is refused at install time rather
  than imported and left to fail inside a hook. Plugin imports, `on_load`, the
  hooks and `on_ready` run on their own thread with a timeout, so a hung
  third-party plugin is recorded in `load_errors` and skipped instead of
  freezing start-up.

- **A single GUI coroutine bridge.** `open_navicat/ui/async_runner.py` is now
  the only place the GUI reaches the connection pool's loop (`run_sync`) or
  moves work to a worker thread (`call_async` / `AsyncCall`, results delivered
  by Qt signals). It replaces ~90 inline `_get_loop().run_until_complete(...)`
  calls and the cross-thread `QTimer.singleShot` in the AI copilot.

- **Feature flags in one place.** `open_navicat/flags.py` parses every
  environment switch with one rule (unset → default, recognised word → on/off,
  anything else → default plus a warning) and owns
  `OPENNAVICAT_AI_DEBUG` and `OPENNAVICAT_LAZY_CLI`.

- **Lazy CLI start-up.** `opennavicat <group> ...` now imports only the group it
  runs: `--version` answers in 0.04 s and a group's help in ~0.25 s instead of
  ~0.39 s. Unknown groups, root options and `gui` still go through the full
  application, and `scripts/gen_docs.py` keeps reflecting `cli/app.py`.

### Changed

- `opennavicat mcp serve` reads the policy and clamps `--access` to its
  `maxTier`; `session_status` reports the policy source, the effective ceiling
  and the pending approval count so a client can see why it was capped.

- Plugin hooks are only invoked when a plugin actually overrides them. A plugin
  that declares nothing is no longer told it lacks `notification.send` for a
  no-op default it never wanted, and a hook returning something other than a
  mapping is reported by name instead of as an `AttributeError`.

- `docs/CLI_REFERENCE.md` is generated from the Typer app and checked in CI and
  pre-commit, next to the module dependency matrix. New static gates reject a
  `t("literal")` key missing from either catalog, a manifest field the plugin
  host does not implement, and a documented hook the manager never wires.

### Fixed

- **Locking reads and executable comments are no longer reads.**
  `SELECT ... FOR UPDATE`, `FOR SHARE`, `FOR NO KEY UPDATE`, `FOR KEY SHARE` and
  `LOCK IN SHARE MODE` are rated high-risk, because they block other sessions;
  MySQL's `/*! ... */` comment, whose body the server executes but `sqlparse`
  treats as a comment, now escalates the whole batch to high-risk.

- **Result masking no longer treats booleans as integers.** `True` in a phone
  column came back as `"xxxx"`; booleans pass through untouched while integer
  identifiers keep their masked shape.

- **`policy show --json` output validates again.** `source` is presentation
  metadata, so `parse_policy()` ignores it instead of rejecting the document as
  containing an unknown key.

- **The MCP gate can see a live session's engine and database.** Connectors
  expose `info`, so dialect-specific classification, the read-only database
  list and the audit row's database name are no longer empty for a real
  connection (only for a saved profile).

## [0.10.2] - 2026-12-15

### Fixed

- **“Run all” in the SQL editor now requires confirmation for dangerous
  statements.** The whole script is checked before any statement runs, matching
  the single-statement execution path.

- **Queries no longer leak cached results across databases.** Cache keys use
  the selected database, database switches and write statements invalidate
  entries correctly, and concurrent read-back cannot repopulate stale data.
  In-flight write invalidation also covers `USE`, `SET`, comments and
  `WITH ... DELETE`.

- **SQL execution no longer freezes the GUI or ignores cancellation.** Queries
  run on a worker thread with cancellation, and database switching is handled
  by the connector rather than a hard-coded MySQL `USE` statement. The
  PostgreSQL connector now follows the explicitly selected database.

- **Schema sync comparison renders its result.** Renamed loop variables no
  longer shadow the translation function and raise `UnboundLocalError`.

- **View data preview works again.** The designer no longer passes the
  unsupported `database` argument to `BaseConnector.execute`.

- **AI Agent SQL confirmation now fails closed.** A required confirmation with
  no callback is rejected instead of silently executed.

- **CSV and TSV exports neutralise spreadsheet formulas.** Text cells starting
  with `=`, `+`, `-`, `@`, a tab or a carriage return are prefixed with an
  apostrophe, while numeric values remain numeric.

### Security

- **Local password encryption no longer relies on a predictable machine name.**
  New values use `enc:v2:` with a random master key stored in the operating
  system keyring when available, or in a user-private key file as a fallback.
  Legacy plaintext and `enc:v1:` values are migrated automatically while
  retaining read compatibility for the old format.

### Changed

- **CI now runs type checking and the complete pre-commit suite.** Ruff and
  mypy findings were resolved across the codebase, the dependency matrix was
  refreshed, and the matrix generator now agrees with the end-of-file hook.
  Existing files were mechanically reformatted with `ruff-format` as part of
  making the repository-wide pre-commit gate pass.

## [0.10.1] - 2026-12-11

### Fixed

This release is the outcome of a full-project code-quality audit: every module
was reviewed, and the defects below were reproduced before the fix and are now
covered by regression tests.

- **The table grid mixed a type icon into the column name.** Every consumer
  that read the header text — commit, sort, copy, the column manager, the saved
  view profile — got `"Abc name"` instead of `name`, so the generated SQL
  referenced a column that does not exist. All of them now go through one
  identifier accessor, and saving a view profile no longer crashes.

- **The SQL preview did not show what the commit would do.** The preview
  planned the raw edit stack while the commit merged it first, so a preview of
  two edits in one row showed one statement while the commit wrote two.

- **The SQL editor executed twice after "stop",** and raised on every cursor
  move and every repaint: `QTextEdit` was imported from `QtGui` (it lives in
  `QtWidgets`), `selectedTexts()` was called on a `QPlainTextEdit` (which has
  `selectedText`), and a `QTextBlock` was asked for a `boundingRect` it does
  not have.

- **SQL Server never ran `USE`, and ClickHouse batch writes never wrote.** The
  `USE` statement was handed to a thread executor as if it were synchronous,
  and the ClickHouse driver was given a whole `INSERT` statement where it
  expects a table name — the error was then swallowed and reported as "0 rows
  inserted".

- **Restoring a backup crashed, and then deleted the backup.** The restore path
  called the connector API wrongly (a `TypeError` on every restore), and the
  "is this a temporary file?" test compared a normalised path against the raw
  argument, so it always concluded the user's own backup was a temporary file.
  Dumps are now written to a temporary file and moved into place atomically.

- **Comparing PostgreSQL tables never worked — and reported "in sync".** The
  PostgreSQL branch used MySQL's `%s` placeholders, so every metadata query
  failed; the failure was swallowed into an empty result and the CLI printed
  "✓ Tables are in sync!". A failed query is now an error, and the comparison
  refuses tables without a primary key instead of matching them on the first
  column (which merged rows and wrote wrong data).

- **An incremental sync would delete the target's history.** The increment
  filter was applied to the source only, so every historical row of the target
  looked like a row to delete.

- **Every MCP call failed.** The local configuration database was opened on the
  importing thread while the MCP server runs its tools on a worker thread, so
  SQLite refused every access ("SQLite objects created in a thread can only be
  used in that same thread"). The store is now shared safely between threads.

- **Closing the GUI hung the process.** An open connection keeps a non-daemon
  worker thread alive (aiosqlite) and CPython joins those *before* running
  atexit handlers, so the window closed and the process stayed alive. The
  connection pool is now closed when the window closes and when the app exits.

- **The AI agent's second tool call was always rejected.** The tool message
  carried no `tool_call_id` and the assistant message carried no `tool_calls`,
  so OpenAI-compatible endpoints answered 400 and the agent stopped after its
  first tool call.

- **The confirmation prompt could be walked straight past.** Only the first
  statement of a script was classified and unknown statements were treated as
  harmless, so `GRANT`, `LOAD DATA`, `CALL` and `SELECT 1; DROP TABLE users`
  ran without a prompt. The whole script is classified now and anything that
  cannot be proven read-only asks first — in the CLI and in the GUI editor too.

- **Credentials leaked into logs.** `redis://:password@host`, passwords
  containing `@`, JSON `"password"` fields and `access_token=` were not
  redacted at all; the stored ciphertext is masked too now.

- **MySQL and PostgreSQL ignored "Use SSL".** Both profiles sent the password
  and every result set in clear text even with SSL ticked.

- **A cell containing `[active]` disappeared from the CLI output.** Database
  values were handed to Rich as markup, so they were swallowed as style tags.

- **`data export --limit 10` wrote 1000 rows,** and the import/export wizard
  opened with an empty database and table, so it could only ever fail. The
  wizard now has a real "select database and table" step, pre-filled from the
  object browser.

- **The data transfer drove the GUI's event loop from its worker thread.**
  asyncio loops belong to the thread that runs them, so a transfer and a query
  at the same time could break the connection. The transfer now owns its own
  event loop and its own connectors.

- **Smaller ones, also fixed:** DuckDB dropped its bound parameters and
  violated the connector contract; SQLite lost the rows of a `WITH` query or an
  `INSERT ... RETURNING`; the SSH tunnel reported an `AttributeError` instead of
  the real reason and only accepted RSA keys; MongoDB URIs did not encode
  credentials; "Copy URI" lost the SSL flag, the charset and the timeout;
  `ai config --api-key` never reached disk; `mysqldump` put the password on the
  command line; the schema sync dropped tables in an order that broke foreign
  keys and missed renamed indexes and changed column defaults.

### Security

- **Database and SSH passwords are encrypted at rest.** They were stored in
  clear text in `connections.sqlite`, even though the project shipped a Fernet
  helper for exactly this. Stored values now carry an `enc:v1:` marker, and
  existing plain-text rows are migrated in place when the database is opened.
  The key lives next to the database (`%APPDATA%/OpenNavicat/data/.machine_key`),
  which protects against a copied configuration folder but not against someone
  who already has access to your user account. The documentation now says so
  instead of claiming the system keychain is used.

## [0.10.0] - 2026-11-23

### Added

- **Connection import from six third-party tools**, matching what DBX offers so
  switching from a commercial client no longer means retyping dozens of
  profiles. `services/connection_import.py` gained parsers for DBX `.dbx`
  exports, DataGrip `dataSources.xml`, RedisDesktopManager JSON and Another
  Redis Desktop Manager `.ano`, alongside the existing DBeaver and Navicat
  readers, and the sidebar grew an "Import/Export" dropdown with one entry per
  source plus "Export Connections".

  The format is detected from a file's *content*, never its extension: all
  these tools write `.json`/`.xml`. That is also how one real bug surfaced —
  an Another-RDM export (`{connections: [...], groups: [...]}`) was being read
  as a DBeaver file, because DBeaver's own `connections` section is always an
  id-keyed object. `--format`/the explicit menu entries override detection when
  a file is ambiguous.

- **DBX's passphrase-protected exports are genuinely decrypted.** DBX publishes
  its envelope (PBKDF2-HMAC-SHA256, 100k rounds, AES-256-GCM), so a passphrase
  the user already knows is enough to recover the passwords inside. Every other
  source keeps to one honest rule: its encrypted password is *not* recovered,
  the field is left blank and a note says so, rather than importing a blob that
  would fail authentication later with a confusing error.

- **DataGrip import resolves engines from three signals** — `<driver-ref>`, the
  JDBC subprotocol, then `<database-info product>` — and parses the URL shapes
  that actually differ: PostgreSQL/MySQL, SQL Server's `;databaseName=`, and
  Oracle's two legacy forms (`@host:port:sid`, `@//host:port/service`).
  `dataSources.local.xml` is auto-discovered for user names, `group` becomes a
  connection group, and DataGrip's `$USER_HOME$` macro expands to this machine's
  home so a SQLite path stays usable.

- **Imported profiles keep their SSH tunnel, TLS paths and group**, not just
  host/port/user/database; `save_imported()` now takes an injectable `store` so
  tests never touch the real profile database.

### Fixed

- **The GUI import handler could block forever under test.** It imported
  `QMessageBox` inside the method, shadowing the module-level symbol a test
  patches, so a real modal dialog opened and the suite hung. Both dialogs are
  now module-level symbols.

- **A refused import reported `ONV-QRY-001` (query failed).** The problem is
  with the file — unknown format, wrong passphrase, unsupported driver — so it
  now reports `ONV-CFG-001` (invalid configuration) instead of sending the user
  looking at a query that never ran.

- **Offline dependency audit** (`scripts/audit_offline.sh`). Runs `osv-scanner`
  against a local OSV database, so an air-gapped runner can answer the same
  question as `pip-audit` without sending the dependency list anywhere, and
  the same lockfile always yields the same verdict. Pass `--no-download` to
  guarantee no network access; `--refresh` updates the cached database (the
  PyPI set is ~37 MB). Wired into `security-audit.yml` as a non-blocking
  second opinion, with `pip-audit` remaining the gate.

  It scans the exported requirements set rather than `poetry.lock` on
  purpose: the lockfile carries optional extras that are switched off
  (`urllib3` only arrives with `clickhouse`) and dev-only tooling, so scanning
  it reported 78 findings for a tree that is actually clean.

### Fixed

- **Both dependency audits passed a flag that does not exist.** `0.9.4`
  "fixed" a false audit failure by adding `--with-markers` to `poetry export`,
  but `poetry-plugin-export` has never had that option, so the step died on
  `The option "--with-markers" does not exist` before `pip-audit` ever ran —
  trading one non-report for another. The flag is gone from `ci.yml` and
  `security-audit.yml`. Markers were never actually missing: the plugin
  already writes them by default, and all 62 exported lines carry their
  `python_version` gate.

- **`certifi` 2026.6.17 carried PYSEC-2026-4320.** With the audit running
  again, it reported a real advisory: eight eMudhra intermediate CAs chaining
  to `emSign ECC Root CA - G3` had their private keys compromised, so
  `certifi` could validate attacker-issued certificates. Bumped to
  2026.10.23 (note: 2026.10.18 removed *all* emSign roots and 2026.10.19
  restored the unaffected ones, so 2026.10.19+ is the correct floor).

## [0.9.7] - 2026-10-30

### Changed

- **PyPI publishing now runs inside the release workflow.** Every attempt to
  chain it (`release: published`, then `workflow_call`) failed: the former
  never fired because the Release is created with `GITHUB_TOKEN` (whose
  triggered runs GitHub suppresses), and the latter aborted with a logless
  `startup_failure`. The `pypi` and `docker` jobs are now inline in
  `release.yml`, so a tag push publishes end to end in one observable run.
  `publish.yml` remains only as a manual re-publish escape hatch.

0.9.4 is confirmed live on PyPI (wheel and sdist), which verifies that the
environment-scoped token was the other real blocker.

## [0.9.4] - 2026-10-30

### Fixed

- **PyPI publishing was never triggered at all.** The publish workflow
  listened for `release: published`, but the Release is created by
  `release.yml` using the repository `GITHUB_TOKEN`, and GitHub suppresses
  workflow runs caused by that token (to prevent recursion). The publish
  workflow therefore never ran, which is why PyPI remained on an old
  version regardless of how many tags were pushed. `release.yml` now calls
  `publish.yml` directly via `workflow_call`, and the caller grants the
  `packages: write` permission the container job needs.
- **CI security audit failed without reporting a vulnerability.**
  `pip-audit` exited before producing a report. The trigger was originally
  believed to be dropped `python_version` markers, so both audit workflows
  were changed to export with `--with-markers` — an option the export plugin
  does not have. That made the step fail harder, on the unknown flag itself.
  See [Unreleased] for the actual fix.

## [0.9.3] - 2026-10-30

### Fixed

- **PyPI publishing could never succeed.** The `PYPI_API_TOKEN` secret was
  stored in a GitHub *environment* named `PYPI_API_TOKEN`, but the publish
  job never declared that environment - and a job only receives an
  environment's secrets when it declares it. `secrets.PYPI_API_TOKEN`
  therefore resolved to an empty string and the upload failed
  authentication. The job now declares `environment: PYPI_API_TOKEN`.
- **The Docker image could not build.** The Dockerfile ran
  `pip install open-navicat`, which can only install a version PyPI actually
  has; while publishing was broken that pulled an old release or failed
  outright. It now builds the wheel from the checked-out tree, so the image
  always matches the commit that triggered it. `.dockerignore` no longer
  excludes `pyproject.toml`, `poetry.lock`, `README.md` and `LICENSE`, which
  are build inputs the wheel cannot be produced without.

## [0.9.2] - 2026-10-30

### Fixed

- **Packaged builds emitted incomplete DDL.** The frozen binary cannot see a
  `pg_dump` that lives outside its PATH, so the catalog-reconstruction
  fallback was in practice the only implementation - and it emitted bare
  columns only, dropping the table's sequence, indexes, foreign keys and
  CHECK constraints. It now builds the full statement set in dependency
  order (sequence, table, OWNED BY, indexes, foreign keys), verified by
  executing the output on a live server and comparing the resulting
  structure against the original.
- Release notes published `pip install open-navicat==v0.9.1`; a version in
  a requirement must not carry the `v` prefix.

## [0.9.1] — 2026-10-30

PostgreSQL was the least-tested engine and it showed: a table list could render
empty while the database was full, and a structure copy could report success
without creating a single table. All of this was found by running every feature
against a live PostgreSQL 18.6 rather than by reading code.

### Fixed

**PostgreSQL metadata (the reported empty table list)**

- `list_tables` / `list_views` / `list_routines` / `list_triggers` ignored the
  `database` argument and always read the pool's own database, so every node in
  the object tree showed the same list. They now open a session per target
  database and read the correct catalogs.
- Only schema `public` was visible. All non-system schemas are listed now, and
  objects outside `public` are shown as `schema.name`.
- `list_tables_with_info` was not overridden, so the Table List grid rendered
  blank metadata. It now reports real on-disk size (`pg_total_relation_size`)
  and access method (`pg_am`).
- `get_table_info` hard-coded schema `public`. It accepts `schema.table` and
  resolves a bare name server-side through `search_path` via `to_regclass`.

**Cross-database references**

- `quote_qualified` emitted `"database"."table"` for PostgreSQL, which the
  server rejects outright (*cross-database references are not implemented*).
  PostgreSQL now qualifies by schema only; every other engine is byte-identical.
- A **bare** name is deliberately left unqualified: forcing `"public"` was
  measured to break tables reached through a custom or `"$user"` search_path.

**Queries and DDL**

- `execute_many` raised `AttributeError: 'NoneType' object has no attribute
  'split'` on every call: asyncpg's `executemany` returns `None`, not a command
  tag. Bulk writes were reported as failed after succeeding.
- Multi-statement DDL could not be executed at all — `prepare()` rejects it with
  *cannot insert multiple commands into a prepared statement*. Add a
  quote/comment/dollar-quote-aware splitter and route scripts to the simple-query
  protocol. This is what made structure copy and pg_dump output usable.
- `EXPLAIN FORMAT=JSON` is MySQL-only syntax; PostgreSQL answered *syntax error
  at or near "FORMAT"*. Plans are now requested in each engine's own spelling.
- `get_create_table_sql` called `pg_get_tabledef`, a pgAdmin helper that does
  **not exist** in PostgreSQL, so "copy DDL" always yielded a placeholder
  comment. It now uses `pg_dump` (with the table's owned sequences, which a
  `-t name` pattern alone omits) and rebuilds from the catalog as a fallback.

**Data and metadata correctness**

- Foreign-key actions were always reported as `NO ACTION`: PostgreSQL's
  `"char"` columns come back from asyncpg as **bytes** (`b'c'`), which matched
  no lookup key. `ON DELETE CASCADE` now reads correctly.
- Row counts showed 0 for any table that had never been `ANALYZE`d
  (`reltuples = -1`). Unanalyzed tables now fall back to a real `COUNT(*)`.
- Cross-schema copies failed with *schema "sales" does not exist*; the target
  schema is created first. A failed structure copy is now reported instead of
  silently counting as success.

**Other**

- `conn add` with an existing name created a new row every run, because
  profiles were keyed by a randomly generated id. Saving is now keyed by name;
  one local database had accumulated 189 duplicate entries.

### Changed

- Optional drivers and `paramiko`/`cryptography` are imported lazily, so a CLI
  invocation no longer loads every connector it does not use
  (`import open_navicat.dal`: 0.114 s, zero heavy drivers loaded).

## [0.9.0] — 2026-10-18

> Note: the MongoDB/Redis work below was previously listed under `[0.8.0]`, but
> it landed in `4c5c6fb`/`3a94cf8`, *after* the `v0.8.0` tag (`c1092ce`). The
> `v0.8.0` release shipped only the Phase 6 items, which are now listed under
> their own heading.

### Added
- MongoDB connector (async motor driver, schema inference from documents)
- Redis connector (async redis.asyncio driver, key browsing + basic commands)
- Both as optional extras: `pip install open-navicat[mongodb,redis]`
- Connection dialog + CLI: engine selection for MongoDB/Redis
- SQL Server, ClickHouse and Oracle connectors, each an optional extra
- Driver-layer refactor: `BaseConnector` contract, `DRIVER_REGISTRY`, DSN
  parse/format — adding an engine is one registry row plus one connector module
- Unified `NavicatError` (`code`/`stage`/`recoverable`/`retryable`, redacted at
  construction so credentials cannot reach logs)
- Streaming import (CSV, TSV, JSON, JSONL, XLSX, Parquet) and export (CSV,
  TSV, JSON, Markdown, XLSX, SQL) with format detection, delimiter sniffing
  and batched iteration
- Cross-engine SQL layer: identifier quoting, `OFFSET/FETCH` limit clauses,
  dependency-ordered schema-diff scripts, statement classification
- Migration pipeline with dry-run planning and per-column type coercion
- Plugin platform MVP: signed `.onvpkg` packages (Ed25519), 14-permission
  catalog with deny-by-default hooks, install/enable/disable lifecycle
- MCP server package (`open_navicat/mcp/`) behind the optional `[mcp]` extra
- Query budget: explicit timeout/cancel racing, write-aware cache invalidation

### Changed
- `conn add` command: new `--engine/-e` option
  (mysql|postgresql|sqlite|mongodb|redis|sqlserver|clickhouse|oracle)
- `ConnectionPool` routes by registry lookup instead of `if/elif` branches
- Optional drivers bumped for Python 3.13/3.14 wheels: `asyncpg` 0.31,
  `clickhouse-connect` 0.10, `oracledb` 3.3, `pytest-asyncio` 1.4
- CLI grew from 59 to 79 commands across 12 command groups, plus the `init`
  wizard and an `ask` alias for `ai`
- i18n grew from 1282 to 1383 keys (zh_CN / en_US, key-symmetric)

### Fixed
- Unknown/legacy theme names no longer crash the GUI at startup (issue #1)
- Connection failures now surface the real cause and an install hint instead of
  a bare "Could not connect to the server." (issue #2)
- Release binaries were built with a bare `poetry install`, so published
  executables contained **no optional driver at all** — PostgreSQL could not
  connect. Build and test now use `--all-extras`, and both PyInstaller specs
  declare the drivers as hidden imports
- `DuckDBConnector` skipped `super().__init__()` and crashed on its own failure
  path; `is_installed()` probed the wrong name
- Saved connections lost their engine on reload (no `engine` column)
- Flaky `test_generate_nullable_can_be_none` (mocked `random.random`)

### Build
- CI and release matrices install all extras; Python 3.13 and 3.14 are green
- macOS builds no longer fail: PyInstaller's contributed `hook-pyodbc.py`
  imports the extension at analysis time, and the macOS pyodbc wheel links
  against Homebrew's unixODBC, which the runner does not have. A local
  `hooks/hook-pyodbc.py` (empty `hiddenimports`) now takes priority over it
- Corrected the documented binary sizes, which had been off by ~3×: measured
  v0.9.0 assets are CLI 50.6 MB / GUI 90.6 MB on Windows x64 (not ~15 MB /
  ~120 MB), 51.3 MB / 79.8 MB on macOS arm64, and 86.0 MB / 146.9 MB on Linux
  x64 — the DuckDB manylinux wheel alone is 20 MB versus 12 MB on Windows
- Excluded dev-only packages (`mypy`, `setuptools`, `pytest`, …) from the CLI
  build, saving ~1.4 MB

## [0.8.0] — 2026-07-10

### Added
- FilterPanel with 16 operators, multi-condition AND and NOT negation
- Transaction control toolbar (Begin/Commit/Rollback)
- Cell editor dialog for long text and JSON
- Column type icons in the data grid
- Empty-table action plus a maintenance submenu
  (CHECK/OPTIMIZE/REPAIR/ANALYZE)
- Create a BI workspace from the table context menu
- SQL editor: line numbers, code folding (BEGIN/END), bracket highlighting
- Import formats: dBase (`*.dbf`), MS Access (`*.mdb`/`*.accdb`), Paradox
  (`*.db`)
- `DataGeneratorService` with 30+ pattern matchers and a
  `--method auto|ai|pattern` CLI option
- `AutoRecoveryService` (30 s auto-save), favorites, multi-window management
  (Ctrl+Tab), table view profiles, tab behavior configuration, telemetry toggle

### Fixed
- Flaky `test_generate_nullable_can_be_none` (mocked random.random)

## [0.7.0] — 2026-07-06

### Added
- Connection grouping/folders with display colors
- Table right-click menu: profile, share URI, desktop shortcut, permissions
- SQL autocomplete (information_schema-based)
- BI Dashboard with self-drawn charts (no external libs)
- ER Model Designer (conceptual/logical/physical levels)
- Object Designer (table/view/procedure/event/trigger)
- AICopilot sidebar with `!sql` execution and schema viewing
- QueryBuilder widget (visual drag-and-drop)
- Data dictionary with HTML/PDF export
- Condition formatting & foreign key picker in TableViewer
- Cloud database discovery (scan local connections)
- Backup history persistence (SQLite)
- i18n: zh_CN + en_US (1282 keys, zero hardcoded strings)
- 30 UI module import tests + 6 service module tests
- Multi-platform PyInstaller builds (Win/Mac/Linux, CLI + GUI)

### Changed
- Unified entry point: `opennavicat` (CLI) / `opennavicat gui` (GUI)
- Version metadata centralized in `__init__.py`
- AsyncPG made optional (`[postgresql]` extra)
- PySide6 packaging: precise Qt module selection (~120 MB → smaller)

### Fixed
- conftest.py: conditional PySide6 mock for pytest-qt compatibility
- Dropped Python 3.10 from CI (EOL, PySide6 6.11+ no longer ships for it)
- All stub implementations completed (4 items)
- Window geometry restore, theme selector, dialog i18n
- Packaging: hidden-imports for theme modules, Qt DLL collection

## [0.3.1] — 2026-07-02

### Fixed
- aiomysql 0.3.0, cryptography 48.0.0, paramiko 5.0.0 CVE fixes
- PyInstaller --windowed for headless EXE
- Schema migration for conn_group column

## [0.3.0] — 2026-07-01

### Added
- AI features: NL2SQL, query optimization, explain, fix, data generation
- AI ReAct agent with Schema RAG and chat history (SQLite)
- AI: data quality analysis, anomaly detection, SQL review
- Model Designer with conceptual/logical/physical levels
- Schema sync & data sync (MySQL ↔ PostgreSQL)
- AutomationService (APScheduler: backup/query/sync)
- Snippet service with variable substitution
- SQL formatter/generator utilities
- Full i18n framework (JSON-based)
- 16 integration tests (MySQL 8.0 + PostgreSQL 16 via testcontainers)

### Changed
- AsyncPG moved to optional `[postgresql]` extra
- Refactored backup commands to use BackupService
- Removed open_navicat_rs (Tauri version) — forked separately

## [0.2.0] — 2026-06-30

### Added
- SQLite connector (aiosqlite)
- MySQL/PostgreSQL integration tests
- Documentation: architecture, data flow, AI module, development guide

## [0.1.0] — 2026-06-29

### Added
- Initial release
- MySQL/MariaDB + PostgreSQL connectors
- CLI: connection management, query, schema, data, backup
- Basic GUI (PySide6) with object browser, SQL editor, table viewer
- SSH tunnel support (asyncssh)
- Connection pooling, metadata caching
- Output formatting (table/json/csv/markdown)
- CI/CD: GitHub Actions, multi-platform builds
- 80 unit tests
