"""#1567, #1572, #1575 together: the session's locks, in the orders the code takes them, with
real processes and real threads.

Four cross-process locks meet in a session where nobody plays: a model slot (#1575, held for a
planning turn), the save turn (#1173, taken before a save pass, given back after the parses,
#1572), the save guard's lock (held from asking for a save to its writing) and the clock
folder's lock (a hold, and the pace control's tick, #1567). In-process, the heavy turn (#1553)
is taken inside the save turn. What each process does here is what a responder does, in that
nesting and no other:

- the save watch: save turn -> heavy turn -> (parse);
- a planning turn: model slot -> save guard lock (a read's save) -> command channel lock;
- the pace control and the clock: clock folder lock -> command channel lock;
- the steady save: save guard lock -> command channel lock.

Each lock's wait is bounded, so a lock order inversion would show as a wait that ran out. Here
every process runs every kind of job on its own threads at once, and none may time out."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

from hoi4_harness import multi_llm

#: run by the Windows CI job too (.github/scripts/windows_tests.py): the slot fault is Windows'
WINDOWS_CI = True
SRC = Path(multi_llm.__file__).resolve().parents[1]
PROCESSES, ROUNDS = 4, 40

WORKER = r"""
import sys, threading, time
from pathlib import Path
from hoi4_harness import cmdchannel, heavy, save_guard, save_turn
from hoi4_harness.clock import ClockRefused, _DirLock
from hoi4_harness.multi_llm import ModelSlots

folder, me, rounds = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
saves, clock_dir = folder / "save games", folder / "clock"
saves.mkdir(exist_ok=True)
clock_dir.mkdir(exist_ok=True)
slots = ModelSlots(folder / "model-slots", 2, wait_s=60.0)
turn = save_turn.Turn(folder / save_turn.FILE, me, wait_s=60.0)
failed = []


def channel():                                  # the command channel's own lock, one post
    with cmdchannel.FileLock(folder / "cmd.lock", wait_s=30.0):
        time.sleep(0.002)


def watch():
    for _ in range(rounds):
        taken = turn.take()
        if not taken.held:
            failed.append("save turn: " + str(taken))
        try:
            with heavy.turn(me + "'s save pass"):
                time.sleep(0.003)
        finally:
            turn.give(taken)


def planning():
    for _ in range(rounds):
        with slots.hold("plan") as slot:
            if slot is None:
                failed.append("model slot")
                continue
            lock = save_guard._take(saves, 60.0, time.monotonic, time.sleep)
            if lock is None:
                failed.append("save guard lock (planning)")
                continue
            try:
                channel()
            finally:
                save_guard._unlink(lock)


def pace():
    for _ in range(rounds):
        try:
            with _DirLock(clock_dir / "lock", wait_s=30.0):
                channel()
        except ClockRefused as exc:
            failed.append(str(exc))


def steady():
    for _ in range(rounds):
        lock = save_guard._take(saves, 60.0, time.monotonic, time.sleep)
        if lock is None:
            failed.append("save guard lock (steady)")
            continue
        try:
            channel()
        finally:
            save_guard._unlink(lock)


threads = [threading.Thread(target=f) for f in (watch, planning, pace, steady)]
[t.start() for t in threads]
[t.join() for t in threads]
(folder / (me + ".done")).write_text("\n".join(failed), encoding="utf-8")
"""


def test_1567_the_session_locks_in_their_orders_never_time_out_with_real_processes(tmp_path):
    env = {**{k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")},
           "PYTHONPATH": str(SRC)}
    kids = [subprocess.Popen([sys.executable, "-c", WORKER, str(tmp_path), f"S{i}", str(ROUNDS)],
                             env=env) for i in range(PROCESSES)]
    try:
        end = time.monotonic() + 240
        while time.monotonic() < end and any(k.poll() is None for k in kids):
            time.sleep(0.1)
        assert all(k.poll() == 0 for k in kids), [k.poll() for k in kids]
        done = sorted(tmp_path.glob("S*.done"))
        assert len(done) == PROCESSES
        failures = {p.name: p.read_text(encoding="utf-8") for p in done if p.read_text(encoding="utf-8")}
        assert not failures, failures
        assert multi_llm.ModelSlots(tmp_path / "model-slots", 2).busy() == 0
    finally:
        for k in kids:
            if k.poll() is None:
                k.kill()
            k.wait(30)
