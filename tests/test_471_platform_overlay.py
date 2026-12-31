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
from hoi4_harness.plat import quartz, windowing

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
    """The conftest guard: with a display in the environment, the platform layer's window
    backend refuses to be built from it inside a test. (It had a key sender too until #568.)"""
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.setenv("DISPLAY", ":0")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.delenv("XDG_SESSION_TYPE", raising=False)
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



_DIAG = {}


def _note(line):
    print(line, flush=True)
    path = os.environ.get("X11_DIAG_NOTES")
    if path:
        with open(path, "a", encoding="utf-8") as out:
            out.write(line + "\n")


def _diag_wait(display):
    """The fixture's second of waiting, spent watching for the window manager's properties."""
    from hoi4_harness.plat import x11

    started = _DIAG["openbox"] = time.monotonic()
    probe, first = x11.X11(display), {}
    try:
        while time.monotonic() - started < 1.0:
            for prop in ("_NET_SUPPORTING_WM_CHECK", "_NET_ACTIVE_WINDOW", "_NET_CLIENT_LIST", "_NET_WORKAREA"):
                if prop not in first and probe.prop(probe.root, prop) is not None:
                    first[prop] = round(time.monotonic() - started, 3)
            time.sleep(0.02)
    finally:
        probe.close()
    _note(f"NOTE openbox started; in its first second these appeared on the root: {first}")


def _wm(display, label):
    import ctypes

    from hoi4_harness.plat import x11

    b = x11.X11(display)
    try:
        since = f"{time.monotonic() - _DIAG['openbox']:.3f}" if "openbox" in _DIAG else "n/a"
        focus, revert = ctypes.c_ulong(0), ctypes.c_int(0)
        b.x.XGetInputFocus(b.d, ctypes.byref(focus), ctypes.byref(revert))
        _note(f"NOTE {label}: {since} s after openbox started; wm check "
              f"{b.prop(b.root, '_NET_SUPPORTING_WM_CHECK')}, active {b.prop(b.root, '_NET_ACTIVE_WINDOW')}, "
              f"clients {b.prop(b.root, '_NET_CLIENT_LIST')}, focus {int(focus.value):#x}")
    finally:
        b.close()


@pytest.fixture(autouse=True)
def _diag_note(request):
    if "xserver" in request.fixturenames:
        _wm(request.getfixturevalue("xserver"), f"start of {request.node.name}")
    yield


@pytest.fixture(scope="module", params=["no window manager", "openbox"])
def xserver(request):
    _DIAG.pop("openbox", None)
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
        oblog = os.environ.get("X11_DIAG_OBLOG")
        manager = subprocess.Popen(["openbox"] + (["--debug", "--debug-focus"] if oblog else []),
                                   env=dict(env, DISPLAY=f":{number}"),
                                   stdout=open(oblog, "w") if oblog else subprocess.DEVNULL,
                                   stderr=subprocess.STDOUT if oblog else subprocess.DEVNULL)
        _diag_wait(f":{number}")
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


#: How the panel script judges the panel (#1327). On its own here because the tests of it
#: further down run it with no X server, over a panel that is not there.
SETTLE = '''

def settle(what, first, saw=None, seconds=10.0, **expected):
    """One check of the script (#1327): ``first`` ticks, as many as the script always did, and
    then one more at a time while a condition is still false, until all of them hold or
    ``seconds`` have passed. The window manager answers a focus change some time after the call
    that asked for it, so the state straight after a fixed number of ticks is not yet the one
    to judge. What is expected is what was asserted before; a failure names the conditions
    that were false, and a check that had to tick on says so. The pause before each further
    tick doubles (0.1 s, 0.2 s, ...): each tick by hand leaves a timer of the overlay's behind,
    and a check that never comes must not bury the script under them."""
    end, pause, more = time.monotonic() + seconds, 0.1, 0
    ticks(first)
    while True:
        false = [name for name, holds in expected.items() if not holds()]
        left = end - time.monotonic()
        if not false or left <= 0:
            break
        time.sleep(min(pause, left))
        ticks(1)
        pause, more = pause * 2, more + 1
    if false:
        try:
            seen = f" (saw {saw()})" if saw else ""
        except Exception as exc:                 # the report must not hide what was false
            seen = f" (saw nothing: {type(exc).__name__}: {exc})"
        raise AssertionError(f"{what}: false after {seconds:g} s of ticks: {', '.join(false)}{seen}")
    if more:
        print(f"ticked on: {what} ({more} more)")

'''

