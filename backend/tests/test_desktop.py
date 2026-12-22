import os

import pytest
from mcp import types as mt

from aethel.tools import desktop
from aethel.tools.base import ToolResult
from aethel.tools.desktop import App, Desktop, parse_snapshot

pytestmark = pytest.mark.anyio

SNAPSHOT = '''Active window: Inbox - Outlook
List of Interactive Elements:
window "Inbox - Outlook"
├── (120,40) button "New mail"  [action: click]
├── (900,610) button "Send"  [action: click]
└── (400,300) edit "Subject"  [action: type]  [focused]

window "Untitled - Notepad"
└── (50,60) menuitem "File"  [action: click]
'''


def _remote(name, props=("loc", "label")):
    schema = {"type": "object", "properties": {p: {"type": "string"} for p in props}, "required": ["label"]}
    return mt.Tool(name=name, description=f"{name} tool", inputSchema=schema)


ALL = ["App", "Snapshot", "Click", "Type", "Scroll", "Move", "Shortcut", "Wait", "WaitFor", "Clipboard",
       "MultiSelect", "MultiEdit", "DisplayInventory",
       "PowerShell", "FileSystem", "Registry", "Process", "Scrape", "Notification", "Screenshot"]


@pytest.fixture
def d(monkeypatch):
    apps = {"at": App(10, "outlook"), "fg": App(11, "notepad")}
    dk = Desktop(window_at=lambda x, y: apps["at"], foreground=lambda: apps["fg"])
    tools = {t.name: t for t in dk.adapt(hub=None, remote_tools=[_remote(n) for n in ALL])}
    dk.elements = parse_snapshot(SNAPSHOT)
    return dk, tools, apps


def test_parse_snapshot():
    els = parse_snapshot(SNAPSHOT)
    assert [(e.x, e.y, e.role, e.name, e.window) for e in els] == [
        (120, 40, "button", "New mail", "Inbox - Outlook"), (900, 610, "button", "Send", "Inbox - Outlook"),
        (400, 300, "edit", "Subject", "Inbox - Outlook"), (50, 60, "menuitem", "File", "Untitled - Notepad")]


def test_manifest_bypassing_tools_are_never_exposed(d):
    _, tools, _ = d
    assert set(tools) == {"win_app", "win_snapshot", "win_click", "win_type", "win_scroll", "win_move",
                          "win_shortcut", "win_wait", "win_wait_for", "win_clipboard", "win_multi_select",
                          "win_multi_edit", "win_displays"}
    assert "label" not in tools["win_click"].parameters["properties"]
    assert "label" not in tools["win_click"].parameters.get("required", [])
    assert all(t.group == "desktop" for t in tools.values())


def test_clicking_send_is_irreversible_and_scoped_to_the_app(d):
    _, tools, _ = d
    click = tools["win_click"]
    a = click.assess({"loc": [902, 612]})
    assert a.tier == "irreversible" and "Send" in a.target and "outlook" in a.target
    assert click.scope_for({"loc": [902, 612]}) == "outlook"
    plain = click.assess({"loc": "[120, 40]"})
    assert plain.verdict == "allow" and plain.tier is None and "New mail" in plain.target


class _Hub:
    def __init__(self):
        self.calls = []

    async def call(self, server, tool, args):
        self.calls.append((tool, args))
        return ToolResult(True, "Done.")


@pytest.mark.parametrize("loc", ["New mail", "120,40", "[120, 40]", {"x": 120, "y": 40}, [120.0, 40.0], '"new mail"'])
async def test_a_place_is_understood_however_the_model_writes_it(d, loc):
    dk, tools, _ = d
    dk.hub = _Hub()
    assert "New mail" in tools["win_click"].assess({"loc": loc}).target
    assert (await tools["win_click"].handler({"loc": loc}, None)).ok
    assert dk.hub.calls == [("Click", {"loc": [120, 40]})]


async def test_a_named_button_is_judged_as_the_button_it_is(d):
    _, tools, _ = d
    assert tools["win_click"].assess({"loc": "Send"}).tier == "irreversible"


