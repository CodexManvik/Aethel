"""Settings → Permissions."""
import os

import pytest
import yaml
from fastapi.testclient import TestClient

from aethel.app import create_app
from aethel.paths import aethel_home
from aethel.safety.permissions import Permissions, default_manifest
from aethel.services import build_services
from tests.fakes import FakeLocal


@pytest.fixture
def api():
    svc = build_services(local_llm=FakeLocal(up=False), mcp_servers=[])
    with TestClient(create_app(svc)) as client:
        yield client, svc


def lists(out):
    return {k: out[k] for k in ("read_paths", "write_paths", "allowed_commands")}


def test_what_is_saved_applies_at_once_and_leaves_the_rest_of_the_file(api, tmp_path):
    client, svc = api
    path = aethel_home() / "permissions.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) | {"mine": {"kept": True}}
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    now = client.get("/api/permissions").json()
    folder = str(tmp_path / "Übung")
    assert svc.permissions.check_path(folder + "/a.txt", "write").verdict == "ask"
    r = client.put("/api/permissions", json={**lists(now), "write_paths": [*now["write_paths"], folder]})
    assert r.status_code == 200 and folder in r.json()["write_paths"]
    assert svc.permissions.check_path(folder + "/a.txt", "write").verdict == "allow"
    saved = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert saved["mine"] == {"kept": True} and saved["filesystem"]["forbidden_paths"] == data["filesystem"]["forbidden_paths"]
    assert Permissions(path).check_path(folder, "write").verdict == "allow"  # and after a restart
    assert not list(path.parent.glob("*.tmp"))


@pytest.mark.parametrize("change,says", [
    ({"read_paths": ["Documents"]}, "full folder path"), ({"read_paths": [""]}, "full folder path"),
    ({"read_paths": ["*"]}, "full folder path"),
    ({"read_paths": [str(aethel_home().anchor) + "a", str(aethel_home().anchor) + "a" + os.sep]}, "twice"),
    ({"write_paths": ["C:/Windows/Temp" if os.name == "nt" else "/x/.env"]}, "can't be allowed"),
    ({"allowed_commands": ["*"]}, "Name the command"), ({"allowed_commands": ["Python.exe foo.py"]}, "any code"),
    ({"allowed_commands": ["dir", " DIR "]}, "twice")])
def test_what_cannot_be_allowed_is_refused_and_nothing_changes(api, change, says):
    client, _ = api
    before = client.get("/api/permissions").json()
    r = client.put("/api/permissions", json={**lists(before), **change})
    assert r.status_code == 422 and says in r.json()["detail"]
    assert client.get("/api/permissions").json() == before


def test_aethels_own_folder_cannot_be_opened_up_and_the_off_limits_list_is_not_editable(api):
    client, _ = api
    now = lists(client.get("/api/permissions").json())
    r = client.put("/api/permissions", json={**now, "write_paths": [str(aethel_home())]})
    assert r.status_code == 422 and "can't be changed by a task" in r.json()["detail"]
    assert client.put("/api/permissions", json={**now, "forbidden_paths": []}).status_code == 422


def test_hand_written_entries_survive_a_save(tmp_path):
    d = default_manifest()
    d["filesystem"].update(allowed_read_paths=["*"], allowed_write_paths=["~/Stuff"])
    d["shell"]["allowed_commands"] = ["*"]
    path = tmp_path / "permissions.yaml"
    path.write_text(yaml.safe_dump(d), encoding="utf-8")
    p = Permissions(path)
    p.save(read=["*"], write=["~/Stuff", str(tmp_path / "more")], commands=["*"])
    assert p.manifest.filesystem.allowed_write_paths == ["~/Stuff", str(tmp_path / "more")]


def test_reset(api, tmp_path):
    client, svc = api
    now = lists(client.get("/api/permissions").json())
    client.put("/api/permissions", json={**now, "read_paths": [str(tmp_path)]})
    assert lists(client.post("/api/permissions/reset").json()) == now
    assert svc.permissions.check_path(str(tmp_path / "x"), "read").verdict == "ask"


@pytest.mark.parametrize("text", ["filesystem: [oops", "- a list", "", "filesystem:\n  allowed_read_paths: 5"])
def test_a_broken_file_never_stops_the_app_or_allows_anything(text, tmp_path):
    path = tmp_path / "permissions.yaml"
    path.write_text(text, encoding="utf-8")
    p = Permissions(path)
    if text:  # an empty file is an empty manifest: nothing is allowed there either
        assert "couldn't be read" in p.problem
    assert p.check_path(str(tmp_path / "x"), "read").verdict == "ask" and p.check_command("dir").verdict == "ask"
    assert p.check_command("rm -rf x").verdict == ("deny" if text else "ask")
    p.save(read=[str(tmp_path)], write=[], commands=[])
    assert p.problem is None and p.check_path(str(tmp_path / "x"), "read").verdict == "allow"
    if text:
        assert (tmp_path / "permissions.broken.yaml").read_text(encoding="utf-8") == text


def test_it_needs_the_token(monkeypatch):
    monkeypatch.setenv("AETHEL_TOKEN", "t")
    monkeypatch.setenv("AETHEL_DEV", "0")
    with TestClient(create_app(build_services(local_llm=FakeLocal(up=False), mcp_servers=[]))) as client:
        assert client.get("/api/permissions").status_code == 401 and client.get("/api/setup").status_code == 401


@pytest.mark.parametrize("broken", [False, True])
def test_reset_works_when_the_app_is_installed_in_an_off_limits_folder(broken, tmp_path, monkeypatch):
    """The installed app sits in Program Files, which is on the off-limits list, and is itself one of the defaults."""
    from aethel.safety import permissions as module
    app = tmp_path / "Program Files" / "Aethel"
    monkeypatch.setattr(module, "PROJECT_ROOT", app)
    d = default_manifest()
    d["filesystem"]["forbidden_paths"].append(str(tmp_path / "Program Files"))
    d["filesystem"]["allowed_read_paths"].remove(str(app))
    monkeypatch.setattr(module, "default_manifest", lambda real=default_manifest: {
        **(m := real()), "filesystem": {**m["filesystem"], "forbidden_paths": d["filesystem"]["forbidden_paths"]}})
    path = tmp_path / "permissions.yaml"
    path.write_text("filesystem: [oops" if broken else yaml.safe_dump(d), encoding="utf-8")
    p = Permissions(path)
    p.reset()
    assert p.problem is None and str(app) in p.manifest.filesystem.allowed_read_paths
    assert p.check_path(str(app / "x"), "write").verdict == "deny"  # off-limits still wins
