"""Cassette/replay tests for the LLM transport and the agent tool loop.

The unit suite never talks to a provider.  Instead each provider response is
stored as a small JSON "cassette" and replayed through the real adapter code
(only the SDK/HTTP boundary is faked), which keeps the parsing, retry and
cancellation paths under test without a network.

The agent test replays a full tool-calling conversation and asserts the two
invariants an OpenAI-compatible API enforces:

* the assistant turn that requested tools is replayed with its ``tool_calls``,
* every ``role=tool`` message carries the matching ``tool_call_id``.

It also checks that runs and events land in the journal, that writes go through
the gated MCP tool, and that a refusal never reaches the database.
"""

from __future__ import annotations

import json
import types
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import httpx
import pytest

from open_navicat.errors import AIError, AITransientError
from open_navicat.services import ai_llm
from open_navicat.services.ai_events import STATUS_CANCELLED, STATUS_COMPLETED, AgentEventStore
from open_navicat.services.ai_llm import (
    AICancelledError,
    CancelToken,
    CustomChatAdapter,
    OllamaAdapter,
    OpenAICompatibleAdapter,
    RetryPolicy,
    classify_llm_error,
    make_adapter,
    normalize_chat_tool_calls,
    parse_tool_arguments,
    retry_llm,
)

_HERE = Path(__file__).resolve().parent
CASSETTE_DIR = _HERE / "cassettes"


def _load_cassette(name: str) -> dict[str, Any]:
    return json.loads((CASSETTE_DIR / f"{name}.json").read_text(encoding="utf-8"))


# ---- provider doubles -------------------------------------------------------


def _openai_sdk_module(handler):
    """A stand-in ``openai`` module whose client delegates to ``handler``."""

    module = types.ModuleType("openai")

    class OpenAI:  # noqa: N801 - mirrors the SDK class name
        def __init__(self, **kwargs: Any) -> None:
            self.kwargs = kwargs
            self.chat = types.SimpleNamespace(
                completions=types.SimpleNamespace(create=lambda **kw: handler(kw, self))
            )

    module.OpenAI = OpenAI  # type: ignore[attr-defined]
    return module


def _sdk_message(text: str, tool_calls: list[dict[str, Any]] | None = None) -> Any:
    calls = None
    if tool_calls:
        calls = [
            types.SimpleNamespace(
                id=tc["id"],
                type="function",
                function=types.SimpleNamespace(
                    name=tc["name"], arguments=json.dumps(tc["arguments"])
                ),
            )
            for tc in tool_calls
        ]
    return types.SimpleNamespace(content=text, tool_calls=calls)


def _sdk_response(text: str, tool_calls: list[dict[str, Any]] | None = None) -> Any:
    return types.SimpleNamespace(
        choices=[types.SimpleNamespace(message=_sdk_message(text, tool_calls))]
    )


def _sdk_chunks(pieces: list[str]) -> list[Any]:
    return [
        types.SimpleNamespace(
            choices=[types.SimpleNamespace(delta=types.SimpleNamespace(content=p))]
        )
        for p in pieces
    ]


class _StatusError(Exception):
    def __init__(self, status: int, message: str = "boom") -> None:
        super().__init__(message)
        self.status_code = status


# ---- OpenAI-compatible adapter ---------------------------------------------


