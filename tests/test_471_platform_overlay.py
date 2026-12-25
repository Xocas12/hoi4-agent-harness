"""The chat overlay and key input off Windows (#471).

Faked: which window system a session has and what the chat does there, the macOS backend over
a fake window list, the key tables, the refusals. Real: the X11 backend and the XTest sender
against an X server this file starts itself (Xvfb), never the display of whoever runs the
tests. No game is involved; the game's own behaviour is live probe 4 (docs/platforms.md).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hoi4_harness import chat_overlay
from hoi4_harness.adapters import keys as keys_module
from hoi4_harness.adapters.keys import SCAN_CODES, UnsupportedPlatform
from hoi4_harness.plat import keysend, quartz, windowing

# --- which session, and what the chat does there -------------------------------------------------


@pytest.mark.parametrize("osname,env,kind", [
    ("windows", {}, "windows"),
    ("macos", {"DISPLAY": ":0"}, "quartz"),
    ("linux", {"DISPLAY": ":0"}, "x11"),
    ("linux", {"DISPLAY": ":0", "XDG_SESSION_TYPE": "x11"}, "x11"),
    ("linux", {"DISPLAY": ":0", "XDG_SESSION_TYPE": "wayland"}, "wayland"),
    ("linux", {"DISPLAY": ":1", "WAYLAND_DISPLAY": "wayland-0"}, "wayland"),
    ("linux", {}, "none"),
])
def test_471_the_session_kind_is_read_from_the_environment(osname, env, kind):
    assert windowing.session_kind(env, osname) == kind


def test_471_the_plan_is_a_panel_on_x11_and_a_separate_window_where_none_can_follow():
    plan = windowing.overlay_plan
    assert plan({}, "windows")[0] == "overlay"
    assert plan({"HOI4_CHAT_OVERLAY": "window"}, "windows")[0] == "overlay"     # Windows: as it was
    assert plan({"DISPLAY": ":0"}, "linux") == ("overlay", "X11")
    mode, why = plan({"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}, "linux")
    assert mode == "window" and "Wayland" in why and "which is in front" in why
    mode, why = plan({}, "macos")
    assert mode == "window" and "untested" in why and "HOI4_CHAT_OVERLAY=overlay" in why
    mode, why = plan({}, "linux")
    assert mode == "window" and "no display" in why
    assert plan({"HOI4_CHAT_OVERLAY": "overlay"}, "macos")[0] == "overlay"
    forced = {"DISPLAY": ":0", "WAYLAND_DISPLAY": "w", "HOI4_CHAT_OVERLAY": "overlay"}
    assert plan(forced, "linux")[0] == "overlay"
    assert plan({"DISPLAY": ":0", "HOI4_CHAT_OVERLAY": "window"}, "linux")[0] == "window"
    assert plan({"HOI4_CHAT_OVERLAY": "overlay"}, "linux")[0] == "window"       # still no display


def test_471_no_display_is_a_backend_error_in_words():
    with pytest.raises(windowing.BackendError, match="DISPLAY is not set"):
        windowing.backend({}, "linux")
    with pytest.raises(windowing.BackendError, match="DISPLAY is not set"):
        windowing.backend({"WAYLAND_DISPLAY": "wayland-0"}, "linux")


def test_471_play_ai_says_when_the_chat_is_a_separate_window(tmp_path, monkeypatch):
    """Wayland: play-ai still starts the same chat-overlay command (which opens the separate
    window) and prints why there is no panel. X11: it prints nothing about it."""
    from types import SimpleNamespace

    import test_374_overlay_lifetime as lifetime

    def lines_for(env, native=True):
        said = []
        for name in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE", "HOI4_CHAT_OVERLAY"):
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        folder = tmp_path / str(len(list(tmp_path.iterdir())))
        folder.mkdir()
        session, spawned = lifetime._session(folder, monkeypatch, SimpleNamespace(add=lambda child: True))
        if native:
            (folder / "game" / "hoi4").write_text("")          # the native build is installed
        session.out = said.append
        assert session.run() == 0
        assert any("chat-overlay" in child.argv for child in spawned)
        return [line for line in said if "separate window" in line]

    from hoi4_harness.plat import process

    monkeypatch.setattr(process, "helper_popen_kwargs", lambda *a, **k: {})   # no prctl on a fake OS
    monkeypatch.setattr(sys, "platform", "linux")
    wayland = lines_for({"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"})
    assert len(wayland) == 1 and "Wayland" in wayland[0] and "not as a panel on the game" in wayland[0]
    assert lines_for({"DISPLAY": ":0"}) == []
    assert lines_for({"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}, native=False) == []   # Proton
    monkeypatch.setattr(sys, "platform", "win32")
    assert lines_for({"WAYLAND_DISPLAY": "wayland-0"}) == []            # Windows: as it was


def test_471_the_platform_report_says_what_the_chat_will_be(monkeypatch):
    from hoi4_harness.plat import report

    for name in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE", "HOI4_CHAT_OVERLAY"):
        monkeypatch.delenv(name, raising=False)
    assert "a panel on the game window" in report.SECTIONS["chat"]({"os": "windows"})["lines"][0]
    assert "a separate chat window" in report.SECTIONS["chat"]({"os": "macos"})["lines"][0]
    monkeypatch.setenv("DISPLAY", ":0")
    assert "a panel on the game window (X11" in report.SECTIONS["chat"]({"os": "linux"})["lines"][0]
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    line = report.SECTIONS["chat"]({"os": "linux"})["lines"][0]
    assert "a separate chat window" in line and "Wayland" in line


class FakeWindow:
    def __init__(self):
        self.root = self
        self.calls = []
        self.jobs = []

    def after(self, ms, job):
        self.jobs.append(job)

    def mainloop(self):
        while self.jobs and "destroy" not in self.calls:
            self.jobs.pop(0)()

    def destroy(self):
        self.calls.append("destroy")


def test_471_off_windows_run_opens_the_separate_window_and_says_why(monkeypatch, capsys):
    """chat-overlay on a Wayland session: no backend is asked for, the chat window opens, the
    reason is printed, and the window ends with the session that started it."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-0")
    monkeypatch.delenv("HOI4_CHAT_OVERLAY", raising=False)
    monkeypatch.setattr(windowing, "backend", lambda *a, **k: pytest.fail("no backend on Wayland"))
    seen = {}

    def fake_window(chat_path, **kw):
        seen.update(kw, chat_path=chat_path)
        return 0

    monkeypatch.setattr(chat_overlay, "run_window", fake_window)
    assert chat_overlay.run("SOV", parent_pid=4242, me="GER", ais=["SOV"]) == 0
    assert seen["parent_pid"] == 4242 and seen["me"] == "GER" and seen["ais"] == ["SOV"]
    assert seen["channel"] == "SOV"                # the country play-ai named, not Everyone
    err = capsys.readouterr().err
    assert "separate window" in err and "Wayland" in err


