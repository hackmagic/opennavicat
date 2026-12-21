"""Tests for AI service."""

from __future__ import annotations

import logging
from unittest.mock import MagicMock, patch

import pytest

from open_navicat.services.ai_service import _LLM_TIMEOUT_S, AIError, _debug_enabled


@pytest.fixture
def ai_service():
    mock_config = MagicMock()
    mock_config.get.side_effect = lambda key: {
        "ai.provider": "openai",
        "ai.api_key": "test-key",
        "ai.api_base": "",
        "ai.model": "test-model",
    }.get(key, "")
    with patch("open_navicat.config.config", mock_config):
        from open_navicat.services.ai_service import AIService

        svc = AIService()
        # Keep unit tests off the developer's real AI journal database.
        svc._events_opened = True
        svc._events = None
        return svc


class _FakeConfig:
    """In-memory stand-in for ``open_navicat.config.config``."""

    def __init__(self, data: dict[str, str] | None = None) -> None:
        self.data: dict[str, str] = dict(data or {})
        self.written: dict[str, object] = {}

    def get(self, key: str, default: object = None) -> object:
        value = self.data.get(key, default)
        return value if value is not None else default

    def set(self, key: str, value: object) -> None:
        self.written[key] = value
        self.data[key] = value  # type: ignore[assignment]


@pytest.fixture
def fake_config():
    """Replace the global config with an in-memory store.

    Without this the service would write to the real settings file of the
    machine running the tests.
    """
    fake = _FakeConfig(
        {
            "ai.provider": "openai",
            "ai.api_key": "",
            "ai.api_base": "",
            "ai.model": "gpt-4o-mini",
        }
    )
    with patch("open_navicat.config.config", fake):
        yield fake


def _mock_llm_response(content: str = "Hello") -> MagicMock:
    msg = MagicMock(content=content)
    msg.tool_calls = None
    response = MagicMock()
    response.choices = [MagicMock(message=msg)]
    return response


