"""Picks a provider per role, walking the failover chain from Settings."""
import logging
import random
import time
from dataclasses import dataclass
from typing import AsyncIterator, Awaitable, Callable

import anyio
import httpx

from ..images.backend import is_loopback
from ..keys import KeyStore
from ..settings import REASONING_REPLY_TOKENS, AppSettings, RouteEntry, SettingsService
from ..usage import UsageLog, estimate_breakdown
from .base import (PROVIDER_NAMES, ChatMessage, LLMProvider, ProviderError, ReasoningDelta, StreamDone, StreamEvent,
                   ToolSpec, Usage)
from .catalog import api_key_for, base_url_for
from .openai_compat import OpenAICompatProvider

log = logging.getLogger("aethel.router")
sleep = anyio.sleep  # replaced in tests
MAX_WAITS = 3        # how often one call waits for a busy provider before giving up
ProviderFactory = Callable[[RouteEntry, str, AppSettings], LLMProvider]
LOCAL_API_KEY = "sk-local"
LOCAL_TIMEOUT_S = 600.0  # a model on this PC's CPU can take minutes to read a long prompt before its first word
# Background work (fact extraction) runs on a small fast model, and falls back to the chat models:
# settings saved before the utility role existed, or a missing key, still work (token spec §5.2).
# Conversation and tasks stand in for each other the same way: with a key for only one of their providers, both work.
ROLE_FALLBACK = {"utility": "chat", "agent": "chat", "chat": "agent"}


def make_provider_factory(http_client: httpx.AsyncClient, local_http: httpx.AsyncClient | None = None) -> ProviderFactory:
    """The production factory: every provider it builds shares `http_client` (one connection pool for the whole
    backend). A server on this PC goes through `local_http` instead, which ignores system proxies: a proxy would
    carry a private-mode conversation off the machine."""
    def factory(entry: RouteEntry, api_key: str, settings: AppSettings) -> LLMProvider:
        base_url = base_url_for(entry.provider, settings)
        here = is_loopback(base_url)
        if (endpoint := settings.endpoint(entry.provider)) is not None:
            PROVIDER_NAMES[endpoint.id] = endpoint.name  # so its errors say "LM Studio", not "lm-studio"
        return OpenAICompatProvider(
            provider=entry.provider,
            base_url=base_url,
            api_key=api_key,
            model=entry.model,
            http_client=(local_http or http_client) if here else http_client,
            **({"timeout": LOCAL_TIMEOUT_S} if here else {}),
        )

    return factory


@dataclass
class ProviderSwitch:
    role: str
    from_label: str
    to_label: str
    reason: str


class NoProviderAvailable(Exception):
    """No model in the chain could answer. str() has every reason, for the log; `user_text` is what to show."""

    def __init__(self, message: str, failures: list[ProviderError] | None = None, local_only: str | None = None):
        super().__init__(message)
        self.local_only = local_only      # why the local model didn't start, when nothing else may be used
        self.failures = failures or []  # the ones that were asked and failed (not the ones with no key)

    @property
    def nothing_set_up(self) -> bool:
        return not self.failures

    @property
    def too_large(self) -> ProviderError | None:
        """The error to shrink the request by, when that's what stopped it."""
        return next((f for f in self.failures if f.kind == "too_large"), None)

    @property
    def user_text(self) -> str:
        if self.nothing_set_up and self.local_only:
            return f"I can only use the model on this PC here, and it isn't running. {self.local_only}"
        if self.nothing_set_up:
            return ("I don't have a model to think with yet. Add an API key in Settings → Providers, or set up a model "
                    "on this PC.")
        return " ".join(dict.fromkeys(f.user_text for f in self.failures))


def _correction(exc: ProviderError, tools: list[ToolSpec] | None) -> ChatMessage:
    """What the model is told after the provider refused its tool call: repeating the same request tends to get the
    same call back."""
    reason = str(exc).split(": ", 1)[-1]
    then = "Call it again with valid arguments, or answer without it." if tools else "No tools are available: answer in words."
    return ChatMessage("user", f"[Your last tool call was rejected before it ran: {reason} {then}]")


