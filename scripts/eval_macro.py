"""Compare a replayed macro with a normal (LLM-driven) run of the same task, with a MOCK LLM.

Both runs go through the real TaskEngine; the model is a scripted provider and the desktop tools are fakes
(the same ones backend/tests/test_macro_run.py uses), so nothing here touches a real screen or provider.
What this measures, honestly:
  * LLM calls: exact (the number of times the engine asked the provider for a turn).
  * Tokens: an ESTIMATE, characters / 4 over every message sent plus the scripted reply. Not a tokenizer count.
  * Latency: wall-clock of the whole engine run. The mock LLM sleeps --llm-latency seconds per call (default
    1.0, a stand-in for a real round trip; set 0 to see pure engine overhead). Latency of the LLM is therefore
    SIMULATED; only the engine/tool overhead is measured.
  * It does NOT measure success rate on real tasks, grounding against a real screen, or a real model's behaviour.
Usage: py -3.11 scripts/eval_macro.py [--runs 5] [--llm-latency 1.0]"""
import argparse
import asyncio
import json
import statistics
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "backend"
sys.path.insert(0, str(ROOT))

import anyio  # noqa: E402
import yaml  # noqa: E402

from aethel.hub import EventHub  # noqa: E402
from aethel.keys import KeyStore  # noqa: E402
from aethel.memory.rsm import KnowledgeStore  # noqa: E402
from aethel.paths import db_path  # noqa: E402
from aethel.providers.router import RoleRouter  # noqa: E402
from aethel.runtime.engine import TaskEngine  # noqa: E402
from aethel.runtime.store import TaskRepo  # noqa: E402
from aethel.safety.approvals import ApprovalBroker  # noqa: E402
from aethel.safety.permissions import default_manifest  # noqa: E402
from aethel.settings import SettingsService  # noqa: E402
from aethel.store.db import Database  # noqa: E402
from aethel.store.repos import ConversationRepo, MessageRepo  # noqa: E402
from aethel.tools.base import Assessment, Tool, ToolResult  # noqa: E402
from aethel.tools.registry import ToolRegistry  # noqa: E402
from aethel.providers.base import ToolCall, ToolCallsReady  # noqa: E402
from tests.fakes import FakeLocal, ScriptedProvider, factory_from  # noqa: E402
from tests.test_macro_run import DESKTOP, MACRO, SNAP, MacroS1  # noqa: E402
from tests.test_rsm import fake_embed  # noqa: E402

GOAL = "play jazz piano on YouTube in Firefox"
PLAN = ["Open firefox", "Search for jazz piano", "Click the first video"]
URL = "youtube.com/results?search_query=jazz+piano"


class TimedProvider(ScriptedProvider):
    """ScriptedProvider that sleeps per call (the simulated LLM round trip) and counts estimated tokens."""

    def __init__(self, turns, latency):
        super().__init__(turns)
        self.latency, self.tokens_in, self.tokens_out = latency, 0, 0

    async def stream(self, messages, *, temperature, max_tokens, tools=None):
        await anyio.sleep(self.latency)
        self.tokens_in += sum(len(m.content or "") + sum(len(c.arguments) for c in m.tool_calls or [])
                              for m in messages) // 4
        self.tokens_in += sum(len(json.dumps(t.parameters)) + len(t.description) for t in tools or []) // 4
        turn = self.turns[0] if self.turns else []
        for event in turn:
            self.tokens_out += len(json.dumps(getattr(event, "calls", ""), default=lambda o: o.__dict__)) // 4
        async for e in super().stream(messages, temperature=temperature, max_tokens=max_tokens, tools=tools):
            yield e


def _turn(*calls: tuple[str, dict]) -> list:
    """One scripted model turn: several tool calls at once."""
    return [ToolCallsReady([ToolCall(id=f"e{i}-{n}", name=n, arguments=json.dumps(a)) for i, (n, a) in enumerate(calls)])]


NORMAL_TURNS = [
    _turn(("submit_plan", {"steps": PLAN, "checks": []})),
    _turn(("win_app", {"mode": "launch", "name": "firefox"}), ("complete_plan_step", {"index": 0})),
    _turn(("win_type", {"text": URL, "press_enter": True, "loc": [640, 60]}), ("complete_plan_step", {"index": 1})),
    _turn(("win_click", {"loc": [400, 300]}), ("complete_plan_step", {"index": 2})),
    _turn(("finish_task", {"summary": "Playing it now."})),
    _turn(("record_learning", {"app_notes": [], "skill": None})),
]
REPLAY_TURNS = [_turn(("record_learning", {"app_notes": [], "skill": None}))]  # only the reflection afterwards


