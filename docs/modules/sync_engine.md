# Sync Engine Module Detailed Design

> Module: sync_service / transfer_service

## 1. Feature Description

### Structure Synchronization
Compares the Schema differences between two databases and generates a synchronization script:
- Missing tables → CREATE TABLE
- Extra columns/indexes/foreign keys → DROP
- Changed columns/indexes/foreign keys → ALTER TABLE ... MODIFY

### Data Synchronization
Row-level data comparison:
- Compare primary keys and mark rows as added/modified/deleted
- Generate INSERT / UPDATE / DELETE statements

### Data Transfer
Data migration across servers (even across database types).

## 2. Structure Synchronization Algorithm

```
1. Get the table lists of the source and target databases
2. For each table:
   a. Table existence check
   b. Column comparison: name → type/nullable/default/comment
   c. Index comparison: name → columns/uniqueness/type
   d. Foreign key comparison: name → references/rules
3. Generate the diff report (added/removed/modified)
4. Show the differences in the UI (green=added, red=removed, yellow=modified)
5. The user selects the changes to apply
6. Generate and execute the SQL script
```

## 3. Class Design

```python
class SyncDiff:
    """Comparison result"""
    added_tables: list[TableInfo]
    removed_tables: list[str]
    modified_tables: list[TableDiff]

class TableDiff:
    """Single-table diff"""
    table_name: str
    added_columns: list[ColumnInfo]
    removed_columns: list[str]
    modified_columns: list[(ColumnInfo, ColumnInfo)]  # (old, new)
    added_indexes: list[IndexInfo]
    removed_indexes: list[str]
    added_foreign_keys: list[ForeignKeyInfo]
    removed_foreign_keys: list[str]
```

## 4. UI Design

```
┌──────────────────────────────────────────────────────────┐
│ Source: [mydb@localhost]  →  Target: [mydb_staging@dev] │
├──────────────────────────────────────────────────────────┤
│  Differences Found:                                       │
│                                                          │
│  ☑ New Table: `orders`              CREATE TABLE ...    │
│  ☑ New Column: `users.status`       ALTER TABLE ADD ... │
│  ☐ Drop Column: `users.old_field`   ALTER TABLE DROP ...│
│  ☑ Modify: `users.email` VARCHAR(255)→VARCHAR(512)     │
│  ☐ Drop Index: `idx_old`                                │
│                                                          │
│  ┌──────────────────────────────────────────────────────┐│
│  │  Preview DDL:                                       ││
│  │  CREATE TABLE `orders` ( ... );                     ││
│  │  ALTER TABLE `users` ADD COLUMN ...;                ││
│  └──────────────────────────────────────────────────────┘│
│                                                          │
│  [Execute] [Save Script] [Cancel]                       │
└──────────────────────────────────────────────────────────┘
```
