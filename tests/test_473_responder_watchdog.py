"""#473 (rehearsal 8, 12-25): play-ai watches its responders. A responder that exits is named in the
console with its exit code and last lines and started again with the same command line and env,
after a backoff, at most MAX_RESTARTS times; then one status line goes to the panel's alert strip.
A stop marked deliberate (``<run>/<tag>/responder.stop``) is left alone. The responders here are
real child processes running a fake script, and a thread for the in-process design."""

from __future__ import annotations

import json
import subprocess
import sys
import time
from types import SimpleNamespace

from hoi4_harness import play_session
from hoi4_harness.chat import AlertFeed
from hoi4_harness.responder_watch import BACKOFF_S, MAX_RESTARTS, STOP_FILE, ResponderWatch, ThreadWorker

#: The fake responder: counts its runs in ``runs``, prints two lines, then does what ``mode`` says
#: ("crash": exit 3; "live": stay up).
FAKE = """
import pathlib, sys, time
here = pathlib.Path(sys.argv[1])
runs = here / "runs"
n = int(runs.read_text()) + 1 if runs.exists() else 1
runs.write_text(str(n))
print(f"fake responder run {n}", flush=True)
mode = (here / "mode").read_text().strip()
if mode == "crash":
    print("Traceback (most recent call last):\\nRuntimeError: boom", flush=True)
    sys.exit(3)
time.sleep(60)
"""


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def _session(tmp_path, mode="crash"):
    ctl = tmp_path / "ctl"
    ctl.mkdir()
    (ctl / "mode").write_text(mode)
    script = tmp_path / "fake_responder.py"
    script.write_text(FAKE, encoding="utf-8")
    said, spawned, clock, procs = [], [], Clock(), []

    def spawn(argv, **kw):
        spawned.append((list(argv), dict(kw["env"])))
        if "baked" not in argv:                      # the overlay
            return SimpleNamespace(poll=lambda: None, terminate=lambda: None)
        child = subprocess.Popen([sys.executable, str(script), str(ctl)], stdout=kw["stdout"],
                                 stderr=kw["stderr"], env=kw["env"])
        procs.append(child)
        return child

    session = play_session.Session("POL", ["GER"], game_dir=tmp_path, user_dir=tmp_path / "user",
                                   run_root=tmp_path / "runs", out=said.append, spawn=spawn,
                                   running=lambda: False, launch_game=False, clock=clock)
    session.job = SimpleNamespace(add=lambda child: True)
    return session, SimpleNamespace(said=said, spawned=spawned, clock=clock, procs=procs, ctl=ctl)


def _until_exited(proc, cap=20.0):
    deadline = time.monotonic() + cap
    while proc.poll() is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert proc.poll() is not None, "the fake responder did not exit"


def _responders(spawned):
    return [(argv, env) for argv, env in spawned if "baked" in argv]


def _cleanup(t):
    for proc in t.procs:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_473_an_exited_responder_is_reported_and_restarted_with_the_same_command(tmp_path):
    session, t = _session(tmp_path)
    try:
        session.start_helpers()
        _until_exited(t.procs[-1])
        (t.ctl / "mode").write_text("live")
        session.check_responders()
        text = "\n".join(t.said)
        assert "GER's chat responder exited (exit code 3)" in text, text
        assert "RuntimeError: boom" in text and "fake responder run 1" in text    # its last lines
        assert f"Restarting it in {BACKOFF_S[0]:.0f} s" in text
        assert len(_responders(t.spawned)) == 1                    # not before the backoff
        t.clock.now += BACKOFF_S[0] - 1
        session.check_responders()
        assert len(_responders(t.spawned)) == 1
        t.clock.now += 1
        session.check_responders()
        first, again = _responders(t.spawned)
        # same argv (plus the restart flag, #676), same env
        assert again[0] == first[0] + ["--restarted"] and again[1] == first[1]
        assert "GER's chat responder restarted (restart 1 of 3)" in t.said[-1]
        assert session.responders["GER"][0] is t.procs[-1] and t.procs[-1].poll() is None
        assert not (session.dir / "alerts.jsonl").exists()          # restarted: the panel is not told
    finally:
        _cleanup(t)


