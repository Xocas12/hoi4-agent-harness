"""The chat overlay and key input off Windows (#471).

Faked: which window system a session has and what the chat does there, the macOS backend over
a fake window list, the key tables, the refusals. Real: the X11 backend and the XTest sender
against an X server this file starts itself (Xvfb), never the display of whoever runs the
tests. No game is involved; the game's own behaviour is live probe 4 (docs/platforms.md).
"""

from __future__ import annotations

import ctypes
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import warnings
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

#: A stand-in for a window manager, for the tests of the wait for one (#1327): it names itself
#: on the root window at once, reads nothing for argv[1] seconds (its start), and from then on
#: answers each request for a window's frame when argv[2] is "answers".
STANDIN = r"""
import ctypes, os, sys, time
from hoi4_harness.plat import x11

starting, answers = float(sys.argv[1]), sys.argv[2] == "answers"
backend = x11.X11(os.environ["DISPLAY"])
x, d, root = backend.x, backend.d, backend.root
x.XCreateSimpleWindow.restype = ctypes.c_ulong
x.XCreateSimpleWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                  ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong,
                                  ctypes.c_ulong]
x.XSelectInput.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_long]
x.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
                              ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
x.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(x11.Event)]


def put(window, name, kind, values):
    data = (ctypes.c_ulong * len(values))(*values)
    x.XChangeProperty(d, window, backend.atom(name), backend.atom(kind), 32, 0, data, len(values))
    x.XFlush(d)


own = x.XCreateSimpleWindow(d, root, -10, -10, 1, 1, 0, 0, 0)
x.XSelectInput(d, root, x11.SUBSTRUCTURE)       # what is sent to the root window comes here now
put(own, "_NET_SUPPORTING_WM_CHECK", "WINDOW", [own])
put(root, "_NET_SUPPORTING_WM_CHECK", "WINDOW", [own])
time.sleep(starting)                            # named, and still starting: nothing is read
event = x11.Event()
while True:
    x.XNextEvent(d, ctypes.byref(event))
    message = event.client
    if (answers and message.type == x11.CLIENT_MESSAGE
            and message.message_type == backend.atom("_NET_REQUEST_FRAME_EXTENTS")):
        put(message.window, "_NET_FRAME_EXTENTS", "CARDINAL", [0, 0, 0, 0])
"""


#: A stand-in for an X server, for the test of how the display pipe is read (#1380). It writes
#: its display number as Xvfb does, in two writes, with a pause between them where Xvfb has
#: none, and like Xvfb it ends with an error when the pipe has been closed by then.
SERVER_STANDIN = r"""
import os, sys, time

fd = int(sys.argv[sys.argv.index("-displayfd") + 1])
os.write(fd, sys.argv[1].encode())
time.sleep(float(sys.argv[2]))
try:
    os.write(fd, b"\n")
except OSError:
    sys.exit(f"Fatal server error: Cannot write display number to fd {fd}")
"""

#: The X servers this file started and has not stopped: display -> (process, what it wrote).
_SERVERS = {}


def _state(server, said):
    """In words: whether an X server this file started is still running or how it ended, and
    the end of what it wrote."""
    code = server.poll()
    how = ("is still running" if code is None else f"has ended (exit code {code})" if code >= 0
           else f"was ended by signal {-code}")
    size = os.fstat(said.fileno()).st_size
    wrote = os.pread(said.fileno(), 2000, max(0, size - 2000)).decode(errors="replace")
    return f"the X server {how} and wrote: {' '.join(wrote.split()) or 'nothing'}"


