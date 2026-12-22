"""Chat answers that can search the web and cite what they found (Phase 3 spec §6).

A bounded tool loop: the model may search and read for up to MAX_TOOL_ROUNDS rounds, then it is asked once more,
without tools, to answer from what it found. Web tools are read-tier, so there is no approval step in chat; their
results are wrapped as untrusted data. Only text the model writes is yielded."""
import json
import logging
from contextlib import aclosing
from typing import AsyncIterator, Awaitable, Callable

from ..context.observations import Observation, fit_to_budget
from ..protocol import ToolActivity
from ..providers.base import (ChatMessage, ProviderError, ReasoningDelta, StreamDone, TextDelta, ToolCall, ToolCallsReady,
                              ToolSpec, in_words)
from ..providers.router import NoProviderAvailable, ProviderSwitch, RoleRouter
from ..safety.untrusted import wrap_untrusted
from ..settings import AppSettings
from ..store.repos import Conversation
from ..tools.base import Tool, ToolContext, ToolResult
from ..tools.web import host_of, unlisted_read
from ..usage import estimate_breakdown

log = logging.getLogger("aethel.chat")
MAX_TOOL_ROUNDS = 3
WEB_NOTE = ("You can search the web and read pages with the tools. Cite sources with [n] exactly as numbered in the "
            "results, and never invent a source or a number. If the results don't answer it, say so.")
ANSWER_NOW = "Answer now from what you found."
MAX_WAIT_S = 30.0  # a reply waits this long for a busy model that says when it is free
RESCUE_CHARS = 8000  # what the tools found, when the model said the whole of it was too long
KINDS = {"web_search": "search", "web_read": "read"}


def effective_web(settings: AppSettings, conv: Conversation) -> bool:
    """Whether web tools may be offered in this conversation. Private mode wins over everything; otherwise the
    conversation's own switch, and where it has none, Settings → Allow web access."""
    return not settings.private_mode and (conv.web if conv.web is not None else settings.internet)


def thinking(message_id: str) -> ToolActivity:
    return ToolActivity(message_id=message_id, task_id=None, kind="think", label="Thinking it through")


def waiting(message_id: str, seconds: float, who: str) -> ToolActivity:
    return ToolActivity(message_id=message_id, task_id=None, kind="wait",
                        label=f"{who} is busy, trying again in {in_words(seconds)}")


