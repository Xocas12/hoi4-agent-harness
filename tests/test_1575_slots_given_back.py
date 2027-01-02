"""#1575: a model slot, and every mark file like it, is given back while other processes read it.

In the war runs U1459T and U1573A the slot files of finished turns stayed (Windows does not delete
a file another process has open, and the delete was tried once): planning waited 8 to 47 minutes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from hoi4_harness import clock, lockfile, multi_llm, speed5
from test_481_clock_hold import FakeGame, hold

#: run by the Windows CI job too (.github/scripts/windows_tests.py): the slot fault is Windows'
WINDOWS_CI = True
SRC = Path(multi_llm.__file__).resolve().parents[1]
ROUNDS, PROCESSES = 250, 4
#: Many short turns, and waiting turns that look often: the reading that got in the way.
WORKER = """
import sys, threading, time
from pathlib import Path
from hoi4_harness.multi_llm import ModelSlots
folder, me, rounds = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
slots = ModelSlots(folder / "model-slots", 2, wait_s=60.0, sleep=lambda s: time.sleep(0.001))
def turns():
    for _ in range(rounds):
        with slots.hold("plan"):
            time.sleep(0.001)
threads = [threading.Thread(target=turns) for _ in range(3)]
[t.start() for t in threads]
[t.join() for t in threads]
(folder / f"{me}.done").write_text(str(sum(w >= 60 for _, w in slots.waits)))
sys.stdin.read()                      # alive until the test has looked: a dead owner frees its slot
"""


def test_1575_no_slot_stays_taken_by_a_finished_turn_with_real_processes(tmp_path):
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")},
           "PYTHONPATH": str(SRC)}
    kids = [subprocess.Popen([sys.executable, "-c", WORKER, str(tmp_path), str(i), str(ROUNDS)],
                             stdin=subprocess.PIPE, env=env) for i in range(PROCESSES)]
    slots = multi_llm.ModelSlots(tmp_path / "model-slots", 2)
    try:
        end, left = time.monotonic() + 45, 2
        while time.monotonic() < end and len(list(tmp_path.glob("*.done"))) < PROCESSES:
            assert all(k.poll() is None for k in kids)
            time.sleep(0.05)
        done = list(tmp_path.glob("*.done"))
        left = slots.busy()
        assert (len(done), left) == (PROCESSES, 0)         # a leaked slot stops every later turn
        assert all(p.read_text() == "0" for p in done)     # no turn gave up waiting
    finally:
        for k in kids:
            k.kill()
            k.wait(30)
            k.stdin.close()


def test_1575_a_killed_process_frees_its_slot_at_once(tmp_path):
    code = ("import sys, time\nfrom pathlib import Path\nfrom hoi4_harness.multi_llm import ModelSlots\n"
            "with ModelSlots(Path(sys.argv[1]), 1).hold('plan'):\n    print('in', flush=True)\n"
            "    time.sleep(60)\n")
    kid = subprocess.Popen([sys.executable, "-c", code, str(tmp_path)], stdout=subprocess.PIPE,
                           text=True, env={**os.environ, "PYTHONPATH": str(SRC)})
    slots = multi_llm.ModelSlots(tmp_path, 1, wait_s=5.0)
    try:
        assert kid.stdout.readline().strip() == "in" and slots.busy() == 1
    finally:
        kid.kill()
        kid.wait(30)
    with slots.hold("plan") as path:
        assert path is not None
    assert slots.waits[-1][1] < 3.0


def test_1575_never_more_turns_at_once_than_slots(tmp_path):
    slots = multi_llm.ModelSlots(tmp_path, 2, sleep=lambda s: time.sleep(0.001))
    now, most, lock = [0], [0], threading.Lock()

    def turns():
        for _ in range(40):
            with slots.hold("plan"):
                with lock:
                    now[0] += 1
                    most[0] = max(most[0], now[0])
                time.sleep(0.001)
                with lock:
                    now[0] -= 1

    threads = [threading.Thread(target=turns) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert most[0] == 2 and slots.busy() == 0


def test_1575_every_wait_is_in_the_timeline_and_the_report(tmp_path):
    rows, said = [], []
    slots = multi_llm.ModelSlots(tmp_path, 1, wait_s=0.0, log=said.append,
                                 mark=lambda kind, **f: rows.append({"ts": 1.0, "kind": kind, **f}))
    with slots.hold("plan"), slots.hold("decide"), slots.hold("chat"):
        pass
    assert [(r["kind"], r["role"], r["got"]) for r in rows] == [("slot_wait", "plan", True),
                                                               ("slot_wait", "decide", False)]
    assert said == ["model slots: all 1 busy for 0 s; the decide turn runs anyway"]
    rows += [{"ts": 2.0, "kind": "slot_wait", "role": "plan", "seconds": 90.0, "got": True}]
    m = speed5.measure(rows)
    assert m["slots"]["plan"] == {"n": 2, "s": 90.0, "max": 90.0, "without": 0}
    text = speed5.text({"GER": m})
    assert "waits for a model slot: 1.5 min in all" in text and "1 ran without one" in text


def test_1575_the_responder_marks_its_slot_waits():
    import inspect

    from hoi4_harness import cli

    assert "args._slots.mark = responder.mark" in inspect.getsource(cli._baked_chat)


# --- the other files that come and go ---------------------------------------------------------------

def _refuse(monkeypatch, times):
    real, left = Path.unlink, [times]

    def unlink(self, missing_ok=False):
        if left[0] > 0:
            left[0] -= 1
            raise PermissionError(13, "in use by another process")
        return real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)


def test_1575_a_file_another_process_reads_is_deleted_a_moment_later(tmp_path, monkeypatch):
    path = tmp_path / "x.lock"
    path.write_text("1")
    _refuse(monkeypatch, 3)
    assert lockfile.remove(path) and not path.exists() and lockfile.remove(path)
    path.write_text("1")
    _refuse(monkeypatch, 10 ** 6)
    assert lockfile.remove(path, 0.05) is False


@pytest.mark.parametrize("times", [3, 10 ** 6])
def test_1575_a_hold_that_ends_resumes_the_game_though_its_file_is_being_read(tmp_path, monkeypatch,
                                                                            times):
    game = FakeGame()
    h = hold(game, tmp_path)
    assert h.begin("a wake") and game.paused
    _refuse(monkeypatch, times)
    h.end()
    assert not game.paused and clock.live_holds(tmp_path / "clock") == []
    state = tmp_path / "clock" / "state.json"
    assert not state.exists() or json.loads(state.read_text()) == {}


def test_1575_the_event_files_lock_is_given_back_while_it_is_read(tmp_path, monkeypatch):
    from hoi4_harness import event_steer

    _refuse(monkeypatch, 3)
    with event_steer._locked(tmp_path):
        pass
    assert not (tmp_path / ".llmb_events.lock").exists()


def test_1575_the_windows_job_runs_the_slot_and_lock_tests():
    """The slot fault is Windows' only; the Windows CI job ran no slot test before."""
    import importlib.util

    root = SRC.parent
    spec = importlib.util.spec_from_file_location(
        "windows_tests", root / ".github" / "scripts" / "windows_tests.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    chosen = {p.name for p in mod.select(root / "tests")}
    assert {"test_1575_slots_given_back.py", "test_1567_locks_together.py"} <= chosen