class TestAIService:
    def test_init_defaults(self, ai_service):
        assert ai_service._provider == "openai"
        assert ai_service._api_key == "test-key"
        assert ai_service._model == "test-model"

    def test_update_config(self, ai_service, fake_config):
        ai_service.update_config({"provider": "ollama", "model": "llama3"})
        assert ai_service._provider == "ollama"
        assert ai_service._model == "llama3"
        # The change is written back, otherwise it is lost with the process.
        assert fake_config.written["ai.provider"] == "ollama"
        assert fake_config.written["ai.model"] == "llama3"

    def test_set_system_prompt(self, ai_service):
        ai_service.set_system_prompt("Custom prompt")
        assert ai_service._system_prompt == "Custom prompt"

    def test_call_llm_routes_to_openai(self, ai_service):
        with patch.object(ai_service, "_call_openai", return_value=("OK", None)) as mock:
            text, tools = ai_service._call_llm([{"role": "user", "content": "hi"}])
            mock.assert_called_once()
            assert text == "OK"
            assert tools is None

    def test_call_llm_routes_to_ollama(self, ai_service):
        ai_service._provider = "ollama"
        with patch.object(ai_service, "_call_ollama", return_value=("OK", None)) as mock:
            ai_service._call_llm([{"role": "user", "content": "hi"}])
            mock.assert_called_once()

    def test_call_llm_routes_to_deepseek(self, ai_service):
        ai_service._provider = "deepseek"
        with patch.object(ai_service, "_call_deepseek", return_value=("OK", None)) as mock:
            ai_service._call_llm([{"role": "user", "content": "hi"}])
            mock.assert_called_once()

    def test_call_llm_routes_to_custom(self, ai_service):
        ai_service._provider = "custom"
        with patch.object(ai_service, "_call_custom", return_value=("OK", None)) as mock:
            ai_service._call_llm([{"role": "user", "content": "hi"}])
            mock.assert_called_once()

    def test_call_openai_success(self, ai_service):
        mock_response = MagicMock()
        msg = MagicMock(content="Hello")
        msg.tool_calls = None
        mock_response.choices = [MagicMock(message=msg)]
        with patch("openai.OpenAI") as MockOpenAI:
            MockOpenAI.return_value.chat.completions.create.return_value = mock_response
            text, tools = ai_service._call_openai([{"role": "user", "content": "hi"}], 0.1)
            assert text == "Hello"
            assert tools is None

    def test_call_openai_error_raises(self, ai_service):
        with patch("openai.OpenAI") as MockOpenAI:
            MockOpenAI.return_value.chat.completions.create.side_effect = Exception("API error")
            with pytest.raises(AIError, match="API error"):
                ai_service._call_openai([{"role": "user", "content": "hi"}], 0.1)

    def test_nl2sql(self, ai_service):
        with patch.object(ai_service, "_call_llm_text", return_value="SELECT * FROM users"):
            result = ai_service.nl2sql("show all users", "users(id, name)")
            assert "SELECT" in result

    def test_optimize(self, ai_service):
        with patch.object(ai_service, "_call_llm_text", return_value="Use index on column"):
            result = ai_service.optimize("SELECT * FROM t WHERE x=1")
            assert "index" in result.lower() or "use" in result.lower()

    def test_explain_query(self, ai_service):
        with patch.object(ai_service, "_call_llm_text", return_value="This query selects all rows"):
            result = ai_service.explain_query("SELECT * FROM t")
            assert "select" in result.lower()

    def test_fix_sql(self, ai_service):
        with patch.object(ai_service, "_call_llm_text", return_value="SELECT * FROM t"):
            result = ai_service.fix_sql("SELCT * FORM t")
            assert result

    def test_generate_data_returns_list(self, ai_service):
        from open_navicat.models.table_schema import ColumnInfo, TableInfo

        table_info = TableInfo(name="users", database="testdb")
        table_info.columns = [
            ColumnInfo(name="id", data_type="INT"),
            ColumnInfo(name="name", data_type="VARCHAR"),
        ]
        with patch.object(ai_service, "_call_llm_text", return_value='[{"id": 1, "name": "test"}]'):
            result = ai_service.generate_data(table_info, 1)
            assert isinstance(result, list)
            assert len(result) == 1

    def test_generate_data_invalid_json_returns_empty(self, ai_service):
        from open_navicat.models.table_schema import ColumnInfo, TableInfo

        table_info = TableInfo(name="users", database="testdb")
        table_info.columns = [ColumnInfo(name="id", data_type="INT")]
        with patch.object(ai_service, "_call_llm_text", return_value="not json"):
            result = ai_service.generate_data(table_info, 1)
            assert result == []

    def test_chat_appends_history(self, ai_service):
        with patch.object(ai_service, "_call_llm_text", return_value="Hi there"):
            result = ai_service.chat("Hello")
            assert result == "Hi there"
            assert len(ai_service._chat_history) == 2

    def test_call_llm_text_wrapper(self, ai_service):
        """Test that _call_llm_text extracts text from the tuple return."""
        with patch.object(ai_service, "_call_llm", return_value=("Hello", None)):
            result = ai_service._call_llm_text([{"role": "user", "content": "hi"}])
            assert result == "Hello"

    def test_agent_returns_result(self, ai_service):
        """Agent returns AgentResult even without tools available."""
        with patch.object(ai_service, "_call_llm", return_value=("Tables: users, orders", None)):
            result = ai_service.agent("list tables", connection_id="c1", database="db1")
            assert result.answer is not None

    def test_agent_handles_tool_calls(self, ai_service):
        """Agent processes tool calls from LLM response."""
        tool_calls = [{"name": "list_tables", "arguments": {}}]
        with patch.object(ai_service, "_call_llm", return_value=("", tool_calls)):
            with patch.object(ai_service, "build_schema_context", return_value="test schema"):
                result = ai_service.agent(
                    "list tables", connection_id="c1", database="db1", max_steps=1
                )
                assert len(result.steps) > 0

    def test_agent_fallback_on_empty(self, ai_service):
        """Agent handles empty response gracefully."""
        with patch.object(ai_service, "_call_llm", return_value=("", None)):
            result = ai_service.agent("test", max_steps=1)
            assert result is not None

    # ---- Schema RAG tests ----

    def test_ensure_embeddings_builds_once(self, ai_service):
        """Embddings are cached per connection+database."""
        target = "open_navicat.services.metadata_service.metadata_service"
        with patch(target) as mock_meta:
            mock_meta.list_tables.return_value = ["users", "orders"]
            col = MagicMock(name="id", data_type="INT")
            mock_meta.get_table_info.return_value = MagicMock(
                columns=[col], indexes=[], foreign_keys=[]
            )
            ai_service._ensure_embeddings("c1", "db1")
            assert len(ai_service._schema_embeddings) == 2
            assert mock_meta.list_tables.call_count == 1

            mock_meta.reset_mock()
            ai_service._ensure_embeddings("c1", "db1")
            mock_meta.list_tables.assert_not_called()

    def test_ensure_embeddings_switches_conn(self, ai_service):
        """Cached embeddings are rebuilt when connection changes."""
        target = "open_navicat.services.metadata_service.metadata_service"
        with patch(target) as mock_meta:
            mock_meta.list_tables.return_value = ["products"]
            col = MagicMock(name="name", data_type="TEXT")
            mock_meta.get_table_info.return_value = MagicMock(
                columns=[col], indexes=[], foreign_keys=[]
            )
            ai_service._ensure_embeddings("c1", "db1")
            ai_service._ensure_embeddings("c2", "db2")
            assert mock_meta.list_tables.call_count == 2

    def test_keyword_search_tables(self, ai_service):
        """Keyword search finds relevant tables."""
        ai_service._schema_embeddings = {
            "users": "Table users: id (INT), name (VARCHAR), email (VARCHAR)",
            "products": "Table products: id (INT), title (VARCHAR), price (DECIMAL)",
            "orders": "Table orders: id (INT), user_id (INT), total (DECIMAL)",
        }
        scored = ai_service._keyword_search_tables("find users by email", top_k=3)
        assert len(scored) > 0
        top_name = scored[0][1]
        assert top_name == "users"

    def test_keyword_search_no_match(self, ai_service):
        """Empty results when nothing matches."""
        ai_service._schema_embeddings = {}
        scored = ai_service._keyword_search_tables("anything", top_k=3)
        assert scored == []

    def test_semantic_search_schema_public_api(self, ai_service):
        """Public semantic_search_schema returns correct format."""
        ai_service._schema_embeddings = {
            "users": "Table users: id (INT), name (VARCHAR)",
        }
        result = ai_service.semantic_search_schema("users")
        assert "Table users" in result

    def test_build_schema_context_for_query_keyword(self, ai_service):
        """Uses keyword path when score >= 2."""
        ai_service._schema_embeddings = {
            "users": "Table users: id (INT), name (VARCHAR), email (VARCHAR)",
            "orders": "Table orders: id (INT), user_id (INT), total (DECIMAL)",
        }
        ai_service._schema_embedding_conn = ("c1", "db1")
        with patch.object(
            ai_service, "build_schema_context", return_value="context for users"
        ) as mock:
            result = ai_service.build_schema_context_for_query("c1", "db1", "find users by email")
            mock.assert_called_once()
            assert result == "context for users"

    def test_build_schema_context_for_query_llm_fallback(self, ai_service):
        """Uses LLM path when keyword scores are low."""
        ai_service._schema_embeddings = {
            "users": "Table users: id (INT), name (VARCHAR)",
            "products": "Table products: id (INT), title (VARCHAR)",
        }
        ai_service._schema_embedding_conn = ("c1", "db1")
        with patch.object(ai_service, "_llm_select_tables", return_value=["users"]) as mock_llm:
            with patch.object(ai_service, "build_schema_context", return_value="context from llm"):
                result = ai_service.build_schema_context_for_query("c1", "db1", "xyzzy")
                mock_llm.assert_called_once()
                assert result == "context from llm"

    def test_llm_select_tables(self, ai_service):
        """_llm_select_tables calls LLM and parses response."""
        with patch.object(ai_service, "_call_llm_text", return_value="users, orders"):
            result = ai_service._llm_select_tables("show users", ["users", "orders", "products"])
            assert result == ["users", "orders"]

    def test_llm_select_tables_ignores_unknown(self, ai_service):
        """Response containing non-existent table names are filtered out."""
        with patch.object(ai_service, "_call_llm_text", return_value="users, nonexistent"):
            result = ai_service._llm_select_tables("show users", ["users"])
            assert result == ["users"]

    def test_llm_select_tables_empty_reply(self, ai_service):
        """Fallback on empty LLM reply."""
        with patch.object(ai_service, "_call_llm_text", return_value=""):
            result = ai_service._llm_select_tables("test", ["users"])
            assert result == []

    def test_nl2sql_with_rag(self, ai_service):
        """nl2sql_with_rag delegates to build_schema_context_for_query."""
        with patch.object(ai_service, "build_schema_context_for_query", return_value="schema"):
            with patch.object(ai_service, "nl2sql", return_value="SELECT * FROM users"):
                result = ai_service.nl2sql_with_rag("show users", "c1", "db1")
                assert "SELECT" in result

    def test_ask_with_rag(self, ai_service):
        """ask_with_rag delegates to build_schema_context_for_query."""
        with patch.object(ai_service, "build_schema_context_for_query", return_value="schema"):
            with patch.object(ai_service, "ask", return_value="42 rows"):
                result = ai_service.ask_with_rag("how many users?", "c1", "db1")
                assert "42" in result

    def test_needs_confirmation_select(self, ai_service):
        """SELECT doesn't need confirmation."""
        assert ai_service._needs_confirmation("SELECT * FROM users") is False

    def test_needs_confirmation_ddl(self, ai_service):
        """DDL needs confirmation."""
        assert ai_service._needs_confirmation("DROP TABLE users") is True

    def test_needs_confirmation_dml(self, ai_service):
        """DML needs confirmation."""
        assert ai_service._needs_confirmation("DELETE FROM users") is True

    def test_agent_confirm_callback_cancels_ddl(self, ai_service):
        """Agent skips execution when confirm_callback returns False."""
        from unittest.mock import MagicMock

        callback = MagicMock(return_value=False)
        tool_calls = [{"name": "execute_sql", "arguments": {"sql": "DROP TABLE users"}}]
        with patch.object(ai_service, "_call_llm", return_value=("", tool_calls)):
            result = ai_service.agent(
                "drop table",
                connection_id="c1",
                database="db1",
                max_steps=1,
                confirm_callback=callback,
            )
            callback.assert_called_once_with("DROP TABLE users")
            assert any("cancelled" in s.observation for s in result.steps)

    def test_agent_confirm_callback_allows(self, ai_service):
        """A confirmed write goes through the gated MCP tool layer, not query_engine."""
        callback = MagicMock(return_value=True)
        tool_calls = [{"name": "execute_sql", "arguments": {"sql": "DELETE FROM orders"}}]
        ok_payload = {"ok": True, "rows": [], "rowCount": 5, "affectedRows": 5, "columns": []}
        target = "open_navicat.mcp.tools.execute_query"
        with patch.object(ai_service, "_call_llm", return_value=("", tool_calls)):
            with patch(target, return_value=ok_payload) as mock_exec:
                result = ai_service.agent(
                    "delete orders",
                    connection_id="c1",
                    database="db1",
                    max_steps=1,
                    confirm_callback=callback,
                )
                callback.assert_called_once_with("DELETE FROM orders")
                mock_exec.assert_called_once_with(
                    "DELETE FROM orders",
                    connection_id="c1",
                    tier="full",
                    approval_id="",
                )
                assert "Query OK, 5 rows affected" in result.steps[0].observation

    def test_agent_no_confirm_for_select(self, ai_service):
        """SELECT doesn't trigger confirm_callback; it still uses the gated tool."""
        callback = MagicMock()
        tool_calls = [{"name": "execute_sql", "arguments": {"sql": "SELECT * FROM users"}}]
        target = "open_navicat.mcp.tools.execute_query"
        ok_payload = {"ok": True, "rows": [], "rowCount": 0, "affectedRows": 0, "columns": []}
        with patch.object(ai_service, "_call_llm", return_value=("", tool_calls)):
            with patch(target, return_value=ok_payload) as mock_exec:
                ai_service.agent(
                    "select",
                    connection_id="c1",
                    database="db1",
                    max_steps=1,
                    confirm_callback=callback,
                )
                callback.assert_not_called()
                mock_exec.assert_called_once_with(
                    "SELECT * FROM users", connection_id="c1", tier="", approval_id=""
                )

    # ---- Multi-agent / tool tests ----

    def test_agent_ask_ai_tool(self, ai_service):
        """Agent calls ask_ai tool and returns answer."""
        tool_calls = [{"name": "ask_ai", "arguments": {"question": "What is a JOIN?"}}]
        with patch.object(ai_service, "_call_llm", return_value=("", tool_calls)):
            with patch.object(ai_service, "ask", return_value="A JOIN combines tables"):
                result = ai_service.agent("what is join", max_steps=1)
                assert any("JOIN" in s.observation for s in result.steps)

    def test_agent_generate_report_tool(self, ai_service):
        """Agent calls generate_report tool."""
        tool_calls = [
            {
                "name": "generate_report",
                "arguments": {"data": '{"count": 42}', "question": "how many?"},
            }
        ]
        with patch.object(ai_service, "_call_llm", return_value=("", tool_calls)):
            with patch.object(ai_service, "_call_llm_text", return_value="There are 42 records"):
                result = ai_service.agent("report", max_steps=1)
                assert any("42" in s.observation for s in result.steps)

    def test_agent_tools_structure(self, ai_service):
        """All tools are properly defined."""
        tools = ai_service._agent_tools()
        names = [t["function"]["name"] for t in tools]
        assert "search_schema" in names
        assert "list_tables" in names
        assert "execute_sql" in names
        assert "ask_ai" in names
        assert "generate_report" in names
        assert "batch_templates" in names
        assert "batch_plan" in names
        assert "batch_status" in names
        assert len(tools) == 8

    # ---- tool-call protocol regressions ----

    def test_agent_replays_tool_calls_with_matching_ids(self, ai_service):
        """The second request must carry assistant ``tool_calls`` and ``tool_call_id``.

        Without both, an OpenAI-compatible endpoint rejects the follow-up request
        with a 400 and the agent dies after its first tool call.
        """
        seen: list[list[dict]] = []

        def fake_call_llm(messages, temperature=0.1, tools=None):
            seen.append([dict(m) for m in messages])
            if len(seen) == 1:
                return ("", [{"id": "call_1", "name": "ask_ai", "arguments": {"question": "q"}}])
            return ("done", None)

        with patch.object(ai_service, "_call_llm", side_effect=fake_call_llm):
            with patch.object(ai_service, "ask", return_value="answer"):
                ai_service.agent("hello", max_steps=2)

        second = seen[1]
        assistant = [m for m in second if m["role"] == "assistant"]
        tool_msgs = [m for m in second if m["role"] == "tool"]
        assert assistant[-1]["tool_calls"][0]["id"] == "call_1"
        assert tool_msgs
        assert all(m.get("tool_call_id") == "call_1" for m in tool_msgs)

    def test_call_openai_keeps_tool_call_ids(self, ai_service):
        """Tool calls must keep the provider's id so results can be matched back."""
        tc = MagicMock()
        tc.id = "call_abc"
        tc.function.name = "list_tables"
        tc.function.arguments = '{"database": "db1"}'
        msg = MagicMock(content="")
        msg.tool_calls = [tc]
        response = MagicMock()
        response.choices = [MagicMock(message=msg)]

        with patch("openai.OpenAI") as MockOpenAI:
            MockOpenAI.return_value.chat.completions.create.return_value = response
            _text, tools = ai_service._call_openai(
                [{"role": "user", "content": "hi"}], 0.1, tools=[{}]
            )

        assert tools == [
            {"id": "call_abc", "name": "list_tables", "arguments": {"database": "db1"}}
        ]

    def test_api_error_without_status_code_is_not_masked(self, ai_service):
        """A bare ``APIError`` has no ``status_code``; reading it raised AttributeError."""
        import httpx
        from openai import APIError

        err = APIError("boom", httpx.Request("POST", "https://example.invalid/v1"), body=None)
        with patch("openai.OpenAI") as MockOpenAI:
            MockOpenAI.return_value.chat.completions.create.side_effect = err
            with pytest.raises(AIError):
                ai_service._call_openai([{"role": "user", "content": "hi"}], 0.1)


