"""The first-run screens' backend: is anything able to answer, and making one choice work."""
import httpx
import pytest
from fastapi.testclient import TestClient

from aethel.app import create_app
from aethel.providers.base import ProviderError
from aethel.services import build_services
from tests.fakes import FakeLocal, FakeProvider


class Local(FakeLocal):
    def __init__(self, folder, server=None):
        super().__init__(up=False)
        self.models_dir, self.server = folder, server

    def status(self):
        return {"model": None, "mmproj": None, "server": self.server, "running": False, "why_not": "No .gguf"}


@pytest.fixture
def make(tmp_path):
    clients = []

    def _make(provider=None, running=None, server=None):
        """running: {port: [model ids]} — the model servers that answer on this PC."""
        svc = build_services(provider_factory=lambda e, k, s: provider, local_llm=Local(tmp_path, server), mcp_servers=[])

        def handler(request):
            if request.url.port in (running or {}):
                return httpx.Response(200, json={"data": [{"id": m} for m in running[request.url.port]]})
            raise httpx.ConnectError("no", request=request)

        svc.local_http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        client = TestClient(create_app(svc))
        client.__enter__()
        clients.append(client)
        return client, svc

    yield _make
    for c in clients:
        c.__exit__(None, None, None)


def test_a_new_install_is_not_ready(make):
    client, _ = make()
    out = client.get("/api/setup").json()
    assert (out["onboarded"], out["ready"], out["servers"], out["gguf_files"]) == (False, False, [], [])
    client.patch("/api/settings", json={"onboarded": True})
    assert client.get("/api/setup").json()["onboarded"] is True


def test_a_key_or_a_saved_endpoint_is_enough_to_be_ready(make):
    client, svc = make()
    svc.keys.set_many({"gemini": "k"})
    assert client.get("/api/setup").json()["ready"] is True
    client, _ = make()
    client.patch("/api/settings", json={"endpoints": [{"id": "lm", "name": "LM", "base_url": "http://127.0.0.1:9/v1"}]})
    assert client.get("/api/setup").json()["ready"] is True


def test_a_key_sets_every_role_it_can_do(make):
    client, svc = make(FakeProvider(models=["whisper-large-v3", "llama-3.3-70b-versatile", "openai/gpt-oss-120b"]))
    assert client.post("/api/setup/use", json={"kind": "cloud", "provider": "groq"}).status_code == 409  # no key yet
    svc.keys.set_many({"groq": "k"})
    assert client.post("/api/setup/use", json={"kind": "cloud", "provider": "groq"}).json() == {"model": "openai/gpt-oss-120b"}
    roles = svc.settings.get().roles
    for role in ("chat", "agent"):
        assert (roles[role][0].provider, roles[role][0].model, roles[role][0].reasoning) == ("groq", "openai/gpt-oss-120b", True)
        assert len(roles[role]) > 1  # what was there is still behind it
    assert roles["vision"][0].provider == "gemini"  # Groq's model can't see
    before = len(roles["chat"])
    client.post("/api/setup/use", json={"kind": "cloud", "provider": "groq"})
    assert len(svc.settings.get().roles["chat"]) == before  # choosing twice doesn't pile up


def test_gemini_also_reads_screenshots(make):
    client, svc = make(FakeProvider(models=["models/text-embedding-004", "models/gemini-2.5-flash"]))
    svc.keys.set_many({"gemini": "k"})
    assert client.post("/api/setup/use", json={"kind": "cloud", "provider": "gemini"}).json()["model"] == "gemini-2.5-flash"
    assert svc.settings.get().roles["vision"][0].model == "gemini-2.5-flash"


def test_a_bad_key_changes_nothing_and_says_so(make):
    class Refuses(FakeProvider):
        async def list_models(self):
            raise ProviderError("groq:_list: HTTP 401: Invalid API Key", retryable=False, status=401)
    client, svc = make(Refuses())
    svc.keys.set_many({"groq": "k"})
    before = svc.settings.get()
    r = client.post("/api/setup/use", json={"kind": "cloud", "provider": "groq"})
    assert r.status_code == 502 and r.json()["detail"] == "Groq didn't accept that key."
    assert svc.settings.get() == before


def test_a_running_server_is_found_and_used(make):
    client, svc = make(running={11434: ["nomic-embed-text", "qwen3:8b"]})
    assert [(s["id"], s["models"]) for s in client.get("/api/setup").json()["servers"]] == [
        ("ollama", ["nomic-embed-text", "qwen3:8b"])]
    assert client.post("/api/setup/use", json={"kind": "server", "provider": "ollama"}).json() == {"model": "qwen3:8b"}
    s = svc.settings.get()
    assert s.endpoint("ollama").base_url == "http://127.0.0.1:11434/v1"
    assert (s.roles["chat"][0].provider, s.roles["agent"][0].model) == ("ollama", "qwen3:8b")
    assert client.post("/api/setup/use", json={"kind": "server", "provider": "lm-studio"}).status_code == 409
    client, _ = make(running={1234: []})
    r = client.post("/api/setup/use", json={"kind": "server", "provider": "lm-studio"})
    assert r.status_code == 409 and "Load one" in r.json()["detail"]


def test_a_model_file(make, tmp_path):
    (tmp_path / "llm").mkdir()
    gguf = tmp_path / "llm" / "tiny.gguf"
    gguf.write_bytes(b"x")
    (tmp_path / "llm" / "mmproj-tiny.gguf").write_bytes(b"x")
    client, svc = make()
    assert client.get("/api/setup").json()["gguf_files"] == [str(gguf)]
    r = client.post("/api/setup/use", json={"kind": "file", "model": str(gguf)})
    assert r.status_code == 409 and "llama.cpp" in r.json()["detail"]
    client, svc = make(server="C:/llama-server.exe")
    assert client.post("/api/setup/use", json={"kind": "file", "model": str(tmp_path / "no.gguf")}).status_code == 422
    assert client.post("/api/setup/use", json={"kind": "file", "model": str(gguf)}).json() == {"model": "tiny.gguf"}
    s = svc.settings.get()
    assert s.local_llm.model_path == str(gguf) and s.roles["chat"][0].provider == "local"