async def test_a_place_that_is_not_there_is_explained_and_nothing_is_touched(d):
    dk, tools, _ = d
    dk.hub, dk.clipboard = _Hub(), None  # typing must not fall back to pasting wherever the focus is
    missing = await tools["win_type"].handler({"loc": "Page 2 of 30", "text": "x"}, None)
    assert not missing.ok and "win_snapshot" in missing.content
    dk.elements = parse_snapshot(SNAPSHOT.replace('"New mail"', '"Send"'))
    twice = await tools["win_click"].handler({"loc": "Send"}, None)
    assert not twice.ok and "[120, 40]" in twice.content and "[900, 610]" in twice.content
    bad = await tools["win_multi_select"].handler({"locs": "here"}, None)
    assert not bad.ok and dk.hub.calls == []


async def test_several_places_at_once(d):
    dk, tools, _ = d
    dk.hub = _Hub()
    await tools["win_multi_edit"].handler({"locs": [["400", 300, "Hi"], [50, 60, "there"]]}, None)
    await tools["win_multi_select"].handler({"locs": '[[120, 40], [900, 610]]'}, None)
    assert [c[1]["locs"] for c in dk.hub.calls] == [[[400, 300, "Hi"], [50, 60, "there"]], [[120, 40], [900, 610]]]


def test_a_busy_clipboard_is_tried_again(monkeypatch):
    clip = pytest.importorskip("win32clipboard")
    tries = []

    def busy():
        tries.append(1)
        if len(tries) < 3:
            raise clip.error(5, "OpenClipboard", "Access is denied.")

    monkeypatch.setattr(clip, "OpenClipboard", busy)  # the real clipboard is never opened
    desktop.WindowsClipboard._open(delay=0)
    assert len(tries) == 3
    monkeypatch.setattr(clip, "OpenClipboard", lambda: (_ for _ in ()).throw(clip.error(5, "x", "y")))
    with pytest.raises(clip.error):
        desktop.WindowsClipboard._open(tries=2, delay=0)


def test_launching_shells_or_programs_asks(d):
    _, tools, _ = d
    app = tools["win_app"]
    assert app.assess({"mode": "launch", "name": "Notepad"}).verdict == "allow"
    assert app.scope_for({"mode": "launch", "name": "Notepad"}) == "notepad"
    for name in ["cmd", "Command Prompt", "PowerShell", "Windows Terminal", "regedit", "python"]:
        assert app.assess({"mode": "launch", "name": name}).verdict == "ask", name
    assert app.assess({"mode": "launch_executable", "name": r"C:\x\tool.exe"}).verdict == "ask"


def test_shortcuts(d):
    _, tools, _ = d
    sc = tools["win_shortcut"]
    assert sc.assess({"shortcut": "ctrl+s"}).verdict == "allow"
    assert sc.assess({"shortcut": "win+r"}).verdict == "ask"
    assert sc.assess({"shortcut": "Alt+F4"}).tier == "irreversible"
    assert sc.scope_for({"shortcut": "ctrl+s"}) == "notepad"  # the foreground app


def test_aethel_itself_and_system_prompts_are_off_limits(d, monkeypatch):
    _, tools, apps = d
    monkeypatch.setenv("AETHEL_PARENT_PID", "10")
    assert tools["win_click"].assess({"loc": [1, 1]}).verdict == "deny"  # the window under the point is ours
    apps["at"] = App(99, "consent")
    assert tools["win_click"].assess({"loc": [1, 1]}).verdict == "deny"
    apps["fg"] = App(98, "Aethel")
    assert tools["win_type"].assess({"text": "hi"}).verdict == "deny"     # typing goes to the foreground
    assert tools["win_shortcut"].assess({"shortcut": "enter"}).verdict == "deny"


async def test_snapshot_refreshes_the_element_map(d):
    dk, tools, _ = d

    class Hub:
        async def call(self, server, tool, args):
            from aethel.tools.base import ToolResult
            assert args.get("use_vision") is False
            return ToolResult(True, 'window "W"\n└── (5,5) button "Delete"  [action: click]', untrusted=True)

    dk.hub = Hub()
    result = await tools["win_snapshot"].handler({}, None)
    assert result.untrusted
    assert [e.name for e in dk.elements] == ["Delete"]
    assert tools["win_click"].assess({"loc": [5, 5]}).tier == "irreversible"


def test_spec_is_pinned_and_telemetry_is_off(monkeypatch):
    monkeypatch.setattr(desktop.shutil, "which", lambda name: "C:/bin/uvx.exe")
    spec = desktop.desktop_spec(Desktop())
    assert spec.command == ["C:/bin/uvx.exe", "windows-mcp==0.8.6", "serve"]
    assert spec.env["ANONYMIZED_TELEMETRY"] == "false"
    monkeypatch.setattr(desktop.shutil, "which", lambda name: None)
    assert desktop.desktop_spec(Desktop()) is None