class TestConfirmationGateway:
    """The gateway must not let a write slip through unconfirmed."""

    def test_write_hidden_behind_select_needs_confirmation(self, ai_service):
        """``SELECT 1; DROP TABLE users`` used to be classified as a plain read."""
        assert ai_service._needs_confirmation("SELECT 1; DROP TABLE users") is True

    @pytest.mark.parametrize(
        "sql",
        [
            "GRANT ALL ON *.* TO bob",
            "REVOKE ALL ON db.t FROM bob",
            "LOAD DATA INFILE 'x.txt' INTO TABLE users",
            "CALL do_something()",
            "EXEC do_something",
            "TRUNCATE TABLE users",
            "MERGE INTO t USING s ON (t.id = s.id) WHEN MATCHED THEN UPDATE SET t.x = 1",
            "REPLACE INTO users VALUES (1)",
            "COPY users FROM STDIN",
            "SET autocommit = 1",
        ],
    )
    def test_write_verbs_need_confirmation(self, ai_service, sql):
        assert ai_service._needs_confirmation(sql) is True

    def test_unrecognised_statement_needs_confirmation(self, ai_service):
        """The gate fails closed: an unknown statement is not a harmless read."""
        assert ai_service._needs_confirmation("gibberish") is True

    def test_select_does_not_need_confirmation(self, ai_service):
        assert ai_service._needs_confirmation("SELECT * FROM users") is False

    def test_agent_confirm_callback_cancels_hidden_write(self, ai_service):
        """A write hidden behind a read must still reach the confirmation."""
        callback = MagicMock(return_value=False)
        sql = "SELECT 1; DROP TABLE users"
        tool_calls = [{"name": "execute_sql", "arguments": {"sql": sql}}]
        with patch.object(ai_service, "_call_llm", return_value=("", tool_calls)):
            result = ai_service.agent(
                "drop table",
                connection_id="c1",
                database="db1",
                max_steps=1,
                confirm_callback=callback,
            )
        callback.assert_called_once_with(sql)
        assert any("cancelled" in s.observation for s in result.steps)