class TestOpenAIAdapterCassette:
    def test_replays_text_and_tool_calls(self) -> None:
        cassette = _load_cassette("openai_agent")
        turn = cassette["turns"][0]
        seen: dict[str, Any] = {}

        def handler(kw: dict[str, Any], client: Any) -> Any:
            seen.update(kw)
            seen["client"] = client
            return _sdk_response(turn["text"], turn["tool_calls"])

        adapter = OpenAICompatibleAdapter(api_key="sk-test", base_url="", model="", timeout=5.0)
        with patch.dict("sys.modules", {"openai": _openai_sdk_module(handler)}):
            response = adapter.complete(
                [{"role": "user", "content": "list the tables"}],
                temperature=0.0,
                tools=[{"type": "function", "function": {"name": "list_tables"}}],
            )

        assert response.text == turn["text"]
        assert response.tool_calls == turn["tool_calls"]
        assert response.streamed is False
        # Empty config falls back to the provider defaults, never to blanks.
        assert seen["model"] == "gpt-4o-mini"
        assert seen["client"].kwargs["base_url"] is None
        assert seen["client"].kwargs["api_key"] == "sk-test"
        assert seen["tools"], "tools must be forwarded to the provider"

    def test_deepseek_defaults_are_used_when_settings_are_empty(self) -> None:
        adapter = OpenAICompatibleAdapter(
            api_key="", base_url="", model="", timeout=5.0, provider="deepseek"
        )
        assert adapter._effective_model() == "deepseek-chat"
        assert adapter._effective_base() == "https://api.deepseek.com/v1"
        assert adapter.api_key_env == "DEEPSEEK_API_KEY"

    def test_deepseek_key_falls_back_to_the_environment(self, monkeypatch) -> None:
        monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-from-env")
        adapter = OpenAICompatibleAdapter(
            api_key="", base_url="", model="", timeout=5.0, provider="deepseek"
        )
        assert adapter._effective_key() == "sk-from-env"

    def test_streaming_joins_deltas(self) -> None:
        pieces = _load_cassette("openai_agent")["stream"]
        adapter = OpenAICompatibleAdapter(
            api_key="sk-test", base_url="https://example.invalid/v1", model="m", timeout=5.0
        )
        with patch.dict(
            "sys.modules", {"openai": _openai_sdk_module(lambda kw, c: _sdk_chunks(pieces))}
        ):
            response = adapter.complete([{"role": "user", "content": "hello"}], stream=True)
        assert response.text == "".join(pieces)
        assert response.streamed is True
        assert response.tool_calls is None

    def test_stream_is_not_requested_when_tools_are_present(self) -> None:
        seen: dict[str, Any] = {}

        def handler(kw: dict[str, Any], client: Any) -> Any:
            seen.update(kw)
            return _sdk_response("ok")

        adapter = OpenAICompatibleAdapter(api_key="k", base_url="", model="", timeout=5.0)
        with patch.dict("sys.modules", {"openai": _openai_sdk_module(handler)}):
            adapter.complete([], tools=[{"type": "function"}], stream=True)
        # A tool-calling turn must be complete before the agent can act on it.
        assert "stream" not in seen

    def test_rate_limit_is_a_retryable_error_with_retry_after(self) -> None:
        headers = {"retry-after": "7"}
        exc = _StatusError(429, "rate limited")
        exc.response = types.SimpleNamespace(status_code=429, headers=headers)

        def handler(kw: dict[str, Any], client: Any) -> Any:
            raise exc

        adapter = OpenAICompatibleAdapter(api_key="k", base_url="", model="", timeout=5.0)
        with patch.dict("sys.modules", {"openai": _openai_sdk_module(handler)}):
            with pytest.raises(AITransientError) as info:
                adapter.complete([])
        assert getattr(info.value, "retry_after", None) == 7.0

    def test_auth_failure_is_not_retryable(self) -> None:
        def handler(kw: dict[str, Any], client: Any) -> Any:
            raise _StatusError(401, "bad key")

        adapter = OpenAICompatibleAdapter(api_key="k", base_url="", model="", timeout=5.0)
        with patch.dict("sys.modules", {"openai": _openai_sdk_module(handler)}):
            with pytest.raises(AIError) as info:
                adapter.complete([])
        assert not isinstance(info.value, AITransientError)

    def test_cancelled_token_is_reported_as_cancelled(self) -> None:
        token = CancelToken()

        def handler(kw: dict[str, Any], client: Any) -> Any:
            token.cancel()
            raise RuntimeError("connection reset")

        adapter = OpenAICompatibleAdapter(api_key="k", base_url="", model="", timeout=5.0)
        with patch.dict("sys.modules", {"openai": _openai_sdk_module(handler)}):
            with pytest.raises(AICancelledError):
                adapter.complete([], cancel_token=token)


# ---- HTTP adapters ----------------------------------------------------------


