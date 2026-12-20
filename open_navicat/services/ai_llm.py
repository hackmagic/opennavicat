"""LLM transport adapters, error classification and retry policy.

Split out of :mod:`open_navicat.services.ai_service` so the service focuses on
prompts and agent orchestration while provider quirks live in one place:

* :class:`OpenAICompatibleAdapter` covers ``openai`` and ``deepseek`` (both
  speak the OpenAI SDK protocol);
* :class:`OllamaAdapter` and :class:`CustomChatAdapter` cover local HTTP
  endpoints (native Ollama chat JSON and an arbitrary OpenAI-compatible URL);
* :func:`classify_llm_error` maps provider exceptions to a stable
  :class:`ErrorInfo` (kind / retryable / retry-after) so callers can make
  decisions without importing ``openai`` or ``httpx``;
* :func:`retry_llm` applies exponential backoff with optional jitter and
  cancellation, and :class:`CancelToken` lets callers abort an in-flight call.
"""

from __future__ import annotations

import json
import logging
import os
import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from open_navicat.errors import AIError, AITransientError

_log = logging.getLogger("opennavicat.ai")

__all__ = [
    "AICancelledError",
    "CancelToken",
    "CustomChatAdapter",
    "ErrorInfo",
    "LLMResponse",
    "OllamaAdapter",
    "OpenAICompatibleAdapter",
    "RetryPolicy",
    "classify_llm_error",
    "classify_status",
    "make_adapter",
    "normalize_chat_tool_calls",
    "parse_tool_arguments",
    "retry_llm",
    "wrap_llm_error",
]


class AICancelledError(AIError):
    """The caller cancelled the AI request."""

    CODE = "ONV-AI-003"
    MESSAGE_KEY = "ai.cancelled"


@dataclass
class LLMResponse:
    """Provider-neutral result of one chat completion."""

    text: str = ""
    tool_calls: list[dict[str, Any]] | None = None
    provider: str = ""
    model: str = ""
    streamed: bool = False


class CancelToken:
    """Thread-safe cancellation flag shared with an in-flight LLM call."""

    def __init__(self) -> None:
        self._event = threading.Event()

    def cancel(self) -> None:
        self._event.set()

    @property
    def cancelled(self) -> bool:
        return self._event.is_set()

    def raise_if_cancelled(self) -> None:
        if self._event.is_set():
            raise AICancelledError("AI call cancelled")


@dataclass(frozen=True)
class ErrorInfo:
    """Classification of a provider failure."""

    kind: str
    retryable: bool
    status: int | None = None
    retry_after: float | None = None
    message: str = ""


def _parse_retry_after(headers: Any) -> float | None:
    if headers is None:
        return None
    try:
        raw = headers.get("retry-after") or headers.get("Retry-After")
    except AttributeError:
        return None
    if raw is None:
        return None
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return None


def classify_status(status: int | None) -> tuple[str, bool]:
    """Map an HTTP status to ``(kind, retryable)``."""
    if status is None:
        return "unknown", False
    if status == 429:
        return "rate_limit", True
    if status in (401, 403):
        return "auth", False
    if status == 404:
        return "not_found", False
    if status == 408:
        return "timeout", True
    if 400 <= status < 500:
        return "bad_request", False
    if 500 <= status < 600:
        return "server", True
    return "unknown", False


def classify_llm_error(exc: BaseException) -> ErrorInfo:
    """Classify any provider/SDK/HTTP exception without importing those libs."""
    if isinstance(exc, AICancelledError):
        return ErrorInfo(kind="cancelled", retryable=False, message=str(exc))

    status: int | None = None
    raw_status = getattr(exc, "status_code", None)
    if isinstance(raw_status, int):
        status = raw_status
    response = getattr(exc, "response", None)
    if status is None and response is not None:
        resp_status = getattr(response, "status_code", None)
        if isinstance(resp_status, int):
            status = resp_status
    retry_after = _parse_retry_after(getattr(response, "headers", None))
    name = type(exc).__name__
    text = str(exc)

    if status is not None:
        kind, retryable = classify_status(status)
        if getattr(exc, "retry_after", None) is not None:
            retry_after = getattr(exc, "retry_after", retry_after)
        return ErrorInfo(kind, retryable, status, retry_after, text)

    if isinstance(exc, AITransientError):
        return ErrorInfo(kind="transient", retryable=True, retry_after=retry_after, message=text)
    if isinstance(exc, AIError):
        return ErrorInfo(kind="api", retryable=False, message=text)

    lowered = name.lower()
    if "timeout" in lowered or isinstance(exc, TimeoutError):
        return ErrorInfo(kind="timeout", retryable=True, message=text)
    if "connection" in lowered or "connect" in lowered or isinstance(exc, ConnectionError):
        return ErrorInfo(kind="connection", retryable=True, message=text)
    if "ratelimit" in lowered or "rate_limit" in lowered:
        return ErrorInfo(kind="rate_limit", retryable=True, message=text)
    return ErrorInfo(kind="unknown", retryable=False, message=text)


