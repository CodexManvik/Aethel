"""What happens when a model call fails: waiting out short rate limits, trying another model, asking again after a
rejected tool call, and saying it in words a person can use."""
import json

import httpx
import pytest

from aethel.keys import KeyStore
from aethel.paths import db_path
from aethel.providers import router as router_mod
from aethel.providers.base import (ChatMessage, ProviderError, ReasoningDelta, StreamDone, TextDelta, ToolSpec,
                                   retry_seconds)
from aethel.providers.openai_compat import OpenAICompatProvider
from aethel.providers.router import NoProviderAvailable, RoleRouter
from aethel.settings import SettingsService
from aethel.store.db import Database
from tests.fakes import factory_from

pytestmark = pytest.mark.anyio

GROQ_429 = ("Rate limit reached for model `openai/gpt-oss-120b` in organization `org_01abc` service tier `on_demand` "
            "on tokens per minute (TPM): Limit 8000, Used 6662, Requested 2074. Please try again in 5.52s. "
            "Need more tokens? Upgrade to Dev Tier today at https://console.groq.com/settings/billing")
GROQ_413 = ("Request too large for model `openai/gpt-oss-120b` in organization `org_01abc` service tier `on_demand` on "
            "tokens per minute (TPM): Limit 8000, Requested 9801, please reduce your message size and try again.")
BAD_ARGS = ("Tool call validation failed: tool call validation failed: parameters for tool web_search did not match "
            "schema: errors: [`/max_results`: maximum: got 10, want 8]")
SPEC = ToolSpec("web_search", "Search", {"type": "object", "properties": {}})


class Turns:
    """A provider that plays one outcome per call: an error to raise, or events to yield (an error may end them)."""

    def __init__(self, *turns, label="groq:big"):
        self.label, self.turns, self.calls = label, list(turns), []

    async def stream(self, messages, *, temperature, max_tokens, tools=None):
        self.calls.append(list(messages))
        turn = self.turns.pop(0)
        for event in turn if isinstance(turn, list) else [turn]:
            if isinstance(event, Exception):
                raise event
            yield event
        yield StreamDone("stop")


@pytest.fixture
def settings():
    db = Database(db_path())
    yield SettingsService(db)
    db.close()