def _xvfb(command=("Xvfb",)):
    """Starts an X server on a display number it picks: (process, display), or (None, why)
    when it did not start. What it writes is kept, for the words of an error.

    Xvfb writes its display number in two writes, the number and then the end of the line,
    and a write to a pipe that nobody reads any more is a fatal error to it. So the pipe is
    read to the end of the line before it is closed (#1380). One read returned the number
    alone when the server was held up between its two writes: the pipe was closed, the server
    ended with "Cannot write display number", and the first connection to the display it had
    just named was refused. That was seen once on Linux CI, and in 280 of 300 starts on a
    machine kept busy."""
    said = tempfile.TemporaryFile()
    read, write = os.pipe()
    server = subprocess.Popen([*command, "-displayfd", str(write), "-screen", "0", "1280x800x24",
                               "-nolisten", "tcp", "-noreset"], pass_fds=[write], stderr=said)
    os.close(write)
    with os.fdopen(read, "rb", buffering=0) as pipe:
        line = pipe.readline()
    if not line.strip():
        try:
            server.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        why = _state(server, said)
        server.kill()
        server.wait(timeout=20)
        said.close()
        return None, why
    display = f":{line.decode().strip()}"
    _SERVERS[display] = (server, said)
    return server, display


def _stop(display):
    """Ends the X server this file started on ``display``."""
    server, said = _SERVERS.pop(display)
    server.kill()
    server.wait(timeout=20)
    said.close()


def _sockets(display):
    """In words: whether each of the two sockets of ``display`` takes a connection now. One
    that is closed before anything is sent over it is not a client to the server."""
    found = []
    for name, address in (("abstract socket", "\0/tmp/.X11-unix/X"), ("socket file", "/tmp/.X11-unix/X")):
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.settimeout(2.0)
            probe.connect(address + display.lstrip(":"))
            found.append(f"its {name} took a connection")
        except OSError as error:
            found.append(f"its {name} took none ({error.strerror or error})")
        finally:
            probe.close()
    return " and ".join(found)


def _connect(display, seconds=10.0):
    """A connection to the X server this file started on ``display``, waited for until the
    server takes one (#1380). A refusal is tried again while the server runs and ``seconds``
    are not over. After that it is an error in words: whether the server runs or how it
    ended, what it wrote, and whether its sockets took a connection. A connection that is
    taken after a refusal is a warning with the same words, so that a run shows it."""
    from hoi4_harness.plat import x11

    server, said = _SERVERS[display]
    began, refused, first = time.monotonic(), 0, ""
    while True:
        try:
            backend = x11.X11(display)
        except windowing.BackendError as error:
            if "could not be opened" not in str(error):
                raise
            refused += 1
            first = first or _sockets(display)
            if server.poll() is None and time.monotonic() - began < seconds:
                time.sleep(0.05)
                continue
            raise AssertionError(
                f"the X display {display} took no connection, {refused} refused in "
                f"{time.monotonic() - began:.1f} s: {_state(server, said)}; at the first refusal {first}, "
                f"at the last {_sockets(display)}") from error
        if refused:
            warnings.warn(f"the X display {display} refused {refused} connections in "
                          f"{time.monotonic() - began:.2f} s before it took one: {_state(server, said)}; "
                          f"at the first refusal {first}", stacklevel=2)
        return backend