def wrap_llm_error(exc: BaseException, provider: str) -> AIError:
    """Turn a raw SDK/HTTP exception into ``AIError`` or ``AITransientError``."""
    if isinstance(exc, (AIError, AICancelledError)):
        return exc  # type: ignore[return-value]
    info = classify_llm_error(exc)
    status_part = f" ({info.status})" if info.status is not None else ""
    if info.retryable:
        err = AITransientError(f"{provider} transient error{status_part}: {exc}", from_exc=exc)
        err.retry_after = info.retry_after  # type: ignore[attr-defined]
        return err
    return AIError(f"{provider} API error{status_part}: {exc}", from_exc=exc)


@dataclass(frozen=True)
class RetryPolicy:
    """Exponential backoff knobs for transient LLM failures."""

    attempts: int = 3
    base_delay: float = 1.5
    max_delay: float = 30.0
    jitter: float = 0.0

    def delay_for(self, attempt: int, retry_after: float | None = None) -> float:
        delay = min(self.max_delay, float(self.base_delay) ** attempt)
        if retry_after is not None:
            delay = max(delay, retry_after)
            delay = min(delay, self.max_delay)
        if self.jitter > 0:
            delay += random.uniform(0.0, self.jitter * delay)
        return delay


def retry_llm(
    call: Callable[[], Any],
    policy: RetryPolicy | None = None,
    *,
    sleep: Callable[[float], None] = time.sleep,
    on_retry: Callable[[int, Exception, float], None] | None = None,
    cancel_token: CancelToken | None = None,
    provider: str = "AI",
) -> Any:
    """Run ``call`` with retries for transient failures only."""
    policy = policy or RetryPolicy()
    attempts = max(1, int(policy.attempts))
    last_error: Exception | None = None
    for attempt in range(attempts):
        if cancel_token is not None:
            cancel_token.raise_if_cancelled()
        try:
            return call()
        except AITransientError as exc:
            last_error = exc
            if attempt >= attempts - 1:
                break
            retry_after = getattr(exc, "retry_after", None)
            delay = policy.delay_for(attempt, retry_after)
            if on_retry is not None:
                on_retry(attempt + 1, exc, delay)
            else:
                _log.warning(
                    "Transient %s error (attempt %d/%d): %s — retrying in %.2fs",
                    provider,
                    attempt + 1,
                    attempts,
                    exc,
                    delay,
                )
            sleep(delay)
    _log.error("AI call failed after %d attempts: %s", attempts, last_error)
    raise AIError(f"AI provider unavailable after {attempts} retries: {last_error}")


# ---- response normalisation ------------------------------------------------


def parse_tool_arguments(raw: Any) -> dict[str, Any]:
    """Arguments arrive as a dict (Ollama/OpenAI SDK) or a JSON string."""
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def normalize_chat_tool_calls(raw_calls: Any) -> list[dict[str, Any]] | None:
    """Normalise the OpenAI HTTP / Ollama ``tool_calls`` array shape."""
    if not raw_calls:
        return None
    out: list[dict[str, Any]] = []
    for index, call in enumerate(raw_calls):
        if not isinstance(call, dict):
            continue
        fn = call.get("function") or {}
        out.append(
            {
                "id": call.get("id") or f"call_{index}",
                "name": fn.get("name", ""),
                "arguments": parse_tool_arguments(fn.get("arguments", {})),
            }
        )
    return out or None


def _openai_sdk_tool_calls(raw_calls: Any) -> list[dict[str, Any]] | None:
    if not raw_calls:
        return None
    out: list[dict[str, Any]] = []
    for index, call in enumerate(raw_calls):
        fn = getattr(call, "function", None)
        out.append(
            {
                "id": getattr(call, "id", None) or f"call_{index}",
                "name": getattr(fn, "name", "") if fn is not None else "",
                "arguments": parse_tool_arguments(
                    getattr(fn, "arguments", {}) if fn is not None else {}
                ),
            }
        )
    return out or None


