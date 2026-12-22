# Automation Scheduling Module Detailed Design

> Module: automation_service

## 1. Feature Description

Execute database management tasks on a schedule, such as backups, data transfer, SQL queries, data synchronization, import/export, and more.

## 2. Task Types

| Task | Description |
|------|------|
| Backup | Scheduled mysqldump, with optional email delivery |
| Query | Scheduled SQL execution, results can be exported/emailed |
| Transfer | Scheduled data migration across databases |
| Sync | Scheduled structure/data synchronization |
| Generate | Scheduled test data generation |
| Dictionary | Scheduled data dictionary PDF generation and export |
| Import/Export | Scheduled file import or export |

## 3. Scheduling Engine

Uses APScheduler:

```python
from apscheduler.schedulers.qt import QtScheduler
from apscheduler.triggers.cron import CronTrigger

scheduler = QtScheduler()

# Back up daily at 2 a.m.
scheduler.add_job(
    backup_job,
    CronTrigger(hour=2, minute=0),
    args=[connection_id, output_dir],
    id="daily-backup",
)
```

## 4. Job Store

SQLite stores the job configuration:

```sql
CREATE TABLE automation_jobs (
    id           TEXT PRIMARY KEY,
    name         TEXT NOT NULL,
    job_type     TEXT NOT NULL,  -- backup/query/transfer/sync/import/export
    connection_id TEXT NOT NULL,
    config       TEXT NOT NULL,  -- JSON: task-specific parameters
    cron_expr    TEXT NOT NULL,  -- cron expression
    enabled      INTEGER DEFAULT 1,
    notify_email TEXT DEFAULT '',
    created_at   TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    last_run     TIMESTAMP,
    last_status  TEXT             -- success/failed
);
```