def _running(display, manager, seconds):
    """Returns once the window manager started on ``display`` is running, and raises when it
    is not within ``seconds`` (#1327). Its process being started is not enough. The first
    start of openbox in a CI job has taken a second and a half, and a window manager that
    takes over the display after a test has begun starts with nothing focused: that took the
    keyboard from the window a panel script had just put in front, for good.

    Running is read from the server, in two steps. The window manager names itself on the
    root window (_NET_SUPPORTING_WM_CHECK). Then it answers a request, which only its event
    loop does, so its start is behind it: the request EWMH gives any program for a window it
    has not shown yet, the frame the window would get (_NET_REQUEST_FRAME_EXTENTS). The
    request changes nothing and is made once. openbox reads a request that reaches it while
    it is still starting and then acts on it only when the next message arrives (its start
    moves what it has read to a queue its event loop does not look at until then), so until
    the answer is there the wait goes on sending an empty message of a kind no window manager
    knows."""
    from hoi4_harness.plat import x11

    def tell(kind):
        event = x11.Event()
        message = event.client
        message.type, message.send_event, message.display = x11.CLIENT_MESSAGE, 1, d
        message.window, message.message_type, message.format = unshown, backend.atom(kind), 32
        x.XSendEvent(d, root, 0, x11.SUBSTRUCTURE, ctypes.byref(event))
        x.XFlush(d)

    backend = _connect(display)
    x, d, root = backend.x, backend.d, backend.root
    x.XCreateSimpleWindow.restype = ctypes.c_ulong
    x.XCreateSimpleWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int,
                                      ctypes.c_uint, ctypes.c_uint, ctypes.c_uint, ctypes.c_ulong,
                                      ctypes.c_ulong]
    x.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    unshown = x.XCreateSimpleWindow(d, root, 0, 0, 1, 1, 0, 0, 0)
    end, named, asked, turn = time.monotonic() + seconds, False, False, 0
    try:
        while manager.poll() is None:
            named = bool(backend.prop(root, "_NET_SUPPORTING_WM_CHECK"))
            if named and not asked:
                tell("_NET_REQUEST_FRAME_EXTENTS")
                asked = True
            elif asked and backend.prop(unshown, "_NET_FRAME_EXTENTS") is not None:
                return
            elif asked and turn % 5 == 0:
                tell("_HOI4_HARNESS_TEST_WAKE")
            if time.monotonic() >= end:
                break
            turn += 1
            time.sleep(0.02)
    finally:
        x.XDestroyWindow(d, unshown)
        backend.close()
    if manager.poll() is not None:
        raise AssertionError(f"the window manager ended (exit code {manager.returncode}) before it was "
                             f"running")
    if not named:
        raise AssertionError(f"no window manager named itself on the root window in {seconds:g} s")
    raise AssertionError(f"the window manager named itself on the root window but answered no request "
                         f"in {seconds:g} s")


def _window_manager(display, command=("openbox",), seconds=30.0):
    """Starts the window manager on ``display`` and returns it once it is running (#1327)."""
    env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "XDG_SESSION_TYPE")}
    manager = subprocess.Popen(list(command), env=dict(env, DISPLAY=display),
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        _running(display, manager, seconds)
    except BaseException:
        manager.kill()
        manager.wait(timeout=20)
        raise
    return manager


@pytest.fixture(scope="module", params=["no window manager", "openbox"])
def xserver(request):
    """An Xvfb of this file's own, once bare (the backend's fallbacks: the window tree, the
    input focus) and once with a window manager (its lists: _NET_CLIENT_LIST,
    _NET_ACTIVE_WINDOW). The display is handed over when the window manager is running, not a
    fixed time after it was started (#1327); one that does not come is an error, not a skip.
    Skipped where Xvfb is missing (Windows, macOS)."""
    if not sys.platform.startswith("linux") or not shutil.which("Xvfb"):
        pytest.skip("needs Linux with Xvfb installed")
    if request.param == "openbox" and not shutil.which("openbox"):
        pytest.skip("openbox is not installed")
    server, display = _xvfb()
    if server is None:
        pytest.skip(f"Xvfb did not start: {display}")     # here ``display`` is why
    manager = None
    try:
        if request.param == "openbox":
            manager = _window_manager(display)
        yield display
    finally:
        if manager is not None:
            manager.kill()
        _stop(display)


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


def other_program():
    return next((w for w in backend.clients() if backend.title(w) == "Some Other Program"), None)


assert wait(other_program), "the other program's window is not among the windows"
elsewhere = other_program()
if late:
    activate(elsewhere)                     # the other program is in front when the game comes
    assert wait(lambda: front() == elsewhere), "the other window did not come in front"
backend.activate(window)
assert wait(lambda: front() == window), "the game window did not come in front"
overlay = chat_overlay.Overlay(model, backend)


def ticks(n):
    for _ in range(n):
        overlay.tick()
        overlay.root.update()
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
            f"{overlay.visible}, placed {overlay.placed}, typing {overlay.keys.typing}")

""" + SETTLE + """
settle("the panel on the game window", 3, seen, bound=lambda: overlay.game == window,
       visible=lambda: overlay.visible, placed=lambda: overlay.placed,
       left_half=lambda: in_lower_left()[0], lower_half=lambda: in_lower_left()[1])
print("placed", *spot(), "in", backend.rect(window))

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


