"""AI service — natural-language to SQL, optimization, query explanation, schema design, chat, agent."""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import dataclass, field
from typing import Any, Callable

logger = logging.getLogger("opennavicat.ai")

from open_navicat.errors import AIError, AITransientError
from open_navicat.flags import AI_DEBUG
from open_navicat.models.table_schema import TableInfo

#: Request timeout (seconds) applied to every LLM backend.  The OpenAI SDK
#: defaults to 600s, which — multiplied by the retry loop in ``_call_llm`` —
#: would block a single agent step for half an hour.
_LLM_TIMEOUT_S = 120

#: Environment variable that turns on the prompt dump (documented in
#: AGENTS.md and docs/DEVELOPMENT.md).  Defined in :mod:`open_navicat.flags`
#: so the name exists exactly once.
_DEBUG_ENV = AI_DEBUG

#: Upper bound for the dumped prompt: a schema dump can be huge and the
#: point of the switch is to eyeball the request, not to archive it.
_DEBUG_PROMPT_LIMIT = 4000


def _debug_enabled() -> bool:
    """True when ``OPENNAVICAT_AI_DEBUG`` asks for the prompt dump."""
    from open_navicat.flags import ai_debug_enabled

    return ai_debug_enabled()


def _log_debug_prompt(text: str) -> None:
    """Emit the prompt dump.

    The record goes to the ``opennavicat.ai`` logger so it lands in the
    normal log stream.  The CLI runs without any logging configuration,
    where an INFO record would be dropped, so the dump is also written to
    stderr — that is where someone who set the variable is looking.
    """
    logger.info("LLM prompt:\n%s", text)
    if not logging.getLogger().handlers:
        print(f"[AI DEBUG] LLM prompt:\n{text}", file=sys.stderr)