class TestHttpAdaptersCassette:
    def test_ollama_replays_message_and_tool_calls(self, monkeypatch) -> None:
        cassette = _load_cassette("ollama_agent")
        posted: dict[str, Any] = {}

        def fake_post(url: str, **kwargs: Any) -> httpx.Response:
            posted["url"] = url
            posted.update(kwargs)
            return httpx.Response(
                200,
                json=cassette["response"],
                request=httpx.Request("POST", url),
            )

        monkeypatch.setattr(httpx, "post", fake_post)
        adapter = OllamaAdapter(base_url="http://gpu-box:11434", model="qwen2.5", timeout=5.0)
        response = adapter.complete(
            [{"role": "user", "content": "hi"}], tools=[{"type": "function"}]
        )

        assert posted["url"] == "http://gpu-box:11434/api/chat"
        assert posted["json"]["model"] == "qwen2.5"
        assert response.text == cassette["response"]["message"]["content"]
        assert response.tool_calls == cassette["expected_tool_calls"]
        assert response.provider == "ollama"

    def test_ollama_streaming_reads_ndjson(self, monkeypatch) -> None:
        lines = _load_cassette("ollama_agent")["stream"]

        class _Stream:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def raise_for_status(self) -> None:
                return None

            def iter_lines(self):
                return iter([json.dumps({"message": {"content": p}}) for p in lines] + [""])

        monkeypatch.setattr(httpx, "stream", lambda *a, **k: _Stream())
        adapter = OllamaAdapter(base_url="http://x", model="m", timeout=5.0)
        response = adapter.complete([], stream=True)
        assert response.text == "".join(lines)
        assert response.streamed is True

    def test_custom_endpoint_replays_openai_shape(self, monkeypatch) -> None:
        cassette = _load_cassette("custom_agent")
        seen: dict[str, Any] = {}

        def fake_post(url: str, **kwargs: Any) -> httpx.Response:
            seen["url"] = url
            seen.update(kwargs)
            return httpx.Response(
                200, json=cassette["response"], request=httpx.Request("POST", url)
            )

        monkeypatch.setattr(httpx, "post", fake_post)
        adapter = CustomChatAdapter(
            url="https://gateway.invalid/v1/chat/completions",
            api_key="tok",
            model="house-model",
            timeout=5.0,
        )
        response = adapter.complete([{"role": "user", "content": "hi"}])

        assert seen["headers"]["Authorization"] == "Bearer tok"
        assert response.text == cassette["response"]["choices"][0]["message"]["content"]
        assert response.tool_calls == cassette["expected_tool_calls"]

    def test_http_5xx_is_transient(self, monkeypatch) -> None:
        def fake_post(url: str, **kwargs: Any) -> httpx.Response:
            return httpx.Response(503, request=httpx.Request("POST", url))

        monkeypatch.setattr(httpx, "post", fake_post)
        adapter = CustomChatAdapter(url="http://x", api_key="", model="m", timeout=5.0)
        with pytest.raises(AITransientError):
            adapter.complete([])

    def test_make_adapter_dispatch(self) -> None:
        assert isinstance(
            make_adapter("ollama", api_key="", api_base="", model="", timeout=1.0), OllamaAdapter
        )
        assert isinstance(
            make_adapter("custom", api_key="", api_base="", model="", timeout=1.0),
            CustomChatAdapter,
        )
        unknown = make_adapter("something-new", api_key="", api_base="", model="", timeout=1.0)
        assert isinstance(unknown, OpenAICompatibleAdapter)


# ---- retry / classification helpers ----------------------------------------