def _without_tools(convo: list[ChatMessage], shorten: bool = False) -> list[ChatMessage]:
    """The conversation with what the tools found as plain text. A provider can refuse a turn that carries tool calls
    (Groq does when a model reaches for a tool that isn't on offer), and with no tool turns in sight there is nothing
    to reach for."""
    kept = [m for m in convo if m.role != "tool" and not m.tool_calls and m.content != ANSWER_NOW]
    results = [m.content for m in convo if m.role == "tool"]
    if shorten:
        results = [_cut(r, RESCUE_CHARS // len(results)) for r in results]
    found = "\n\n".join(results)
    return [*kept, ChatMessage("user", f"What your searches found:\n\n{found}\n\n{ANSWER_NOW}")]


def _cut(text: str, size: int) -> str:
    """The start of a tool result, keeping the closing tag that marks it as outside data."""
    if len(text) <= size:
        return text
    last = text.rstrip().rsplit("\n", 1)[-1]
    return f"{text[:size]}\n[cut to fit]" + (f"\n{last}" if last.startswith("</untrusted") else "")


def _args(raw: str) -> dict | None:
    try:
        value = json.loads(raw or "{}")
    except ValueError:
        return None
    return value if isinstance(value, dict) else None


def activity_label(name: str, args: dict) -> str:
    if name == "web_read":
        return f"Reading {host_of(str(args.get('url') or '')) or 'a page'}"
    if name == "web_search":
        query = " ".join(str(args.get("query") or "").split())
        return f'Searching "{query[:60]}"'
    return name


def _what(call: ToolCall, args: dict) -> str:
    """What a result was, for the stub that may replace it: 'web_read of https://…'."""
    target = next((str(args[k]) for k in ("url", "query", "path") if args.get(k)), "")
    return f"{call.name} of {target[:120]}" if target else call.name


async def run_web_turn(*, router: RoleRouter, prompt: list[ChatMessage], tools: list[Tool], ctx: ToolContext,
                       sources, publish: Callable[[object], Awaitable[None]], message_id: str,
                       on_switch: Callable[[ProviderSwitch], Awaitable[None]], budget: int,
                       purpose: str = "web_chat", max_wait: float = MAX_WAIT_S) -> AsyncIterator[str]:
    """Yields the reply's text. `sources` is the turn's numbered source list (the tools add to it through ctx).
    `budget` is how many prompt tokens the model about to be called can take (RoleRouter.primary's real limit).
    The loop isn't only for the web: a companion's image_generate goes through it too."""
    ctx.sources = sources
    convo = list(prompt)
    specs = [ToolSpec(t.name, t.description, t.parameters) for t in tools]
    schema_tokens = sum(estimate_breakdown([], specs).values())
    by_name = {t.name: t for t in tools}
    observed: list[Observation] = []
    malformed = 0
    spoke = False
    rescued = False

    async def reply(messages: list[ChatMessage], tools: list[ToolSpec] | None, text: list[str], calls: list[ToolCall]):
        """One model turn: its words as they come, its tool calls into `calls`."""
        async def on_wait(seconds: float, who: str) -> None:
            await publish(waiting(message_id, seconds, who))

        thought = False
        stream = router.stream("chat", messages, tools=tools, on_switch=on_switch, purpose=purpose,
                               ref={"message_id": message_id}, max_wait=max_wait, on_wait=on_wait)
        async with aclosing(stream):
            async for ev in stream:
                if isinstance(ev, TextDelta):
                    if spoke and not text:
                        yield "\n\n"  # a new paragraph after the words that came before the tools
                    text.append(ev.text)
                    yield ev.text
                elif isinstance(ev, ReasoningDelta):
                    if not thought and not text:
                        thought = True
                        await publish(thinking(message_id))
                elif isinstance(ev, ToolCallsReady):
                    calls.extend(ev.calls)
                elif isinstance(ev, StreamDone):
                    pass

    for round_no in range(MAX_TOOL_ROUNDS + 1):
        final = round_no == MAX_TOOL_ROUNDS or malformed >= 2
        if final:
            convo.append(ChatMessage("user", ANSWER_NOW))
        calls: list[ToolCall] = []
        text: list[str] = []
        try:
            async with aclosing(reply(convo, None if final else specs, text, calls)) as words:
                async for piece in words:
                    yield piece
        except (ProviderError, NoProviderAvailable) as exc:
            if not observed or text:  # nothing found to answer from, or the words have started: it's a real failure
                raise
            log.warning("a reply failed after using its tools (%s); answering from what they found", exc)
            rescued = True
            shorten = isinstance(exc, NoProviderAvailable) and exc.too_large is not None
            async with aclosing(reply(_without_tools(convo, shorten), None, text, calls)) as words:
                async for piece in words:
                    yield piece
        spoke = spoke or bool("".join(text).strip())
        if rescued:
            return
        if final or not calls:
            return

        convo.append(ChatMessage("assistant", "".join(text), tool_calls=calls))
        round_malformed = False
        for call in calls:
            args = _args(call.arguments)
            tool = by_name.get(call.name)
            ctx.last_ok = False
            if args is None:
                round_malformed = True
                result = ToolResult(False, f"Error: the arguments for {call.name} were not a JSON object. Try again.")
            elif tool is None:
                result = ToolResult(False, f"Error: there's no tool called {call.name!r}. "
                                           f"Tools: {', '.join(by_name)}.")
            elif unlisted_read(call.name, args, ctx):
                result = ToolResult(False, "Error: I can only open pages that came up in a search, or that you gave me, "
                                           "once I've read outside content. Search again, or ask the user for the address.")
            else:
                if call.name in KINDS:
                    await publish(ToolActivity(message_id=message_id, task_id=None, kind=KINDS[call.name],
                                               label=activity_label(call.name, args)))
                try:
                    result = await tool.handler(args, ctx)
                except Exception as exc:  # a tool that crashes is an error the model can read, not a dead reply
                    result = ToolResult(False, f"Error: {exc}")
            ctx.last_ok = result.ok  # only what a tool really returned counts as an observation
            if result.untrusted:
                ctx.tainted = True  # outside content has been read: see unlisted_read
            convo.append(ChatMessage("tool", wrap_untrusted(call.name, result.content) if result.untrusted
                                     else result.content, tool_call_id=call.id))
            if tool is not None and args is not None and ctx.last_ok:
                observed.append(Observation(len(convo) - 1, call.name, None, _what(call, args), call.name +
                                            json.dumps(args, sort_keys=True)))
        malformed = malformed + 1 if round_malformed else 0
        fit_to_budget(convo, observed, budget, extra=schema_tokens)
