"""Runs chat turns: persist → stream from the router → persist → emit events."""
import asyncio
import logging
import re
from contextlib import aclosing
from dataclasses import dataclass
from typing import Awaitable, Callable, Literal

import anyio

from ..context.builder import budget_for
from ..context.recipes import chat_context
from ..hub import EventHub
from ..images.tool import chat_image_tool
from ..personas.prompt import persona_system_prompt
from ..personas.tone import Tone, prompt_line
from ..protocol import (ContextUsed, ConversationUpdated, ErrorEvent, MessageEnd, MessageStart, ProviderSwitched,
                        Source, Sources, Token, ToneChanged, UserMessage)
from ..providers.base import ChatMessage, ProviderError, ReasoningDelta, TextDelta
from ..providers.router import NoProviderAvailable, ProviderSwitch, RoleRouter
from ..settings import SettingsService
from ..store.repos import Conversation, ConversationRepo, MessageRepo
from ..tools.base import Tool, ToolContext
from ..tools.web import SourceList
from .persona import system_prompt, time_note
from .web_loop import MAX_WAIT_S, WEB_NOTE, effective_web, run_web_turn, thinking, waiting

log = logging.getLogger("aethel.chat")
TITLE_MAX = 48
CALL_MAX_WAIT_S = 4.0  # on a call, a longer silence than this is worse than saying it didn't work
TextSink = Callable[[str], Awaitable[None]]


@dataclass
class TurnResult:
    user_message_id: str | None
    assistant_message_id: str | None
    status: Literal["complete", "stopped", "error"]


def make_title(text: str) -> str:
    flat = re.sub(r"\s+", " ", text).strip()
    return flat if len(flat) <= TITLE_MAX else flat[: TITLE_MAX - 1].rstrip() + "…"