class RoleRouter:
    def __init__(self, *, settings: SettingsService, keys: KeyStore, local, factory: ProviderFactory,
                 usage: UsageLog | None = None):
        self.settings = settings
        self.keys = keys
        self.local = local
        self.factory = factory
        self.usage = usage  # every call is recorded here (token-efficiency spec §3)

    def chain(self, role: str) -> list[RouteEntry]:
        s = self.settings.get()
        entries = list(s.roles.get(role, []))
        fallback = ROLE_FALLBACK.get(role)
        # utility: its own small model first, then whatever chat uses. The others only when none of their own could
        # answer, so a busy model never sends a conversation to a provider the user picked for something else.
        if role == "utility":
            entries += [e for e in s.roles.get(fallback, []) if e not in entries]
        elif fallback and not self._could_answer(entries, s):
            borrowed = list(s.roles.get(fallback, []))
            entries = [*borrowed, *(e for e in entries if e not in borrowed)]
        if s.private_mode:
            entries = [e for e in entries if e.provider == "local"] or [RouteEntry(provider="local", model="local")]
        return entries

    def _could_answer(self, entries: list[RouteEntry], s: AppSettings) -> bool:
        if entries and all(is_loopback(base_url_for(e.provider, s)) for e in entries):
            return True  # a role given only models on this PC is meant to stay on it, running or not
        for e in entries:
            if e.provider != "local":
                if api_key_for(e.provider, self.keys, s)[0] is not None:
                    return True
            elif self.local is not None and (not hasattr(self.local, "status") or self.local.status()["why_not"] is None):
                return True
        return False

    def primary(self, role: str) -> list[RouteEntry]:
        """The entry a call would try first: the first with a key (or local, when local is available).
        As a one-item list, for budget_for(entries=…); empty when nothing is usable."""
        s = self.settings.get()
        for entry in self.chain(role):
            if entry.provider == "local":
                if self.local is not None:
                    return [entry]
            elif api_key_for(entry.provider, self.keys, s)[0] is not None:
                return [entry]
        return []

    async def stream(
        self,
        role: str,
        messages: list[ChatMessage],
        *,
        tools: list[ToolSpec] | None = None,
        on_switch: Callable[[ProviderSwitch], Awaitable[None]] | None = None,
        max_tokens: int | None = None,  # overrides settings.max_tokens (the agent role has its own limit)
        temperature: float | None = None,  # overrides settings.temperature (e.g. low for JSON extraction)
        purpose: str = "chat_reply",       # what the call is for, in the usage log (usage.PURPOSES)
        ref: dict | None = None,           # {"task_id"} or {"message_id"} it belongs to
        max_wait: float = 0.0,  # the longest pause to sit out when every model is busy but says when it's free again
        on_wait: Callable[[float, str], Awaitable[None]] | None = None,  # told before each such pause (seconds, who)
    ) -> AsyncIterator[StreamEvent]:
        s = self.settings.get()
        breakdown = estimate_breakdown(messages, tools) if self.usage is not None else {}
        limit = max_tokens if max_tokens is not None else s.max_tokens
        temp = temperature if temperature is not None else s.temperature
        errors: list[str] = []
        failures: list[ProviderError] = []
        failed_label: str | None = None
        entries = self.chain(role)
        only_local = all(e.provider == "local" for e in entries)  # private mode, or nothing else chosen
        local_reason: str | None = None
        for waits in range(MAX_WAITS + 1):
            busy: list[tuple[float, RouteEntry]] = []  # the models that said when to come back
            for entry in entries:
                label = f"{entry.provider}:{entry.model}"
                if entry.provider == "local":
                    if self.local is None:
                        errors.append(f"{label}: local models are not available")
                        local_reason = "Local models are not available."
                        continue
                    try:
                        await anyio.to_thread.run_sync(self.local.ensure_running)
                    except Exception as exc:  # LocalLLMUnavailable or OS errors
                        errors.append(f"{label}: {exc}")
                        local_reason = str(exc)
                        continue
                    api_key = LOCAL_API_KEY
                else:
                    api_key, why = api_key_for(entry.provider, self.keys, s)
                    if api_key is None:
                        errors.append(f"{label}: {why}")
                        continue
                provider = self.factory(entry, api_key, s)
                if failed_label is not None and failed_label != label and on_switch is not None:
                    await on_switch(ProviderSwitch(role, failed_label, label, failures[-1].user_text))
                asked = messages
                for attempt in range(2):  # the second only after a rejected tool call
                    started = False  # whether the caller got anything it may have shown
                    status = "cancelled"  # the consumer stopped reading (stop button, shutdown), unless set below
                    usage: Usage | None = None
                    t0 = time.perf_counter()
                    try:
                        async for event in provider.stream(
                            asked, temperature=temp, tools=tools,
                            # thinking uses it first
                            max_tokens=max(limit, REASONING_REPLY_TOKENS) if entry.reasoning else limit,
                        ):
                            if isinstance(event, StreamDone):
                                usage = event.usage
                            if not isinstance(event, ReasoningDelta):
                                started = True
                            yield event
                        status = "ok"
                        return
                    except ProviderError as exc:
                        status = "error"
                        if started or not exc.retryable:
                            raise
                        log.info("%s call to %s failed: %s", role, label, exc)
                        if exc.kind == "bad_tool_call" and attempt == 0:
                            asked = [*messages, _correction(exc, tools)]
                            continue
                        errors.append(str(exc))
                        failures.append(exc)
                        failed_label = label
                        if exc.kind == "rate_limit" and exc.retry_after is not None and exc.retry_after <= max_wait:
                            busy.append((exc.retry_after, entry))
                    except Exception:
                        status = "error"
                        raise
                    finally:
                        if status == "cancelled" and usage is not None:
                            status = "ok"  # the reply was complete; the reader just stopped after the final chunk
                        if self.usage is not None:
                            self.usage.record(role=role, purpose=purpose, provider=entry.provider, model=entry.model,
                                              ref=ref, usage=usage, breakdown=breakdown, status=status, started=started,
                                              latency_ms=int((time.perf_counter() - t0) * 1000))
                    break
            if not busy or waits == MAX_WAITS:
                break
            # Every model failed, but at least one says it's free again shortly: ask those once more, soonest first.
            busy.sort(key=lambda b: b[0])
            pause = busy[0][0] + 0.5 + random.uniform(0, 0.5)  # its clock isn't ours
            if on_wait is not None:
                first = busy[0][1].provider
                await on_wait(pause, PROVIDER_NAMES.get(first, first))
            await sleep(pause)
            entries = [entry for _, entry in busy]
            errors, failures = [], []
        raise NoProviderAvailable("; ".join(errors) or f"No providers configured for role '{role}'.", failures,
                                  local_reason if only_local else None)