class TestConfigPersistence:
    """``ai config --api-key`` must survive the end of the process."""

    def test_api_key_is_written_to_the_config(self, ai_service, fake_config):
        ai_service.update_config({"api_key": "sk-persisted"})
        assert fake_config.written["ai.api_key"] == "sk-persisted"

    def test_api_key_is_read_by_a_new_process(self, fake_config):
        """A fresh service instance only knows the key through the config."""
        from open_navicat.services.ai_service import AIService

        first = AIService()
        first.update_config({"api_key": "sk-persisted"})
        assert fake_config.written["ai.api_key"] == "sk-persisted"

        second = AIService()
        assert second._api_key == "sk-persisted"

    def test_only_changed_keys_are_persisted(self, ai_service, fake_config):
        ai_service.update_config({"model": "llama3"})
        assert fake_config.written == {"ai.model": "llama3"}

    def test_test_config_does_not_persist(self, ai_service, fake_config):
        """Testing a configuration must not overwrite the saved one."""
        with patch.object(ai_service, "_call_llm_text", return_value="OK"):
            ok, _msg = ai_service.test_config({"api_key": "sk-temporary"})
        assert ok is True
        assert fake_config.written == {}

    def test_api_key_is_not_logged(self, ai_service, fake_config, caplog):
        """The key is stored, never written to the log."""
        with caplog.at_level(logging.DEBUG, logger="opennavicat.ai"):
            ai_service.update_config({"api_key": "sk-not-in-the-log"})
        assert "sk-not-in-the-log" not in caplog.text