def test_window_lookup_works_on_this_machine():
    app = desktop.foreground_window()
    assert app is None or isinstance(app.name, str)


async def test_win_locate_asks_the_vision_role_and_scales_back_to_the_screen():
    from aethel.providers.base import StreamDone, TextDelta

    class Hub:
        async def call_raw(self, server, tool, args):
            assert tool == "Screenshot"
            return mt.CallToolResult(content=[
                mt.TextContent(type="text", text="Screenshot Coordinate Scale: 2.0 — image pixels are downscaled"),
                mt.ImageContent(type="image", data="QUJD", mimeType="image/png")])

    class Router:
        def __init__(self, reply):
            self.reply, self.seen = reply, []

        async def stream(self, role, messages, **kw):
            self.seen.append((role, messages))
            yield TextDelta(self.reply)
            yield StreamDone("stop")

    router = Router("The button is at 150, 40.")
    dk = Desktop(vision=router)
    tools = {t.name: t for t in dk.adapt(Hub(), [_remote("Screenshot"), _remote("Click")])}
    result = await tools["win_locate"].handler({"description": "the Save button"}, None)
    assert result.ok and "(300, 80)" in result.content
    role, messages = router.seen[0]
    assert role == "vision" and messages[0].images == ["data:image/png;base64,QUJD"]
    assert tools["win_locate"].tier == "read"

    dk.vision = Router("none")
    missing = await tools["win_locate"].handler({"description": "a unicorn"}, None)
    assert not missing.ok
    assert "win_locate" not in {t.name for t in Desktop().adapt(Hub(), [_remote("Screenshot")])}  # no vision role


def _png(w=1920, h=1080):
    import base64
    import io
    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (w, h), (200, 180, 160)).save(out, "PNG")
    return base64.b64encode(out.getvalue()).decode()


class ReplayHub:
    def __init__(self):
        self.raw_calls = []

    async def call(self, server, tool, args):
        from aethel.tools.base import ToolResult
        return ToolResult(True, "Clicked.", untrusted=True)

    async def call_raw(self, server, tool, args):
        self.raw_calls.append(tool)
        return mt.CallToolResult(content=[mt.ImageContent(type="image", data=_png(), mimeType="image/png")])


async def test_screen_steps_record_the_element_and_a_small_thumbnail():
    import io
    from PIL import Image
    hub = ReplayHub()
    dk = Desktop(window_at=lambda x, y: App(10, "outlook"), foreground=lambda: App(11, "notepad"),
                 thumbnails=lambda: True)
    tools = {t.name: t for t in dk.adapt(hub, [_remote(n) for n in ALL])}
    dk.elements = parse_snapshot(SNAPSHOT)
    r = await tools["win_click"].handler({"loc": [902, 612]}, None)
    assert r.meta == {"app": "outlook", "element": {"role": "button", "name": "Send", "window": "Inbox - Outlook"}}
    assert r.thumbnail[:2] == b"\xff\xd8"
    assert Image.open(io.BytesIO(r.thumbnail)).size == (480, 270)
    app = await tools["win_app"].handler({"mode": "launch", "name": "Notepad"}, None)
    assert app.meta == {"app": "notepad"}
    assert (await tools["win_snapshot"].handler({}, None)).thumbnail is None  # observing doesn't change the screen


async def test_no_screenshots_when_thumbnails_are_off():
    hub = ReplayHub()
    dk = Desktop(window_at=lambda x, y: App(10, "outlook"), foreground=lambda: App(11, "notepad"))
    tools = {t.name: t for t in dk.adapt(hub, [_remote(n) for n in ALL])}
    r = await tools["win_click"].handler({"loc": [5, 5]}, None)
    assert r.thumbnail is None and hub.raw_calls == [] and r.meta["element"] is None


async def test_the_ghost_cursor_hears_about_a_click_before_it_happens():
    from aethel.tools.base import ToolContext
    order = []

    class Hub(ReplayHub):
        async def call(self, server, tool, args):
            order.append(("click", tool))
            return await super().call(server, tool, args)

    async def on_pointer(task_id, x, y, label):
        order.append(("cursor", task_id, x, y, label))

    dk = Desktop(window_at=lambda x, y: App(10, "outlook"), foreground=lambda: App(11, "notepad"),
                 on_pointer=on_pointer)
    tools = {t.name: t for t in dk.adapt(Hub(), [_remote(n) for n in ALL])}
    dk.elements = parse_snapshot(SNAPSHOT)
    await tools["win_click"].handler({"loc": [902, 612]}, ToolContext(task_id="t1"))
    await tools["win_shortcut"].handler({"shortcut": "ctrl+s"}, ToolContext(task_id="t1"))
    assert order[0] == ("cursor", "t1", 902, 612, "Click “Send” in outlook")
    assert order[1] == ("click", "Click") and len(order) == 3  # a shortcut has no cursor position


