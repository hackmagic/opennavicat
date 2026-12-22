# AI Module Detailed Design

> Module: services/ai_service.py | CLI: ai_cmd.py

## 1. Design Goals

Make the LLM (Large Language Model) a first-class citizen of database interaction. Users can complete queries, optimization, design, and all other operations in natural language.

### Core Capabilities

```
Natural language → SQL  ← core feature
SQL → optimization advice  ← performance tuning
SQL → natural-language explanation ← learning/review
Broken SQL → fix  ← debugging
Business description → DDL  ← schema design
Table structure → test data ← dev testing
Multi-turn conversation ← interactive analysis
```

## 2. Architecture

```
┌──────────────────────────────────────────────────────────────┐
│                    AIService                                  │
├──────────────────────────────────────────────────────────────┤
│  Providers (strategy pattern)                                │
│  ┌──────────┐ ┌──────────┐ ┌──────────┐ ┌──────────┐       │
│  │ OpenAI   │ │ DeepSeek │ │  Ollama  │ │ Custom   │       │
│  │ GPT-4o   │ │ DeepSeek │ │  Llama3  │ │ Any API  │       │
│  └──────────┘ └──────────┘ └──────────┘ └──────────┘       │
├──────────────────────────────────────────────────────────────┤
│  Features                                                    │
│  nl2sql() → optimize() → explain_query() → fix_sql()        │
│  → design_schema() → generate_data() → ask() → chat()       │
├──────────────────────────────────────────────────────────────┤
│  Context Pipeline                                            │
│  Schema Context (tables/columns) → System Prompt → History   │
└──────────────────────────────────────────────────────────────┘
```

## 3. Function Details

### 3.1 nl2sql(description, schema_context) → str

**Converts natural language into SQL queries**.

```
Input: "Sales revenue per category over the last 30 days, descending"
Input: schema_context (table/column info)
      ↓
System Prompt: "You are a SQL expert. Generate clean, correct SQL queries."
User Prompt: "Database schema context:\n{schema_context}\n\nConvert this
             natural language request to a SQL query. Return ONLY the
             SQL query, no explanations:\n\n{description}"
      ↓
Output: "SELECT c.name AS category, SUM(o.total) AS revenue
       FROM orders o JOIN products p ON o.product_id = p.id
       JOIN categories c ON p.category_id = c.id
       WHERE o.created_at >= DATE_SUB(CURDATE(), INTERVAL 30 DAY)
       GROUP BY c.id ORDER BY revenue DESC"
```

**Prompt design points**:
- Include the Schema context so the LLM knows the table names and column names
- Ask for "return SQL only, no explanations" — convenient for direct execution
- Temperature: 0.1 (low randomness, precision first)

### 3.2 optimize(sql, explain_data) → str

**Analyzes SQL and provides optimization suggestions**.

```
Input: "SELECT * FROM orders WHERE YEAR(created_at)=2026"
Input: (optional) result of EXPLAIN FORMAT=JSON
      ↓
System Prompt: "You are a SQL performance expert."
User Prompt: "Analyze this SQL query and suggest optimizations:
              {sql}\n\n{explain_data}\n\nProvide: 1) Performance issues
              found 2) Specific recommendations 3) Rewritten query"
      ↓
Output: "## Performance issues\n1. Wrapping created_at in YEAR() prevents index use
       2. SELECT * fetches all columns\n\n## Recommendations\n...
       ## Rewritten\nSELECT id, user_id, total FROM orders WHERE
       created_at >= '2026-01-01' AND created_at < '2027-01-01'"
```

### 3.3 explain_query(sql) → str

**Explains in natural language what the SQL does**.

```
Input: "SELECT u.name, COUNT(o.id) AS order_count
       FROM users u LEFT JOIN orders o ON u.id = o.user_id
       GROUP BY u.id HAVING order_count > 5"
      ↓
Output: "This query does the following: 1) fetch all users from users ..."
```

### 3.4 fix_sql(sql, error) → str

**Fixes SQL that has syntax errors**.

```
Input: "SELECT * FORM users"
Input: "You have an error in your SQL syntax..."
      ↓
Output: "SELECT * FROM users"
```

### 3.5 design_schema(description) → str

**Generates complete CREATE TABLE DDL from a business description**.

```
Input: "E-commerce: users table (name, email, phone), products table
       (name, price, stock), orders table (user, product, qty, total,
       status, time)"
      ↓
Prompt: "- Use InnoDB engine\n- Include appropriate data types, constraints
         - Primary keys, foreign keys, useful indexes\n- utf8mb4 charset
         - Return ONLY the DDL, no explanations"
      ↓
Output: "CREATE TABLE users (...); CREATE TABLE products (...);
       CREATE TABLE orders (...);"
```

**Key design**: The output is DDL directly — it can be executed or previewed without any post-processing.

### 3.6 generate_data(table_info, count, prompt) → list[dict]

**Generates test data that conforms to the Schema and business rules**.

```
Input: TableInfo (columns+types) + count=1000 + prompt="realistic Chinese user data"
      ↓
Prompt: "Generate 1000 realistic JSON records for this MySQL table schema:
         {schema}\n\nBusiness rules: {prompt}\n\nReturn ONLY a JSON array"
      ↓
Output: [{"name": "Zhang San", "email": "zhangsan@test.com", "phone": "13800138000"}, ...]
```

