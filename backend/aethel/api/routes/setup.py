"""First run: whether anything can answer yet, and turning one choice (a key, a server, a model file) into working
settings for every role."""
import asyncio
import os
from pathlib import Path
from typing import Literal

import anyio
import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ...providers.base import ProviderError
from ...providers.catalog import BUILTINS, LOCAL_BASE_URL, api_key_for
from ...services import Services
from ...settings import Endpoint, RouteEntry
from ..deps import get_services, require_auth

router = APIRouter(prefix="/api/setup", dependencies=[Depends(require_auth)])
PROBE_TIMEOUT_S = 0.8  # they're on this PC: they answer at once or aren't there
KNOWN_SERVERS = (("lm-studio", "LM Studio", "http://127.0.0.1:1234/v1"), ("ollama", "Ollama", "http://127.0.0.1:11434/v1"))
CLOUD = ("groq", "gemini", "openrouter")
# The first of these the key can use; else the first model listed that isn't for something else.
PREFERRED = {"groq": ("openai/gpt-oss-120b", "llama-3.3-70b-versatile"),
             "gemini": ("gemini-2.5-flash", "gemini-2.0-flash"),
             "openrouter": ("google/gemini-2.5-flash", "openai/gpt-oss-120b")}
SEES = ("gemini", "openrouter")  # whose preferred model can also read a screenshot
NOT_CHAT = ("embed", "whisper", "tts", "guard", "rerank", "image", "vision-only", "orpheus")
REASONS = ("gpt-oss", "qwen3", "deepseek-r1", "gemma-4", "gemma4", "gemini-2.5", "gemini-3")


class LocalServer(BaseModel):
    id: str      # an endpoint's id, or "local" for a llama-server on Aethel's own port
    name: str
    url: str
    models: list[str]


class SetupOut(BaseModel):
    onboarded: bool
    ready: bool                  # something in Settings can answer already
    has_cloud_key: bool
    servers: list[LocalServer]   # model servers found running on this PC
    gguf_files: list[str]
    llama_server: bool           # Aethel can start a .gguf itself
    personas: list[str]


class Choice(BaseModel):
    kind: Literal["cloud", "server", "file"]
    provider: str = ""   # cloud: groq | gemini | openrouter (its key is saved first). server: LocalServer.id
    model: str = ""      # empty: Aethel picks. file: the .gguf's path


class ChoiceOut(BaseModel):
    model: str


async def _probe(svc: Services, id: str, name: str, url: str) -> LocalServer | None:
    try:
        reply = await svc.local_http.get(f"{url}/models", timeout=PROBE_TIMEOUT_S)
        rows = reply.json().get("data") or [] if reply.status_code == 200 else None
        return None if rows is None else LocalServer(id=id, name=name, url=url,
                                                     models=[str(r["id"]) for r in rows if isinstance(r, dict) and r.get("id")])
    except (httpx.HTTPError, ValueError, AttributeError, TypeError):
        return None  # not there, or something else is on that port


async def _servers(svc: Services) -> list[LocalServer]:
    found = await asyncio.gather(_probe(svc, "local", "llama.cpp", LOCAL_BASE_URL.rstrip("/")),
                                 *(_probe(svc, *s) for s in KNOWN_SERVERS))
    return [s for s in found if s is not None]


def _local(svc: Services) -> dict:
    if svc.local_llm is None or not hasattr(svc.local_llm, "status"):
        return {"model": None, "server": None, "why_not": "Not available."}
    return svc.local_llm.status()


def _ggufs(svc: Services) -> list[str]:
    folder = getattr(svc.local_llm, "models_dir", None)
    files = sorted((Path(folder) / "llm").glob("*.gguf")) if folder else []
    return [str(f) for f in files if "mmproj" not in f.name.lower()]