class ChatService:
    def __init__(self, *, conversations: ConversationRepo, messages: MessageRepo, router: RoleRouter,
                 settings: SettingsService, hub: EventHub,
                 task_note: Callable[[str], str | None] | None = None,
                 facts=None, episodic=None, extractor=None,
                 web_tools: Callable[[], list[Tool]] | None = None, personas=None, tone=None, lines=None,
                 images=None, image_rule=None):
        self.images = images            # images.service.ImageService: a companion's photos; None: never offered
        self.image_rule = image_rule    # images.tool.FrequencyRule: whether this message may get one
        self.personas = personas    # PersonaStore: who the conversation is with; None: always the built-in text
        self.tone = tone            # personas.tone.ToneEngine: a companion's running mood; None: off
        self.lines = lines          # personas.lines.PersonaLines: imported messages, recalled as style examples
        self.web_tools = web_tools  # the web tools to offer when a conversation has the web on; None: never
        self.conversations = conversations
        self.messages = messages
        self.router = router
        self.settings = settings
        self.hub = hub
        self.task_note = task_note
        self.facts = facts          # FactStore: remembered facts recalled into the prompt
        self.episodic = episodic    # EpisodicIndex: earlier exchanges recalled, and each finished one indexed
        self.extractor = extractor  # FactExtractor: runs after each reply
        self._active: dict[str, asyncio.Task] = {}
        self._partials: dict[str, list[str]] = {}
        self._stop_requested: set[str] = set()
        self._tasks: set[asyncio.Task] = set()
        # conversation_id -> [lock, number of turns holding or waiting on it]
        self._locks: dict[str, list] = {}

    def start_turn(self, event: UserMessage) -> None:
        task = asyncio.create_task(self._turn(event))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def partial(self, message_id: str) -> str | None:
        """Text streamed so far for a reply still in flight, else None."""
        parts = self._partials.get(message_id)
        return "".join(parts) if parts is not None else None

    async def stop(self, message_id: str) -> bool:
        """Cancel a running reply (its turn persists the partial text and
        publishes message_end). A row still marked streaming with no task
        behind it is ended here instead. Unknown or finished: no-op."""
        task = self._active.get(message_id)
        if task is not None:
            self._stop_requested.add(message_id)
            task.cancel()
            return True
        if self.messages.mark_stopped_if_streaming(message_id):
            await self.hub.publish(MessageEnd(message_id=message_id, status="stopped"))
            return True
        return False

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.gather(*list(self._tasks), return_exceptions=True)

    async def shutdown(self, timeout: float = 10.0) -> None:
        try:
            await asyncio.wait_for(self.wait_idle(), timeout=timeout)
        except asyncio.TimeoutError:
            for task in list(self._tasks):
                task.cancel()
            if self._tasks:
                await asyncio.gather(*list(self._tasks), return_exceptions=True)
        if self.extractor is not None:
            await self.extractor.shutdown(timeout)

    async def run_turn(self, event: UserMessage, *, sink: TextSink | None = None, meta: dict | None = None,
                       started: Callable[[str, str], None] | None = None) -> TurnResult:
        """A turn whose text also goes to `sink` as it streams (a call speaks it); see `_turn`."""
        return await self._turn(event, sink=sink, meta=meta, started=started)

    async def _turn(self, event: UserMessage, *, sink: TextSink | None = None, meta: dict | None = None,
                       started: Callable[[str, str], None] | None = None) -> TurnResult:
        """One reply at a time per conversation. The lock is taken BEFORE the user message is persisted, so the DB
        order stays user1, assistant1, user2, assistant2 and each turn's context includes the previous reply.

        `sink` also gets each streamed piece of text (a call speaks the reply as it comes); `meta` is stored on both
        messages (e.g. {"modality": "voice"}); `started(user_id, assistant_id)` says which messages the turn made,
        so a caller can stop the reply while it streams."""
        entry = self._locks.setdefault(event.conversation_id, [asyncio.Lock(), 0])
        entry[1] += 1
        try:
            async with entry[0]:
                return await self._run_turn(event, sink, dict(meta or {}), started)
        finally:
            entry[1] -= 1
            if entry[1] == 0:
                self._locks.pop(event.conversation_id, None)

    async def _run_turn(self, event: UserMessage, sink: TextSink | None, base_meta: dict,
                        started: Callable[[str, str], None] | None) -> TurnResult:
        publish = self.hub.publish
        conv = self.conversations.get(event.conversation_id)
        if conv is None:
            await publish(ErrorEvent(message="Conversation not found.", code="bad_request",
                                     conversation_id=event.conversation_id))
            return TurnResult(None, None, "error")
        user_msg = self.messages.add(conv.id, "user", event.text, meta=base_meta)
        assistant = self.messages.add(conv.id, "assistant", "", status="streaming", meta=base_meta)
        self._active[assistant.id] = asyncio.current_task()
        parts = self._partials[assistant.id] = []
        if started is not None:
            started(user_msg.id, assistant.id)
        status = "complete"
        failure: tuple[str, str] | None = None  # (what went wrong, its code): kept with the message, so a reload shows it
        web_tools = self._web_tools_for(conv)
        sources = SourceList() if web_tools else None
        if sources is not None:
            sources.seed(event.text)  # an address the user wrote is theirs to ask for
        try:
            await publish(MessageStart(conversation_id=conv.id, message_id=assistant.id,
                                       user_message_id=user_msg.id, client_id=event.client_id))
            if not conv.title:
                title = make_title(event.text)
                self.conversations.rename(conv.id, title)
                await publish(ConversationUpdated(conversation_id=conv.id, title=title))

            async def on_switch(sw: ProviderSwitch) -> None:
                await publish(ProviderSwitched(role=sw.role, from_provider=sw.from_label, to_provider=sw.to_label,
                                               reason=sw.reason, message_id=assistant.id))

            prompt, recalled = await self._context(conv, assistant.id, event.text, web=bool(web_tools))
            if recalled["facts"] or recalled["episodes"]:
                self.messages.update(assistant.id, meta={**base_meta, "context": recalled})
                await publish(ContextUsed(message_id=assistant.id, **recalled))
            tools = [*web_tools, *await self._image_tools_for(conv, event.text, assistant.id)]
            max_wait = MAX_WAIT_S if sink is None else CALL_MAX_WAIT_S
            if tools:
                s = self.settings.get()
                deltas = run_web_turn(
                    router=self.router, prompt=prompt, tools=tools, ctx=ToolContext(task_id=None),
                    sources=sources, publish=publish, message_id=assistant.id, on_switch=on_switch,
                    budget=budget_for(s, "chat", s.max_tokens, capped=False, entries=self.router.primary("chat")),
                    purpose="web_chat" if web_tools else "chat_reply", max_wait=max_wait)
            else:
                deltas = self._plain_turn(prompt, on_switch, assistant.id, max_wait)
            async with aclosing(deltas):
                async for text in deltas:
                    parts.append(text)
                    await publish(Token(message_id=assistant.id, text=text))
                    if sink is not None:
                        try:
                            await sink(text)
                        except Exception:  # the reply matters more than whatever is listening to it
                            log.exception("the text sink failed")
        except asyncio.CancelledError:
            status = "stopped"
            if assistant.id not in self._stop_requested:
                raise  # shutdown or a caller's cancellation: persist below, then propagate
        except NoProviderAvailable as exc:
            status, failure = "error", (exc.user_text, "no_provider" if exc.nothing_set_up else "provider_error")
            log.warning("no provider for a reply: %s", exc)
            await publish(ErrorEvent(message=failure[0], code=failure[1], message_id=assistant.id))
        except ProviderError as exc:
            status, failure = "error", (exc.user_text, "provider_error")
            log.warning("a reply failed: %s", exc)
            await publish(ErrorEvent(message=exc.user_text, code="provider_error", message_id=assistant.id))
        except Exception:
            log.exception("chat turn failed")
            status, failure = "error", ("Something went wrong while replying.", "internal")
            await publish(ErrorEvent(message=failure[0], code=failure[1], message_id=assistant.id))
        finally:
            self.messages.update(assistant.id, content="".join(parts), status=status)
            if failure is not None:
                self.messages.merge_meta(assistant.id, lambda m: {**m, "error": failure[0], "error_code": failure[1]})
            if sources is not None and sources.all():  # before the end of the message, so [n] can become footnotes
                listed = [Source(n=s.n, title=s.title, url=s.url) for s in sources.all()]
                # False if the conversation was deleted mid-reply; merged, so a photo finishing meanwhile isn't lost
                if self.messages.merge_meta(assistant.id, lambda m: {**m, "sources": [s.model_dump() for s in listed]}):
                    await publish(Sources(message_id=assistant.id, task_id=None, sources=listed))
            self._active.pop(assistant.id, None)
            self._partials.pop(assistant.id, None)
            self._stop_requested.discard(assistant.id)
            await publish(MessageEnd(message_id=assistant.id, status=status))
        await self._after_turn(conv, user_msg, assistant.id, status)
        return TurnResult(user_msg.id, assistant.id, status)

    async def _after_turn(self, conv, user_msg, assistant_id: str, status: str) -> None:
        """Memory upkeep once the reply is saved: index the exchange, then look for facts to remember."""
        if status == "complete" and self.episodic is not None and self.settings.get().memory.episodic_enabled:
            final = self.messages.get(assistant_id)
            try:
                await anyio.to_thread.run_sync(self.episodic.add_exchange, user_msg, final)
            except Exception:
                log.exception("indexing the exchange failed")
        if status == "complete":
            await self._step_tone(conv, user_msg.content)
        if status in ("complete", "stopped") and self.extractor is not None:
            self.extractor.schedule(conversation_id=conv.id, persona_id=conv.persona_id, user_message_id=user_msg.id)

    async def reply_done(self, message_id: str) -> None:
        """Returns once that reply's turn has finished (at once if it isn't running)."""
        task = self._active.get(message_id)
        if task is not None and task is not asyncio.current_task():
            await asyncio.wait({task})

    async def _image_tools_for(self, conv, user_text: str, message_id: str) -> list[Tool]:
        """image_generate, when the persona may send a photo now (its frequency rule) and some image model is
        available (in private mode only one on this PC). A failure here never costs the reply."""
        if self.images is None or self.image_rule is None:
            return []
        persona = self.persona_for(conv.persona_id)
        try:
            if persona is None or not await self.image_rule.allowed(persona, conv.id, user_text):
                return []
            if await self.images.backend() is None:
                return []
        except Exception:
            log.exception("deciding whether to offer a photo failed")
            return []
        return [chat_image_tool(self.images, persona, conv.id, message_id)]

    async def _step_tone(self, conv, text: str) -> None:
        """A companion's tone moves with what the user said; the UI's glow follows it."""
        persona = self.persona_for(conv.persona_id)
        if not self._tone_on(persona):
            return
        try:
            meta = self.conversations.meta(conv.id)
            state = await anyio.to_thread.run_sync(self.tone.step, Tone(**meta.get("tone", {})), text)
            self.conversations.update_meta(conv.id, {"tone": {"mood": state.mood, "energy": state.energy}})
            await self.hub.publish(ToneChanged(conversation_id=conv.id, **state.to_dict()))
        except Exception:
            log.exception("the tone engine failed")

    def _web_tools_for(self, conv: Conversation) -> list[Tool]:
        """The web tools this conversation may use: none unless the web is on for it (private mode: never)."""
        if self.web_tools is None or not effective_web(self.settings.get(), conv):
            return []
        return self.web_tools()

    async def _plain_turn(self, prompt: list[ChatMessage], on_switch, message_id: str, max_wait: float = MAX_WAIT_S):
        """A reply with no tools: the model's text as it streams."""
        async def on_wait(seconds: float, who: str) -> None:
            await self.hub.publish(waiting(message_id, seconds, who))

        quiet = True  # nothing shown yet: worth saying that it's thinking
        stream = self.router.stream("chat", prompt, on_switch=on_switch, purpose="chat_reply",
                                    ref={"message_id": message_id}, max_wait=max_wait, on_wait=on_wait)
        async with aclosing(stream):
            async for ev in stream:
                if isinstance(ev, TextDelta):
                    quiet = False
                    yield ev.text
                elif quiet and isinstance(ev, ReasoningDelta):
                    quiet = False
                    await self.hub.publish(thinking(message_id))

    def persona_for(self, persona_id: str):
        """A persona that's gone (deleted, or a file that no longer parses) falls back to the built-in rather than
        fail the turn. None when there's no persona store at all."""
        if self.personas is None:
            return None
        return self.personas.get(persona_id) or self.personas.builtin()

    def system_for(self, persona_id: str) -> str:
        persona = self.persona_for(persona_id)
        if persona is None:
            return system_prompt()
        return persona_system_prompt(persona, self.personas.style_directive(persona.id))

    def _tone_on(self, persona) -> bool:
        return self.tone is not None and persona is not None and persona.tone_engine and not persona.built_in

    async def _context(self, conv, exclude_id: str, query: str, web: bool = False) -> tuple[list[ChatMessage], dict]:
        settings = self.settings.get()
        history = [
            m for m in self.messages.list(conv.id, limit=settings.history_window + 1)
            if m.id != exclude_id and m.status != "error" and m.content
        ]
        note = self.task_note(conv.id) if self.task_note else None
        persona = self.persona_for(conv.persona_id)
        tone = prompt_line(Tone(**self.conversations.meta(conv.id).get("tone", {}))) if self._tone_on(persona) else None
        built, recalled = await chat_context(
            system=self.system_for(conv.persona_id), window=[ChatMessage(m.role, m.content) for m in history], query=query,
            persona_id=conv.persona_id, facts=self.facts, episodic=self.episodic, settings=settings,
            exclude_messages={m.id for m in history},
            tail="\n\n".join(filter(None, [note, tone, time_note(), WEB_NOTE if web else None])),
            lines=self.lines if persona is not None and not persona.built_in else None,
            persona_name=persona.name if persona is not None else "Aethel")
        return built.messages, recalled
