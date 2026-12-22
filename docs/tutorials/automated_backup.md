# Tutorial 3: Scheduled Backups + Automated Operations

**Goal:** Configure scheduled database backups and scheduled SQL query monitoring, and set up AI anomaly detection.

---

## 1. Create Backup Jobs

```bash
# Create a daily backup at 3 AM
opennavicat backup schedule --name daily-backup --conn prod --cron "0 3 * * *" --retain 7

# Create a weekly full backup
opennavicat backup schedule --name weekly-full --conn prod --cron "0 5 * * 0" --compress
```

## 2. View Scheduled Jobs

```bash
# List all jobs
opennavicat backup jobs

# View details of a specific job
opennavicat backup jobs --name daily-backup
```

## 3. Create a SQL Monitoring Job

Use the AI to generate a monitoring query:

```bash
opennavicat ai ask "write a SQL query to find long-running transactions and deadlocks in MySQL"
```

Configure the resulting SQL as a scheduled job (via the GUI Scheduler panel or by calling it directly):

```bash
opennavicat query run "SELECT * FROM information_schema.INNODB_TRX WHERE TIME_TO_SEC(TIMEDIFF(NOW(), trx_started)) > 60"
```

## 4. AI Anomaly Detection

```bash
# Analyze anomalous data in the orders table
opennavicat ai anomaly orders total --conn prod

# Data quality check
opennavicat ai data-quality users --conn prod
```

## 5. Restore Drill

```bash
# List available backups
opennavicat backup list

# Restore into the test environment
opennavicat backup restore --backup-id weekly-full-20260706 --conn prod-restore
```

## 6. One-Click Export of the Configuration as a Script

In the GUI:
1. Set up the backup, sync, and monitoring jobs
2. Open the **CLI Commands** panel at the bottom
3. Click **Export Script** → save as `.sh` or `.ps1`
4. Integrate the script into your CI/CD pipeline

---

## Outcome

- ✅ Zero-code configuration of scheduled backups
- ✅ Automated monitoring + AI anomaly detection
- ✅ Exportable operations scripts
- ✅ Fully repeatable disaster-recovery workflow