class TestRetryAndClassification:
    def test_transient_failures_are_retried_with_backoff(self) -> None:
        sleeps: list[float] = []
        calls = {"n": 0}

        def call() -> str:
            calls["n"] += 1
            if calls["n"] < 3:
                raise AITransientError("temporary")
            return "ok"

        result = retry_llm(
            call,
            RetryPolicy(attempts=3, base_delay=1.0),
            sleep=sleeps.append,
        )
        assert result == "ok"
        assert calls["n"] == 3
        assert sleeps == [1.0, 1.0]

    def test_persistent_failure_is_wrapped_after_the_last_attempt(self) -> None:
        calls = {"n": 0}

        def call() -> str:
            calls["n"] += 1
            raise AITransientError("still down")

        with pytest.raises(AIError, match="after 2 retries"):
            retry_llm(call, RetryPolicy(attempts=2, base_delay=1.0), sleep=lambda _s: None)
        assert calls["n"] == 2

    def test_non_transient_errors_are_not_retried(self) -> None:
        calls = {"n": 0}

        def call() -> str:
            calls["n"] += 1
            raise AIError("bad request")

        with pytest.raises(AIError, match="bad request"):
            retry_llm(call, RetryPolicy(attempts=3), sleep=lambda _s: None)
        assert calls["n"] == 1

    def test_retry_after_is_honoured(self) -> None:
        sleeps: list[float] = []
        calls = {"n": 0}

        def call() -> str:
            calls["n"] += 1
            if calls["n"] == 1:
                err = AITransientError("slow down")
                err.retry_after = 9.0  # type: ignore[attr-defined]
                raise err
            return "ok"

        retry_llm(
            call, RetryPolicy(attempts=2, base_delay=1.0, max_delay=30.0), sleep=sleeps.append
        )
        assert sleeps == [9.0]

    def test_cancel_token_stops_before_the_next_attempt(self) -> None:
        token = CancelToken()

        def call() -> str:
            token.cancel()
            raise AITransientError("temporary")

        with pytest.raises(AICancelledError):
            retry_llm(call, RetryPolicy(attempts=3), sleep=lambda _s: None, cancel_token=token)

    @pytest.mark.parametrize(
        "status,kind,retryable",
        [
            (429, "rate_limit", True),
            (401, "auth", False),
            (403, "auth", False),
            (404, "not_found", False),
            (408, "timeout", True),
            (400, "bad_request", False),
            (500, "server", True),
            (503, "server", True),
        ],
    )
    def test_status_classification(self, status: int, kind: str, retryable: bool) -> None:
        info = classify_llm_error(_StatusError(status))
        assert (info.kind, info.retryable, info.status) == (kind, retryable, status)

    def test_timeout_and_connection_errors_are_transient(self) -> None:
        assert classify_llm_error(TimeoutError("slow")).retryable is True
        assert classify_llm_error(ConnectionResetError("reset")).retryable is True
        assert classify_llm_error(ValueError("?")) == ai_llm.ErrorInfo(
            kind="unknown", retryable=False, message="?"
        )

    def test_tool_argument_parsing_tolerates_provider_shapes(self) -> None:
        assert parse_tool_arguments({"sql": "SELECT 1"}) == {"sql": "SELECT 1"}
        assert parse_tool_arguments('{"sql": "SELECT 1"}') == {"sql": "SELECT 1"}
        assert parse_tool_arguments("not json") == {}
        assert parse_tool_arguments("[1, 2]") == {}
        assert parse_tool_arguments(None) == {}

    def test_tool_call_normalisation(self) -> None:
        raw = [
            {"function": {"name": "a", "arguments": '{"x": 1}'}},
            {"id": "call_9", "function": {"name": "b", "arguments": {}}},
            "garbage",
        ]
        calls = normalize_chat_tool_calls(raw)
        assert calls == [
            {"id": "call_0", "name": "a", "arguments": {"x": 1}},
            {"id": "call_9", "name": "b", "arguments": {}},
        ]
        assert normalize_chat_tool_calls([]) is None


# ---- agent replay -----------------------------------------------------------


@pytest.fixture()
def service(tmp_path: Path):
    config = MagicMock()
    config.get.side_effect = lambda key, default=None: {
        "ai.provider": "openai",
        "ai.api_key": "test-key",
        "ai.api_base": "",
        "ai.model": "test-model",
    }.get(key, default)
    with patch("open_navicat.config.config", config):
        from open_navicat.services.ai_service import AIService

        svc = AIService()
        svc._events_opened = True
        svc._events = AgentEventStore(tmp_path / "ai.sqlite")
        yield svc
        svc._events.close()


