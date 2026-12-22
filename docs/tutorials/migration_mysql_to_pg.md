# Tutorial 2: Database Migration MySQL → PostgreSQL

**Goal:** Migrate a MySQL database's schema + data to PostgreSQL.

---

## 1. Add Two Connections

```bash
# MySQL source database
opennavicat conn add --name mysql-source --host 192.168.1.100 --port 3306 --user root --password pass --database myapp

# PostgreSQL target database
opennavicat conn add --name pg-target --host 192.168.1.101 --port 5432 --user postgres --password pass --database myapp
```

## 2. Schema Sync

```bash
# View the differences
opennavicat schema diff mysql-source pg-target

# Sync the schema
opennavicat schema sync mysql-source pg-target --apply
```

## 3. Data Sync

```bash
# Full data sync
opennavicat data sync mysql-source pg-target --apply
```

## 4. AI-Assisted Dialect Conversion

If you run into incompatible SQL:

```bash
# Let the AI do the conversion
opennavicat ai ask "convert this MySQL SQL to PostgreSQL: SELECT * FROM users WHERE DATE(created_at) = '2026-01-01'"
```

## 5. Verify the Migration

```bash
# Switch to PostgreSQL to query
opennavicat conn open pg-target

# Check row counts
opennavicat query run "SELECT COUNT(*) FROM users"

# Verify data integrity with the AI
opennavicat ai ask "compare row counts between mysql-source and pg-target databases"
```

---

## Outcome

- ✅ No need to hand-write DDL conversion scripts
- ✅ Schema + data done in one step
- ✅ AI assists with dialect differences