class AIService:
    """AI-powered database assistant — supports multiple LLM backends."""

    def __init__(self) -> None:
        from open_navicat.config import config

        self._provider = config.get("ai.provider") or os.environ.get(
            "OPENNAVICAT_AI_PROVIDER", "openai"
        )
        self._api_key = config.get("ai.api_key") or os.environ.get("OPENNAVICAT_AI_API_KEY", "")
        self._api_base = config.get("ai.api_base") or os.environ.get("OPENNAVICAT_AI_API_BASE", "")
        self._model = config.get("ai.model") or os.environ.get(
            "OPENNAVICAT_AI_MODEL", "gpt-4o-mini"
        )
        self._chat_history: list[dict[str, str]] = []
        self._system_prompt = "You are a helpful database expert assistant."
        self._schema_embeddings: dict[str, str] = {}
        self._schema_embedding_conn: tuple[str, str] | None = (
            None  # (connection_id, database) cache key
        )
        #: Recoverable run/chat journal; opened lazily so importing this module
        #: (which builds the singleton) touches no files.
        self._events: Any = None
        self._events_opened = False

    def update_config(self, cfg: dict, persist: bool = True) -> None:
        """Update AI configuration at runtime from a config dict.

        The CLI runs one command per process, so a change that only lives in
        the memory of this singleton is gone as soon as the process exits.
        Unless ``persist`` is turned off, the changed values are therefore
        written back to the on-disk settings file.
        """
        self._provider = cfg.get("provider", self._provider)
        self._api_key = cfg.get("api_key", self._api_key)
        self._api_base = cfg.get("api_base", self._api_base)
        self._model = cfg.get("model", self._model)
        if persist:
            self._persist_config(cfg)

    def _persist_config(self, cfg: dict) -> None:
        """Write the given AI settings to the on-disk configuration.

        Only the keys the caller actually changed are written, so a value
        inherited from the environment is never copied into the settings file
        behind the user's back.  The API key is stored like any other
        setting and never logged.
        """
        from open_navicat.config import config

        for key in ("provider", "api_key", "api_base", "model"):
            if key in cfg:
                config.set(f"ai.{key}", cfg[key])

    def test_config(self, cfg: dict | None = None) -> tuple[bool, str]:
        """Test the AI connection with given (or current) config. Returns (ok, message)."""
        if cfg:
            saved = (self._provider, self._api_key, self._api_base, self._model)
            # A test is a throw-away configuration: it must not overwrite the
            # settings the user actually saved.
            self.update_config(cfg, persist=False)
        else:
            saved = None

        try:
            msg = self._call_llm_text(
                [
                    {"role": "system", "content": "You are a helpful assistant."},
                    {"role": "user", "content": "Reply with exactly: OK"},
                ],
                temperature=0.0,
            )
            if "OK" in msg.strip():
                return True, f"提供商: {self._provider}, 模型: {self._model}"
            else:
                return True, f"响应: {msg[:100]}"
        except Exception as e:
            return False, str(e)
        finally:
            if saved:
                self._provider, self._api_key, self._api_base, self._model = saved

    def set_system_prompt(self, prompt: str) -> None:
        self._system_prompt = prompt

    # ── Function definition templates ──────────────────────────────────

    def _agent_tools(self) -> list[dict]:
        """Return tool definitions for the AI agent from the shared contract."""
        from open_navicat.mcp.contract import openai_tools
        from open_navicat.services.agent_tools import AGENT_TOOLS

        return openai_tools(AGENT_TOOLS)

    # ---- core LLM call ----

    def _call_llm_text(self, messages: list[dict[str, Any]], temperature: float = 0.1) -> str:
        """Convenience: call LLM and return only text content."""
        text, _ = self._call_llm(messages, temperature)
        return text

    def _call_llm(
        self,
        messages: list[dict[str, Any]],
        temperature: float = 0.1,
        tools: list[dict] | None = None,
        *,
        cancel_token: Any = None,
        stream: bool = False,
    ) -> tuple[str, list[dict] | None]:
        """Send messages to the configured LLM backend with retry.

        Returns (text_content, tool_calls) where tool_calls is a list of
        {"name": ..., "arguments": {...}} dicts, or None if no tools were used.
        ``cancel_token`` aborts between attempts/chunks, and ``stream=True``
        asks providers that support it to deliver the answer incrementally.
        """
        from open_navicat.services.ai_llm import RetryPolicy, retry_llm

        if _debug_enabled():
            _log_debug_prompt(self._debug_prompt(messages))

        provider_dispatch = {
            "openai": self._call_openai,
            "deepseek": self._call_deepseek,
            "ollama": self._call_ollama,
            "custom": self._call_custom,
        }
        caller = provider_dispatch.get(self._provider, self._call_openai)

        def invoke() -> tuple[str, list[dict] | None]:
            return caller(
                messages,
                temperature,
                tools,
                cancel_token=cancel_token,
                stream=stream,
            )

        return retry_llm(
            invoke,
            RetryPolicy(attempts=3, base_delay=1.5),
            cancel_token=cancel_token,
            provider=self._provider,
        )

    # ---- provider adapters ------------------------------------------------

    def _make_adapter(self, provider: str) -> Any:
        """Build the transport adapter for ``provider`` from current settings."""
        from open_navicat.services.ai_llm import make_adapter

        api_base = self._api_base
        model = self._model
        if provider == "deepseek":
            # Config defaults name OpenAI's endpoint/model; leaving them in
            # place would send DeepSeek requests to OpenAI with an OpenAI model
            # name.  Treat those defaults as "not configured".
            if api_base == "https://api.openai.com/v1":
                api_base = ""
            if model in ("", "gpt-4o-mini"):
                model = ""
        return make_adapter(
            provider,
            api_key=self._api_key,
            api_base=api_base,
            model=model,
            timeout=_LLM_TIMEOUT_S,
        )

    def _complete(
        self,
        provider: str,
        messages: list[dict[str, Any]],
        temperature: float,
        tools: list[dict] | None,
        cancel_token: Any,
        stream: bool,
    ) -> tuple[str, list[dict] | None]:
        adapter = self._make_adapter(provider)
        response = adapter.complete(
            messages,
            temperature=temperature,
            tools=tools,
            stream=stream,
            cancel_token=cancel_token,
        )
        return response.text, response.tool_calls

    def _call_openai(
        self,
        messages: list[dict[str, Any]],
        temperature: float,
        tools: list[dict] | None = None,
        *,
        cancel_token: Any = None,
        stream: bool = False,
    ) -> tuple[str, list[dict] | None]:
        return self._complete("openai", messages, temperature, tools, cancel_token, stream)

    def _call_deepseek(
        self,
        messages: list[dict[str, Any]],
        temperature: float,
        tools: list[dict] | None = None,
        *,
        cancel_token: Any = None,
        stream: bool = False,
    ) -> tuple[str, list[dict] | None]:
        return self._complete("deepseek", messages, temperature, tools, cancel_token, stream)

    def _call_ollama(
        self,
        messages: list[dict[str, Any]],
        temperature: float,
        tools: list[dict] | None = None,
        *,
        cancel_token: Any = None,
        stream: bool = False,
    ) -> tuple[str, list[dict] | None]:
        return self._complete("ollama", messages, temperature, tools, cancel_token, stream)

    def _call_custom(
        self,
        messages: list[dict[str, Any]],
        temperature: float,
        tools: list[dict] | None = None,
        *,
        cancel_token: Any = None,
        stream: bool = False,
    ) -> tuple[str, list[dict] | None]:
        return self._complete("custom", messages, temperature, tools, cancel_token, stream)

    # ---- AI features ----

    def nl2sql(self, description: str, schema_context: str = "") -> str:
        """Convert natural language description to SQL query."""
        prompt = (
            f"Database schema context:\n{schema_context}\n\n"
            f"Convert this natural language request to a SQL query. "
            f"Return ONLY the SQL query, no explanations:\n\n{description}"
        )
        messages = [
            {
                "role": "system",
                "content": "You are a SQL expert. Generate clean, correct SQL queries.",
            },
            {"role": "user", "content": prompt},
        ]
        return self._call_llm_text(messages).strip()

    def optimize(self, sql: str, explain_data: str = "") -> str:
        """Suggest optimizations for a SQL query."""
        context = f"\nEXPLAIN data:\n{explain_data}" if explain_data else ""
        prompt = (
            f"Analyze this SQL query and suggest optimizations:\n\n{sql}{context}\n\n"
            f"Provide: 1) Performance issues found 2) Specific recommendations "
            f"3) Rewritten query if applicable"
        )
        messages = [
            {"role": "system", "content": "You are a SQL performance expert."},
            {"role": "user", "content": prompt},
        ]
        return self._call_llm_text(messages).strip()

    def explain_query(self, sql: str) -> str:
        """Explain what a SQL query does in plain language."""
        prompt = (
            f"Explain this SQL query in plain language, step by step:\n\n{sql}\n\n"
            f"Describe: 1) What the query does overall 2) Each clause's purpose "
            f"3) Expected result set"
        )
        messages = [
            {"role": "system", "content": "You are a SQL teacher explaining concepts clearly."},
            {"role": "user", "content": prompt},
        ]
        return self._call_llm_text(messages).strip()

    def fix_sql(self, sql: str, error: str = "") -> str:
        """Fix a broken SQL query."""
        error_context = f"\n\nError message: {error}" if error else ""
        prompt = (
            f"The following SQL query has an error:{error_context}\n\n{sql}\n\n"
            f"Fix the query and return ONLY the corrected SQL."
        )
        messages = [
            {
                "role": "system",
                "content": "You are a SQL debugging expert. Fix queries efficiently.",
            },
            {"role": "user", "content": prompt},
        ]
        return self._call_llm_text(messages).strip()

    def data_quality(self, table_name: str, schema_context: str, sample_data: str = "") -> str:
        """Analyze data quality issues in a table."""
        prompt = (
            f"Analyze data quality issues for table `{table_name}`.\nSchema:\n{schema_context}\n"
        )
        if sample_data:
            prompt += f"Sample data:\n{sample_data}\n"
        prompt += "\nCheck for: NULL rates, duplicate values, format issues, outliers. Give specific findings."
        messages = [
            {"role": "system", "content": "You are a data quality analyst."},
            {"role": "user", "content": prompt},
        ]
        return self._call_llm_text(messages)

    def anomaly_detection(self, table_name: str, column: str, sql_sampling: str = "") -> str:
        """Detect anomalies in table data."""
        prompt = (
            f"Suggest SQL queries to detect anomalies in table `{table_name}`, column `{column}`."
        )
        if sql_sampling:
            prompt += f"\nAvailable via SQL:\n{sql_sampling}"
        messages = [
            {"role": "system", "content": "You are an anomaly detection expert."},
            {"role": "user", "content": prompt},
        ]
        return self._call_llm_text(messages)

    def sql_review(self, sql: str, schema_context: str = "") -> str:
        """Review SQL for security and performance issues."""
        prompt = f"Review this SQL query for security and performance issues:\n```sql\n{sql}\n```\n"
        if schema_context:
            prompt += f"\nSchema context:\n{schema_context}\n"
        prompt += "\nCheck: SQL injection risks, missing WHERE on DELETE/UPDATE, N+1 queries, missing indexes, SELECT * in production."
        messages = [
            {"role": "system", "content": "You are a SQL security and performance reviewer."},
            {"role": "user", "content": prompt},
        ]
        return self._call_llm_text(messages)

    def design_schema(self, description: str) -> str:
        """Design a database schema from a natural language description."""
        prompt = (
            f"Design a MySQL database schema based on this requirement:\n\n{description}\n\n"
            f"Requirements:\n"
            f"- Use InnoDB engine\n"
            f"- Include appropriate data types, constraints, primary keys, foreign keys\n"
            f"- Include useful indexes\n"
            f"- Use utf8mb4 charset\n"
            f"- Return complete CREATE TABLE statements with all constraints\n"
            f"- Return ONLY the DDL, no explanations."
        )
        messages = [
            {
                "role": "system",
                "content": "You are a database architect. Design clean, normalized schemas.",
            },
            {"role": "user", "content": prompt},
        ]
        return self._call_llm_text(messages).strip()

    def design_schema_iterative(self, current_ddl: str, request: str) -> str:
        """Iteratively modify an existing schema based on a natural language request.

        Args:
            current_ddl: The current CREATE TABLE statement(s).
            request: A natural language modification request (e.g. "add an index on email").

        Returns:
            Updated DDL with the requested modifications applied.
        """
        prompt = (
            f"Current schema:\n{current_ddl}\n\n"
            f"Modification request: {request}\n\n"
            f"Apply the requested change and return the COMPLETE updated CREATE TABLE statement(s). "
            f"Also include ALTER TABLE statements needed to migrate from the old schema. "
            f"Return ONLY the SQL, no explanations."
        )
        messages = [
            {"role": "system", "content": "You are a database migration expert."},
            {"role": "user", "content": prompt},
        ]
        return self._call_llm_text(messages).strip()

    def generate_data(
        self, table_info: TableInfo | None, count: int, prompt: str = ""
    ) -> list[dict]:
        """Generate realistic test data based on table schema."""
        schema_desc = f"Table: {table_info.name}\n" if table_info is not None else ""
        if table_info is not None:
            for col in table_info.columns:
                schema_desc += (
                    f"  - {col.name} ({col.data_type}), "
                    f"nullable={col.nullable}, default={col.default}\n"
                )
        if prompt:
            schema_desc += f"\nBusiness rules: {prompt}\n"

        json_prompt = (
            f"Generate {count} realistic JSON records for this MySQL table schema:\n\n{schema_desc}\n\n"
            f"Return ONLY a JSON array of objects, no other text. "
            f'Example format: [{{"col1": "value1", "col2": 123}}]'
        )
        messages = [
            {
                "role": "system",
                "content": "You are a data generator. Return ONLY valid JSON arrays.",
            },
            {"role": "user", "content": json_prompt},
        ]

        response = self._call_llm_text(messages, temperature=0.8)
        try:
            # Try to parse JSON from the response
            # Find JSON array in the response
            start = response.find("[")
            end = response.rfind("]") + 1
            if start >= 0 and end > start:
                json_str = response[start:end]
                return json.loads(json_str)
            return json.loads(response)
        except (json.JSONDecodeError, ValueError):
            return []

    def ask(self, question: str, schema_context: str = "") -> str:
        """Answer any database-related question."""
        context = f"\n\nDatabase schema:\n{schema_context}" if schema_context else ""
        prompt = f"{question}{context}"
        messages = [
            {"role": "system", "content": self._system_prompt},
            {"role": "user", "content": prompt},
        ]
        return self._call_llm_text(messages, temperature=0.3)

    def chat(self, message: str) -> str:
        """Interactive chat with history."""
        self._chat_history.append({"role": "user", "content": message})
        messages = [
            {"role": "system", "content": self._system_prompt},
            *self._chat_history[-20:],  # Keep last 20 turns
        ]
        response = self._call_llm_text(messages, temperature=0.3)

        self._chat_history.append({"role": "assistant", "content": response})

        # Keep history manageable
        if len(self._chat_history) > 40:
            self._chat_history = self._chat_history[-20:]

        return response

    # ---- Schema RAG ----

    def build_schema_context(
        self,
        connection_id: str,
        database: str,
        tables: list[str] | None = None,
        max_tables: int = 10,
    ) -> str:
        """Build schema context string for RAG-enhanced prompts.

        Fetches column/index/FK info for the specified tables (or all tables
        in the database if not specified) and formats it as concise text.
        """
        from open_navicat.services.metadata_service import metadata_service

        if tables is None:
            from open_navicat.dal.connection_pool import connection_pool

            conn = connection_pool.get(connection_id)
            if not conn:
                return ""
            from open_navicat.dal.connection_pool import _get_loop

            # Use the target database
            table_names = _get_loop().run_until_complete(conn.list_tables(database))
            tables = [getattr(t, "name", t) for t in table_names][:max_tables]

        parts: list[str] = []
        for tbl in tables[:max_tables]:
            info = metadata_service.get_table_info(connection_id, database, tbl)
            if not info:
                continue
            lines = [f"CREATE TABLE {tbl} ("]
            for col in info.columns:
                parts_col = [f"  {col.name} {col.data_type}"]
                if not col.nullable:
                    parts_col.append("NOT NULL")
                if col.is_primary_key:
                    parts_col.append("PRIMARY KEY")
                if col.default:
                    parts_col.append(f"DEFAULT {col.default}")
                lines.append(" ".join(parts_col) + ",")
            # Indexes
            for idx in info.indexes:
                cols = ", ".join(idx.columns)
                if idx.is_primary:
                    lines.append(f"  PRIMARY KEY ({cols}),")
                elif idx.is_unique:
                    lines.append(f"  UNIQUE KEY {idx.name} ({cols}),")
                else:
                    lines.append(f"  INDEX {idx.name} ({cols}),")
            # FKs
            for fk in info.foreign_keys:
                lines.append(
                    f"  FOREIGN KEY ({fk.column}) REFERENCES " f"{fk.ref_table}({fk.ref_column}),"
                )
            # Remove trailing comma from last line
            if lines[-1].endswith(","):
                lines[-1] = lines[-1][:-1]
            lines.append(");")
            parts.append("\n".join(lines))

        return "\n\n".join(parts)

    def build_schema_context_for_query(
        self, connection_id: str, database: str, query: str, top_k: int = 5
    ) -> str:
        """Build schema context for only the tables relevant to a natural language query.

        Uses keyword matching first; if scores are low, falls back to LLM table selection.
        """
        self._ensure_embeddings(connection_id, database)
        keyword_tables = self._keyword_search_tables(query, top_k)

        if keyword_tables and keyword_tables[0][0] >= 2:
            table_names = [t for _, t in keyword_tables[:top_k]]
        else:
            table_names = self._llm_select_tables(query, list(self._schema_embeddings.keys()))

        return self.build_schema_context(connection_id, database, table_names, max_tables=top_k)

    def _ensure_embeddings(self, connection_id: str, database: str) -> None:
        """Build embeddings if not cached for this connection+database."""
        cache_key = (connection_id, database)
        if self._schema_embedding_conn == cache_key and self._schema_embeddings:
            return
        from open_navicat.services.metadata_service import metadata_service

        tables = metadata_service.list_tables(connection_id, database)
        self._schema_embeddings = {}
        for t in tables:
            info = metadata_service.get_table_info(connection_id, database, t)
            if info:
                text = f"Table {t}: " + ", ".join(f"{c.name} ({c.data_type})" for c in info.columns)
                self._schema_embeddings[t] = text
        self._schema_embedding_conn = cache_key

    def _keyword_search_tables(self, query: str, top_k: int = 5) -> list[tuple[int, str]]:
        """Score tables by keyword overlap with the query."""
        if not self._schema_embeddings:
            return []
        query_words = set(query.lower().split())
        scored: list[tuple[int, str]] = []
        for name, text in self._schema_embeddings.items():
            score = sum(1 for w in query_words if w in text.lower())
            if score > 0:
                scored.append((score, name))
        scored.sort(reverse=True)
        return scored[:top_k]

    def _llm_select_tables(self, query: str, all_tables: list[str]) -> list[str]:
        """Ask LLM which tables are relevant to the query."""
        prompt = (
            f"A user asked about a database: '{query}'\n\n"
            f"Available tables: {', '.join(all_tables)}\n\n"
            "Return ONLY a comma-separated list of the most relevant table names (max 5), nothing else."
        )
        reply = self._call_llm_text(
            [
                {"role": "system", "content": "You are a database expert. Select relevant tables."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.0,
        ).strip()
        return [t.strip() for t in reply.split(",") if t.strip() in all_tables][:5]

    def nl2sql_with_rag(self, description: str, connection_id: str, database: str) -> str:
        """Natural language to SQL with schema RAG context."""
        schema = self.build_schema_context_for_query(connection_id, database, description)
        return self.nl2sql(description, schema_context=schema)

    def ask_with_rag(self, question: str, connection_id: str, database: str) -> str:
        """Answer a database question with schema RAG context."""
        schema = self.build_schema_context_for_query(connection_id, database, question)
        return self.ask(question, schema_context=schema)

    # ---- Schema Embeddings (lightweight RAG) ----

    def build_schema_embeddings(self, connection_id: str, database: str) -> None:
        """Build in-memory text embeddings for schema tables (public API)."""
        self._ensure_embeddings(connection_id, database)

    def semantic_search_schema(self, query: str, top_k: int = 3) -> str:
        """Keyword-based search: find tables relevant to a query."""
        scored = self._keyword_search_tables(query, top_k)
        if not scored:
            return ""
        return "\n".join(
            self._schema_embeddings[t] for _, t in scored if t in self._schema_embeddings
        )

    # ---- ReAct Agent ----

    @dataclass
    class AgentStep:
        """One step in the agent's reasoning loop."""

        thought: str = ""
        action: str = ""
        action_input: str = ""
        observation: str = ""

    @dataclass
    class AgentResult:
        """Final result from the agent."""

        answer: str = ""
        steps: list["AIService.AgentStep"] = field(default_factory=list)
        sql: str = ""
        run_id: str = ""

    def _debug_prompt(self, messages: list[dict[str, Any]]) -> str:
        """Render the outgoing prompt for the debug log, without secrets.

        Credentials are removed before the text is logged: ``redact()`` masks
        ``password=``/``api_key=`` pairs, DSN user info and ``Bearer`` tokens,
        and the configured API key is masked wherever it appears.
        """
        from open_navicat.errors import redact

        parts: list[str] = []
        for msg in messages:
            content = redact(str(msg.get("content", "")))
            if self._api_key and len(self._api_key) >= 8:
                content = content.replace(self._api_key, "***")
            parts.append(f"[{msg.get('role', '')}] {content}")
        text = "\n".join(parts)
        if len(text) > _DEBUG_PROMPT_LIMIT:
            text = text[:_DEBUG_PROMPT_LIMIT] + f"\n... (+{len(text) - _DEBUG_PROMPT_LIMIT} chars)"
        return text

    def _needs_confirmation(self, sql: str) -> bool:
        """Check if SQL requires user confirmation before execution.

        The whole script is classified, not just its first statement, and the
        gate fails closed: only a provably read-only script may run without
        asking.
        """
        from open_navicat.utils.sql_formatter import requires_confirmation

        return requires_confirmation(sql)

    def _event_store(self) -> Any:
        """The lazily-opened AI journal, or ``None`` when it is unavailable."""
        if not self._events_opened:
            self._events_opened = True
            try:
                from open_navicat.services.ai_events import AgentEventStore

                store = AgentEventStore()
                try:
                    store.recover_interrupted()
                except Exception:
                    logger.warning("could not recover interrupted AI runs", exc_info=True)
                self._events = store
            except Exception:
                logger.warning("AI event journal unavailable", exc_info=True)
                self._events = None
        return self._events

    def agent(
        self,
        request: str,
        connection_id: str = "",
        database: str = "",
        max_steps: int = 5,
        confirm_callback: Callable[[str], bool] | None = None,
        cancel_token: Any = None,
    ) -> AgentResult:
        """Function Calling agent that reasons, calls tools, and answers.

        Uses native tool/function calling via the LLM API (OpenAI-compatible).
        Falls back to text-based ReAct if the response doesn't contain tool_calls.

        Every SQL statement the agent runs goes through the same gated MCP tool
        layer as an external MCP client (policy, approval, audit); the agent
        never reaches the query engine directly.  Runs are journaled to the AI
        event store so an interrupted conversation can be inspected or resumed.
        """
        from open_navicat.services.ai_events import (
            STATUS_CANCELLED,
            STATUS_COMPLETED,
            STATUS_FAILED,
        )
        from open_navicat.services.ai_llm import AICancelledError
        from open_navicat.services.metadata_service import metadata_service

        result = self.AgentResult()
        events = self._event_store()
        run_id = ""
        if events is not None:
            try:
                run_id = events.create_run(request, connection_id=connection_id, database=database)
                result.run_id = run_id
            except Exception:
                logger.warning("could not journal agent run", exc_info=True)
                events = None

        def record(kind: str, payload: dict[str, Any]) -> None:
            if events is None or not run_id:
                return
            try:
                events.append_event(run_id, kind, payload)
            except Exception:
                logger.warning("could not journal agent event %s", kind, exc_info=True)

        context_parts: list[str] = []

        if connection_id and database:
            schema_ctx = self.build_schema_context(connection_id, database)
            if schema_ctx:
                context_parts.append(f"Available schema:\n{schema_ctx}")

        system = (
            "You are a database assistant. You have access to tools to explore "
            "the database schema, execute SQL queries, ask database knowledge questions, "
            "generate reports from data, and prepare guarded data-batch plans "
            "(batch_templates / batch_plan / batch_status). Batch plans never "
            "write data themselves; applying one still requires a human approval "
            "in the CLI. Use the tools step by step. "
            "When you have the answer, respond directly to the user."
        )

        history: list[dict[str, Any]] = [
            {"role": "system", "content": system},
        ]

        user_msg = f"Request: {request}"
        if context_parts:
            user_msg += "\n\n" + "\n\n".join(context_parts)
        history.append({"role": "user", "content": user_msg})

        tools = self._agent_tools()

        try:
            for step_i in range(max_steps):
                if cancel_token is not None:
                    text, tool_calls = self._call_llm(
                        history, temperature=0.1, tools=tools, cancel_token=cancel_token
                    )
                else:
                    text, tool_calls = self._call_llm(history, temperature=0.1, tools=tools)
                step = self.AgentStep()

                if not text and not tool_calls:
                    break

                if tool_calls:
                    # The API requires the assistant turn that asked for the tools to be
                    # replayed with its ``tool_calls``, and every result to carry the
                    # matching ``tool_call_id``.  Without both, the next request is
                    # rejected with a 400 and the agent dies after its first tool call.
                    history.append(
                        {
                            "role": "assistant",
                            "content": text or None,
                            "tool_calls": [
                                {
                                    "id": tc.get("id") or f"call_{step_i}_{i}",
                                    "type": "function",
                                    "function": {
                                        "name": tc.get("name", ""),
                                        "arguments": json.dumps(
                                            tc.get("arguments", {}), ensure_ascii=False
                                        ),
                                    },
                                }
                                for i, tc in enumerate(tool_calls)
                            ],
                        }
                    )
                    record(
                        "tool_call",
                        {
                            "step": step_i,
                            "calls": [
                                {
                                    "id": tc.get("id") or f"call_{step_i}_{i}",
                                    "name": tc.get("name", ""),
                                    "arguments": tc.get("arguments", {}),
                                }
                                for i, tc in enumerate(tool_calls)
                            ],
                        },
                    )
                elif text:
                    # Handle text response (could be final answer or text-based ReAct fallback)
                    history.append({"role": "assistant", "content": text})
                    # Check if it looks like a final answer (no action JSON)
                    if not text.strip().startswith("{"):
                        result.answer = text
                        step.action = "answer"
                        step.observation = text
                        result.steps.append(step)
                        record("answer", {"text": text})
                        break

                # Handle tool calls
                if tool_calls:
                    for call_index, tc in enumerate(tool_calls):
                        call_id = tc.get("id") or f"call_{step_i}_{call_index}"
                        fn_name = tc.get("name", "")
                        fn_args = tc.get("arguments", {})
                        step = self.AgentStep()
                        step.action = fn_name
                        step.action_input = json.dumps(fn_args, ensure_ascii=False)

                        if fn_name == "search_schema":
                            tbl = fn_args.get("table", "")
                            if connection_id and database and tbl:
                                info = metadata_service.get_table_info(connection_id, database, tbl)
                                if info:
                                    cols = ", ".join(
                                        f"{c.name} ({c.data_type})" for c in info.columns
                                    )
                                    step.observation = f"Table {tbl}: columns=[{cols}]"
                                else:
                                    step.observation = f"Table '{tbl}' not found"
                            else:
                                step.observation = "No connection or table name provided"

                        elif fn_name == "list_tables":
                            if connection_id and database:
                                from open_navicat.dal.connection_pool import (
                                    _get_loop,
                                    connection_pool,
                                )

                                conn = connection_pool.get(connection_id)
                                if conn:
                                    tables = _get_loop().run_until_complete(
                                        conn.list_tables(database)
                                    )
                                    names = [getattr(t, "name", t) for t in tables]
                                    step.observation = f"Tables: {', '.join(names)}"
                                else:
                                    step.observation = "No connection available"
                            else:
                                step.observation = "No connection or database specified"

                        elif fn_name == "execute_sql":
                            sql = fn_args.get("sql", "")
                            approval_id = str(fn_args.get("approval_id", "") or "")
                            if connection_id:
                                needs_confirm = self._needs_confirmation(sql)
                                confirmed = True
                                if needs_confirm:
                                    # Fail closed: no callback means no confirmation.
                                    confirmed = False
                                    if confirm_callback:
                                        confirmed = bool(confirm_callback(sql))
                                    if not confirmed:
                                        step.observation = (
                                            "Execution cancelled by user"
                                            if confirm_callback
                                            else "Execution denied: confirmation callback is required"
                                        )
                                if confirmed:
                                    from open_navicat.mcp import tools as mcp_tools

                                    payload = mcp_tools.execute_query(
                                        sql,
                                        connection_id=connection_id,
                                        tier="full" if needs_confirm else "",
                                        approval_id=approval_id,
                                    )
                                    if payload.get("ok"):
                                        rows = payload.get("rows") or []
                                        if rows:
                                            rows_str = json.dumps(
                                                rows[:10], default=str, ensure_ascii=False
                                            )
                                            step.observation = (
                                                f"Result ({payload.get('rowCount', len(rows))} "
                                                f"rows): {rows_str}"
                                            )
                                        else:
                                            step.observation = (
                                                f"Query OK, {payload.get('affectedRows', 0)} "
                                                "rows affected"
                                            )
                                        result.sql = sql
                                    else:
                                        err = payload.get("error") or {}
                                        detail = err.get("detail") or err.get("message") or str(err)
                                        step.observation = f"Error: {detail}"
                                        if payload.get("approval"):
                                            step.observation += (
                                                " — ask a human to approve this request, then "
                                                "retry with approval_id"
                                            )
                            else:
                                step.observation = "No active connection"

                        elif fn_name == "ask_ai":
                            question = fn_args.get("question", "")
                            step.observation = self.ask(question)

                        elif fn_name == "generate_report":
                            data = fn_args.get("data", "")
                            question = fn_args.get("question", "")
                            prompt = (
                                f"Based on this question: {question}\n\n"
                                f"And the following query results:\n{data}\n\n"
                                "Generate a concise natural-language report that answers "
                                "the question. Include key numbers and findings."
                            )
                            step.observation = self._call_llm_text(
                                [
                                    {
                                        "role": "system",
                                        "content": "You are a data analyst. Generate clear reports from data.",
                                    },
                                    {"role": "user", "content": prompt},
                                ],
                                temperature=0.1,
                            )

                        elif fn_name == "batch_templates":
                            from open_navicat.mcp import tools as mcp_tools

                            payload = mcp_tools.batch_templates(
                                str(fn_args.get("template", "") or "")
                            )
                            if payload.get("ok"):
                                items = payload.get("template") or payload.get("templates") or []
                                step.observation = json.dumps(
                                    items, default=str, ensure_ascii=False
                                )[:4000]
                            else:
                                err = payload.get("error") or {}
                                step.observation = f"Error: {err.get('detail') or err}"

                        elif fn_name == "batch_plan":
                            from open_navicat.mcp import tools as mcp_tools

                            recipe_obj = fn_args.get("recipe", "")
                            recipe = (
                                recipe_obj
                                if isinstance(recipe_obj, str)
                                else json.dumps(recipe_obj, ensure_ascii=False)
                            )
                            params = fn_args.get("params") or {}
                            target_db = str(fn_args.get("database") or database or "")
                            if not recipe:
                                step.observation = "No batch recipe provided"
                            else:
                                payload = mcp_tools.batch_plan(
                                    recipe,
                                    params=params if isinstance(params, dict) else None,
                                    connection_id=connection_id or "",
                                    database=target_db,
                                )
                                if payload.get("ok"):
                                    plan = payload.get("plan") or {}
                                    summary = {
                                        "id": plan.get("id"),
                                        "status": plan.get("status"),
                                        "stats": plan.get("stats"),
                                        "checksum": plan.get("checksum"),
                                        "requiresApproval": plan.get("requiresApproval"),
                                        "preview": (plan.get("preview") or [])[:5],
                                        "errors": (plan.get("errors") or [])[:5],
                                    }
                                    step.observation = json.dumps(
                                        summary, default=str, ensure_ascii=False
                                    )[:4000]
                                else:
                                    err = payload.get("error") or {}
                                    step.observation = f"Error: {err.get('detail') or err}"

                        elif fn_name == "batch_status":
                            from open_navicat.mcp import tools as mcp_tools

                            plan_id = str(fn_args.get("plan_id", "") or "")
                            if not plan_id:
                                step.observation = "No batch plan id provided"
                            else:
                                payload = mcp_tools.batch_status(plan_id)
                                if payload.get("ok"):
                                    summary = {
                                        "plan": payload.get("plan"),
                                        "running": payload.get("running"),
                                        "progress": payload.get("progress"),
                                        "result": payload.get("result"),
                                        "errors": (payload.get("errors") or [])[:5],
                                    }
                                    step.observation = json.dumps(
                                        summary, default=str, ensure_ascii=False
                                    )[:4000]
                                else:
                                    err = payload.get("error") or {}
                                    step.observation = f"Error: {err.get('detail') or err}"

                        else:
                            step.observation = f"Unknown function: {fn_name}"

                        result.steps.append(step)
                        record(
                            "tool_result",
                            {
                                "tool": fn_name,
                                "callId": call_id,
                                "observation": str(step.observation)[:4000],
                            },
                        )
                        history.append(
                            {
                                "role": "tool",
                                "tool_call_id": call_id,
                                "content": step.observation,
                            }
                        )

                # No tool_calls and no text → done
                if not tool_calls and text:
                    break
        except AICancelledError:
            if events is not None and run_id:
                try:
                    events.finish_run(
                        run_id,
                        status=STATUS_CANCELLED,
                        answer=result.answer,
                        error="cancelled",
                    )
                except Exception:
                    logger.warning("could not journal cancelled run", exc_info=True)
            raise
        except Exception as exc:
            if events is not None and run_id:
                try:
                    events.finish_run(
                        run_id,
                        status=STATUS_FAILED,
                        answer=result.answer,
                        error=str(exc),
                    )
                except Exception:
                    logger.warning("could not journal failed run", exc_info=True)
            raise

        if not result.answer and result.steps:
            result.answer = result.steps[-1].observation

        if events is not None and run_id:
            try:
                events.finish_run(run_id, status=STATUS_COMPLETED, answer=result.answer)
            except Exception:
                logger.warning("could not journal finished run", exc_info=True)

        return result

    # ---- Chat history persistence ----

    def save_chat_history(self, session_id: str = "default") -> None:
        """Persist chat history to the AI journal database."""
        store = self._event_store()
        if store is not None:
            store.save_chat(session_id, self._chat_history)

    def load_chat_history(self, session_id: str = "default") -> None:
        """Load chat history from the AI journal database."""
        store = self._event_store()
        if store is not None:
            history = store.load_chat(session_id)
            if history:
                self._chat_history = history

    def clear_chat_history(self, session_id: str = "default") -> None:
        """Clear persisted chat history."""
        self._chat_history = []
        store = self._event_store()
        if store is not None:
            store.clear_chat(session_id)


# Module-level singleton
ai_service = AIService()