# ---- adapters --------------------------------------------------------------


class OpenAICompatibleAdapter:
    """OpenAI SDK transport used by ``openai`` and ``deepseek``."""

    default_base_url: str | None = None
    default_model: str = ""
    api_key_env = ""
    provider = "openai"

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str,
        model: str,
        timeout: float,
        provider: str | None = None,
    ) -> None:
        self._api_key = api_key
        self._base_url = base_url
        self._model = model
        self._timeout = timeout
        if provider:
            self.provider = provider
        if self.provider == "deepseek":
            self.default_base_url = "https://api.deepseek.com/v1"
            self.default_model = "deepseek-chat"
            self.api_key_env = "DEEPSEEK_API_KEY"
        elif self.provider == "openai":
            self.default_model = "gpt-4o-mini"

    def _effective_key(self) -> str:
        if self._api_key:
            return self._api_key
        if self.api_key_env:
            return os.environ.get(self.api_key_env, "")
        return ""

    def _effective_base(self) -> str | None:
        base = self._base_url or self.default_base_url
        return base or None

    def _effective_model(self) -> str:
        return self._model or self.default_model

    def complete(
        self,
        messages: list[dict[str, Any]],
        temperature: float = 0.1,
        tools: list[dict[str, Any]] | None = None,
        *,
        stream: bool = False,
        cancel_token: CancelToken | None = None,
    ) -> LLMResponse:
        try:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            from openai import OpenAI

            client = OpenAI(
                api_key=self._effective_key(),
                base_url=self._effective_base(),
                timeout=self._timeout,
            )
            kwargs: dict[str, Any] = {
                "model": self._effective_model(),
                "messages": messages,
                "temperature": temperature,
            }
            if tools:
                kwargs["tools"] = tools
            if stream and not tools:
                kwargs["stream"] = True
                return self._stream(client, kwargs, cancel_token)
            response = client.chat.completions.create(**kwargs)
            msg = response.choices[0].message
            return LLMResponse(
                text=msg.content or "",
                tool_calls=_openai_sdk_tool_calls(getattr(msg, "tool_calls", None)),
                provider=self.provider,
                model=self._effective_model(),
            )
        except AIError:
            raise
        except Exception as exc:  # noqa: BLE001 - boundary maps provider exceptions
            if cancel_token is not None and cancel_token.cancelled:
                raise AICancelledError("AI call cancelled") from exc
            raise wrap_llm_error(exc, self.provider.capitalize()) from exc

    def _stream(
        self,
        client: Any,
        kwargs: dict[str, Any],
        cancel_token: CancelToken | None,
    ) -> LLMResponse:
        chunks: list[str] = []
        for chunk in client.chat.completions.create(**kwargs):
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            choices = getattr(chunk, "choices", None) or []
            if not choices:
                continue
            delta = getattr(choices[0], "delta", None)
            piece = getattr(delta, "content", None) if delta is not None else None
            if piece:
                chunks.append(piece)
        return LLMResponse(
            text="".join(chunks),
            tool_calls=None,
            provider=self.provider,
            model=self._effective_model(),
            streamed=True,
        )


class OllamaAdapter:
    """Native Ollama ``/api/chat`` transport."""

    provider = "ollama"

    def __init__(self, *, base_url: str, model: str, timeout: float) -> None:
        self._base_url = (base_url or "http://localhost:11434").rstrip("/")
        self._model = model or "llama3"
        self._timeout = timeout

    def complete(
        self,
        messages: list[dict[str, Any]],
        temperature: float = 0.1,
        tools: list[dict[str, Any]] | None = None,
        *,
        stream: bool = False,
        cancel_token: CancelToken | None = None,
    ) -> LLMResponse:
        import httpx

        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "stream": bool(stream and not tools),
            "options": {"temperature": temperature},
        }
        if tools:
            payload["tools"] = tools
        url = f"{self._base_url}/api/chat"
        try:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            if payload["stream"]:
                pieces: list[str] = []
                with httpx.stream("POST", url, json=payload, timeout=self._timeout) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        if cancel_token is not None:
                            cancel_token.raise_if_cancelled()
                        if not line:
                            continue
                        try:
                            event = json.loads(line)
                        except json.JSONDecodeError:
                            continue
                        piece = (event.get("message") or {}).get("content") or ""
                        if piece:
                            pieces.append(piece)
                return LLMResponse(
                    text="".join(pieces),
                    tool_calls=None,
                    provider=self.provider,
                    model=self._model,
                    streamed=True,
                )
            response = httpx.post(url, json=payload, timeout=self._timeout)
            response.raise_for_status()
            data = response.json()
            msg = data.get("message", {}) or {}
            return LLMResponse(
                text=msg.get("content", "") or "",
                tool_calls=normalize_chat_tool_calls(msg.get("tool_calls")),
                provider=self.provider,
                model=self._model,
            )
        except AIError:
            raise
        except Exception as exc:  # noqa: BLE001
            if cancel_token is not None and cancel_token.cancelled:
                raise AICancelledError("AI call cancelled") from exc
            raise wrap_llm_error(exc, "Ollama") from exc