def _panel(xserver, tmp_path, late=0):
    """The panel script in a process of its own (a Tk that has lost its X server ends the
    process it is in), beside a game window and another program's. ``late``: through how many
    runs of ticks() the script holds the window manager's answer back from the overlay (#1327)."""
    game, _, _ = _client(xserver, tmp_path, "Hearts of Iron IV (OpenGL)", "1000x700+40+30")
    other, _, _ = _client(xserver, tmp_path, "Some Other Program", "200x100+1050+10")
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
    assert done.returncode == 0 and done.stdout.strip().endswith("OK"), done.stdout + done.stderr


def test_1327_real_x11_the_panel_script_passes_when_the_window_manager_answers_late(xserver, tmp_path):
    """The same script on the same X server, with the window manager's answer to each
    activate() held back from the overlay through a check's own ticks and one more. A check
    that judges the panel straight after a fixed number of ticks fails here; the four checks
    that follow a change of the window in front tick on to their state, and say that they
    had to."""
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


@pytest.fixture
def bare_display():
    """An Xvfb of the test's own with nothing on it, for the tests of the wait for the window
    manager."""
    if not sys.platform.startswith("linux") or not shutil.which("Xvfb"):
        pytest.skip("needs Linux with Xvfb installed")
    server, display = _xvfb()
    if server is None:
        pytest.skip(f"Xvfb did not start: {display}")     # here ``display`` is why
    yield display
    _stop(display)


def test_1327_real_x11_a_window_manager_that_starts_late_is_running_when_the_display_is_handed_over(
        bare_display, tmp_path):
    """What failed on CI: openbox took longer to start than the second the fixture gave it, the
    tests began with no window manager, and openbox took over in the middle of a panel script.
    Here openbox starts a second and a half late on purpose, through the call the fixture
    makes. When that call returns the window manager is there: it names itself, its start (which
    leaves the keyboard on its own window) is behind it, and a window shown from now on is
    one it manages and puts in front, with no call of the backend's own."""
    if not shutil.which("openbox"):
        pytest.skip("openbox is not installed")
    late, began = 1.5, time.monotonic()
    manager = _window_manager(bare_display, ("sh", "-c", f"sleep {late}; exec openbox"))
    waited = time.monotonic() - began
    backend, game = _connect(bare_display), None
    try:
        named = backend.prop(backend.root, "_NET_SUPPORTING_WM_CHECK")
        assert named and backend.title(named[0]) == "Openbox", named
        focus, revert = ctypes.c_ulong(0), ctypes.c_int(0)
        backend.x.XGetInputFocus(backend.d, ctypes.byref(focus), ctypes.byref(revert))
        assert focus.value == named[0], (focus.value, named)    # nothing focused: its start is over
        assert waited >= late, waited                           # and it did start late
        game, _, _ = _client(bare_display, tmp_path, "Hearts of Iron IV (OpenGL)", "640x480+100+60")
        found = _wait(backend.find_games)
        assert len(found) == 1, found
        assert _wait(lambda: backend.prop(backend.root, "_NET_ACTIVE_WINDOW") == [found[0][0]]), (
            backend.prop(backend.root, "_NET_ACTIVE_WINDOW"), found)
        assert backend.prop(backend.root, "_NET_CLIENT_LIST") == [found[0][0]]
    finally:
        backend.close()
        for child in (game, manager):
            if child is not None:
                child.kill()


def test_1327_real_x11_a_window_manager_that_has_named_itself_is_waited_for_until_it_answers(
        bare_display, tmp_path):
    """Its name on the root window is among the first things a window manager sets, and its
    start goes on after it: openbox then reads its configuration and its theme, leaves the
    keyboard on its own window and takes over the windows that are there. A display handed
    over at the name is handed over in the middle of that. A stand-in names itself at once and
    reads nothing for a second and a half: the hand-over comes when it answers."""
    script = tmp_path / "standin.py"
    script.write_text(STANDIN, encoding="utf-8")
    held, manager = _connect(bare_display), None
    try:
        began = time.monotonic()
        manager = _window_manager(bare_display, (sys.executable, str(script), "1.5", "answers"))
        waited = time.monotonic() - began
        assert held.prop(held.root, "_NET_SUPPORTING_WM_CHECK"), "the stand-in did not name itself"
        assert waited >= 1.5, waited
    finally:
        held.close()
        if manager is not None:
            manager.kill()