def test_471_a_backend_that_cannot_start_also_falls_back_with_its_reason(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":77")
    for name in ("WAYLAND_DISPLAY", "XDG_SESSION_TYPE", "HOI4_CHAT_OVERLAY"):
        monkeypatch.delenv(name, raising=False)

    def broken(*a, **k):
        raise windowing.BackendError("the X display :77 could not be opened")

    monkeypatch.setattr(windowing, "backend", broken)
    monkeypatch.setattr(chat_overlay, "run_window", lambda chat_path, **kw: 0)
    assert chat_overlay.run(None) == 0
    assert "the X display :77 could not be opened" in capsys.readouterr().err


def test_471_with_no_display_nothing_is_promised(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "linux")
    for name in ("DISPLAY", "WAYLAND_DISPLAY", "XDG_SESSION_TYPE", "HOI4_CHAT_OVERLAY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(chat_overlay, "run_window", lambda *a, **k: pytest.fail("no window, no display"))
    assert chat_overlay.run("SOV") == 1
    err = capsys.readouterr().err
    assert "no chat window can open" in err and "hoi4-harness chat" in err and "separate window" not in err


def test_471_a_backend_with_a_missing_call_falls_back_too(monkeypatch, capsys):
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setenv("HOI4_CHAT_OVERLAY", "overlay")

    def missing(*a, **k):
        raise AttributeError("function 'CGWindowListCopyWindowInfo' not found")

    monkeypatch.setattr(windowing, "backend", missing)
    monkeypatch.setattr(chat_overlay, "run_window", lambda chat_path, **kw: 0)
    assert chat_overlay.run(None) == 0
    assert "could not start (AttributeError" in capsys.readouterr().err


def test_471_the_suite_cannot_reach_the_real_display(monkeypatch):
    """The conftest guard: with a display in the environment, the platform layer's sender and
    backend refuse to be built from it inside a test."""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
    monkeypatch.setattr(keysend, "_sender", None)
    with pytest.raises(AssertionError, match="reached for the real display"):
        keysend.send(0x39, False)
    with pytest.raises(AssertionError, match="reached for the real display"):
        windowing.backend()


def test_471_the_separate_window_closes_when_the_session_is_gone(capsys):
    window = FakeWindow()
    answers = iter([True, True, True, False])
    assert chat_overlay.run_window(None, parent_pid=4242, alive=lambda pid: next(answers),
                                   window=window) == 0
    assert window.calls == ["destroy"]
    assert "the session that started this window has ended" in capsys.readouterr().err


def test_471_alive_is_the_same_process_not_just_the_same_pid():
    born = {7: 100}
    clock = {"t": 0.0}
    alive = windowing.Alive(identity=lambda pid: born.get(pid), exists=lambda pid: pid in born,
                            every_s=2.0, clock=lambda: clock["t"], osname="macos")
    assert alive(7) and alive(7)
    born[7] = 200                                 # the pid now belongs to another process
    assert alive(7)                               # not asked again within every_s
    clock["t"] = 3.0
    assert not alive(7)
    del born[7]
    assert not alive(7) and not alive(8)
    zombie = windowing.Alive(identity=lambda pid: None, exists=lambda pid: True, osname="linux")
    assert not zombie(5)
    # macOS asks by running ps, which can fail once: one miss is not "gone", two are
    answers = iter([100, None, 100, None, None])
    flaky = windowing.Alive(identity=lambda pid: next(answers), exists=lambda pid: True, every_s=1.0,
                            clock=lambda: clock["t"], osname="macos")
    seen = []
    for _ in range(5):
        clock["t"] += 2.0
        seen.append(flaky(9))
    assert seen == [True, True, True, True, False]


# --- macOS: a fake window list -------------------------------------------------------------------


class FakeQuartz:
    def __init__(self):
        self.rows = [
            {"number": 90, "pid": 1, "layer": 25, "owner": "Window Server", "bounds": (0, 0, 1920, 24)},
            {"number": 31, "pid": 500, "layer": 3, "owner": "Python", "bounds": (20, 800, 340, 260)},
            {"number": 12, "pid": 900, "layer": 0, "owner": "hoi4", "bounds": (0.0, 25.0, 1920.0, 1055.0)},
            {"number": 13, "pid": 700, "layer": 0, "owner": "Terminal", "bounds": (100, 100, 800, 600)},
        ]
        self.down: set[int] = set()
        self.activated = []

    def windows(self):
        return [dict(row) for row in self.rows]

    def key_down(self, code):
        return code in self.down

    def activate(self, pid):
        self.activated.append(pid)
        return True


def test_471_macos_backend_reads_the_window_list():
    api = FakeQuartz()
    now = {"t": 0.0}

    def later():                                   # the next tick: the window list is read again
        now["t"] += 1.0

    q = quartz.Quartz(api, game_pids=lambda: {900}, alive=lambda pid: True, own_pid=500,
                      clock=lambda: now["t"])
    reads = []
    real = api.windows
    api.windows = lambda: reads.append(1) or real()
    assert q.keeps_topmost
    assert q.find_games() == [(12, 900)]
    assert q.rect(12) == chat_overlay.Rect(0, 25, 1920, 1080) and q.rect(99) is None
    assert q.foreground() == 12 and not q.iconic(12)
    assert chat_overlay.should_show(q.foreground(), 12, q.own(None))
    assert len(reads) == 1                         # one reading serves a whole tick
    api.rows.insert(2, api.rows.pop(3))            # the terminal comes in front
    later()
    assert q.foreground() == 13 and not chat_overlay.should_show(q.foreground(), 12, q.own(None))
    assert q.own(None) == {31}
    api.rows = [row for row in api.rows if row["number"] != 12]     # minimised: not on screen
    later()
    assert q.iconic(12) and q.find_games() == []
    api.rows.append({"number": 12, "pid": 900, "layer": 0, "bounds": (0, 0, 10, 10)})
    later()
    q.find_games()
    q.activate(12)
    q.activate(31)
    q.activate(424242)                             # unknown: our own application
    assert api.activated == [900, 500, 500]
    assert not q.chat_key()
    api.down = {quartz.KEY_CONTROL}
    assert not q.chat_key()
    api.down = {quartz.KEY_RIGHT_CONTROL, quartz.KEY_KEYPAD_ENTER}
    assert q.chat_key()


def test_471_macos_game_pids_are_read_at_most_every_two_seconds():
    calls = []
    clock = {"t": 0.0}
    q = quartz.Quartz(FakeQuartz(), game_pids=lambda: calls.append(1) or {900}, alive=lambda pid: True,
                      own_pid=500, clock=lambda: clock["t"])
    for _ in range(5):
        q.find_games()
    assert len(calls) == 1
    clock["t"] = 2.5
    q.find_games()
    assert len(calls) == 2


# --- keys ----------------------------------------------------------------------------------------


def test_471_every_named_key_has_an_x_keycode_and_a_macos_keycode():
    # set-1 scan codes are the kernel's key numbers for these keys; X adds 8
    assert keysend.x_keycode(SCAN_CODES["enter"]) == 36 and keysend.x_keycode(SCAN_CODES["a"]) == 38
    assert keysend.x_keycode(SCAN_CODES["ctrl"]) == 37 and keysend.x_keycode(SCAN_CODES["space"]) == 65
    assert keysend.x_keycode(SCAN_CODES["grave"]) == 49 and keysend.x_keycode(SCAN_CODES["kp_plus"]) == 86
    codes = {name: keysend.mac_keycode(code) for name, code in SCAN_CODES.items()}
    assert len(set(codes.values())) == len(codes)             # no two keys share one
    assert codes["a"] == 0 and codes["enter"] == 36 and codes["space"] == 49 and codes["grave"] == 50
    with pytest.raises(UnsupportedPlatform, match="no macOS keycode"):
        keysend.mac_keycode(0x57)                             # F11: not in the table
    with pytest.raises(UnsupportedPlatform, match="no X keycode"):
        keysend.x_keycode(0x70)                               # a raw code past the shared range


def test_471_keys_are_refused_in_words_where_no_route_exists():
    with pytest.raises(UnsupportedPlatform, match="Wayland does not let one program send keys"):
        keysend.make({"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0"}, "linux")
    with pytest.raises(UnsupportedPlatform, match="no display"):
        keysend.make({}, "linux")


def test_471_the_default_sender_goes_to_the_platform_layer_off_windows(monkeypatch, real_sendinput):
    sent = []
    monkeypatch.setattr(keys_module.sys, "platform", "linux")
    monkeypatch.setattr(keys_module, "_sendinput", real_sendinput)
    monkeypatch.setattr(keysend, "_sender", lambda scan, up: sent.append((scan, up)))
    keys_module.ScanCodeKeys(sleep=lambda s: None).chord("ctrl+enter")
    assert sent == [(0x1D, False), (0x1C, False), (0x1C, True), (0x1D, True)]


# --- a real X server -----------------------------------------------------------------------------

CLIENT = """
import ctypes, ctypes.util, os, sys, tkinter
root = tkinter.Tk()
root.title(sys.argv[1])
root.geometry(sys.argv[2])
root.update()
if sys.argv[3] == "pid":       # as SDL (the game) does; Tk does not set _NET_WM_PID itself
    x = ctypes.CDLL(ctypes.util.find_library("X11") or "libX11.so.6")
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x.XInternAtom.restype = ctypes.c_ulong
    x.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
    x.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    x.XFlush.argtypes = [ctypes.c_void_p]
    x.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong] + [ctypes.c_void_p] * 4
    d = x.XOpenDisplay(None)
    top, parent, kids, count = ctypes.c_ulong(0), ctypes.c_ulong(0), ctypes.c_void_p(), ctypes.c_uint(0)
    x.XQueryTree(d, root.winfo_id(), ctypes.byref(top), ctypes.byref(parent), ctypes.byref(kids),
                 ctypes.byref(count))                 # Tk's wrapper window carries the title
    value = ctypes.c_ulong(os.getpid())
    x.XChangeProperty(d, parent.value, x.XInternAtom(d, b"_NET_WM_PID", 0), 6, 32, 0,
                      ctypes.byref(value), 1)
    x.XFlush(d)
print(os.getpid(), root.winfo_id(), flush=True)
root.mainloop()
"""


@pytest.fixture(scope="module", params=["no window manager", "openbox"])
def xserver(request):
    """An Xvfb of this file's own, once bare (the backend's fallbacks: the window tree, the
    input focus) and once with a window manager (its lists: _NET_CLIENT_LIST,
    _NET_ACTIVE_WINDOW). Skipped where Xvfb is missing (Windows, macOS)."""
    if not sys.platform.startswith("linux") or not shutil.which("Xvfb"):
        pytest.skip("needs Linux with Xvfb installed")
    if request.param == "openbox" and not shutil.which("openbox"):
        pytest.skip("openbox is not installed")
    read, write = os.pipe()
    server = subprocess.Popen(["Xvfb", "-displayfd", str(write), "-screen", "0", "1280x800x24", "-nolisten",
                               "tcp"], pass_fds=[write], stderr=subprocess.DEVNULL)
    os.close(write)
    try:
        number = os.read(read, 16).decode().strip()
    finally:
        os.close(read)
    if not number:
        server.kill()
        pytest.skip("Xvfb did not start")
    manager = None
    if request.param == "openbox":
        env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "XDG_SESSION_TYPE")}
        manager = subprocess.Popen(["openbox"], env=dict(env, DISPLAY=f":{number}"),
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(1.0)
    yield f":{number}"
    if manager is not None:
        manager.kill()
    server.kill()
    server.wait(timeout=20)


def _client(display, tmp_path, title, geometry, pid_property="pid"):
    script = tmp_path / "client.py"
    script.write_text(CLIENT, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "XDG_SESSION_TYPE")}
    child = subprocess.Popen([sys.executable, str(script), title, geometry, pid_property],
                             stdout=subprocess.PIPE,
                             text=True, env=dict(env, DISPLAY=display))
    pid, inner = (int(x) for x in child.stdout.readline().split())
    return child, pid, inner


