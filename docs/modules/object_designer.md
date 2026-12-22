# Object Designer Module Detailed Design

> Module: object_designer/

## 1. Feature Description

Visually create and modify database objects (tables, views, stored procedures, functions, events, triggers), generating the corresponding DDL statements.

## 2. Table Designer (TableDesigner)

### Feature List

| Feature | Description |
|------|------|
| Column management | Add/delete/reorder columns; edit name/type/length/default/comment |
| Index management | Primary/unique/normal/full-text/spatial indexes |
| Foreign key management | Referenced table/column, ON DELETE/UPDATE rules |
| Table options | Engine/character set/collation/AUTO_INCREMENT/comment |
| DDL preview | Generate CREATE/ALTER TABLE statements in real time |
| Execute | Send the DDL to the server for execution |

### SQL Generation

Uses `utils/sql_generator.py`:

- **New table**: `generate_create_table(TableInfo)` → `CREATE TABLE ...`
- **Modify table**: Compare the old and new TableInfo → `ALTER TABLE ... ADD/DROP/MODIFY`
- **Drop table**: `DROP TABLE IF EXISTS ...`

### Interface Layout

```
┌──────────────────────────────────────────────────────┐
│  Table: [users]  Database: [mydb]                    │
├───────┬──────────────────────────────────────────────┤
│       │  Columns                                     │
│ Table │  ┌───┬──────────┬───────┬─────┬───────────┐  │
│ ───── │  │ # │ Name     │ Type  │ Len │ Default   │  │
│ Table │  ├───┼──────────┼───────┼─────┼───────────┤  │
│       │  │ 1 │ id       │ INT   │ 11  │           │  │
│       │  │ 2 │ name     │ VARCHAR│ 255 │           │  │
│       │  │ 3 │ email    │ VARCHAR│ 255 │           │  │
│       │  └───┴──────────┴───────┴─────┴───────────┘  │
│       │                                               │
│       │  Indexes / Foreign Keys / Options              │
│       │  [tabs]                                       │
│       │                                               │
│       │  ┌──────────────────────────────────────────┐  │
│       │  │ DDL Preview                              │  │
│       │  │ CREATE TABLE `users` (                   │  │
│       │  │   `id` INT(11) NOT NULL AUTO_INCREMENT,   │  │
│       │  │   ...                                     │  │
│       │  └──────────────────────────────────────────┘  │
│       │  [Save] [Cancel]                              │
└───────┴──────────────────────────────────────────────┘
```

## 3. View Designer (ViewDesigner)

- Visually select tables/columns
- Set JOIN conditions
- WHERE/ORDER BY/GROUP BY/HAVING condition editing
- Real-time SQL preview

## 4. Stored Procedure/Function Designer (RoutineDesigner)

- Code editor (syntax highlighting)
- Parameter management (IN/OUT/INOUT)
- DDL preview and execution
- Debugging (future)

## 5. Future Extensions

- **Event designer**: Scheduled SQL execution configuration
- **Trigger designer**: BEFORE/AFTER INSERT/UPDATE/DELETE
- **User management**: Visual GRANT/REVOKE