def test_1327_real_x11_a_window_manager_that_does_not_come_is_an_error_that_says_what_is_missing(
        bare_display, tmp_path):
    """No skip and no test run without the window manager it is named for: a window manager
    that does not name itself, one that ends, and one that names itself and answers nothing
    each fail the hand-over in words."""
    script = tmp_path / "standin.py"
    script.write_text(STANDIN, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if k not in ("WAYLAND_DISPLAY", "XDG_SESSION_TYPE")}
    held, silent = _connect(bare_display), None
    try:
        began = time.monotonic()
        with pytest.raises(AssertionError, match="no window manager named itself on the root .* in 0.5 s"):
            _window_manager(bare_display, ("sleep", "30"), seconds=0.5)
        assert 0.5 <= time.monotonic() - began < 10
        with pytest.raises(AssertionError, match=r"ended \(exit code 3\) before it was running"):
            _window_manager(bare_display, ("sh", "-c", "exit 3"))
        silent = subprocess.Popen([sys.executable, str(script), "0", "silent"],
                                  env=dict(env, DISPLAY=bare_display))
        assert _wait(lambda: held.prop(held.root, "_NET_SUPPORTING_WM_CHECK")), "the stand-in did not start"
        with pytest.raises(AssertionError, match="named itself on the root window but answered no request "
                                                 "in 1 s"):
            _running(bare_display, silent, 1.0)
    finally:
        held.close()
        if silent is not None:
            silent.kill()


def test_1380_the_display_pipe_is_read_to_the_end_of_its_line_before_it_is_closed(tmp_path):
    """What refused a first connection on CI. Xvfb writes its display number and the end of
    the line in two writes, and ends with a fatal error when the second finds the pipe closed.
    A stand-in writes the same way with half a second between the two: its second write goes
    through, so the pipe was still open then."""
    if not sys.platform.startswith("linux"):
        pytest.skip("the X server of this file is started on Linux only")
    script = tmp_path / "server.py"
    script.write_text(SERVER_STANDIN, encoding="utf-8")
    began = time.monotonic()
    server, display = _xvfb((sys.executable, str(script), "4712", "0.5"))
    assert server is not None, display
    try:
        assert server.wait(timeout=20) == 0, _state(*_SERVERS[display])
        assert display == ":4712" and time.monotonic() - began >= 0.5
    finally:
        _stop(display)


def test_1380_real_x11_an_x_server_that_does_not_start_says_why_in_its_own_words(bare_display):
    """A server that ends before it has named a display: how it ended and what it wrote are
    the reason the tests are skipped with, where "Xvfb did not start" was all there was. Xvfb
    itself refuses a second server on a display that has one."""
    before = dict(_SERVERS)
    server, why = _xvfb(("Xvfb", bare_display))
    assert server is None
    assert "the X server has ended (exit code 1) and wrote: " in why and "Fatal server error" in why, why
    assert _SERVERS == before                   # and nothing is left of it


def _free_display():
    """A display number with no X server and nothing left of one."""
    return next(f":{number}" for number in range(4712, 4812)
                if not os.path.exists(f"/tmp/.X{number}-lock")
                and not os.path.exists(f"/tmp/.X11-unix/X{number}"))