@router.get("")
async def get_setup(svc: Services = Depends(get_services)) -> SetupOut:
    s = svc.settings.get()
    local, ggufs = await anyio.to_thread.run_sync(lambda: (_local(svc), _ggufs(svc)))
    servers = await _servers(svc)
    has_key = any(svc.keys.get(p) for p in CLOUD)
    ready = has_key or local["why_not"] is None or any(x.id == "local" for x in servers) \
        or any(e.base_url for e in s.endpoints)
    return SetupOut(onboarded=s.onboarded, ready=ready, has_cloud_key=has_key, servers=servers, gguf_files=ggufs,
                    llama_server=local["server"] is not None,
                    personas=[p.name for p in svc.personas.list() if not p.built_in])


def _pick(provider: str, models: list[str]) -> str | None:
    short = {m.removeprefix("models/"): m for m in models}  # Gemini lists "models/gemini-…"
    for name in PREFERRED.get(provider, ()):
        if name in short:
            return name
    return next((m for m in short if not any(x in m.lower() for x in NOT_CHAT)), None)


def _first(entry: RouteEntry, entries: list[RouteEntry]) -> list[dict]:
    rest = [e for e in entries if (e.provider, e.model) != (entry.provider, entry.model)]
    return [e.model_dump() for e in (entry, *rest)]


@router.post("/use")
async def use(choice: Choice, svc: Services = Depends(get_services)) -> ChoiceOut:
    """Makes one choice work: checks it really answers, then puts it first for conversation and tasks (and for
    reading screenshots, when it can). What was there stays behind it as a fallback."""
    s = svc.settings.get()
    patch: dict = {}
    if choice.kind == "file":
        path = Path(choice.model)
        if path.suffix.lower() != ".gguf" or not path.is_file():
            raise HTTPException(status_code=422, detail="That isn't a .gguf file on this PC.")
        entry = RouteEntry(provider="local", model="local")
        patch["local_llm"] = {"model_path": str(path)}
        if (await anyio.to_thread.run_sync(lambda: _local(svc)))["server"] is None:
            raise HTTPException(status_code=409, detail="Running a model file needs llama.cpp's server, which isn't on this "
                                                        "PC yet. Settings → Local model can download it.")
    else:
        if choice.kind == "cloud":
            if choice.provider not in CLOUD:
                raise HTTPException(status_code=422, detail="Unknown provider.")
            if s.private_mode:
                raise HTTPException(status_code=409, detail="Private mode is on.")
            provider, models = choice.provider, await _models(svc, choice.provider)
        else:
            server = next((x for x in await _servers(svc) if x.id == choice.provider), None)
            if server is None:
                raise HTTPException(status_code=409, detail="That server isn't answering any more. Is it still running?")
            provider, models = server.id, server.models
            if provider != "local" and s.endpoint(provider) is None:
                patch["endpoints"] = [*(e.model_dump() for e in s.endpoints),
                                      Endpoint(id=provider, name=server.name, base_url=server.url).model_dump()]
        model = choice.model or ("local" if provider == "local" else _pick(provider, models))
        if not model:
            raise HTTPException(status_code=409, detail="It answered, but it has no chat model to offer. Load one there first.")
        entry = RouteEntry(provider=provider, model=model, reasoning=any(r in model.lower() for r in REASONS))
    patch["roles"] = {role: _first(entry, s.roles.get(role, []))
                      for role in ("chat", "agent", *(("vision",) if entry.provider in SEES else ()))}
    svc.settings.update(patch)
    return ChoiceOut(model=os.path.basename(choice.model) if choice.kind == "file" else entry.model)


async def _models(svc: Services, provider: str) -> list[str]:
    settings = svc.settings.get()
    key, _ = api_key_for(provider, svc.keys, settings)
    if key is None:
        raise HTTPException(status_code=409, detail=f"Add your {BUILTINS[provider].label} key first.")
    lister = svc.provider_factory(RouteEntry(provider=provider, model="_list"), key, settings)
    try:
        return await lister.list_models()
    except ProviderError as exc:
        # Gemini answers 400 for a bad key; here it can hardly be anything else
        detail = f"{BUILTINS[provider].label} didn't accept that key." if exc.status in (400, 401, 403) else exc.user_text
        raise HTTPException(status_code=502, detail=detail) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Couldn't reach {BUILTINS[provider].label}.") from exc