def _replay(turns: list[dict[str, Any]], recorder: list[list[dict[str, Any]]]):
    """Return a ``_call_llm`` replacement that replays ``turns``."""

    def fake_call_llm(messages, temperature=0.1, tools=None):
        recorder.append([dict(m) for m in messages])
        turn = turns[min(len(recorder) - 1, len(turns) - 1)]
        return turn.get("text", ""), turn.get("tool_calls")

    return fake_call_llm


class TestAgentReplay:
    def test_tool_calls_are_replayed_with_matching_tool_call_ids(self, service) -> None:
        cassette = _load_cassette("openai_agent")
        turns = cassette["turns"]
        seen: list[list[dict[str, Any]]] = []

        with (
            patch.object(service, "_call_llm", side_effect=_replay(turns, seen)),
            patch(
                "open_navicat.mcp.tools.execute_query",
                return_value={"ok": True, "rows": [{"n": 3}], "rowCount": 1},
            ) as execute,
        ):
            result = service.agent("how many users are there?", connection_id="c1")

        assert result.answer == "There are 3 users."
        assert execute.call_count == 1
        assert execute.call_args.args[0] == "SELECT count(*) FROM users"
        # A read runs at the default tier and needs no approval id.
        assert execute.call_args.kwargs["tier"] == ""
        assert execute.call_args.kwargs["approval_id"] == ""

        # Second turn: assistant tool_calls replayed, then the tool result.
        second = seen[1]
        assistant_turns = [m for m in second if m.get("role") == "assistant"]
        assert assistant_turns and assistant_turns[-1]["tool_calls"][0]["id"] == "call_1"
        tool_turns = [m for m in second if m.get("role") == "tool"]
        assert [m["tool_call_id"] for m in tool_turns] == ["call_1"]

        # Third turn: both results are present, in order, with their own ids.
        third = seen[2]
        assert [m["tool_call_id"] for m in third if m.get("role") == "tool"] == [
            "call_1",
            "call_2",
        ]
        assert all(m.get("content") for m in third if m.get("role") == "tool")

    def test_run_and_events_are_journaled(self, service) -> None:
        turns = _load_cassette("openai_agent")["turns"]
        with (
            patch.object(service, "_call_llm", side_effect=_replay(turns, [])),
            patch(
                "open_navicat.mcp.tools.execute_query",
                return_value={"ok": True, "rows": [], "affectedRows": 0},
            ),
        ):
            result = service.agent("count users", connection_id="c1", database="app")

        run = service._events.get_run(result.run_id)
        assert run is not None
        assert run.status == STATUS_COMPLETED
        assert run.answer == "There are 3 users."
        assert run.connection_id == "c1"
        kinds = [e.kind for e in service._events.events(result.run_id)]
        assert kinds.count("tool_call") == 2
        assert kinds.count("tool_result") == 2
        assert kinds[-1] == "answer"
        assert [e.seq for e in service._events.events(result.run_id)] == list(
            range(1, len(kinds) + 1)
        )

    def test_write_without_confirmation_never_reaches_the_database(self, service) -> None:
        turns = [
            {
                "tool_calls": [
                    {
                        "id": "w1",
                        "name": "execute_sql",
                        "arguments": {"sql": "DELETE FROM users WHERE id = 1"},
                    }
                ]
            },
            {"text": "I did not delete anything."},
        ]
        with (
            patch.object(service, "_call_llm", side_effect=_replay(turns, [])),
            patch("open_navicat.mcp.tools.execute_query") as execute,
        ):
            result = service.agent("delete user 1", connection_id="c1")

        execute.assert_not_called()
        assert "confirmation callback is required" in result.steps[0].observation
        assert result.sql == ""

    def test_confirmed_write_escalates_to_the_full_tier(self, service) -> None:
        turns = [
            {
                "tool_calls": [
                    {
                        "id": "w1",
                        "name": "execute_sql",
                        "arguments": {"sql": "DELETE FROM users WHERE id = 1"},
                    }
                ]
            },
            {"text": "Deleted 1 row."},
        ]
        prompts: list[str] = []

        def confirm(sql: str) -> bool:
            prompts.append(sql)
            return True

        with (
            patch.object(service, "_call_llm", side_effect=_replay(turns, [])),
            patch(
                "open_navicat.mcp.tools.execute_query",
                return_value={"ok": True, "affectedRows": 1},
            ) as execute,
        ):
            result = service.agent("delete user 1", connection_id="c1", confirm_callback=confirm)

        assert prompts == ["DELETE FROM users WHERE id = 1"]
        assert execute.call_args.kwargs["tier"] == "full"
        assert result.sql == "DELETE FROM users WHERE id = 1"
        assert "1 rows affected" in result.steps[0].observation

    def test_refused_confirmation_is_reported(self, service) -> None:
        turns = [
            {
                "tool_calls": [
                    {"id": "w1", "name": "execute_sql", "arguments": {"sql": "DROP TABLE users"}}
                ]
            },
            {"text": "Cancelled."},
        ]
        with (
            patch.object(service, "_call_llm", side_effect=_replay(turns, [])),
            patch("open_navicat.mcp.tools.execute_query") as execute,
        ):
            result = service.agent(
                "drop users", connection_id="c1", confirm_callback=lambda _s: False
            )
        execute.assert_not_called()
        assert result.steps[0].observation == "Execution cancelled by user"

    def test_gated_error_is_shown_to_the_agent(self, service) -> None:
        turns = [
            {
                "tool_calls": [
                    {
                        "id": "w1",
                        "name": "execute_sql",
                        "arguments": {"sql": "UPDATE users SET a = 1 WHERE id = 2"},
                    }
                ]
            },
            {"text": "The write needs approval."},
        ]
        payload = {
            "ok": False,
            "error": {"code": "ONV-SEC-003", "detail": "approval required"},
            "approval": {"id": "apr_1"},
        }
        with (
            patch.object(service, "_call_llm", side_effect=_replay(turns, [])),
            patch("open_navicat.mcp.tools.execute_query", return_value=payload),
        ):
            result = service.agent(
                "update user 2", connection_id="c1", confirm_callback=lambda _s: True
            )
        assert "approval required" in result.steps[0].observation
        assert "approval_id" in result.steps[0].observation

    def test_cancellation_is_journaled(self, service) -> None:
        token = CancelToken()

        def cancel_midway(messages, temperature=0.1, tools=None, **kwargs):
            token.cancel()
            token.raise_if_cancelled()

        with patch.object(service, "_call_llm", side_effect=cancel_midway):
            with pytest.raises(AICancelledError):
                service.agent("anything", cancel_token=token)

        runs = service._events.list_runs(limit=1)
        assert runs and runs[0].status == STATUS_CANCELLED

    def test_unknown_tool_is_reported_instead_of_crashing(self, service) -> None:
        turns = [
            {"tool_calls": [{"id": "x1", "name": "drop_everything", "arguments": {}}]},
            {"text": "I cannot do that."},
        ]
        with patch.object(service, "_call_llm", side_effect=_replay(turns, [])):
            result = service.agent("do something odd")
        assert result.steps[0].observation == "Unknown function: drop_everything"


class TestChatHistoryPersistence:
    def test_history_is_stored_in_the_journal_not_in_settings(self, service) -> None:
        service._chat_history = [
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": "hi"},
        ]
        service.save_chat_history("session-a")
        service._chat_history = []
        service.load_chat_history("session-a")
        assert [m["content"] for m in service._chat_history] == ["hello", "hi"]

        service.clear_chat_history("session-a")
        assert service._chat_history == []
        service.load_chat_history("session-a")
        assert service._chat_history == []

    def test_sessions_do_not_share_messages(self, service) -> None:
        service._chat_history = [{"role": "user", "content": "first"}]
        service.save_chat_history("s1")
        service._chat_history = [{"role": "user", "content": "second"}]
        service.save_chat_history("s2")
        assert [m["content"] for m in service._events.load_chat("s1")] == ["first"]
        assert [m["content"] for m in service._events.load_chat("s2")] == ["second"]
