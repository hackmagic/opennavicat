# Data Viewer Module Detailed Design

> Module: table_viewer / data_cmd

## 1. Feature Description

Display table data in a grid (Grid View), supporting pagination, sorting, filtering, and export. CLI mode is the primary interaction mode, and GUI mode provides visual editing.

## 2. CLI Mode (data Command Group)

### Subcommands

| Command | Description | Usage |
|------|------|------|
| `data browse` | Browse table data | `data browse db.table --limit 100 --where "status='active'"` |
| `data export` | Export to a file | `data export db.table --format json --output data.json` |
| `data import` | Import from a file | `data import db.table data.csv --batch-size 500` |
| `data generate` | AI-generate test data | `data generate db.table --count 1000` |

### 2.1 data browse

```
opennavicat data browse mydb.users \
  --limit 50 --offset 100 \
  --where "status='active'" \
  --order "created_at DESC" \
  --format table
```

Parameters:
| Parameter | Type | Default | Description |
|------|------|--------|------|
| `table` | str | Required | Format: db.table |
| `--limit` | int | 100 | Maximum number of rows |
| `--offset` | int | 0 | Offset |
| `--where` | str | '' | WHERE condition |
| `--order` | str | '' | ORDER BY |
| `--format` | str | table | Output format |

### 2.2 data export

Supported formats: csv / json / excel

### 2.3 data import

Supported formats: csv / json / excel, with automatic detection or manual specification.

### 2.4 data generate

AI-driven: pass in the table structure and business rules → the LLM generates JSON → bulk insert.

## 3. GUI Mode (TableViewerWidget)

### 3.1 Interface Layout

```
┌──────────────────────────────────────────────────────────┐
│ [↻Refresh] [+Add Row] [−Delete] | Filter: [___] [Apply] │ Rows/page: [500]
├──────────────────────────────────────────────────────────┤
│  id │ name    │ email             │ created_at           │
│─────│─────────│───────────────────│──────────────────────│
│  1  │ Alice   │ alice@test.com    │ 2026-01-15 10:30:00  │
│  2  │ Bob     │ bob@test.com      │ 2026-01-16 14:20:00  │
│  3  │ Charlie │ charlie@test.com  │ 2026-01-17 09:15:00  │
│ ... │         │                   │                      │
├──────────────────────────────────────────────────────────┤
│ [⏮ First] [◀ Prev]  Page 1 of 10  [Next ▶] [Last ⏭]    │ Total rows: 5000 │
└──────────────────────────────────────────────────────────┘
```

### 3.2 Pagination Implementation

```sql
-- Total row count
SELECT COUNT(*) FROM `db`.`table` [WHERE ...]
-- Paginated query
SELECT * FROM `db`.`table` [WHERE ...] [ORDER BY ...] LIMIT {page_size} OFFSET {offset}
```

### 3.3 Filtering

The user enters a WHERE clause fragment → build the complete SQL → re-run the query.

### 3.4 Inline Editing (GUI Mode)

```
The user edits a cell
  → Extract the primary key (or use the whole row as the condition)
  → Generate UPDATE `table` SET `col`=%s WHERE `pk`=%s
  → Execute and refresh the current row
```

## 4. Data Export Implementation

```python
def export_data(conn_id, table, output, format, where, limit):
    # 1. Query the data
    result = query_engine.execute(conn_id, f"SELECT * FROM {table}...")

    # 2. Convert the format
    data = [{c.name: v for c, v in zip(result.columns, row)} for row in result.rows]

    # 3. Write the file
    if format == "json":
        json.dump(data, f, ensure_ascii=False, default=str)
    elif format == "csv":
        csv.DictWriter(f, fieldnames=result.columns).writerows(data)
    elif format == "excel":
        wb = openpyxl.Workbook()
        ws.append(result.columns) + data
        wb.save(output)
```

## 5. Data Import Implementation

```python
def import_data(conn_id, table, file, format, batch_size=500):
    # 1. Load the file
    data = load_file(file, format)  # → list[dict]

    # 2. Insert in batches
    for batch in chunks(data, batch_size):
        connector = connection_pool.get(conn_id)
        inserted = asyncio.run(
            connector.batch_insert(database, table_name, batch)
        )
```

## 6. Future Extensions

- **Form View**: Display a single record vertically
- **BLOB viewer**: Image/text/Hex multi-mode preview
- **Foreign key selector**: Double-click an FK field → pop up related data selection
- **Data Profiling**: Column statistics/distribution charts/completeness analysis
- **Conditional formatting**: Cell colors/icons/data bars
- **Incremental sync**: Data synchronization based on timestamps/version numbers