def _wait(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        got = check()
        if got:
            return got
        time.sleep(0.1)
    return check()


def test_471_real_x11_finds_the_game_window_with_its_pid_and_rectangle(xserver, tmp_path):
    from hoi4_harness.plat import x11

    game, pid, inner = _client(xserver, tmp_path, "Hearts of Iron IV (OpenGL)", "640x480+100+60")
    other, _, _ = _client(xserver, tmp_path, "Some Other Program", "200x100+800+10")
    backend = x11.X11(xserver, game_pids=lambda: pytest.fail("the window names its pid"))
    try:
        found = _wait(backend.find_games)
        assert len(found) == 1 and found[0][1] == pid, found
        window = found[0][0]
        assert backend.title(window) == "Hearts of Iron IV (OpenGL)"
        rect = backend.rect(window)
        assert (rect.right - rect.left, rect.bottom - rect.top) == (640, 480)
        # bare: where it was asked to be; a window manager may shift it by its frame
        assert abs(rect.left - 100) <= 40 and abs(rect.top - 60) <= 60, rect
        assert not backend.iconic(window) and backend.process_alive(pid)
        backend.activate(window)
        assert _wait(lambda: backend.foreground() == window)
        assert chat_overlay.should_show(backend.foreground(), window, set())
        assert not backend.chat_key()
        backend.attach(window, window)             # a property write on a live window: no error

        class Widget:                              # what Tk reports for the client: the inner window
            def winfo_id(self):
                return inner

        assert backend.outer(Widget()) == window and backend.own(Widget()) == {inner, window}
        game.kill()
        game.wait(timeout=20)
        assert _wait(lambda: backend.find_games() == [])
        assert backend.rect(window) is None        # the window is gone: an X error, survived
        assert backend.iconic(window) is False and backend.errors >= 1
        assert _wait(lambda: not backend.process_alive(pid))
    finally:
        backend.close()
        for child in (game, other):
            child.kill()


def test_471_real_x11_a_game_window_without_a_pid_gets_the_one_running_games(xserver, tmp_path):
    from hoi4_harness.plat import x11

    game, pid, _ = _client(xserver, tmp_path, "Hearts of Iron IV", "320x200+10+10", "nopid")
    running = [pid]
    backend = x11.X11(xserver, game_pids=lambda: list(running))
    try:
        assert _wait(backend.find_games) == [(backend.find_games()[0][0], pid)]
        running.append(pid + 1)                    # two games: which one is not known
        backend._pids_at = None                    # the list is read again after two seconds
        assert backend.find_games()[0][1] == 0
    finally:
        backend.close()
        game.kill()


PANEL = """
import sys, time
from pathlib import Path
from hoi4_harness import chat_overlay
from hoi4_harness.adapters.keys import SCAN_CODES
from hoi4_harness.chat import ChatLog
from hoi4_harness.chat_gui import ChatModel
from hoi4_harness.plat import keysend, x11
from hoi4_harness.players import PlayersRegistry

display, folder = sys.argv[1], Path(sys.argv[2])


def wait(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return bool(check())


backend = x11.X11(display)
sender = keysend.make({"DISPLAY": display}, "linux")
model = ChatModel(ChatLog(folder / "chat.jsonl"),
                  PlayersRegistry(folder / "players.json", alive=lambda p: True),
                  ("GER",), {"SOV": "Soviet Union"})
assert wait(backend.find_games)
window = backend.find_games()[0][0]
elsewhere = next(w for w in backend.clients() if backend.title(w) == "Some Other Program")
backend.activate(window)
assert wait(lambda: backend.foreground() == window), "the game window did not come in front"
overlay = chat_overlay.Overlay(model, backend)


def ticks(n=3):
    for _ in range(n):
        overlay.tick()
        overlay.root.update()


ticks()
assert overlay.game == window and overlay.visible and overlay.placed
rect = backend.rect(window)
x, y = overlay.root.winfo_rootx(), overlay.root.winfo_rooty()
assert rect.left <= x < (rect.left + rect.right) // 2, (x, y, rect)
assert (rect.top + rect.bottom) // 2 < y < rect.bottom, (x, y, rect)
print("placed", x, y, "in", rect)

backend.activate(elsewhere)                 # another program in front: the panel hides
assert wait(lambda: backend.foreground() == elsewhere), "the other window did not come in front"
ticks()
assert not overlay.visible
print("hidden behind another program")

backend.activate(window)
assert wait(lambda: backend.foreground() == window)
ticks()
assert overlay.visible and not overlay.typing
sender(SCAN_CODES["ctrl"], False)
sender(SCAN_CODES["enter"], False)
assert wait(backend.chat_key)
ticks(1)
sender(SCAN_CODES["enter"], True)
sender(SCAN_CODES["ctrl"], True)
assert overlay.typing and not overlay.folded
assert wait(lambda: overlay.root.update() or overlay.root.focus_get() is not None), "no keyboard focus"
print("ctrl+enter opened the panel for typing")
sender(SCAN_CODES["h"], False)              # a key typed now must land in the panel's entry
sender(SCAN_CODES["h"], True)
assert wait(lambda: overlay.root.update() or "h" in overlay.entry.get()), (
    "the typed key did not reach the panel: " + repr(overlay.entry.get()))
print("a typed key reached the panel")
overlay.back_to_game()                      # sending a line gives the keyboard back
assert wait(lambda: backend.foreground() == window) and not overlay.typing

overlay.open_for_typing()                   # typing, and the person switches to another program
ticks(1)
assert overlay.typing and overlay.visible
backend.activate(elsewhere)
assert wait(lambda: backend.foreground() == elsewhere)
ticks()
assert not overlay.typing and not overlay.visible, "the panel stayed over another program"
print("OK")
"""


def test_471_real_x11_the_panel_follows_the_game_hides_and_opens_on_ctrl_enter(xserver, tmp_path):
    """The overlay itself, unchanged, over the X11 backend on a real X server: it binds to the
    game window, sits inside its lower left, hides when another program is in front, and
    Ctrl+Enter (sent through XTest) opens it for typing with the keyboard on the panel. Run in a
    process of its own: a Tk that has lost its X server ends the process it is in."""
    game, _, _ = _client(xserver, tmp_path, "Hearts of Iron IV (OpenGL)", "1000x700+40+30")
    other, _, _ = _client(xserver, tmp_path, "Some Other Program", "200x100+1050+10")
    script = tmp_path / "panel.py"
    script.write_text(PANEL, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "XDG_SESSION_TYPE")}
    src = str(Path(chat_overlay.__file__).resolve().parents[1])
    try:
        done = subprocess.run([sys.executable, str(script), xserver, str(tmp_path)], capture_output=True,
                              text=True, timeout=120,
                              env=dict(env, DISPLAY=xserver, PYTHONPATH=src, HOI4_HARNESS_HOME=str(tmp_path)))
        assert done.returncode == 0 and done.stdout.strip().endswith("OK"), done.stdout + done.stderr
    finally:
        for child in (game, other):
            child.kill()


