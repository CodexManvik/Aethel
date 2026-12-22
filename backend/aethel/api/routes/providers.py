import time

import anyio
import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from ...providers.base import ChatMessage, ProviderError, TextDelta
from ...providers.catalog import api_key_for, key_name, meta_for, providers
from ...providers.router import LOCAL_API_KEY
from ...services import Services
from ...settings import ProviderId, RouteEntry
from ..deps import get_services, require_auth

router = APIRouter(prefix="/api/providers", dependencies=[Depends(require_auth)])
PRIVATE_MODE_DETAIL = "Private mode is on."


def _refuse_cloud_in_private_mode(svc: Services, provider_id: str) -> None:
    """Private mode keeps everything on this machine: no cloud call, not even
    a model listing or a connection test."""
    if provider_id != "local" and svc.settings.get().private_mode:
        raise HTTPException(status_code=409, detail=PRIVATE_MODE_DETAIL)


class ProviderInfo(BaseModel):
    id: str
    label: str
    needs_key: bool
    key_optional: bool = False
    has_key: bool
    base_url: str
    endpoint: bool = False  # one of the user's own endpoints
    key_name: str = ""      # where its key is kept (POST /api/keys, the OS credential store)


class TestIn(BaseModel):
    provider: ProviderId
    model: str


class TestOut(BaseModel):
    ok: bool
    latency_ms: int
    reply: str | None = None
    error: str | None = None


@router.get("")
def list_providers(svc: Services = Depends(get_services)) -> list[ProviderInfo]:
    s = svc.settings.get()
    return [
        ProviderInfo(id=m.id, label=m.label, needs_key=m.needs_key,
                     has_key=(not m.needs_key) or svc.keys.get(key_name(m.id)) is not None,
                     key_optional=m.endpoint, base_url=m.base_url, endpoint=m.endpoint, key_name=key_name(m.id))
        for m in providers(s)
    ]


@router.get("/local/status")
def local_status(svc: Services = Depends(get_services)) -> dict:
    """Which .gguf and llama-server the local model would use, or why it can't start."""
    if svc.local_llm is None or not hasattr(svc.local_llm, "status"):
        return {"model": None, "mmproj": None, "server": None, "running": False, "why_not": "Not available."}
    return svc.local_llm.status()


@router.get("/{provider_id}/models")
async def list_models(provider_id: str, svc: Services = Depends(get_services)) -> dict:
    if meta_for(provider_id, svc.settings.get()) is None:
        raise HTTPException(status_code=404, detail="Unknown provider")
    _refuse_cloud_in_private_mode(svc, provider_id)
    if provider_id == "local":
        if svc.local_llm is None or not await anyio.to_thread.run_sync(svc.local_llm.is_up):
            return {"models": []}
        api_key = LOCAL_API_KEY
    else:
        api_key, why = api_key_for(provider_id, svc.keys, svc.settings.get())
        if api_key is None:
            raise HTTPException(status_code=400, detail=why[0].upper() + why[1:] + ".")
    lister = svc.provider_factory(RouteEntry(provider=provider_id, model="_list"), api_key, svc.settings.get())
    try:
        return {"models": await lister.list_models()}
    except ProviderError as exc:
        raise HTTPException(status_code=502, detail=exc.user_text) from exc
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/test")
async def test_provider(body: TestIn, svc: Services = Depends(get_services)) -> TestOut:
    _refuse_cloud_in_private_mode(svc, body.provider)
    if body.provider == "local":
        try:
            await anyio.to_thread.run_sync(svc.local_llm.ensure_running)
        except Exception as exc:
            return TestOut(ok=False, latency_ms=0, error=str(exc))
        api_key = LOCAL_API_KEY
    else:
        api_key, why = api_key_for(body.provider, svc.keys, svc.settings.get())
        if api_key is None:
            return TestOut(ok=False, latency_ms=0, error=why[0].upper() + why[1:] + ".")
    provider = svc.provider_factory(RouteEntry(provider=body.provider, model=body.model), api_key,
                                    svc.settings.get())
    started = time.perf_counter()
    parts: list[str] = []
    try:
        async for ev in provider.stream([ChatMessage("user", "Reply with the single word: ok")],
                                        temperature=0.0, max_tokens=16):
            if isinstance(ev, TextDelta):
                parts.append(ev.text)
    except ProviderError as exc:
        return TestOut(ok=False, latency_ms=int((time.perf_counter() - started) * 1000), error=exc.user_text)
    return TestOut(ok=True, latency_ms=int((time.perf_counter() - started) * 1000), reply="".join(parts).strip())