async def one_run(replay: bool, latency: float) -> dict:
    with tempfile.TemporaryDirectory() as tmp_s:
        tmp = Path(tmp_s)
        import os
        os.environ.update({"AETHEL_HOME": str(tmp / "home"), "AETHEL_DEV": "1", "AETHEL_MCP": "0",
                           "AETHEL_SYSTEM1": "0", "AETHEL_MIGRATE_LEGACY": "0"})
        import aethel.memory.embed as embed
        embed.embed = fake_embed
        db = Database(db_path())
        (tmp / "permissions.yaml").write_text(yaml.safe_dump(default_manifest()), encoding="utf-8")
        settings = SettingsService(db)
        settings.update({"roles": {"agent": [{"provider": "groq", "model": "g"}]}})
        keys = KeyStore()
        keys.set_many({"groq": "k"})
        hub = EventHub()
        if os.environ.get('EVAL_DEBUG'):
            async def _dbg(payload):
                print(payload[:200])
            hub.subscribe(_dbg)
        provider = TimedProvider(REPLAY_TURNS if replay else NORMAL_TURNS, latency)
        router = RoleRouter(settings=settings, keys=keys, local=FakeLocal(), factory=factory_from({"groq:g": provider}))
        registry = ToolRegistry()
        tasks = TaskRepo(db)
        engine = TaskEngine(tasks=tasks, messages=MessageRepo(db), conversations=ConversationRepo(db), router=router,
                            registry=registry, approvals=ApprovalBroker(hub), hub=hub)
        engine.knowledge = KnowledgeStore(tmp / "k", fake_embed)
        skill, _ = engine.knowledge.upsert_skill(
            {"title": "Play a YouTube video in Firefox", "apps": ["firefox"],
             "intent": "Play a video on YouTube matching a search query",
             "steps": ["Open Firefox", "Search", "Open the first result"]}, "approved")
        if replay:
            engine.knowledge.set_macro(skill["id"], MACRO, "compiled")
            engine.system1 = MacroS1(skill["id"], ("e0", 0.9))
        calls = []

        def fake(name):
            async def handler(args, ctx):
                calls.append(name)
                return ToolResult(True, SNAP if name == "win_snapshot" else "ok", untrusted=name == "win_snapshot")
            return Tool(name, name, {"type": "object"}, "read" if name == "win_snapshot" else "write", handler,
                        lambda a: Assessment("allow", "", name))
        for name in DESKTOP:
            registry.register(fake(name))
        conv = ConversationRepo(db).create()
        t0 = time.perf_counter()
        task_id = await engine.start(conversation_id=conv.id, goal=GOAL)
        await engine.wait_idle()
        seconds = time.perf_counter() - t0
        task = tasks.get(task_id)
        deciders = [s.decider for s in tasks.steps(task_id)]
        out = {"state": task.state, "llm_calls": len(provider.calls), "tokens_in_est": provider.tokens_in,
               "tokens_out_est": provider.tokens_out, "seconds": seconds,
               "acting_tool_calls": len([c for c in calls if c != "win_snapshot"]),
               "steps_decided_by_macro": deciders.count("macro"), "steps_total": len(deciders)}
        db.close()
        return out


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--llm-latency", type=float, default=1.0)
    a = ap.parse_args()
    result = {"goal": GOAL, "runs": a.runs, "simulated_llm_latency_s": a.llm_latency, "mock_llm": True}
    for name, replay in (("normal", False), ("replayed_macro", True)):
        rows = [await one_run(replay, a.llm_latency) for _ in range(a.runs)]
        agg = {k: statistics.median(r[k] for r in rows) for k in rows[0] if k != "state"}
        agg["all_done"] = all(r["state"] == "done" for r in rows)
        result[name] = agg
    n, r = result["normal"], result["replayed_macro"]
    print(json.dumps(result, indent=2))
    print(f"\nLLM calls {n['llm_calls']:.0f} -> {r['llm_calls']:.0f}; est. tokens in "
          f"{n['tokens_in_est']:.0f} -> {r['tokens_in_est']:.0f}; "
          f"latency {n['seconds']:.2f}s -> {r['seconds']:.2f}s (LLM latency simulated at {a.llm_latency}s/call)")
    print("Mock LLM and fake desktop tools: this shows the engine's call pattern, not real-world speedups.")


if __name__ == "__main__":
    asyncio.run(main())
