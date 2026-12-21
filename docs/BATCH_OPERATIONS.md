# Guarded Batch Operations

OpenNavicat's batch planner turns an import, update, delete, or multi-step data
reconciliation recipe into an immutable plan. Nothing touches the database
until the plan has been reviewed and, when policy requires it, approved by a
human. The same engine is used by the CLI, the MCP server, and the AI agent's
planning tools.

## Workflow

```text
recipe ──► plan (validate + checksum + preview rows)
              │
              ├─► preview / show          inspect SQL and row-level errors
              ├─► request approval        when policy requires a human
              └─► apply (approved plan)   guarded execution + snapshots
```

1. **Plan** — validates the recipe, resolves the target connection/engine,
   reads and normalizes the source, generates preview SQL, computes a SHA-256
   checksum, and persists the plan under the local data directory.
2. **Preview** — regenerates the first rows and exact statements so the
   operator can verify column mapping, transforms, SQL dialect, and errors.
3. **Approve** — high-risk writes respect the workspace policy. A pending
   approval is bound to the plan id and checksum, so changes to the plan or
   to a source file invalidate it (`ONV-BAT-004`).
4. **Apply** — runs asynchronously with progress, cancellation, per-row error
   records, audit entries, and optional before-image snapshots for updates and
   deletes.

## Built-in templates

| Template | Purpose |
|----------|---------|
| `data.import` | Read CSV/TSV/JSON/JSONL/XLSX/Parquet, map columns, apply transforms, then insert, upsert, update, or delete rows |
| `user.import` | Upsert users keyed by `id`/`username`; password values are hashed unless `hash_password` is false |
| `relation.bind_parent_student` | Upsert parent/student relations from a roster |
| `notice.add_remove_students` | Add and remove notice recipients in one reviewed plan |
| `agenda.add_remove_students` | Add and remove agenda participants in one reviewed plan |
| `course_plan.update_lessons_sync` | Upsert lessons keyed by `course_plan_id` + `lesson_no` |
| `library.import_books` | Upsert books keyed by ISBN with a column mapping |
| `library.cancel_stocks` | Update book stock rows to a cancelled status by `book_id` |
| `checklist.reconcile_payment` | Update checklist rows with payment status/receipt values |

Inspect a template's fields and example with:

```bash
opennavicat batch templates
opennavicat batch templates --template user.import
```

## Recipe shape

A recipe is JSON or YAML. `rows` can be inline objects; `source` points to a
local file. `mapping` maps **target column → source column**.

```json
{
  "template": "user.import",
  "table": "users",
  "source": "users.csv",
  "keys": ["id"],
  "mapping": {"id": "student_id", "username": "login", "password": "pwd"},
  "transform": {"role": {"type": "constant", "value": "student"}}
}
```

Supported options include `mode` (`insert`, `upsert`, `insert_ignore`,
`update`, `delete`), `keys`/`where` for row identity, `transform`, `batch_size`,
`snapshot`, `on_error`, `guards` (`max_affected_rows`, `require_where`, tenant
scope and allowed tables), and file-import options such as `format`,
`delimiter`, `encoding`, `sheet`, and `header`.

## CLI

```bash
opennavicat batch templates
opennavicat batch plan --conn mydb --file recipe.json
opennavicat batch show <plan-id>
opennavicat batch preview <plan-id> --limit 10
opennavicat batch apply <plan-id>            # prints a pending approval if needed
opennavicat batch apply <plan-id> --approval-id <approval-id> --approver alice
opennavicat batch status <plan-id>
opennavicat batch cancel <plan-id>
```

Use `--json` on any command for machine-readable output. `apply --detach`
returns after the job is queued.

## MCP and AI agent

The MCP server exposes six batch tools: `batch_templates`, `batch_plan`,
`batch_preview`, `batch_apply`, `batch_status`, and `batch_cancel`.
`batch_apply` never grants approval itself; without a valid human approval it
returns `approval-required` with a pending request id.

The AI agent can call `batch_templates`, `batch_plan`, and `batch_status` to
prepare and inspect a plan. It cannot call `batch_apply`; a person must review
the plan, approve it, and execute it from the CLI or MCP surface.

## Guards and failure behavior

- **Plan integrity** — every stored plan carries a checksum over the recipe,
  connection context, and prepared operations. Editing the plan file is
  rejected before execution.
- **Source integrity** — file sources store a SHA-256 digest at plan time; a
  changed or missing file fails with `ONV-BAT-004`.
- **Secrets** — password-like values are masked before plans and previews are
  persisted; user passwords are hashed and never printed.
- **Approval binding** — approvals are scoped to the plan and its checksum, so
  an approval cannot be replayed for a different plan.
- **Row limits** — `max_affected_rows` is enforced during planning/execution to
  prevent accidental mass updates.
- **Snapshots** — update/delete operations can record the matched rows before
  changing them, under the plan's snapshot directory.
- **Errors and cancellation** — per-row failures are recorded with row numbers
  and error codes; a queued or running plan can be cancelled and reports its
  final status.

## Related documentation

- [CLI Reference](CLI_REFERENCE.md) — generated command syntax
- [Security](SECURITY.md) — policy, approvals, and audit
- [UPDATES](UPDATES.md) — program update feed and signatures