def test_1380_real_x11_a_first_connection_is_waited_for_until_the_server_takes_it():
    """A server that takes its first connection late: the connection is tried again until it
    is taken, and the refusals before it are a warning in words, not nothing."""
    if not sys.platform.startswith("linux") or not shutil.which("Xvfb"):
        pytest.skip("needs Linux with Xvfb installed")
    display, late, said = _free_display(), 0.7, tempfile.TemporaryFile()
    began = time.monotonic()
    server = subprocess.Popen(["sh", "-c", f"sleep {late}; exec Xvfb {display} -screen 0 1280x800x24 "
                                           f"-nolisten tcp"], stderr=said)
    _SERVERS[display] = (server, said)
    backend = None
    try:
        with pytest.warns(UserWarning, match=f"the X display {display} refused [0-9]+ connections") as told:
            backend = _connect(display)
        assert time.monotonic() - began >= late
        words = next(str(one.message) for one in told if "refused" in str(one.message))
        assert "the X server is still running and wrote: " in words, words
        assert "its abstract socket took none" in words and "its socket file took none" in words, words
        assert backend.find_games() == []       # and it is a connection the backend can use
    finally:
        if backend is not None:
            backend.close()
        server.terminate()                      # not killed: Xvfb then removes its lock and socket files
        server.wait(timeout=20)
        _stop(display)


def test_1380_real_x11_a_display_that_takes_no_connection_is_an_error_in_the_servers_own_words(
        bare_display):
    """A refused connection was "could not be opened" and nothing else. Now the error says how
    the server is and what it wrote: one that was ended, one that ended by itself with an
    error, and one that runs and takes nothing, which is waited for until the time is up."""
    server = _SERVERS[bare_display][0]
    server.kill()
    server.wait(timeout=20)
    began = time.monotonic()
    with pytest.raises(AssertionError, match=f"the X display {bare_display} took no connection, 1 refused in "
                                             "[0-9.]+ s: the X server was ended by signal 9 and wrote: "):
        _connect(bare_display)
    assert time.monotonic() - began < 5         # a server that has ended is not waited for
    with pytest.raises(AssertionError, match="took no connection, 1 refused in [0-9.]+ s: the X server was "
                                             "ended by signal 9"):
        _window_manager(bare_display, ("sleep", "30"))      # the hand-over says the same
    display, said = _free_display(), tempfile.TemporaryFile()
    ended = subprocess.Popen(["sh", "-c", "echo 'stand-in: a fatal error' >&2; exit 7"], stderr=said)
    _SERVERS[display] = (ended, said)
    try:
        ended.wait(timeout=20)
        with pytest.raises(AssertionError, match=(
                r"the X server has ended \(exit code 7\) and wrote: stand-in: a fatal error; at the first "
                r"refusal its abstract socket took none \(Connection refused\) and its socket file took "
                r"none")):
            _connect(display)
    finally:
        _stop(display)
    display, said = _free_display(), tempfile.TemporaryFile()
    _SERVERS[display] = (subprocess.Popen(["sh", "-c", "echo 'stand-in: takes nothing' >&2; exec sleep 30"],
                                          stderr=said), said)
    try:
        assert _wait(lambda: "takes nothing" in _state(*_SERVERS[display])), "the stand-in did not start"
        began = time.monotonic()
        with pytest.raises(AssertionError, match=(
                r"the X server is still running and wrote: stand-in: takes nothing; at the first refusal "
                r"its abstract socket took none \(Connection refused\) and its socket file took none")):
            _connect(display, seconds=0.5)
        assert 0.5 <= time.monotonic() - began < 10     # it was waited for, and no longer than asked
    finally:
        _stop(display)


def test_1376_real_x11_the_server_does_not_reset_when_its_last_client_has_gone(bare_display):
    """As between two tests with no window manager: the only client goes and the next connects.
    A server that resets refuses a connection made during the reset; one made after it finds
    the root window bare, which is how the reset is seen here."""
    from hoi4_harness.plat import x11

    first = _connect(bare_display)
    x = first.x
    x.XChangeProperty.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong, ctypes.c_ulong,
                                  ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    mark = (ctypes.c_ulong * 1)(1376)
    x.XChangeProperty(first.d, first.root, first.atom("_HOI4_TEST_1376"), first.atom("CARDINAL"), 32, 0,
                      mark, 1)
    x.XFlush(first.d)
    assert first.prop(first.root, "_HOI4_TEST_1376") == [1376]
    first.close()
    time.sleep(0.5)                          # the server has seen the client go
    second = x11.X11(bare_display)           # one try: a refusal is the failure
    try:
        assert second.prop(second.root, "_HOI4_TEST_1376") == [1376], "the server reset"
    finally:
        second.close()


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