def test_473_after_the_cap_it_gives_up_with_one_status_line_in_the_panel(tmp_path):
    session, t = _session(tmp_path)
    try:
        session.start_helpers()
        for n in range(MAX_RESTARTS + 1):
            _until_exited(t.procs[-1])
            session.check_responders()
            if n < MAX_RESTARTS:
                t.clock.now += BACKOFF_S[n]
                session.check_responders()
        assert len(_responders(t.spawned)) == 1 + MAX_RESTARTS
        text = "\n".join(t.said)
        assert f"was restarted {MAX_RESTARTS} times; it is not restarted again" in text, text
        alerts = AlertFeed(session.dir / "alerts.jsonl").alerts()
        assert len(alerts) == 1 and alerts[0].kind == "responder" and alerts[0].tag == "GER"
        assert "could not be restarted" in alerts[0].text and alerts[0].audience == "person"
        chat = session.chat.read_text(encoding="utf-8") if session.chat.exists() else ""
        assert not [json.loads(line) for line in chat.splitlines() if line.strip()]   # no chat message
        t.clock.now += 10_000
        session.check_responders()                                  # and it stays given up
        assert len(_responders(t.spawned)) == 1 + MAX_RESTARTS and len(alerts) == 1
    finally:
        _cleanup(t)


def test_473_a_stop_marked_deliberate_is_not_restarted(tmp_path):
    session, t = _session(tmp_path, mode="live")
    try:
        stale = session.dir / "ger" / STOP_FILE
        stale.parent.mkdir(parents=True)
        stale.write_text("")                                         # last session's flag
        session.start_helpers()
        assert not stale.exists()                                    # cleared at start
        (session.dir / "ger" / STOP_FILE).write_text("scope probe\n")
        t.procs[-1].terminate()
        _until_exited(t.procs[-1])
        for _ in range(3):
            session.check_responders()
            t.clock.now += 1_000
        assert len(_responders(t.spawned)) == 1
        assert "marks the stop as deliberate, so it is not restarted" in "\n".join(t.said)
        assert not (session.dir / "alerts.jsonl").exists()
    finally:
        _cleanup(t)


def test_473_the_wait_loop_runs_the_watchdog(tmp_path):
    session, t = _session(tmp_path)
    try:
        session.start_helpers()
        _until_exited(t.procs[-1])
        ticks = iter([True, True, False])
        session.running = lambda: next(ticks)
        session.wait(poll=0, sleep=lambda s: None)
        assert any("GER's chat responder exited (exit code 3)" in line for line in t.said), t.said
    finally:
        _cleanup(t)


def _wait_thread(worker, cap=5.0):
    deadline = time.monotonic() + cap
    while worker.poll() is None and time.monotonic() < deadline:
        time.sleep(0.01)


def test_473_a_responder_on_a_thread_is_supervised_the_same_way(tmp_path):
    said, clock, runs = [], Clock(), []

    def responder():
        runs.append(1)
        if len(runs) == 1:
            raise RuntimeError("country names went wrong")
        return 0

    watch = ResponderWatch(said.append, clock, alerts=AlertFeed(tmp_path / "alerts.jsonl"))
    first = ThreadWorker(responder)
    holder = {"w": first}

    def start():
        holder["w"] = ThreadWorker(responder)
        return holder["w"]

    watch.add("GER", first, start, tmp_path / STOP_FILE, tail=lambda: holder["w"].tail())
    _wait_thread(first)
    watch.check()
    assert "GER's chat responder exited (exit code 1)" in said[0]
    assert "RuntimeError: country names went wrong" in said[0]
    clock.now += BACKOFF_S[0]
    watch.check()
    assert len(runs) == 2 and "restarted (restart 1 of 3)" in said[-1]
    _wait_thread(holder["w"])
    assert holder["w"].poll() == 0


def test_473_a_long_healthy_run_resets_the_restart_count(tmp_path):
    said, clock = [], Clock()
    state = {"code": 1}
    worker = SimpleNamespace(poll=lambda: state["code"])
    watch = ResponderWatch(said.append, clock, stable_s=100)
    item = watch.add("GER", worker, lambda: worker, tmp_path / STOP_FILE)
    watch.check()
    state["code"] = None
    clock.now += BACKOFF_S[0]
    watch.check()
    assert item.restarts == 1
    clock.now += 100
    watch.check()
    assert item.restarts == 0


def test_473_a_responder_that_dies_before_ready_is_said_to_be_restarted_once_the_game_runs(tmp_path):
    session, t = _session(tmp_path)
    try:
        session.launch_game = True
        session.start_helpers()
        _until_exited(t.procs[-1])
        assert session.wait_ready(cap=60, sleep=lambda s: None) == ["GER"]
        text = "\n".join(t.said)
        assert "play-ai starts it again once the game runs" in text and "you can play, but" not in text
    finally:
        _cleanup(t)