class TestLlmTimeout:
    """Every backend must carry an explicit request timeout."""

    def test_timeout_constant(self):
        assert _LLM_TIMEOUT_S == 120

    def test_openai_client_sets_timeout(self, ai_service):
        with patch("openai.OpenAI") as MockOpenAI:
            MockOpenAI.return_value.chat.completions.create.return_value = _mock_llm_response()
            ai_service._call_openai([{"role": "user", "content": "hi"}], 0.1)
        assert MockOpenAI.call_args.kwargs["timeout"] == _LLM_TIMEOUT_S

    def test_deepseek_client_sets_timeout(self, ai_service):
        ai_service._provider = "deepseek"
        with patch("openai.OpenAI") as MockOpenAI:
            MockOpenAI.return_value.chat.completions.create.return_value = _mock_llm_response()
            ai_service._call_deepseek([{"role": "user", "content": "hi"}], 0.1)
        assert MockOpenAI.call_args.kwargs["timeout"] == _LLM_TIMEOUT_S


class TestAiDebugSwitch:
    """``OPENNAVICAT_AI_DEBUG`` dumps the prompt — without leaking secrets."""

    @pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes", "on"])
    def test_truthy_values_enable_debug(self, monkeypatch, value):
        monkeypatch.setenv("OPENNAVICAT_AI_DEBUG", value)
        assert _debug_enabled() is True

    @pytest.mark.parametrize("value", ["", "false", "0", "no", "off", "maybe"])
    def test_falsy_values_disable_debug(self, monkeypatch, value):
        monkeypatch.setenv("OPENNAVICAT_AI_DEBUG", value)
        assert _debug_enabled() is False

    def test_debug_logs_the_prompt(self, ai_service, monkeypatch, caplog):
        monkeypatch.setenv("OPENNAVICAT_AI_DEBUG", "true")
        with caplog.at_level(logging.INFO, logger="opennavicat.ai"):
            with patch.object(ai_service, "_call_openai", return_value=("OK", None)):
                ai_service._call_llm([{"role": "user", "content": "count the users"}])
        assert "LLM prompt" in caplog.text
        assert "count the users" in caplog.text

    def test_debug_does_not_leak_credentials(self, ai_service, monkeypatch, caplog):
        monkeypatch.setenv("OPENNAVICAT_AI_DEBUG", "true")
        ai_service._api_key = "sk-configured-secret"
        prompt = (
            "connect to mysql://root:sup3rs3cret@localhost:3306/app "
            "with api_key=sk-inline-secret and sk-configured-secret"
        )
        with caplog.at_level(logging.INFO, logger="opennavicat.ai"):
            with patch.object(ai_service, "_call_openai", return_value=("OK", None)):
                ai_service._call_llm([{"role": "user", "content": prompt}])
        text = caplog.text
        assert "connect to mysql" in text
        assert "sup3rs3cret" not in text
        assert "sk-inline-secret" not in text
        assert "sk-configured-secret" not in text

    def test_debug_disabled_logs_nothing(self, ai_service, monkeypatch, caplog):
        monkeypatch.setenv("OPENNAVICAT_AI_DEBUG", "false")
        with caplog.at_level(logging.INFO, logger="opennavicat.ai"):
            with patch.object(ai_service, "_call_openai", return_value=("OK", None)):
                ai_service._call_llm([{"role": "user", "content": "count the users"}])
        assert "LLM prompt" not in caplog.text

    def test_debug_prompt_is_length_capped(self, ai_service):
        text = ai_service._debug_prompt([{"role": "user", "content": "x" * 10000}])
        assert len(text) < 10000