class CustomChatAdapter:
    """OpenAI-compatible HTTP endpoint over ``httpx`` (no SDK required)."""

    provider = "custom"

    def __init__(self, *, url: str, api_key: str, model: str, timeout: float) -> None:
        self._url = url or "http://localhost:8000/v1/chat/completions"
        self._api_key = api_key
        self._model = model
        self._timeout = timeout

    def complete(
        self,
        messages: list[dict[str, Any]],
        temperature: float = 0.1,
        tools: list[dict[str, Any]] | None = None,
        *,
        stream: bool = False,
        cancel_token: CancelToken | None = None,
    ) -> LLMResponse:
        import httpx

        headers = {"Content-Type": "application/json"}
        if self._api_key:
            headers["Authorization"] = f"Bearer {self._api_key}"
        payload: dict[str, Any] = {
            "model": self._model,
            "messages": messages,
            "temperature": temperature,
        }
        if tools:
            payload["tools"] = tools
        if stream and not tools:
            payload["stream"] = True
        try:
            if cancel_token is not None:
                cancel_token.raise_if_cancelled()
            if payload.get("stream"):
                pieces: list[str] = []
                with httpx.stream(
                    "POST",
                    self._url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                ) as resp:
                    resp.raise_for_status()
                    for line in resp.iter_lines():
                        if cancel_token is not None:
                            cancel_token.raise_if_cancelled()
                        if not line or not line.startswith("data:"):
                            continue
                        data_text = line[5:].strip()
                        if not data_text or data_text == "[DONE]":
                            continue
                        try:
                            event = json.loads(data_text)
                        except json.JSONDecodeError:
                            continue
                        choices = event.get("choices") or []
                        if not choices:
                            continue
                        delta = choices[0].get("delta") or {}
                        piece = delta.get("content") or ""
                        if piece:
                            pieces.append(piece)
                return LLMResponse(
                    text="".join(pieces),
                    tool_calls=None,
                    provider=self.provider,
                    model=self._model,
                    streamed=True,
                )
            response = httpx.post(
                self._url, json=payload, headers=headers, timeout=self._timeout
            )
            response.raise_for_status()
            data = response.json()
            msg = data.get("choices", [{}])[0].get("message", {}) or {}
            return LLMResponse(
                text=msg.get("content", "") or "",
                tool_calls=normalize_chat_tool_calls(msg.get("tool_calls")),
                provider=self.provider,
                model=self._model,
            )
        except AIError:
            raise
        except Exception as exc:  # noqa: BLE001
            if cancel_token is not None and cancel_token.cancelled:
                raise AICancelledError("AI call cancelled") from exc
            raise wrap_llm_error(exc, "Custom API") from exc


def make_adapter(
    provider: str,
    *,
    api_key: str,
    api_base: str,
    model: str,
    timeout: float,
) -> Any:
    """Create the adapter for ``provider`` (unknown names use OpenAI)."""
    name = (provider or "openai").strip().lower()
    if name == "deepseek":
        return OpenAICompatibleAdapter(
            api_key=api_key,
            base_url=api_base,
            model=model,
            timeout=timeout,
            provider="deepseek",
        )
    if name == "ollama":
        return OllamaAdapter(base_url=api_base, model=model, timeout=timeout)
    if name == "custom":
        return CustomChatAdapter(
            url=api_base, api_key=api_key, model=model, timeout=timeout
        )
    return OpenAICompatibleAdapter(
        api_key=api_key, base_url=api_base, model=model, timeout=timeout, provider="openai"
    )
