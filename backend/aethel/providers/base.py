import math
import re
from dataclasses import dataclass, field
from typing import AsyncIterator, Literal, Protocol, Union


@dataclass
class ToolSpec:
    name: str
    description: str
    parameters: dict  # JSON Schema for the arguments object


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON text exactly as the model produced it


@dataclass
class ChatMessage:
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    tool_calls: list[ToolCall] | None = None  # assistant turns that called tools
    tool_call_id: str | None = None           # tool results: which call this answers
    images: list[str] = field(default_factory=list)  # data: URLs, for the vision role


@dataclass
class TextDelta:
    text: str


@dataclass
class ReasoningDelta:
    """A piece of a reasoning model's thinking: never part of the reply, only a sign that it's working."""
    text: str


@dataclass
class ToolCallsReady:
    calls: list[ToolCall]


@dataclass
class Usage:
    """Tokens as the provider counted them for one call."""
    prompt: int
    completion: int
    cached: int = 0  # prompt tokens served from the provider's prompt cache


@dataclass
class StreamDone:
    finish_reason: str | None
    usage: Usage | None = None  # None when the provider didn't report it


StreamEvent = Union[TextDelta, ReasoningDelta, ToolCallsReady, StreamDone]


# rate_limit: busy, worth asking again after `retry_after`. too_large: this request will never fit this model.
# bad_tool_call: the provider refused what the model wrote (arguments off the schema, a tool that isn't on offer).
ErrorKind = Literal["rate_limit", "too_large", "bad_tool_call"]
_WAIT_RE = re.compile(r"(?:try again|retry) in ((?:[\d.]+\s*(?:ms|h|m|s)\s*)+)", re.IGNORECASE)
_UNIT_SECONDS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
_ACCOUNT_RE = re.compile(r"\s*(?:in organization )?`?\borg[_-]\w+`?")
PROVIDER_NAMES = {"groq": "Groq", "gemini": "Gemini", "openrouter": "OpenRouter", "local": "The local model"}  # the user's own endpoints join it as they're used


def retry_seconds(text: str) -> float | None:
    """How long an error message asks to wait ("Please try again in 7m12.5s"), or None."""
    m = _WAIT_RE.search(text)
    if m is None:
        return None
    try:
        return sum(float(n) * _UNIT_SECONDS[unit.lower()]
                   for n, unit in re.findall(r"([\d.]+)\s*(ms|h|m|s)", m.group(1), re.IGNORECASE))
    except ValueError:
        return None


def in_words(seconds: float) -> str:
    if seconds < 90:
        n, unit = math.ceil(seconds), "second"
    elif seconds < 5400:
        n, unit = math.ceil(seconds / 60), "minute"
    else:
        n, unit = math.ceil(seconds / 3600), "hour"
    return f"{n} {unit}{'' if n == 1 else 's'}"


class ProviderError(Exception):
    """str() is the provider's own message, for the log; `user_text` is what to show."""

    def __init__(self, message: str, *, retryable: bool, status: int | None = None, kind: ErrorKind | None = None,
                 retry_after: float | None = None, limit: int | None = None, requested: int | None = None):
        super().__init__(message)
        self.retryable = retryable
        self.status = status
        self.kind = kind
        self.retry_after = retry_after  # seconds
        self.limit = limit              # tokens the provider allows, and how many this request came to
        self.requested = requested

    @property
    def provider(self) -> str:
        """Messages start with the "provider:model" they came from."""
        head = str(self).split(":", 1)[0]
        return PROVIDER_NAMES.get(head, head if re.fullmatch(r"[a-z][a-z0-9-]*", head) else "The model")

    @property
    def user_text(self) -> str:
        who = self.provider
        if self.kind == "rate_limit":
            when = f" It should be free again in {in_words(self.retry_after)}." if self.retry_after else ""
            return f"{who} has reached its usage limit for now.{when}"
        if self.kind == "too_large":
            size = f" (it takes {self.limit:,} tokens at a time)" if self.limit else ""
            return f"This was too long for {who}{size}. A model with more room would manage it."
        if self.kind == "bad_tool_call":
            return f"{who}'s model kept calling a tool the wrong way. Try again, or pick another model in Settings."
        if self.status in (401, 403):
            return f"{who} didn't accept the API key. Check it in Settings → Providers."
        if self.status == 404:
            return f"{who} doesn't have that model. Pick another in Settings → Models."
        if self.status is not None and self.status >= 500:
            return f"{who} is having trouble right now ({self.status}). Try again in a moment."
        return _ACCOUNT_RE.sub("", str(self))


class LLMProvider(Protocol):
    label: str

    def stream(
        self,
        messages: list[ChatMessage],
        *,
        temperature: float,
        max_tokens: int,
        tools: list[ToolSpec] | None = None,
    ) -> AsyncIterator[StreamEvent]: ...