PANEL = """
import sys, time
from pathlib import Path
from hoi4_harness import chat_overlay
from hoi4_harness.chat import ChatLog
from hoi4_harness.chat_gui import ChatModel
from hoi4_harness.plat import x11
from hoi4_harness.players import PlayersRegistry

display, folder, late = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3])


def wait(check, seconds=10.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.1)
    return bool(check())


backend = x11.X11(display)

import ctypes, os


class Attrs(ctypes.Structure):
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int),
                ("height", ctypes.c_int), ("border_width", ctypes.c_int), ("depth", ctypes.c_int),
                ("visual", ctypes.c_void_p), ("root", ctypes.c_ulong), ("cls", ctypes.c_int),
                ("bit_gravity", ctypes.c_int), ("win_gravity", ctypes.c_int),
                ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int),
                ("colormap", ctypes.c_ulong), ("map_installed", ctypes.c_int),
                ("map_state", ctypes.c_int), ("all_event_masks", ctypes.c_long),
                ("your_event_mask", ctypes.c_long), ("do_not_propagate_mask", ctypes.c_long),
                ("override_redirect", ctypes.c_int), ("screen", ctypes.c_void_p)]


backend.x.XGetWindowAttributes.restype = ctypes.c_int
backend.x.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(Attrs)]
T0 = time.monotonic()


def state(w):
    a = Attrs()
    if not backend.x.XGetWindowAttributes(backend.d, w, ctypes.byref(a)):
        return "gone"
    return ("unmapped", "unviewable", "viewable")[a.map_state] + (" override" if a.override_redirect else "")


def name(w):
    return f"{w:#x} {backend.title(w)!r} {state(w)}"


def focus_chain():
    focus, revert = ctypes.c_ulong(0), ctypes.c_int(0)
    backend.x.XGetInputFocus(backend.d, ctypes.byref(focus), ctypes.byref(revert))
    w, out = int(focus.value), []
    for _ in range(8):
        if w in (0, 1):
            out.append(("None", "PointerRoot")[w])
            break
        if w == backend.root:
            out.append("root")
            break
        out.append(name(w))
        w = backend.children(w)[0]
        if not w:
            break
    return f"revert {revert.value}: " + " < ".join(out)


def raw():
    lines = []
    for top in backend.children(backend.root)[1]:
        inner = [name(k) for k in backend.children(top)[1] if (k >> 21) != (top >> 21)]
        if inner or state(top).startswith("viewable"):
            lines.append(name(top) + (" [" + "; ".join(inner) + "]" if inner else ""))
    hexes = lambda v: [f"{int(i):#x}" for i in v] if v else v
    return (f"t={time.monotonic() - T0:.3f} active {hexes(backend.prop(backend.root, '_NET_ACTIVE_WINDOW'))}, "
            f"wm check {hexes(backend.prop(backend.root, '_NET_SUPPORTING_WM_CHECK'))}, "
            f"clients {hexes(backend.prop(backend.root, '_NET_CLIENT_LIST'))}, focus {focus_chain()}; "
            f"tops: " + " | ".join(lines))


TRACE = []
print("RAW start:", raw(), flush=True)
front = backend.foreground                  # the script's own reading of the window in front
held, activate = {"front": None, "runs": 0}, backend.activate
if late:
    # A window manager that answers late, stood in for (#1327): after each activate() the
    # overlay still reads the window it read in front before the call, through the next `late`
    # runs of ticks(), as it can between two of the window manager's steps. The script's own
    # waits read the real one.
    def answer_late(target):
        held["front"], held["runs"] = backend.foreground(), late
        activate(target)

    backend.activate = answer_late
    backend.foreground = lambda: held["front"] if held["runs"] > 0 else front()
model = ChatModel(ChatLog(folder / "chat.jsonl"),
                  PlayersRegistry(folder / "players.json", alive=lambda p: True),
                  ("GER",), {"SOV": "Soviet Union"})
assert wait(backend.find_games)
window = backend.find_games()[0][0]
elsewhere = next(w for w in backend.clients() if backend.title(w) == "Some Other Program")
if late:
    activate(elsewhere)                     # the other program is in front when the game comes
    assert wait(lambda: front() == elsewhere), "the other window did not come in front"
print("RAW before activate:", raw(), flush=True)
backend.activate(window)
print("RAW after activate:", raw(), flush=True)
assert wait(lambda: front() == window), "the game window did not come in front"
print("RAW game in front:", raw(), flush=True)
overlay = chat_overlay.Overlay(model, backend)
print("RAW overlay made:", raw(), flush=True)


def ticks(n):
    for _ in range(n):
        overlay.tick()
        overlay.root.update()
        TRACE.append(f"{time.monotonic() - T0:.3f} front {front() or 0:#x} visible {overlay.visible}")
    held["runs"] -= 1                       # a late answer is one run of ticks nearer


def spot():
    return overlay.root.winfo_rootx(), overlay.root.winfo_rooty()


def in_lower_left():
    rect, (x, y) = backend.rect(window), spot()
    return (rect.left <= x < (rect.left + rect.right) // 2,
            (rect.top + rect.bottom) // 2 < y < rect.bottom)


def seen():
    return (f"in front {front()}, read by the panel as {backend.foreground()}; the game {window}, "
            f"bound to {overlay.game}; the other program {elsewhere}; the panel "
            f"{sorted(backend.own(overlay.root))} at {spot()} in {backend.rect(window)}; visible "
            f"{overlay.visible}, placed {overlay.placed}, typing {overlay.keys.typing}; RAW {raw()}; "
            f"TRACE {TRACE[-12:]}")

""" + SETTLE + """
settle("the panel on the game window", 3, seen, bound=lambda: overlay.game == window,
       visible=lambda: overlay.visible, placed=lambda: overlay.placed,
       left_half=lambda: in_lower_left()[0], lower_half=lambda: in_lower_left()[1])
print("placed", *spot(), "in", backend.rect(window))
print("RAW placed:", raw(), flush=True)

backend.activate(elsewhere)                 # another program in front: the panel hides
assert wait(lambda: front() == elsewhere), "the other window did not come in front"
settle("hidden behind another program", 3, seen, hidden=lambda: not overlay.visible)
print("hidden behind another program")

backend.activate(window)
assert wait(lambda: front() == window)
settle("shown again with the game in front", 3, seen, visible=lambda: overlay.visible,
       not_typing=lambda: not overlay.keys.typing)
# The person's Ctrl+Enter. No key is sent, even to this test server (#568: nothing in the
# repository can send one): the backend's reading of the keyboard is stood in for.
read_keys = backend.chat_key
backend.chat_key = lambda: True
overlay.poll_key()                          # the chat key's own poll (#1014)
ticks(1)
backend.chat_key = read_keys
assert not backend.chat_key()               # and the real keyboard of the test server is idle
settle("typing after ctrl+enter", 0, seen, typing=lambda: overlay.keys.typing,
       unfolded=lambda: not overlay.folded)
assert wait(lambda: overlay.root.update() or overlay.root.focus_get() is not None), "no keyboard focus"
print("ctrl+enter opened the panel for typing")
overlay.escape()                            # Esc (like sending a line) gives the keyboard back
assert wait(lambda: front() == window) and not overlay.keys.typing

overlay.open_for_typing()                   # typing, and the person switches to another program
settle("typing after a click on the line", 1, seen, typing=lambda: overlay.keys.typing,
       visible=lambda: overlay.visible)
backend.activate(elsewhere)
assert wait(lambda: front() == elsewhere)
settle("typing ended and hidden behind another program", 3, seen,
       typing_ended=lambda: not overlay.keys.typing, hidden=lambda: not overlay.visible)
print("OK")
"""

