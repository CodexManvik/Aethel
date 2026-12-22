"""One client for every OpenAI-compatible endpoint (Groq, Gemini, OpenRouter,
custom servers and local llama.cpp)."""
import re
from typing import AsyncIterator

import httpx
import openai
from openai import AsyncOpenAI

from .base import (ChatMessage, ProviderError, ReasoningDelta, StreamDone, StreamEvent, TextDelta, ToolCall,
                   ToolCallsReady, ToolSpec, Usage, retry_seconds)

MAX_ERROR_CHARS = 500  # Groq says how long to wait after ~200 characters of who and what
RETRYABLE_STATUS = {408, 409, 425, 429, 500, 502, 503, 504}
# Endpoints that rejected stream_options this session (providers are built per call, so it's module state).
NO_USAGE_OPTION: set[str] = set()


def _usage(u) -> Usage:
    details = getattr(u, "prompt_tokens_details", None)
    cached = getattr(details, "cached_tokens", None) if details is not None else None
    return Usage(int(u.prompt_tokens or 0), int(u.completion_tokens or 0), int(cached or 0))


def _error_text(exc: openai.APIStatusError) -> str:
    body = exc.body
    if isinstance(body, dict):
        err = body.get("error", body)
        if isinstance(err, dict) and err.get("message"):
            return str(err["message"])[:MAX_ERROR_CHARS]
    return str(exc)[:MAX_ERROR_CHARS]


_TOO_LARGE = ("context_length_exceeded", "context length", "context size", "request too large", "maximum context",
              "too many tokens", "reduce the length")
_BAD_TOOL_CALL = ("tool_use_failed", "tool call validation failed", "failed to call a function",
                  "tool choice is none, but model called a tool")


def _code(body) -> str:
    err = body.get("error", body) if isinstance(body, dict) else None
    return str(err.get("code") or "") if isinstance(err, dict) else ""


def _number(name: str, text: str) -> int | None:
    m = re.search(rf"\b{name}:? (\d+)", text)
    return int(m.group(1)) if m else None


def _provider_error(label: str, text: str, body, status: int | None = None, headers=None) -> ProviderError:
    """A provider's error, sorted into what can be done about it (base.ErrorKind)."""
    low = f"{_code(body)} {text}".lower()
    limit, requested = _number("Limit", text), _number("Requested", text)
    never_fits = limit is not None and requested is not None and requested > limit
    kind, retry_after = None, None
    if status == 413 or never_fits or (status in (400, 422, 500, None) and any(p in low for p in _TOO_LARGE)):
        kind = "too_large"  # waiting won't help; another model, or a shorter request, will
    elif any(p in low for p in _BAD_TOOL_CALL):
        kind = "bad_tool_call"
    elif status == 429 or "rate limit" in low:
        kind = "rate_limit"
        try:
            retry_after = float((headers or {}).get("retry-after") or "")
        except ValueError:
            retry_after = retry_seconds(text)
    prefix = f"{label}: HTTP {status}: " if status is not None else f"{label}: "
    return ProviderError(prefix + text, retryable=kind is not None or status is None or status in RETRYABLE_STATUS,
                         status=status, kind=kind, retry_after=retry_after, limit=limit, requested=requested)


def _wire_message(m: ChatMessage) -> dict:
    if m.role == "tool":
        return {"role": "tool", "tool_call_id": m.tool_call_id, "content": m.content}
    if m.tool_calls:
        return {
            "role": m.role,
            "content": m.content or None,
            "tool_calls": [
                {"id": c.id, "type": "function", "function": {"name": c.name, "arguments": c.arguments}}
                for c in m.tool_calls
            ],
        }
    if m.images:
        return {"role": m.role, "content": [{"type": "text", "text": m.content}] + [
            {"type": "image_url", "image_url": {"url": url}} for url in m.images]}
    return {"role": m.role, "content": m.content}


def _wire_tools(tools: list[ToolSpec]) -> list[dict]:
    return [
        {"type": "function", "function": {"name": t.name, "description": t.description, "parameters": t.parameters}}
        for t in tools
    ]