@pytest.mark.skipif(os.name != "nt", reason="Win32 windows")
def test_window_lookup_sees_through_click_through_windows():
    """Aethel's overlay covers the screen: it must never be mistaken for the window being clicked."""
    import win32api
    import win32con
    import win32gui
    wc = win32gui.WNDCLASS()
    wc.lpszClassName = "AethelTestClickThrough"
    wc.lpfnWndProc = lambda hwnd, msg, wp, lp: win32gui.DefWindowProc(hwnd, msg, wp, lp)
    wc.hInstance = win32api.GetModuleHandle(None)
    try:
        win32gui.RegisterClass(wc)
    except win32gui.error:
        pass  # registered by an earlier run in this process
    ex = (win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_TOPMOST
          | win32con.WS_EX_TOOLWINDOW | win32con.WS_EX_NOACTIVATE)
    hwnd = win32gui.CreateWindowEx(ex, wc.lpszClassName, "click-through", win32con.WS_POPUP, 0, 0, 300, 300,
                                   0, 0, wc.hInstance, None)
    try:
        win32gui.SetLayeredWindowAttributes(hwnd, 0, 1, win32con.LWA_ALPHA)  # effectively invisible
        win32gui.ShowWindow(hwnd, win32con.SW_SHOWNOACTIVATE)
        assert desktop._click_through(hwnd)
        assert desktop._window_under(100, 100) != hwnd
    finally:
        win32gui.DestroyWindow(hwnd)


def test_typing_into_aethels_own_focused_window_explains_how_to_recover(d):
    _, tools, apps = d
    apps["fg"] = App(98, "aethel")
    a = tools["win_type"].assess({"text": "lofi music"})
    assert a.verdict == "deny" and 'mode "switch"' in a.reason and "Aethel itself" in a.reason


async def test_a_launched_app_is_brought_to_the_front():
    calls = []

    class Hub(ReplayHub):
        async def call(self, server, tool, args):
            calls.append((tool, args))
            return await super().call(server, tool, args)

    dk = Desktop(window_at=lambda x, y: App(10, "firefox"), foreground=lambda: App(11, "firefox"))
    tools = {t.name: t for t in dk.adapt(Hub(), [_remote(n) for n in ALL])}
    r = await tools["win_app"].handler({"mode": "launch", "name": "Firefox"}, None)
    assert calls == [("App", {"mode": "launch", "name": "Firefox"}), ("App", {"mode": "switch", "name": "Firefox"})]
    assert "Firefox is now the focused window." in r.content
    calls.clear()
    await tools["win_app"].handler({"mode": "resize", "name": "Firefox"}, None)
    assert len(calls) == 1  # only launches get the extra switch


async def test_typing_without_a_location_pastes_and_restores_the_clipboard():
    calls = []

    class Hub(ReplayHub):
        async def call(self, server, tool, args):
            calls.append((tool, args))
            return await super().call(server, tool, args)

    class Clip:
        value, history = "the user's own text", []

        def get(self):
            return self.value

        def set(self, text):
            self.history.append(text)
            self.value = text

    clip = Clip()
    dk = Desktop(window_at=lambda x, y: App(10, "firefox"), foreground=lambda: App(11, "firefox"), clipboard=clip)
    tools = {t.name: t for t in dk.adapt(Hub(), [_remote(n) for n in ALL])}
    r = await tools["win_type"].handler({"text": "youtube.com", "press_enter": True}, None)
    assert r.ok and "pressed Enter" in r.content
    assert calls == [("Shortcut", {"shortcut": "ctrl+v"}), ("Shortcut", {"shortcut": "enter"})]
    assert clip.history == ["youtube.com", "the user's own text"] and clip.value == "the user's own text"
    calls.clear()
    await tools["win_type"].handler({"text": "x", "loc": [5, 5]}, None)
    assert calls == [("Type", {"text": "x", "loc": [5, 5]})]  # with a location, Windows-MCP types it