#: Runs of ticks() through which the late run holds the window manager's answer back from
#: the overlay: a check's own ticks and its first tick on.
LATE = 2


def _oblog():
    path = os.environ.get("X11_DIAG_OBLOG")
    if not path or not os.path.exists(path):
        return ""
    lines = open(path, encoding="utf-8", errors="replace").read().splitlines()
    return "\nOPENBOX LOG (last 260 lines):\n" + "\n".join(lines[-260:])


def _panel(xserver, tmp_path, late=0):
    """The panel script in a process of its own (a Tk that has lost its X server ends the
    process it is in), beside a game window and another program's. ``late``: through how many
    runs of ticks() the script holds the window manager's answer back from the overlay (#1327)."""
    game, _, _ = _client(xserver, tmp_path, "Hearts of Iron IV (OpenGL)", "1000x700+40+30")
    other, _, _ = _client(xserver, tmp_path, "Some Other Program", "200x100+1050+10")
    _wm(xserver, "clients up")
    script = tmp_path / "panel.py"
    script.write_text(PANEL, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "XDG_SESSION_TYPE")}
    src = str(Path(chat_overlay.__file__).resolve().parents[1])
    try:
        return subprocess.run([sys.executable, str(script), xserver, str(tmp_path), str(late)],
                              capture_output=True, text=True, timeout=120,
                              env=dict(env, DISPLAY=xserver, PYTHONPATH=src, HOI4_HARNESS_HOME=str(tmp_path)))
    finally:
        for child in (game, other):
            child.kill()