@pytest.fixture
def slept(monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    monkeypatch.setattr(router_mod, "sleep", sleep)
    return waits


def _router(settings, **providers):
    keys = KeyStore()
    keys.set_many({"groq": "k", "gemini": "k"})
    names = {"big": "groq:big", "other": "gemini:other"}
    settings.update({"roles": {"chat": [dict(zip(("provider", "model"), names[n].split(":"))) for n in providers]}})
    return RoleRouter(settings=settings, keys=keys, local=None,
                      factory=factory_from({names[n]: p for n, p in providers.items()}))


async def _text(stream):
    return "".join([e.text async for e in stream if isinstance(e, TextDelta)])


def limited(seconds=5.52):
    return ProviderError("groq:big: HTTP 429: busy", retryable=True, status=429, kind="rate_limit", retry_after=seconds)


# ---- reading a provider's error ------------------------------------------------------------------------------------
@pytest.mark.parametrize("text,seconds", [("Please try again in 5.52s.", 5.52), ("try again in 450ms", 0.45),
                                          ("Please try again in 7m12s", 432), ("try again in 1h2m3.5s", 3723.5),
                                          ("Please retry in 31.2s.", 31.2), ("come back later", None)])
def test_reads_how_long_a_provider_asks_to_wait(text, seconds):
    assert retry_seconds(text) == (pytest.approx(seconds) if seconds is not None else None)


def _provider(handler):
    return OpenAICompatProvider(provider="groq", base_url="https://example.test/v1", api_key="k", model="m",
                                http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def _error(response):
    with pytest.raises(ProviderError) as exc:
        [e async for e in _provider(lambda r: response).stream([ChatMessage("user", "hi")], temperature=0, max_tokens=8)]
    return exc.value


async def test_http_errors_are_sorted_into_kinds():
    err = await _error(httpx.Response(429, json={"error": {"message": GROQ_429}}))
    assert (err.kind, err.retry_after, err.retryable) == ("rate_limit", pytest.approx(5.52), True)
    err = await _error(httpx.Response(429, headers={"retry-after": "3"}, json={"error": {"message": GROQ_429}}))
    assert err.retry_after == 3  # the header is the provider's own number
    err = await _error(httpx.Response(413, json={"error": {"message": GROQ_413}}))
    assert (err.kind, err.retryable, err.limit, err.requested) == ("too_large", True, 8000, 9801)
    err = await _error(httpx.Response(400, json={"error": {
        "message": "This model's maximum context length is 8192 tokens.", "code": "context_length_exceeded"}}))
    assert (err.kind, err.retryable) == ("too_large", True)
    err = await _error(httpx.Response(400, json={"error": {"message": BAD_ARGS, "code": "tool_use_failed"}}))
    assert (err.kind, err.retryable) == ("bad_tool_call", True)
    err = await _error(httpx.Response(400, json={"error": {"message": "temperature must be a number"}}))
    assert (err.kind, err.retryable) == (None, False)


async def test_a_429_that_can_never_fit_is_too_large_not_busy():
    never = GROQ_429.replace("Requested 2074", "Requested 9000")
    err = await _error(httpx.Response(429, json={"error": {"message": never}}))
    assert err.kind == "too_large"


async def test_a_rejected_tool_call_inside_the_stream_is_recognised():
    body = "event: error\ndata: " + json.dumps({"error": {"message": BAD_ARGS, "code": "tool_use_failed"}}) + "\n\n"
    err = await _error(httpx.Response(200, text=body, headers={"content-type": "text/event-stream"}))
    assert err.kind == "bad_tool_call"


@pytest.mark.parametrize("field", ["reasoning", "reasoning_content"])
async def test_thinking_is_reported_apart_from_the_words(field):
    def chunk(delta):
        return "data: " + json.dumps({"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m",
                                      "choices": [{"index": 0, "delta": delta, "finish_reason": None}]}) + "\n\n"
    text = chunk({field: "hmm"}) + chunk({"content": "Hi"}) + "data: [DONE]\n\n"
    provider = _provider(lambda r: httpx.Response(200, text=text, headers={"content-type": "text/event-stream"}))
    events = [e async for e in provider.stream([ChatMessage("user", "hi")], temperature=0, max_tokens=8)]
    assert events[:2] == [ReasoningDelta("hmm"), TextDelta("Hi")]


# ---- waiting ---------------------------------------------------------------------------------------------------------
async def test_a_short_rate_limit_is_waited_out(settings, slept):
    big, told = Turns(limited(), [TextDelta("ok")]), []

    async def on_wait(seconds, label):
        told.append((seconds, label))

    r = _router(settings, big=big)
    assert await _text(r.stream("chat", [ChatMessage("user", "hi")], on_wait=on_wait, max_wait=30)) == "ok"
    assert len(slept) == 1 and 5.5 < slept[0] < 8
    assert told == [(slept[0], "Groq")]


async def test_another_model_is_tried_before_waiting(settings, slept):
    r = _router(settings, big=Turns(limited()), other=Turns([TextDelta("from the other")]))
    assert await _text(r.stream("chat", [ChatMessage("user", "hi")], max_wait=30)) == "from the other"
    assert slept == []


async def test_only_the_model_that_said_when_is_asked_again(settings, slept):
    down = ProviderError("gemini:other: HTTP 401: bad key", retryable=True, status=503)
    big, other = Turns(limited(), [TextDelta("ok")]), Turns(down)
    r = _router(settings, big=big, other=other)
    assert await _text(r.stream("chat", [ChatMessage("user", "hi")], max_wait=30)) == "ok"
    assert len(big.calls) == 2 and len(other.calls) == 1


@pytest.mark.parametrize("seconds,max_wait", [(5.5, 0.0), (432, 30), (None, 30)])
async def test_a_long_or_unknown_wait_is_an_error_at_once(settings, slept, seconds, max_wait):
    r = _router(settings, big=Turns(limited(seconds)))
    with pytest.raises(NoProviderAvailable):
        await _text(r.stream("chat", [ChatMessage("user", "hi")], max_wait=max_wait))
    assert slept == []


async def test_waiting_gives_up_after_a_few_tries(settings, slept):
    r = _router(settings, big=Turns(*[limited()] * 9))
    with pytest.raises(NoProviderAvailable) as exc:
        await _text(r.stream("chat", [ChatMessage("user", "hi")], max_wait=30))
    assert len(slept) == router_mod.MAX_WAITS
    assert "Groq" in exc.value.user_text and "limit" in exc.value.user_text


# ---- rejected tool calls ------------------------------------------------------------------------------------------------
def rejected():
    return ProviderError(f"groq:big: {BAD_ARGS}", retryable=True, kind="bad_tool_call")


async def test_a_rejected_tool_call_is_asked_again_with_the_reason(settings):
    big = Turns(rejected(), [TextDelta("ok")])
    convo = [ChatMessage("user", "weather?")]
    r = _router(settings, big=big)
    assert await _text(r.stream("chat", convo, tools=[SPEC])) == "ok"
    assert "want 8" in big.calls[1][-1].content and len(convo) == 1  # the caller's conversation isn't touched


async def test_two_rejected_tool_calls_move_on_to_the_next_model(settings):
    big, other = Turns(rejected(), rejected()), Turns([TextDelta("other")])
    assert await _text(_router(settings, big=big, other=other).stream(
        "chat", [ChatMessage("user", "x")], tools=[SPEC])) == "other"
    assert other.calls[0][-1].content == "x"  # the correction was for the first model only


async def test_nothing_is_asked_again_once_words_were_shown(settings):
    big = Turns([TextDelta("Let me"), rejected()])
    with pytest.raises(ProviderError):
        await _text(_router(settings, big=big).stream("chat", [ChatMessage("user", "x")], tools=[SPEC]))
    assert len(big.calls) == 1


async def test_thinking_alone_does_not_stop_a_retry(settings):
    big = Turns([ReasoningDelta("hmm"), rejected()], [TextDelta("ok")])
    assert await _text(_router(settings, big=big).stream("chat", [ChatMessage("user", "x")], tools=[SPEC])) == "ok"


# ---- too much for the model --------------------------------------------------------------------------------------------------
def too_large():
    return ProviderError(f"groq:big: HTTP 413: {GROQ_413}", retryable=True, status=413, kind="too_large", limit=8000,
                         requested=9801)


async def test_a_request_too_large_for_one_model_goes_to_the_next(settings, slept):
    r = _router(settings, big=Turns(too_large()), other=Turns([TextDelta("fits")]))
    assert await _text(r.stream("chat", [ChatMessage("user", "x")], max_wait=30)) == "fits"


async def test_too_large_everywhere_says_by_how_much(settings, slept):
    with pytest.raises(NoProviderAvailable) as exc:
        await _text(_router(settings, big=Turns(too_large())).stream("chat", [ChatMessage("user", "x")], max_wait=30))
    assert exc.value.too_large.requested == 9801 and slept == []


# ---- in words -----------------------------------------------------------------------------------------------------------------
async def test_errors_are_put_in_words_without_account_details(settings):
    err = ProviderError(f"groq:big: HTTP 429: {GROQ_429}", retryable=True, status=429, kind="rate_limit", retry_after=432)
    assert "org_" not in err.user_text and "8 minutes" in err.user_text and "Groq" in err.user_text
    assert "API key" in ProviderError("groq:m: HTTP 401: x", retryable=False, status=401).user_text
    plain = ProviderError("groq:m: HTTP 400: odd thing in organization `org_01abc`", retryable=False, status=400)
    assert "odd thing" in plain.user_text and "org_01abc" not in plain.user_text


async def test_no_keys_at_all_says_what_to_do(settings):
    r = RoleRouter(settings=settings, keys=KeyStore(), local=None, factory=lambda *a: None)
    with pytest.raises(NoProviderAvailable) as exc:
        await _text(r.stream("chat", [ChatMessage("user", "hi")]))
    assert exc.value.nothing_set_up and "Settings" in exc.value.user_text
    assert "llama-3.3" not in exc.value.user_text and "llama-3.3" in str(exc.value)  # the detail is for the log


# ---- in replies and tasks -------------------------------------------------------------------------------------------------------
from tests.test_engine import h, plan  # noqa: E402,F401  (h is a fixture)
from tests.fakes import tool_call  # noqa: E402


class Script:
    """Like Turns, but as the engine's provider."""

    def __init__(self, provider, turns):
        self.provider, self.turns = provider, list(turns)
        provider.stream = self.stream
        self.calls = []

    async def stream(self, messages, *, temperature, max_tokens, tools=None):
        self.calls.append([ChatMessage(m.role, m.content) for m in messages])
        for event in self.turns.pop(0):
            if isinstance(event, Exception):
                raise event
            yield event
        yield StreamDone("stop")


async def _run_task(h, turns, **kw):  # noqa: F811
    engine, provider = h.make([], settings=h.settings, **kw)
    script = Script(provider, turns)
    task_id = await engine.start(conversation_id=h.convs.create().id, goal="do it")
    await engine.wait_idle()
    return h.tasks.get(task_id), script


async def test_a_task_waits_out_a_rate_limit_and_says_so(h, slept):  # noqa: F811
    task, _ = await _run_task(h, [[plan(["Do it"])], [limited()], [tool_call("finish_task", summary="Done.")]])
    assert (task.state, task.summary) == ("done", "Done.")
    assert len(slept) == 1
    note = next(e for e in h.events if e["type"] == "task_note")
    assert note["text"].startswith("Groq is at its limit. Carrying on in ")


async def test_a_task_that_stops_on_a_limit_says_it_plainly(h, slept):  # noqa: F811
    task, _ = await _run_task(h, [[plan(["Do it"])], [limited(4000)]])
    assert task.state == "failed" and task.error == "Groq has reached its usage limit for now. It should be free again in 67 minutes."


async def test_a_call_that_breaks_off_part_way_is_made_again(h):  # noqa: F811
    dropped = ProviderError("groq:g: ReadError", retryable=True)
    task, _ = await _run_task(h, [[plan(["Do it"])], [TextDelta("I will"), dropped],
                                  [tool_call("finish_task", summary="Done.")]])
    assert task.state == "done"


async def test_a_task_too_long_for_the_model_leaves_out_old_results(h, slept):  # noqa: F811
    for name in "ab":
        (h.tmp / f"{name}.txt").write_text(name * 9000)
    big = ProviderError("groq:g: HTTP 413: x", retryable=True, status=413, kind="too_large", limit=4000, requested=6000)
    read = [[tool_call("fs_read", path=str(h.tmp / f"{n}.txt"))] for n in "ab"]
    task, script = await _run_task(h, [[plan(["Read"])], *read, [big], [tool_call("finish_task", summary="Read both.")]])
    assert task.state == "done"
    refused, sent = ["\n".join(m.content for m in c) for c in script.calls[-2:]]
    assert "a" * 9000 in refused and "a" * 9000 not in sent and "left out to fit" in sent
    assert "b" * 500 in sent  # the newest result is still there


async def test_a_task_that_can_never_fit_stops_with_the_reason(h, slept):  # noqa: F811
    big = ProviderError("groq:g: HTTP 413: x", retryable=True, status=413, kind="too_large", limit=4000, requested=6000)
    task, script = await _run_task(h, [[plan(["Read"])], [big], [big], [big], [big]])
    assert task.state == "failed" and "too long for Groq" in task.error and "4,000 tokens" in task.error
    assert len(script.calls) == 2  # nothing could be left out, so it wasn't asked again


def test_a_search_the_provider_refused_still_ends_in_an_answer(monkeypatch):
    """The 'aqi in ghaziabad' failure: the refusal comes as an error in the stream, twice, after a first search."""
    from tests.test_review_fixes import _ask, _web_client
    provider = Turns([tool_call("web_search", query="aqi")], rejected(), rejected(), [TextDelta("Poor [1].")], label="groq:g")
    client, _ = _web_client(provider, monkeypatch)
    with client:
        reply = _ask(client, "aqi in ghaziabad")
    assert (reply["status"], reply["content"]) == ("complete", "Poor [1].")
    assert not any(m.role == "tool" for m in provider.calls[-1])


def test_a_reasoning_model_is_seen_to_think(monkeypatch):
    from tests.test_web_chat import _client, _conversation, _turn
    provider = Turns([ReasoningDelta("a"), ReasoningDelta("b"), TextDelta("Hi")], label="groq:g")
    client, _ = _client(provider)
    with client:
        with client.websocket_connect("/ws/session") as ws:
            events = _turn(ws, _conversation(client, False)["id"], "hello")
    assert [e["label"] for e in events if e["type"] == "tool_activity"] == ["Thinking it through"]


def test_a_cut_tool_result_stays_marked_as_outside_data():
    from aethel.context.observations import cut_longest
    from aethel.safety.untrusted import wrap_untrusted
    convo = [ChatMessage("user", "x"), ChatMessage("tool", wrap_untrusted("web_read", "y" * 9000), tool_call_id="1")]
    closing = convo[1].content.rstrip().rsplit("\n", 1)[-1]
    cut_longest(convo, 800)
    assert len(convo[1].content) < 3300 and convo[1].content.endswith(closing) and closing.startswith("</")


def test_an_endpoint_is_called_by_the_name_the_user_gave_it(monkeypatch):
    from aethel.providers import router as r
    from aethel.settings import AppSettings, RouteEntry
    monkeypatch.setattr(r, "PROVIDER_NAMES", names := dict(r.PROVIDER_NAMES))
    monkeypatch.setattr("aethel.providers.base.PROVIDER_NAMES", names)
    s = AppSettings.model_validate({"endpoints": [{"id": "lm-studio", "name": "LM Studio", "base_url": "http://127.0.0.1:1234/v1"}]})
    r.make_provider_factory(None)(RouteEntry(provider="lm-studio", model="m"), "k", s)
    assert ProviderError("lm-studio:m: HTTP 500: crashed", retryable=True, status=500).user_text.startswith("LM Studio ")