**Key design**: Temperature: 0.8 (high randomness, diverse data) + fault-tolerant JSON parsing

### 3.7 ask(question, schema_context) → str

**General database Q&A** — any question about the database can be asked.

### 3.8 chat(message) → str

**Multi-turn conversation** — maintains chat history and supports continuous follow-up questions.

```
# History management: keep the last 20 turns, truncate beyond 40 messages
self._chat_history: list[{"role": "user"|"assistant", "content": str}]
```

## 4. Prompt Engineering Strategies

### 4.1 System Prompts

Each feature uses a customized System Prompt:

| Feature | System Prompt |
|------|--------------|
| nl2sql | "You are a SQL expert. Generate clean, correct SQL queries." |
| optimize | "You are a SQL performance expert." |
| explain_query | "You are a SQL teacher explaining concepts clearly." |
| fix_sql | "You are a SQL debugging expert. Fix queries efficiently." |
| design_schema | "You are a database architect. Design clean, normalized schemas." |
| generate_data | "You are a data generator. Return ONLY valid JSON arrays." |

### 4.2 Schema Context Construction

```python
def _get_schema_context(conn_id: str) -> str:
    dbs = metadata_service.list_databases(conn_id)
    for db in dbs[:5]:                    # at most 5 databases
        tables = list_tables(conn_id, db)
        for table in tables[:20]:         # at most 20 tables per database
            info = get_table_info(conn_id, db, table)
            cols = ", ".join(f"{c.name} ({c.data_type})" for c in info.columns[:10])
            lines.append(f"{db}.{table}: {cols}")
    return "\n".join(lines)
```

Limiting strategy: prevent Token overflow — only database/table/column names are loaded, not indexes or data.

### 4.3 Error Handling Tolerance

```python
def generate_data(...) -> list[dict]:
    response = self._call_llm(messages, temperature=0.8)
    try:
        # extract the JSON array from the response (LLM may add extra text)
        start = response.find("[")
        end = response.rfind("]") + 1
        json_str = response[start:end]
        return json.loads(json_str)
    except (json.JSONDecodeError, ValueError):
        return []  # graceful degradation
```

## 5. Provider Configuration

| Variable | Description | Example |
|------|------|------|
| `OPENNAVICAT_AI_PROVIDER` | Provider | `openai` / `deepseek` / `ollama` / `custom` |
| `OPENNAVICAT_AI_API_KEY` | API key | `sk-xxx` |
| `OPENNAVICAT_AI_API_BASE` | Custom API address | `http://localhost:11434` (Ollama) |
| `OPENNAVICAT_AI_MODEL` | Model name | `gpt-4o-mini` / `deepseek-chat` / `llama3` |

### Quick Configuration Example

```bash
# OpenAI
export OPENNAVICAT_AI_PROVIDER=openai
export OPENNAVICAT_AI_API_KEY=sk-xxxxx
export OPENNAVICAT_AI_MODEL=gpt-4o-mini

# DeepSeek (free tier)
export OPENNAVICAT_AI_PROVIDER=deepseek
export DEEPSEEK_API_KEY=sk-xxxxx

# Local Ollama
export OPENNAVICAT_AI_PROVIDER=ollama
export OPENNAVICAT_AI_API_BASE=http://localhost:11434
export OPENNAVICAT_AI_MODEL=llama3
```

## 6. Implemented Features

| Feature | Description | Status |
|------|------|------|
| **Schema RAG** | Automatically fetches table structures, column names, indexes, and foreign keys as context | ✅ v0.2.0 |
| **AI Agent (ReAct)** | The LLM autonomously plans multi-step operations: search Schema → generate SQL → execute → analyze | ✅ v0.2.0 |
| **AI Agent (Function Calling)** | Native function calling: search_schema / list_tables / execute_sql, no text JSON parsing required | ✅ v0.5.0 |
| **Multi-turn Schema Design** | Iterative database design: make successive modifications on top of existing DDL ("add an index", "change status to ENUM") | ✅ v0.5.0 |
| **Conversational Query Builder** | Build and refine SQL queries step by step in natural language, with `/run` for direct execution | ✅ v0.5.0 |
| **Chat History Persistence** | SQLite stores multi-turn conversation history, managed per session | ✅ v0.2.0 |
| **AI Configuration CLI** | `ai config` configures provider, API Key, and model from the command line | ✅ v0.2.0 |

### 6.1 Function Calling Agent

v0.5.0 upgrades the ReAct Agent to native LLM Function Calling:

1. **Tool definition**: Registers the three database tools `search_schema`, `list_tables`, `execute_sql`
2. **Native invocation**: The LLM requests function execution directly via the `tool_calls` parameter, no text JSON parsing required
3. **Multi-tool support**: A single response can invoke multiple tools (natively supported by OpenAI/DeepSeek)
4. **Compatibility fallback**: Providers that do not support tools (older Ollama versions, etc.) automatically degrade to plain-text conversation
5. **All backends supported**: OpenAI, DeepSeek, Ollama (≥0.3.0), custom OpenAI-compatible API

## 7. Future Extensions

| Feature | Description |
|------|------|
| **Data Quality Analysis** | "Check whether the format of the email column is correct" |
| **Anomaly Detection** | "Detect whether abnormal data exists in the orders table" |
| **Vector Embeddings** | Pre-encode table structures as vector embeddings to improve retrieval accuracy |