class OpenAICompatProvider:
    def __init__(
        self,
        *,
        provider: str,
        base_url: str,
        api_key: str,
        model: str,
        http_client: httpx.AsyncClient | None = None,
        timeout: float = 60.0,
    ):
        self.label = f"{provider}:{model}"
        self.model = model
        self._endpoint = base_url.rstrip("/")
        self._client = AsyncOpenAI(
            base_url=base_url, api_key=api_key, http_client=http_client, timeout=timeout, max_retries=0
        )

    async def stream(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float,
        max_tokens: int,
        tools: list[ToolSpec] | None = None,
    ) -> AsyncIterator[StreamEvent]:
        kwargs: dict = {
            "model": self.model,
            "messages": [_wire_message(m) for m in messages],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "stream": True,
        }
        if tools:
            kwargs["tools"] = _wire_tools(tools)
        if self._endpoint not in NO_USAGE_OPTION:
            kwargs["stream_options"] = {"include_usage": True}  # a last chunk with the token counts
        try:
            try:
                stream = await self._client.chat.completions.create(**kwargs)
            except openai.APIStatusError as exc:
                if exc.status_code not in (400, 422) or "stream_options" not in _error_text(exc) \
                        or "stream_options" not in kwargs:
                    raise
                NO_USAGE_OPTION.add(self._endpoint)  # an older server: ask without it from now on
                del kwargs["stream_options"]
                stream = await self._client.chat.completions.create(**kwargs)
            finish = None
            usage: Usage | None = None
            pending: dict[int, dict] = {}  # tool calls arrive as deltas keyed by index
            renumbered: dict[int, int] = {}
            last_index: int | None = None
            async for chunk in stream:
                if getattr(chunk, "usage", None) is not None:
                    usage = _usage(chunk.usage)
                if not chunk.choices:
                    continue
                choice = chunk.choices[0]
                delta = choice.delta
                if delta is not None:
                    # Groq and OpenRouter call it "reasoning", llama-server and DeepSeek "reasoning_content"
                    thought = getattr(delta, "reasoning", None) or getattr(delta, "reasoning_content", None)
                    if isinstance(thought, str) and thought:
                        yield ReasoningDelta(thought)
                    if delta.content:
                        yield TextDelta(delta.content)
                    for tc in delta.tool_calls or []:
                        if tc.index is not None:
                            index = renumbered.get(tc.index, tc.index)
                            taken = pending.get(index)
                            if tc.id and taken and taken["id"] and taken["id"] != tc.id:
                                # Some servers (Gemini's) number every parallel call 0: a new id is a new call.
                                index = renumbered[tc.index] = max(pending) + 1
                        else:
                            starts_new = tc.id is not None or (
                                tc.function is not None
                                and tc.function.name
                                and last_index is not None
                                and pending.get(last_index, {}).get("name")
                            )
                            if starts_new:
                                index = (max(pending) + 1) if pending else 0
                            else:
                                index = last_index if last_index is not None else 0
                        last_index = index
                        slot = pending.setdefault(index, {"id": "", "name": "", "arguments": ""})
                        if tc.id:
                            slot["id"] = tc.id
                        if tc.function is not None:
                            if tc.function.name:
                                slot["name"] += tc.function.name
                            if tc.function.arguments:
                                slot["arguments"] += tc.function.arguments
                if choice.finish_reason:
                    finish = choice.finish_reason
            if pending:
                yield ToolCallsReady([
                    ToolCall(id=s["id"] or f"call_{i}", name=s["name"], arguments=s["arguments"] or "{}")
                    for i, s in sorted(pending.items())
                ])
            yield StreamDone(finish, usage)
        except openai.APIStatusError as exc:
            raise _provider_error(self.label, _error_text(exc), exc.body, exc.status_code,
                                  exc.response.headers) from exc
        except (openai.APIConnectionError, httpx.TransportError) as exc:  # timeouts, drops mid-stream
            raise ProviderError(f"{self.label}: {exc.__class__.__name__}", retryable=True) from exc
        except openai.APIError as exc:  # an error event inside the stream, e.g. OpenRouter's upstream failures
            raise _provider_error(self.label, str(exc)[:MAX_ERROR_CHARS], exc.body) from exc

    async def list_models(self) -> list[str]:
        try:
            page = await self._client.models.list()
        except openai.APIStatusError as exc:
            raise ProviderError(
                f"{self.label}: HTTP {exc.status_code}: {_error_text(exc)}", retryable=False, status=exc.status_code
            ) from exc
        except openai.APIConnectionError as exc:
            raise ProviderError(f"{self.label}: {exc.__class__.__name__}", retryable=True) from exc
        return sorted(m.id for m in page.data)