def test_471_real_x11_the_panel_follows_the_game_hides_and_opens_on_ctrl_enter(xserver, tmp_path):
    """The overlay itself, unchanged, over the X11 backend on a real X server: it binds to the
    game window, sits inside its lower left, hides when another program is in front, and
    Ctrl+Enter (the backend's chat key, stood in for: no key is sent) opens it for typing with
    the keyboard focus on the panel."""
    done = _panel(xserver, tmp_path)
    if os.environ.get("X11_DIAG_SHOW"):
        print(done.stdout)
    assert done.returncode == 0 and done.stdout.strip().endswith("OK"), (
        done.stdout + done.stderr + _oblog())


def test_1327_real_x11_the_panel_script_passes_when_the_window_manager_answers_late(xserver, tmp_path):
    """The same script on the same X server, with the window manager's answer to each
    activate() held back from the overlay through a check's own ticks and one more. A check
    that judges the panel straight after a fixed number of ticks fails here, as one did on CI;
    the four checks that follow a change of the window in front tick on to their state, and
    say that they had to."""
    done = _panel(xserver, tmp_path, late=LATE)
    assert done.returncode == 0 and done.stdout.strip().endswith("OK"), done.stdout + done.stderr
    for check in ("the panel on the game window", "hidden behind another program",
                  "shown again with the game in front",
                  "typing ended and hidden behind another program"):
        assert f"ticked on: {check} (" in done.stdout, done.stdout


class _NoScreen:
    """What settle() uses of the script, with nothing on a screen: a clock that only sleep()
    moves, and ticks that are counted."""

    def __init__(self):
        self.now, self.done, self.slept = 0.0, 0, []
        space = {"time": self, "ticks": self.ticks}
        exec(compile(SETTLE, "<the panel script's settle>", "exec"), space)
        self.settle = space["settle"]

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.now += seconds

    def ticks(self, n):
        self.done += n


def test_1327_a_state_that_comes_late_is_waited_for_where_three_ticks_and_an_assert_failed(capsys):
    script = _NoScreen()

    def shown():                                  # the window manager answers at the fifth tick
        return script.done >= 5

    script.ticks(3)
    assert not shown()                            # the check as it was: three ticks, then the assert
    script.done = 0
    script.settle("shown again", 3, visible=shown, not_typing=lambda: True)
    assert (script.done, script.slept) == (5, [0.1, 0.2])
    assert capsys.readouterr().out == "ticked on: shown again (2 more)\n"


@pytest.mark.parametrize("first", [3, 1, 0])
def test_1327_a_state_that_is_there_is_judged_after_the_same_ticks_as_before(first, capsys):
    script = _NoScreen()
    script.settle("there", first, visible=lambda: True, placed=lambda: True)
    assert (script.done, script.slept) == (first, [])
    assert capsys.readouterr().out == ""          # nothing ticked on, nothing said


def test_1327_a_state_that_never_comes_fails_at_the_deadline_naming_what_was_false():
    script = _NoScreen()
    with pytest.raises(AssertionError) as failure:
        script.settle("the panel on the game window", 3, lambda: "in front 7", bound=lambda: True,
                      visible=lambda: False, placed=lambda: False)
    assert str(failure.value) == ("the panel on the game window: false after 10 s of ticks: "
                                  "visible, placed (saw in front 7)")
    # ten seconds and no longer, the pauses doubling: seven ticks on, seven timers left behind
    assert script.now == 10.0 and script.slept[:6] == [0.1, 0.2, 0.4, 0.8, 1.6, 3.2]
    assert len(script.slept) == 7 and script.done == 3 + 7


def test_1327_a_report_that_cannot_be_made_does_not_hide_what_was_false():
    script = _NoScreen()

    def saw():
        raise RuntimeError("the window is gone")

    with pytest.raises(AssertionError) as failure:
        script.settle("hidden", 3, saw, seconds=0.3, hidden=lambda: False)
    assert str(failure.value) == ("hidden: false after 0.3 s of ticks: hidden "
                                  "(saw nothing: RuntimeError: the window is gone)")


def test_1327_no_check_of_the_panel_script_follows_a_fixed_number_of_ticks():
    """Every line of the script that judges the overlay goes through settle() or wait(): none
    asserts its state where a fixed number of ticks left it. The six checks that followed a
    ticks() are the six settle() calls."""
    bare = [line for line in PANEL.splitlines()
            if line.startswith("assert ") and "overlay." in line and "wait(" not in line]
    assert bare == [], bare
    assert PANEL.count("\nsettle(") == 6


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
