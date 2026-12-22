# SQL Query Editor Module Detailed Design

> Module: sql_editor / query_engine / sql_formatter

## 1. Functional Description

Provides a complete SQL editing, execution, and result viewing experience, supporting both CLI and GUI modes. CLI mode is the primary interaction method; GUI mode is its visual equivalent.

## 2. Feature Matrix

### 2.1 CLI Mode (query command group)

| Subcommand | Description | AI Enhancement |
|--------|------|---------|
| `query run` | Execute raw SQL | — |
| `query file` | Execute SQL file | — |
| `query explain` | Execution plan analysis | — |
| `query nl` | Natural language→SQL→execute | ✅ LLM generates SQL |
| `query history` | View query history | — |

### 2.2 GUI Mode (SQLEditorWidget)

| Feature | Status | Implementation |
|------|------|------|
| Syntax highlighting | ✅ | QSyntaxHighlighter |
| SQL beautification | ✅ | sqlparse.format() |
| Multi-statement execution | ✅ | sqlparse.split() |
| Result table | ✅ | QTableWidget |
| Execution time/row count | ✅ | Status bar |
| Auto-completion | 🔄 Planned | information_schema tables/columns |
| Code snippets | 🔄 Planned | SQLite storage |
| Query builder | 📋 Planned | Drag-and-drop visualization |
| Result pins | 📋 Planned | Pin result tabs |

### 2.3 Key Differences

| Dimension | CLI Mode | GUI Mode |
|------|---------|----------|
| Interaction | Command-line arguments + stdin | Keyboard + mouse |
| Result display | Rich tables / JSON / CSV | QTableWidget |
| Pipe-friendly | ✅ `\| jq` `\| wc -l` | ❌ |
| CI/CD integration | ✅ `opennavicat query run "SQL"` | ❌ |
| AI Agent invocation | ✅ Directly callable by LLM | ❌ |

## 3. Query Execution Flow

```
┌──────────────┐    ┌──────────────┐    ┌──────────────┐
│  CLI/GUI      │    │  QueryEngine │    │  MySQLConn   │
│  query run    │───→│  .execute()  │───→│  .execute()  │
│  query nl     │    │  .explain()  │    │              │
│  sql_editor   │    │  .count()    │    │              │
└──────────────┘    └──────────────┘    └──────────────┘
                       │                    │
                       ▼                    ▼
                ┌──────────────┐    ┌──────────────┐
                │ SQL format   │    │  aiomysql    │
                │ sqlparse     │    │  cur.execute │
                │ format/split │    │  fetchall()  │
                └──────────────┘    └──────────────┘
```

## 4. Class Design

### QueryEngine (services/query_engine.py)

Core methods:

```python
def execute(connection_id, sql) -> QueryResult
    """Execute a single SQL statement and return a structured result"""
    connector = connection_pool.get(connection_id)
    loop = asyncio.new_event_loop()
    return loop.run_until_complete(connector.execute(sql))

def execute_script(connection_id, script) -> list[QueryResult]
    """Split a multi-statement script and execute it statement by statement"""
    for stmt in sqlparse.split(script):
        results.append(self.execute(connection_id, stmt))

def explain(connection_id, sql) -> QueryResult
    """EXPLAIN execution plan"""
    return self.execute(connection_id, f"EXPLAIN {sql}")

def explain_format_json(connection_id, sql) -> QueryResult
    """Execution plan in JSON format"""
    return self.execute(connection_id, f"EXPLAIN FORMAT=JSON {sql}")
```

### QueryResult (models/query_result.py)

```python
@dataclass
class QueryResult:
    success: bool
    error_message: str
    columns: list[ColumnMeta]    # SELECT result columns
    rows: list[list]             # data rows
    row_count: int
    affected_rows: int           # INSERT/UPDATE/DELETE
    insert_id: int | None
    execution_time_ms: float
    plan: str                    # EXPLAIN output
    warnings: list[str]
```

## 5. NL→SQL Data Flow

```
User: "Query the top 10 products by sales over the last 30 days"

    │
    ▼
query_cmd.natural_language_query()
    │
    ├── 1. Schema Context construction
    │     metadata_service.list_databases(conn_id)
    │     metadata_service.list_tables(conn_id, db)
    │     metadata_service.get_table_info(conn_id, db, table)
    │     → "mydb.products: id(INT), name(VARCHAR), price(DECIMAL)
    │        mydb.orders: id(INT), product_id(INT), quantity(INT),
    │                     total(DECIMAL), created_at(DATETIME)"
    │
    ├── 2. LLM Prompt
    │     System: "You are a SQL expert. Generate clean, correct SQL."
    │     User:   "Schema:\n{ctx}\n\nConvert:\n{query}\n\nReturn ONLY SQL."
    │
    ├── 3. LLM Response
    │     → "SELECT p.name, SUM(o.total) AS revenue
    │        FROM products p JOIN orders o ON p.id = o.product_id
    │        WHERE o.created_at >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
    │        GROUP BY p.id ORDER BY revenue DESC LIMIT 10"
    │
    ├── 4. Execute
    │     QueryEngine.execute(conn_id, sql)
    │
    └── 5. Display
          format_output(rows, "table", "Top 10 Products (30 days)")
```

## 6. SQL Beautification (sql_formatter.py)

| Feature | Function | Description |
|------|------|------|
| Beautification | `beautify(sql)` | Indentation + uppercase keywords |
| Minification | `minify(sql)` | Remove extra whitespace, compact output |
| Extract table names | `extract_table_names(sql)` | Parse FROM/JOIN/INTO |
| Split statements | `split_statements(sql)` | Split on `;` |
| Type detection | `is_select()/is_ddl()/is_dml()` | SQL type detection |

## 7. Execution Engine Performance

| Scenario | Latency | Description |
|------|------|------|
| `SELECT 1` | < 5ms | Connection pool reuse |
| Simple query (100 rows) | 5-50ms | Depends on network |
| Complex query (100K rows) | 100ms-5s | Depends on DB performance |
| EXPLAIN | < 20ms | Does not scan data |
| Data export (100K rows) | 1-10s | Serialization + file writing |

## 8. Future Extensions

- **AI query builder**: "Build me a query: order volume for each city this month"
- **Query result cache**: reuse results for identical SQL within a short time
- **Streaming results**: output very large result sets in batches (CLI mode)
- **Query comparison**: compare two query results side by side
- **SQL Review**: AI review of SQL security and performance