def test_471_real_x11_keys_arrive_as_held_keys_and_ctrl_enter_is_the_chat_key(xserver):
    """XTest in, XQueryKeymap out: the sender's Control and Enter are the keys the overlay
    watches for, and they are released again."""
    from hoi4_harness.plat import x11

    backend = x11.X11(xserver)
    sender = keysend.make({"DISPLAY": xserver}, "linux")
    try:
        assert not backend.chat_key()
        sender(SCAN_CODES["ctrl"], False)
        assert _wait(lambda: keysend.x_keycode(SCAN_CODES["ctrl"]) in backend.keys_down())
        assert not backend.chat_key()
        sender(SCAN_CODES["enter"], False)
        assert _wait(backend.chat_key)
        sender(SCAN_CODES["enter"], True)
        sender(SCAN_CODES["ctrl"], True)
        assert _wait(lambda: not backend.keys_down())
    finally:
        backend.close()


def test_471_real_x11_a_display_that_is_not_there_is_an_error_in_words():
    from hoi4_harness.plat import x11

    if not sys.platform.startswith("linux"):
        pytest.skip("needs Xlib")
    try:
        x11.load("X11")
    except windowing.BackendError:
        pytest.skip("libX11 is not installed")
    with pytest.raises(windowing.BackendError, match="could not be opened"):
        x11.X11(":4711")


@pytest.mark.skipif(sys.platform != "darwin", reason="needs macOS")
def test_471_real_macos_the_window_list_and_key_state_can_be_read():
    """The CoreGraphics bindings on a real Mac: the calls return without crashing and in the
    shapes the backend reads. What they return on a CI runner (no game) is printed."""
    api = quartz.CoreGraphics()
    rows = api.windows()
    print(f"CGWindowList: {len(rows)} windows; first: {rows[:2]}")
    for row in rows:
        assert isinstance(row["number"], int) and isinstance(row["pid"], int)
        assert row["bounds"] is None or len(row["bounds"]) == 4
    assert api.key_down(quartz.KEY_CONTROL) in (True, False)
    q = quartz.Quartz(api, game_pids=lambda: set(), alive=lambda pid: True)
    assert q.find_games() == [] and q.chat_key() in (True, False)
    assert q.foreground() is None or isinstance(q.foreground(), int)
