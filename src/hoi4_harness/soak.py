"""A whole game in as many legs as it takes, unattended and with no input (#654).

``hoi4-harness soak run --save NAME --ai TAG --me SEAT --end YYYY-MM-DD --dll PATH`` plays a game
from a save to an end date. A leg is one game process:

1. play-ai starts with ``--continue-save`` (the game loads the save from its command line), the
   harness's clock and the way of holding it that was asked for (the default is the speed-5 one:
   ``--clock-hold urgent --plan-gather 30``, docs/speed5.md);
2. once the game's pid is in the session's pids.json and the DLL gate has passed, the clock is
   resumed and the speed set through ``hoi4-harness clock`` (the command DLL). With a warm-up
   (``--warm-up``, #762) the game first runs at speed 1 until every LLM country's live channel
   is ready, or the bound has passed: the channel needs a running game to find its cells (two
   memory scans, 109 s in the first live soak), and at speed 5 that was 35 game days in which
   every order waited. The orders queued by then are not waited for: one goes out per game
   hour at any speed, so speed 1 would only make the same game hours take longer (the second
   live soak sat out its whole bound with 64 orders left);
3. the game date is read from the session's ``game_date.json``, which the responders write from
   the game's log. No save is forced to read it: a forced autosave is a 75 MB write, a hitch
   every poll;
4. the leg ends when the end date is reached (the clock is paused, one autosave taken, the game
   ended by its pid), when the game exits by itself, when its date has not moved for two stall
   periods (one resume is tried first; then it is ended by its pid), or when play-ai exits.

After a leg that did not reach the end date the newest autosave is copied under the next leg's
name and the next leg starts from it, in the same session folder, so the plans, goals and chat
carry on. Two legs in a row that gain no game day stop the run. ``soak.json`` records every leg;
``--resume`` goes on from it. After every leg ``report.md`` is written: the legs, the session's
``hoi4-harness speed5`` figures and the verdict against the target. Every poll also writes a row
to ``rate.jsonl``: the game date, the game process's CPU seconds and the machine's busy CPU
seconds, so the report can say whether the game had a core to itself (#762).

For v1's proof (two unattended full games) there are three more options:

* ``--no-person``: nobody holds a seat; ``--ai`` names every LLM country (play-ai --no-person).
  The save's own player country stays the player's, so a start save for this has a small seat.
* ``--playset``: the game loads the mods the rig's launcher enables (its dlc_load.json), not
  vanilla; ``plan`` lists them, and ``run`` refuses when the launcher enables none.
* ``--strict``: the run is graded against the v1 pass criteria (:func:`v1_verdict`), and any leg
  after the first is a failure of "no crash" even when the run goes on to the end date.

Every ``--watch`` seconds (60) a row goes to ``watch.jsonl``: the game's memory, the disk's free
space, each country's live channel (times ready, orders queued), the age of its last timeline
row and the size of its chat output, the DLL's acks since the leg began, and the chat's lines by
sender. The disk falling under ``--disk-floor`` GB (10) ends the run: the game is paused, saved
and ended by its pid.

What it never does: start while another hoi4.exe runs, or go on when one appears that it did not
start (the person may be playing: its own game is paused, saved and ended by its pid, and the run
stops); send a key or a click; end a process it did not start. The rig seams are bench_live's
(``Rig``: play-ai as a child, ``hoi4-harness clock``, the process list), so the loop is tested
without a game.

For a night alone (#1080): ``--detach`` starts the run as a process of its own and returns at
once, so closing the terminal does not end it (its output goes to ``soak.out`` in the run folder);
the PC is kept from going to sleep while a run goes on (closing a laptop's lid still does);
``report.md`` is rewritten after every watch row, so it can be read during the first leg; with no
``--end`` the end date is the ``END_DATE`` of the defines the run loads (the playset's mods, else
the game's); and a ``--no-person`` run says which country is the save's player seat, which the
game's own AI does not run.

When the LLM goes offline (#1271: a usage limit, a failed login, an outage; llm_status.py) the
leg ends cleanly: the game is paused, saved under the next leg's name and ended, and soak.json
says who, why and when the LLM should be back. ``--resume`` before that time does not start;
after it the next leg starts from that save. The grader counts every outage it finds in the
countries' timelines as "LLM online" lost, with its game dates and wall times, and ``soak grade``
grades a run folder again from its files.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import bench_live as BL
from . import effects, llm_status, soak_saves, speed5
from .play_session import matchup_name
from .shared_read import copy_shared
from .soak_channel import FIRST_S, LIMIT_S, ChannelHealth, describe, stretch_lines

STATE_FILE, REPORT_FILE, RATE_FILE, WATCH_FILE = "soak.json", "report.md", "rate.jsonl", "watch.jsonl"
DONE, STOPPED, FAILED = "done", "stopped", "failed"
#: play-ai's lines when a responder ends (responder_watch): the LLM country is offline then
OFFLINE_LINES = ("chat responder exited", "chat responder stopped")


@dataclass
class Plan:
    save: str                       # the start save's name in the rig's save folder
    ais: list[str]
    seat: str | None                # None: nobody holds a seat (play-ai --no-person)
    end_date: str                   # YYYY-MM-DD
    speed: int = 5
    clock_hold: str = "urgent"
    plan_gather_s: float = 30.0
    name: str = "soak"
    extra: list[str] = field(default_factory=list)      # more play-ai arguments
    vanilla: bool = True            # False: the mods the rig's launcher enables (--playset)
    strict: bool = False            # graded against the v1 pass criteria; any restart fails
    snapshot_days: int = soak_saves.EVERY_DAYS  # game days between kept saves (0: none)


@dataclass
class Timing:
    gate_s: float = 90.0            # after the game's pid appears: the DLL's 60 s gate and the load
    load_wait_s: float = 600.0      # a save still loading refuses the clock: asked again this long
    retry_s: float = 15.0
    pid_wait_s: float = 900.0       # play-ai's setup (the first plan) and the game's start
    poll_s: float = 20.0
    stall_s: float = 600.0          # no date change this long: one resume; twice: the leg ends
    save_wait_s: float = 60.0
    exit_wait_s: float = 240.0      # play-ai's tidy-up after the game ends
    max_legs: int = 20
    no_gain_legs: int = 2
    warm_s: float = 0.0             # speed 1 until the live channels are ready, at most this long
    warm_poll_s: float = 5.0
    watch_s: float = 60.0           # between two watch.jsonl rows
    disk_floor_gb: float = 10.0     # free space under this ends the run
    channel_s: float = LIMIT_S      # offline this long, the clock running: "LLM online" is lost
    first_attach_s: float = FIRST_S  # the same, before a leg's first attach
    offline_s: float = 1800.0       # a country with no timeline row this long, the date moving: offline


def play_ai_argv(plan: Plan, save_name: str, rig: BL.RigPaths, runs: Path, *, first: bool) -> list[str]:
    seat = ["--me", plan.seat] if plan.seat else ["--no-person"]
    argv = [sys.executable, "-m", "hoi4_harness.cli", "play-ai", *seat,
            "--ai", ",".join(plan.ais), "--clock", "harness", "--clock-hold", plan.clock_hold,
            "--command-dll", str(Path(rig.dll).resolve()), "--continue-save", save_name,
            "--user-dir", str(Path(rig.user_dir).resolve()), "--hook-docs"]
    if getattr(plan, "vanilla", True):
        argv += ["--vanilla"]
    argv += ["--runs", str(Path(runs).resolve()), "--talk", "quiet", "--no-debrief"]
    if not getattr(plan, "strict", False):
        # named, not play-ai's default (commander,micro=ai): a soak runs as it always did; v1's
        # proof (--strict) is of the defaults. The speed is --speed's: ``-- --pace auto`` after the
        # soak's own arguments has the game slow down for its countries (#1567)
        argv += ["--control", BL.PINNED_CONTROL, "--pace", "off"]
    if plan.plan_gather_s > 0:
        argv += ["--plan-gather", f"{plan.plan_gather_s:g}"]
    if rig.game_dir:
        argv += ["--game-dir", str(Path(rig.game_dir).resolve())]
    if first:
        argv += ["--new"]           # a first leg plans afresh; later legs keep the session's plans
    if "--rig-debug-mode" in plan.extra:
        raise ValueError("--rig-debug-mode is refused in a soak run")
    return argv + list(plan.extra)


def read_date(session: Path, since: float | None = None) -> str | None:
    """The game date the responders last wrote (``<session>/game_date.json``), ISO; None if none.

    ``since`` (wall time): a row stamped earlier is not this game's. play-ai writes the file once
    from the log the last game left, before its own game has opened it (#729: a leg from a 1939
    save read 1942-08-03, the date of the game before)."""
    try:
        row = json.loads((Path(session) / "game_date.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if since is not None and isinstance(row, dict) and isinstance(row.get("ts"), (int, float)) \
            and row["ts"] < since:
        return None
    date = str(row.get("date") or "") if isinstance(row, dict) else ""
    return date if speed5.game_hours(date) is not None else None


def channel_state(session: Path, tag: str) -> tuple[int, int]:
    """``(times the live channel became ready, orders waiting in its queue)`` for one country, from
    its folder in the session (memchannel.jsonl ``ready`` rows, live_queue.jsonl)."""
    folder = Path(session) / tag.lower()
    ready = sum(1 for row in speed5.read_jsonl(folder / "memchannel.jsonl") if row.get("kind") == "ready")
    return ready, len(speed5.read_jsonl(folder / "live_queue.jsonl"))


def cpu_times(pid: int) -> tuple[float | None, float | None, int]:
    """``(the process's CPU seconds so far, the machine's busy CPU seconds so far, cores)``; None
    where it cannot be read (not Windows, the process gone). Read only: no handle with more than
    the right to query."""
    import os

    cores = os.cpu_count() or 1
    if sys.platform != "win32":
        return None, None, cores
    import ctypes
    from ctypes import wintypes

    def seconds(*filetimes) -> float:
        return sum((ft.dwHighDateTime << 32 | ft.dwLowDateTime) for ft in filetimes) / 1e7

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    ft = [wintypes.FILETIME() for _ in range(7)]
    game = busy = None
    handle = k32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
    if handle:
        try:
            if k32.GetProcessTimes(wintypes.HANDLE(handle), *(ctypes.byref(f) for f in ft[:4])):
                game = seconds(ft[2], ft[3])                   # kernel + user
        finally:
            k32.CloseHandle(wintypes.HANDLE(handle))
    if k32.GetSystemTimes(*(ctypes.byref(f) for f in ft[4:])):
        busy = seconds(ft[5], ft[6]) - seconds(ft[4])          # kernel (idle included) + user - idle
    return game, busy, cores


def rate_summary(rows: list[dict]) -> dict:
    """What the rate samples of a run say: game days a wall second, the game's share of one core
    and the other processes' cores, over the samples where the date moved (the clock was free)."""
    spans = []
    for a, b in zip(rows, rows[1:], strict=False):
        if a.get("leg") != b.get("leg") or a.get("warm") or b.get("warm"):
            continue
        wall = b["ts"] - a["ts"]
        days = _days(a.get("date"), b.get("date"))
        if wall <= 0 or days <= 0:
            continue
        span = {"wall": wall, "days": days}
        if all(isinstance(r.get(k), (int, float)) for r in (a, b) for k in ("game_cpu_s", "busy_cpu_s")):
            span["game"] = (b["game_cpu_s"] - a["game_cpu_s"]) / wall
            span["others"] = (b["busy_cpu_s"] - a["busy_cpu_s"]) / wall - span["game"]
        spans.append(span)
    if not spans:
        return {}
    wall = sum(s["wall"] for s in spans)
    out = {"samples": len(spans), "wall_s": round(wall, 1),
           "days_per_s": round(sum(s["days"] for s in spans) / wall, 3)}
    timed = [s for s in spans if "game" in s]
    if timed:
        w = sum(s["wall"] for s in timed)
        out["game_cores"] = round(sum(s["game"] * s["wall"] for s in timed) / w, 2)
        out["other_cores"] = round(sum(s["others"] * s["wall"] for s in timed) / w, 2)
        out["cores"] = next((int(r["cores"]) for r in rows if r.get("cores")), None)
        # the same, for the busiest and the quietest third of the samples by the others' load
        timed.sort(key=lambda s: s["others"])
        third = max(1, len(timed) // 3)
        for name, part in (("quiet", timed[:third]), ("busy", timed[-third:])):
            pw = sum(s["wall"] for s in part)
            out[name] = {"other_cores": round(sum(s["others"] * s["wall"] for s in part) / pw, 2),
                         "days_per_s": round(sum(s["days"] for s in part) / pw, 3)}
    return out


def _days(a: str | None, b: str | None) -> int:
    ha, hb = speed5.game_hours(a), speed5.game_hours(b)
    return (hb - ha) // 24 if ha is not None and hb is not None else 0


def _save_iso(path: Path) -> str | None:
    """A text save's date, ISO (its header's ``date=``); None when it cannot be read."""
    return BL._date_of(path)


def past_end(save: Path, end_date: str) -> str | None:
    """Why a leg from ``save`` would play nothing: its date is on or after the end date (#902)."""
    started = _save_iso(save)
    if started and started >= end_date:
        return (f"the save {save.name} is at {started}, on or after the end date {end_date}: "
                "nothing to play, the game was not started")
    return None


def defines_end_date(game_dir: Path | None, mod_dirs=()) -> tuple[str, Path] | None:
    """The ``END_DATE`` the game would load, ISO, and the file it is in: the last of the enabled
    mods that sets it, else the game's own defines. None when neither does."""
    for folder in [*reversed(list(mod_dirs)), *([Path(game_dir)] if game_dir else [])]:
        found = None
        for lua in sorted((Path(folder) / "common" / "defines").glob("*.lua")):
            text = re.sub(r"--[^\n]*", "", lua.read_text(encoding="utf-8", errors="replace"))
            for y, m, d in re.findall(r'\bEND_DATE\s*=\s*"(\d+)\.(\d+)\.(\d+)', text):
                found = f"{int(y):04d}-{int(m):02d}-{int(d):02d}", lua
        if found:
            return found
    return None


def save_seat(save: Path) -> str | None:
    """The country a text save's player holds (its header's ``player="TAG"``). Nothing else of
    the header is read."""
    from .shared_read import read_shared

    try:
        head = read_shared(Path(save), 4096)     # a save: never in the game's way (#1554)
    except OSError:
        return None
    found = re.search(rb'^player="([A-Z0-9]{3})"', head, re.M)
    return found.group(1).decode() if found else None


def seat_warning(plan: Plan, save: Path) -> str | None:
    """What a ``--no-person`` run must say about the save's own player country."""
    tag = None if plan.seat else save_seat(save)
    if tag is None:
        return None
    if tag in plan.ais:
        return (f"{tag} is the save's player country: the game's own AI does not run it, so it "
                "does only what the LLM's own orders do (not proven over a whole game)")
    return (f"{tag} is the save's player country and is not in --ai: nobody plays it and the "
            f"game's own AI does not run it, so {tag} STANDS IDLE for the whole game")


def keep_awake(on: bool) -> None:
    """Ask Windows not to sleep while a run goes on (nothing to undo if the process dies)."""
    if sys.platform != "win32":
        return
    import ctypes

    # ES_CONTINUOUS, with ES_SYSTEM_REQUIRED while on; the display may still turn off
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)


def detach(argv: list[str], out: Path) -> tuple[subprocess.Popen, bool]:
    """``soak`` with ``argv`` as a process of its own: no terminal, no window anyone sees, its
    output in ``<out>/soak.out``. Returns it and whether it left the caller's job (a job that
    forbids leaving may end the run when the caller ends)."""
    out.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
    env["HOI4_SOAK_LEG"] = "1"        # play_session.SOAK_LEG_ENV: a soak leg never takes -debug_mode
    env["PYTHONUTF8"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(
        x for x in (str(Path(__file__).resolve().parents[1]), env.get("PYTHONPATH")) if x)
    cmd = [sys.executable, "-u", "-m", "hoi4_harness.soak", *argv]
    with open(out / "soak.out", "a", encoding="utf-8") as log:
        keep = dict(stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, env=env)
        if sys.platform != "win32":
            return subprocess.Popen(cmd, start_new_session=True, **keep), True
        flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        try:
            return subprocess.Popen(cmd, creationflags=flags | 0x01000000, **keep), True  # breakaway
        except OSError:
            return subprocess.Popen(cmd, creationflags=flags, **keep), False


def memory_mb(pid: int) -> dict:
    """The process's private bytes and working set in MB (``{}`` where it cannot be read). Read
    only: a handle with the right to query and nothing more."""
    if sys.platform != "win32":
        return {}
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t), ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t), ("PrivateUsage", ctypes.c_size_t)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = k32.OpenProcess(0x1000, False, int(pid))          # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return {}
    try:
        c = Counters()
        c.cb = ctypes.sizeof(c)
        if not k32.K32GetProcessMemoryInfo(wintypes.HANDLE(handle), ctypes.byref(c), c.cb):
            return {}
        return {"private_mb": round(c.PrivateUsage / 2**20), "ws_mb": round(c.WorkingSetSize / 2**20)}
    finally:
        k32.CloseHandle(wintypes.HANDLE(handle))


class AckCount:
    """The DLL's ack lines (``llmb_cmd.log`` beside the DLL) since a leg began: commands posted,
    refused by the game's own check, skipped (the clock in the other state) and refused by the
    DLL. Clock state reads are left out: they post nothing."""

    def __init__(self, log: Path):
        self.log = Path(log)
        self.pos = self.log.stat().st_size if self.log.exists() else 0
        self.counts = {"posted": 0, "guard": 0, "skipped": 0, "refused": 0}

    def read(self) -> dict:
        try:
            with open(self.log, "rb") as fh:
                fh.seek(self.pos)
                chunk = fh.read()
        except OSError:
            return dict(self.counts)
        end = chunk.rfind(b"\n") + 1
        self.pos += end
        for line in chunk[:end].decode("utf-8", "replace").splitlines():
            if "|dll|refused|" in line:
                self.counts["refused"] += 1
            elif "|dll|ack|" in line and "|state=1|" not in line:
                key = ("posted" if "|posted=1|" in line else "guard" if "|guard=1|" in line
                       else "skipped" if "|skip=1|" in line else "refused")
                self.counts[key] += 1
        return dict(self.counts)


def _last_ts(path: Path) -> float | None:
    """The ``ts`` of a JSON lines file's last row (read from its end)."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, 2)
            size = fh.tell()
            fh.seek(max(0, size - 65536))
            lines = fh.read().splitlines()
    except OSError:
        return None
    for raw in reversed(lines):
        try:
            ts = json.loads(raw).get("ts")
        except (ValueError, AttributeError):
            continue
        if isinstance(ts, (int, float)):
            return float(ts)
    return None


def chat_counts(session: Path) -> dict[str, int]:
    """The session chat's lines by sender (``person`` is someone stepping in)."""
    counts: dict[str, int] = {}
    for row in speed5.read_jsonl(Path(session) / "chat.jsonl"):
        who = str(row.get("from") or "?")
        counts[who] = counts.get(who, 0) + 1
    return counts


def offline_lines(run_dir: Path) -> list[str]:
    """play-ai's lines, over every leg, saying a responder ended."""
    found = []
    for out in sorted(Path(run_dir).glob("play-ai-leg*.out")):
        try:
            text = out.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        found += [f"{out.name}: {ln.strip()}" for ln in text.splitlines()
                  if any(key in ln for key in OFFLINE_LINES)]
    return found


def _clock(ts) -> str:
    return time.strftime("%m-%d %H:%M", time.localtime(float(ts)))


#: A responder's line for a turn that failed (responder.py): what follows is the model's error.
_FAILED_TURN = re.compile(r"responder [A-Z0-9]{3}: (?:plan job|speak turn|chat turn failed|"
                          r"urgent turn|quick turn): ")


def _why_from_chat(folder: Path) -> tuple[str, str]:
    """The first line of a country's chat.out that says why the LLM went offline: (kind, line)."""
    try:
        with (folder / "chat.out").open(encoding="utf-8", errors="replace") as handle:
            for ln in handle:
                turn = _FAILED_TURN.search(ln)
                kind = llm_status.classify(ln[turn.end():]) if turn else None
                if kind:
                    return kind, ln[turn.end():].strip()[:200]
    except OSError:
        pass
    return "", ""


def _outages_of(folder: Path, min_s: float) -> list[dict]:
    """One country's outages (see llm_outages)."""
    tag = folder.name.upper()
    out: list[dict] = []
    run: dict | None = None

    def close(end: dict | None, ongoing: bool) -> None:
        nonlocal run
        if run is None:
            return
        first, last = run["first"], run["last"]
        if run.get("kind") or (run["fails"] >= llm_status.OUTAGE_FAILS
                               and last["ts"] - first["ts"] >= min_s):
            kind, why = run.get("kind") or "", run.get("why") or ""
            if not why:
                found, why = _why_from_chat(folder)
                kind = kind or found
            out.append({"tag": tag, "kind": kind or llm_status.OUTAGE, "why": why,
                        "from_date": first.get("date"), "to_date": last.get("date"),
                        "from_ts": first["ts"], "to_ts": last["ts"],
                        "back_date": (end or {}).get("date"), "failed_turns": run["fails"],
                        "ongoing": ongoing})
        run = None

    for row in speed5.read_jsonl(folder / "timeline.jsonl"):
        kind = row.get("kind")
        if not isinstance(row.get("ts"), (int, float)):
            continue
        if kind == "llm_offline":
            if run is None:
                run = {"first": row, "last": row, "fails": 0}
            run["kind"] = str(row.get("outage") or llm_status.OUTAGE)
            run["why"] = str(row.get("why") or "")
        elif kind == "llm_online":
            close(row, False)
        elif kind == "decided":
            if row.get("error"):
                if run is None:
                    run = {"first": row, "last": row, "fails": 0}
                run["fails"] += 1
                run["last"] = row
            elif not row.get("timed_out"):
                close(row, False)
    close(None, True)
    return out


def llm_outages(session_root: Path, min_s: float = llm_status.OUTAGE_S) -> list[dict]:
    """Every stretch in which an LLM country was offline (#1271), from each country's timeline
    under ``session_root`` (``<matchup>/<tag>/timeline.jsonl``): its own ``llm_offline`` and
    ``llm_online`` marks, or, in a run older than them, a row of failed planning turns
    (``decided`` with error) of at least llm_status.OUTAGE_FAILS turns over ``min_s`` with no
    answered one between. V1-B: the weekly limit, from 1943-12, 1.5 game years with every turn
    failing. A stretch still open at the end of the file is ``ongoing``."""
    out = []
    for timeline in sorted(Path(session_root).glob("*/*/timeline.jsonl")):
        out += _outages_of(timeline.parent, min_s)
    return sorted(out, key=lambda o: o["from_ts"])


def outage_text(o: dict) -> str:
    """One outage in the report's words."""
    minutes = (o["to_ts"] - o["from_ts"]) / 60
    until = "still offline at the end" if o["ongoing"] else f"back at {o.get('back_date')}"
    why = f": {o['why']}" if o.get("why") else ""
    return (f"{o['tag']} LLM offline ({o['kind']}) from game {o['from_date']} to {o['to_date']}, "
            f"wall {_clock(o['from_ts'])} to {_clock(o['to_ts'])} ({minutes:.0f} min, "
            f"{o['failed_turns']} failed turns, {until}){why}")


#: v1's pass criteria for an unattended full game (RIG_QUEUE.md, V1-A and V1-B); every one must hold
V1_CRITERIA = {
    "no crash": "one leg, ended by the end date: any restart from an autosave fails this",
    "end date": "the game date reached the end date",
    "LLM online": "no country's live channel offline channel_s with the clock running (or "
                  "unacknowledged orders that long), no responder ended, no country went "
                  "offline_s without a timeline row while the date moved, and no country's "
                  "model offline (a usage limit, a failed login, failed turns for minutes)",
    "nobody stepped in": "no chat line from a person, and no other game started",
    "disk": "free space never under the floor",
}


def v1_verdict(state: dict, rows: list[dict], run_dir: Path, timing: Timing) -> dict:
    """Each of V1_CRITERIA, held or not, with the evidence; ``pass`` when all hold."""
    legs = state.get("legs") or []
    checks: dict[str, dict] = {}

    def put(name: str, ok: bool, detail: str) -> None:
        checks[name] = {"ok": bool(ok), "detail": detail}

    whys = [str(leg.get("why") or "") for leg in legs]
    put("no crash", len(legs) == 1 and whys == ["end date"],
        f"{len(legs)} leg(s): " + "; ".join(f"leg {i + 1} {w}" for i, w in enumerate(whys)))
    put("end date", "end date" in whys,
        f"reached {max([str(leg.get('end_date') or '') for leg in legs] + [''])}, "
        f"end {state.get('plan', {}).get('end_date')}")
    ended = offline_lines(run_dir)
    gaps = []
    for a, b in zip(rows, rows[1:], strict=False):
        if a.get("leg") != b.get("leg") or not b.get("date") or b.get("date") == a.get("date"):
            continue
        for tag, c in (b.get("countries") or {}).items():
            age = c.get("timeline_age_s")
            if isinstance(age, (int, float)) and age > timing.offline_s:
                gaps.append(f"{tag} {age / 60:.0f} min at {b['date']}")
    moved = [r for r in rows if r.get("date") and r.get("countries")]
    if moved and moved[0]["date"] != moved[-1]["date"] \
            and moved[-1].get("ts", 0) - moved[0].get("ts", 0) > timing.offline_s:
        for tag in moved[-1]["countries"]:
            if all((r["countries"].get(tag) or {}).get("timeline_age_s") is None for r in moved):
                gaps.append(f"{tag} never wrote a timeline row")
    drops = state.get("channel") or []
    down = [describe(r)[:300] for r in drops if r["failed"]]
    outages = [outage_text(o)[:400] for o in llm_outages(Path(run_dir) / "session")]
    put("LLM online", not down and not ended and not gaps and not outages,
        "; ".join(outages[:4] + down[:4] + ended[:5] + gaps[:5])
        or f"no channel lost for long ({len(drops)} short drop(s)); no responder ended; "
           "no country went silent")
    person = max([int((r.get("chat") or {}).get("person", 0)) for r in rows] + [0])
    stranger = [w for w in whys if w.startswith("another game started")]
    put("nobody stepped in", person == 0 and not stranger,
        f"{person} chat line(s) from a person" + (f"; {stranger[0]}" if stranger else ""))
    free = [r["disk_free_gb"] for r in rows if isinstance(r.get("disk_free_gb"), (int, float))]
    put("disk", all(f >= timing.disk_floor_gb for f in free),
        f"lowest {min(free):.1f} GB free" if free else "not measured")
    return {"pass": all(c["ok"] for c in checks.values()), "checks": checks}


def regrade(run_dir: Path, timing: Timing | None = None) -> dict | None:
    """The v1 verdict of a run folder from its files alone (``soak grade``): a run graded with
    an older harness is graded again by today's criteria. None without a soak.json."""
    try:
        state = json.loads((Path(run_dir) / STATE_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return v1_verdict(state, speed5.read_jsonl(Path(run_dir) / WATCH_FILE), Path(run_dir),
                      timing or Timing())


def watch_summary(rows: list[dict]) -> list[str]:
    """What the watch rows say, for the report: memory over the game, acks, chat."""
    out = []
    mem = [(r.get("date"), r["game"]["private_mb"]) for r in rows
           if isinstance((r.get("game") or {}).get("private_mb"), (int, float)) and r.get("date")]
    if mem:
        first, last = mem[0], mem[-1]
        peak = max(m for _d, m in mem)
        years = _days(first[0], last[0]) / 365.0
        growth = f", {(last[1] - first[1]) / years:+.0f} MB a game year" if years >= 0.25 else ""
        out.append(f"Game memory (private): {first[1]} MB at {first[0]}, {last[1]} MB at {last[0]}, "
                   f"peak {peak} MB{growth}.")
    acks: dict[str, int] = {}
    for i, r in enumerate(rows):        # each leg's last row holds that leg's totals
        nxt = rows[i + 1] if i + 1 < len(rows) else None
        if nxt is None or nxt.get("leg") != r.get("leg"):
            for k, v in (r.get("acks") or {}).items():
                acks[k] = acks.get(k, 0) + int(v)
    if acks:
        out.append("DLL acks: " + ", ".join(f"{k} {v}" for k, v in acks.items()) + ".")
    if rows and rows[-1].get("chat"):
        senders = sorted(rows[-1]["chat"].items())
        out.append("Chat lines by sender: " + ", ".join(f"{k} {v}" for k, v in senders) + ".")
    free = [r["disk_free_gb"] for r in rows if isinstance(r.get("disk_free_gb"), (int, float))]
    if free:
        out.append(f"Disk free: lowest {min(free):.1f} GB.")
    return out


class Soak:
    def __init__(self, plan: Plan, rig: BL.RigPaths, run_dir: Path, driver: BL.Rig | None = None,
                 timing: Timing | None = None, log: Callable[[str], None] = print):
        self.plan, self.rig, self.run_dir = plan, rig, Path(run_dir).resolve()
        self.driver, self.timing, self.log = driver or BL.RealRig(), timing or Timing(), log
        self.runs = self.run_dir / "session"
        self.session = self.runs / matchup_name(plan.seat, plan.ais)
        self.state: dict = {"plan": asdict(plan), "legs": [], "status": "", "why": ""}
        self.now_at: dict | None = None             # the running leg, for the partial report
        self.snapshots = soak_saves.Snapshots(rig.save_dir / BL.AUTOSAVE, self.run_dir,
                                              plan.snapshot_days)
        self.channels: ChannelHealth | None = None

    # --- the record ---------------------------------------------------------------------------

    def load(self) -> bool:
        try:
            state = json.loads((self.run_dir / STATE_FILE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False
        if not isinstance(state, dict) or not isinstance(state.get("legs"), list):
            return False
        self.state = {**self.state, **state, "plan": asdict(self.plan)}
        return True

    def _write(self) -> None:
        self.run_dir.mkdir(parents=True, exist_ok=True)
        tmp = self.run_dir / (STATE_FILE + ".tmp")
        if self.plan.snapshot_days:
            self.state["snapshots"] = self.snapshots.state()
        tmp.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        tmp.replace(self.run_dir / STATE_FILE)
        self._write_report()

    def _write_report(self) -> None:
        try:
            (self.run_dir / REPORT_FILE).write_text(self.report(), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 - the report is a note; the run goes on
            self.log(f"soak: report not written ({type(exc).__name__}: {exc})")

    def _stop(self, status: str, why: str) -> dict:
        self.now_at = None
        self.state["status"], self.state["why"] = status, why
        verdict = v1_verdict(self.state, speed5.read_jsonl(self.run_dir / WATCH_FILE), self.run_dir,
                             self.timing)
        self.state["verdict"] = verdict
        if self.plan.strict and not verdict["pass"]:
            failed = [name for name, c in verdict["checks"].items() if not c["ok"]]
            self.state["status"] = status = FAILED
            self.state["why"] = why = f"{why}; v1 criteria not met: {', '.join(failed)}"
        self._write()
        self.log(f"soak {self.plan.name}: {status}: {why}")
        return self.state

    # --- the legs -----------------------------------------------------------------------------

    def _next_save(self, n: int) -> str | None:
        """The save leg ``n`` starts from: the plan's for leg 1, else the newest autosave copied
        under the leg's name (the game overwrites ``autosave.hoi4`` itself)."""
        if n == 1:
            return self.plan.save
        # a leg the LLM going offline ended was saved under the next leg's name (#1271)
        last = self.state["legs"][-1] if self.state["legs"] else {}
        kept = (last.get("offline") or {}).get("save")
        if kept and (self.rig.save_dir / kept).is_file():
            return kept
        autosave = self.rig.save_dir / BL.AUTOSAVE
        if not autosave.is_file():
            return None
        name = f"SOAK_{self.plan.name}_leg{n}.hoi4"
        copy_shared(autosave, self.rig.save_dir / name)
        return name

    def run(self, resume: bool = False) -> dict:
        """The whole run. A fault of the runner's own is written down as a failed run, so that a
        run left alone never looks like one still going."""
        keep_awake(True)
        try:
            return self._run(resume)
        except Exception as exc:  # noqa: BLE001
            import traceback

            self.log(traceback.format_exc())
            return self._stop(FAILED, f"the runner itself failed: {type(exc).__name__}: {exc}")
        finally:
            keep_awake(False)

    def _run(self, resume: bool) -> dict:
        legs = self.state["legs"]
        reached = max([str(leg.get("end_date") or "") for leg in legs] + [""])
        if resume and self.state.get("status") == DONE and reached >= self.plan.end_date:
            return self.state          # a later --end goes on from the autosave the last leg left
        off = (legs[-1].get("offline") or {}) if legs else {}
        if resume and isinstance(off.get("reset"), (int, float)) and time.time() < off["reset"]:
            return self._stop(STOPPED, f"the LLM is offline until {off.get('reset_words') or 'its reset'} "
                                       f"({_clock(off['reset'])}): resume after that")
        self.run_dir.mkdir(parents=True, exist_ok=True)
        disk = getattr(self.driver, "disk_free", None)
        short = soak_saves.room(self.run_dir, "1936-01-01", self.plan.end_date,
                                self.plan.snapshot_days, self.timing.disk_floor_gb,
                                disk() if disk else None)
        if short:
            return self._stop(FAILED, short)
        # the furthest date any leg reached: a leg that starts from an older autosave and dies
        # before it gets past that has gained nothing
        best = max([str(leg.get("end_date") or "") for leg in legs] + [""])
        no_gain = 0
        warning = seat_warning(self.plan, self.rig.save_dir / self.plan.save)
        if warning:
            self.state["seat_warning"] = warning
            self.log(f"soak {self.plan.name}: WARNING: {warning}")
        self._write()
        while True:
            n = len(legs) + 1
            if n > self.timing.max_legs:
                return self._stop(STOPPED, f"{self.timing.max_legs} legs played")
            others = self.driver.games_since(0.0)
            if others:
                return self._stop(STOPPED, f"another game is running (pid {others[0]}): not started")
            save = self._next_save(n)
            if save is None:
                return self._stop(STOPPED, "no autosave to start the next leg from")
            past = past_end(self.rig.save_dir / save, self.plan.end_date)
            if past:
                return self._stop(STOPPED, past)
            leg = self._leg(n, save)
            legs.append(leg)
            self._write()
            if leg["why"] == "end date":
                return self._stop(DONE, f"reached {leg['end_date']} in {len(legs)} leg(s)")
            if leg.get("fatal"):
                return self._stop(STOPPED, leg["why"])
            reached = str(leg.get("end_date") or "")
            gained = reached > (best or str(leg.get("start_date") or ""))
            best = max(best, reached)
            no_gain = 0 if gained else no_gain + 1
            if no_gain >= self.timing.no_gain_legs:
                return self._stop(STOPPED, f"{no_gain} legs in a row gained no game day ({leg['why']})")

    def _leg(self, n: int, save: str) -> dict:
        d, t = self.driver, self.timing
        leg: dict = {"n": n, "save": save, "started": time.strftime("%Y-%m-%d %H:%M"), "nudges": 0,
                     "start_date": _save_iso(self.rig.save_dir / save), "end_date": None, "why": ""}
        leg["end_date"] = leg["start_date"]
        (self.session / "game_date.json").unlink(missing_ok=True)      # the last leg's date
        # the last leg's LLM state: this leg's responders find out again (#1271)
        (self.session / llm_status.STATUS_FILE).unlink(missing_ok=True)
        argv = play_ai_argv(self.plan, save, self.rig, self.runs, first=n == 1 and not self.session.is_dir())
        self.log(f"soak {self.plan.name}: leg {n} from {save} ({leg['start_date']}), to {self.plan.end_date}")
        wall0 = time.time()
        # how often each country's channel has been ready so far: this leg's is one more
        before = {tag: channel_state(self.session, tag)[0] for tag in self.plan.ais}
        acks = AckCount(Path(self.rig.dll).resolve().parent / "llmb_cmd.log")
        mono = getattr(d, "mono", time.monotonic)
        self.channels = ChannelHealth(self.session, self.plan.ais, self.state.setdefault("channel", []),
                                      limit_s=t.channel_s, first_s=t.first_attach_s)
        self.channels.start_leg(n, mono())
        proc = d.spawn(argv, self.run_dir / f"play-ai-leg{n}.out")
        t0 = d.now()
        pid = None
        watched = [None]

        def done(why: str, *, kill: bool = False, fatal: bool = False) -> dict:
            if kill and pid is not None:
                d.kill(pid)
            leg["why"], leg["wall_s"] = why, round(d.now() - t0, 1)
            if fatal:
                leg["fatal"] = True
            return leg

        try:
            while pid is None:
                pid = BL._pid_from(self.session / "pids.json")
                if pid is not None and not d.alive(pid):
                    pid = None                         # a row left by the last leg's game
                if pid is None:
                    if proc.poll() is not None:
                        return done("play-ai exited before the game started", fatal=True)
                    if d.now() - t0 > t.pid_wait_s:
                        return done("no game pid in pids.json", fatal=True)
                    d.sleep(5.0)
            leg["game_pid"] = pid
            d.sleep(t.gate_s)
            clock = dict(session=self.session, dll=Path(self.rig.dll).resolve(),
                         user_dir=Path(self.rig.user_dir).resolve())
            # a save that is still loading refuses the clock (the DLL acks posted=0), and how long
            # a load takes is the machine's business: asked again until it is taken (#729)
            asked = d.now()
            warm = t.warm_s > 0 and self.plan.speed > 1
            first_speed = "1" if warm else str(self.plan.speed)
            while not (d.clock(**clock, args=["resume"])
                       and d.clock(**clock, args=["speed", first_speed])):
                if not d.alive(pid):
                    return done("the game exited before it took the clock")
                if d.now() - asked > t.load_wait_s:
                    return done("the command DLL did not take resume/speed", kill=True, fatal=True)
                leg["clock_retries"] = leg.get("clock_retries", 0) + 1
                d.sleep(t.retry_s)
            took = time.time() - 1.0
            if warm:
                # speed 1 until every country's channel is ready (its queue costs game hours, not wall)
                began = d.now()
                why = "the bound"
                while d.alive(pid) and d.now() - began < t.warm_s:
                    states = [channel_state(self.session, tag) for tag in self.plan.ais]
                    leg["warm_queue"] = sum(waiting for _ready, waiting in states)
                    if all(ready > before.get(tag, 0)
                           for tag, (ready, _w) in zip(self.plan.ais, states, strict=True)):
                        why = "every live channel ready"
                        break
                    seen = read_date(self.session, took)
                    self._rate(n, pid, seen, warm=True)
                    self._look(mono(), seen)
                    d.sleep(t.warm_poll_s)
                d.clock(**clock, args=["speed", str(self.plan.speed)])
                leg["warm_s"], leg["warm_why"] = round(d.now() - began, 1), why
                self.log(f"soak {self.plan.name}: leg {n}: speed {self.plan.speed} after "
                         f"{leg['warm_s']:.0f} s at speed 1 ({why})")
            date, changed, nudged = None, d.now(), False
            while True:
                if not d.alive(pid):
                    return done(f"the game exited at {date or leg['start_date']}")
                self._rate(n, pid, date)
                if watched[0] is None or d.now() - watched[0] >= t.watch_s:
                    watched[0] = d.now()
                    row = self._watch(n, pid, date, acks)
                    low = row.get("disk_free_gb")
                    if isinstance(low, (int, float)) and low < t.disk_floor_gb:
                        d.clock(**clock, args=["pause"])
                        BL.fresh_save(d, clock, self.rig.save_dir / BL.AUTOSAVE, t.save_wait_s)
                        return done(f"the disk has {low:.1f} GB free, under {t.disk_floor_gb:g}: the "
                                    "game was paused, saved and ended", kill=True, fatal=True)
                strangers = [p for p in d.games_since(wall0) if p != pid]
                if strangers:
                    # a game this run did not start: the person may be playing. Put ours away.
                    d.clock(**clock, args=["pause"])
                    BL.fresh_save(d, clock, self.rig.save_dir / BL.AUTOSAVE, t.save_wait_s)
                    return done(f"another game started (pid {strangers[0]}): this run's game was "
                                "paused, saved and ended", kill=True, fatal=True)
                if proc.poll() is not None:
                    return done(f"play-ai exited at {date or leg['start_date']}", kill=True)
                down = llm_status.offline(self.session)
                if down:
                    # #1271: no LLM decides: stop cleanly, saved, and say when to go on
                    return done(self._offline_stop(n, leg, down, date, clock), kill=True, fatal=True)
                got = read_date(self.session, took)
                self._look(mono(), got)
                self.snapshots.tick()
                if got and got != date:
                    date, changed, nudged = got, d.now(), False
                    leg["end_date"] = date
                elif d.now() - changed > t.stall_s:
                    if nudged:
                        return done(f"the date stood at {date or leg['start_date']} for "
                                    f"{2 * t.stall_s:.0f} s", kill=True)
                    # a hold nobody ended, or a load that came up paused: one resume, counted
                    d.clock(**clock, args=["resume"])
                    leg["nudges"] += 1
                    nudged, changed = True, d.now()
                if date and date >= self.plan.end_date:
                    break
                d.sleep(t.poll_s)
            d.clock(**clock, args=["pause"])
            autosave = self.rig.save_dir / BL.AUTOSAVE
            if BL.fresh_save(d, clock, autosave, t.save_wait_s):
                copy_shared(autosave, self.run_dir / "end.hoi4")
            return done("end date", kill=True)
        finally:
            deadline = d.now() + t.exit_wait_s
            while proc.poll() is None and d.now() < deadline:
                d.sleep(5.0)
            if proc.poll() is None:
                proc.terminate()                       # ours: the play-ai this leg started
                leg["play_ai"] = "terminated: it did not exit after its game ended"
            BL._copy_logs(self.rig, self.run_dir)
            if (self.run_dir / "game.log").is_file():   # the next leg's game starts a new log
                shutil.copyfile(self.run_dir / "game.log", self.run_dir / f"game-leg{n}.log")

    def _offline_stop(self, n: int, leg: dict, down: dict[str, dict], date: str | None,
                      clock: dict) -> str:
        """Pause, save and keep the save under the next leg's name; ``leg["offline"]`` says who,
        why and when the LLM should be back (``--resume`` waits for that). The leg's why."""
        d, t = self.driver, self.timing
        d.clock(**clock, args=["pause"])
        autosave = self.rig.save_dir / BL.AUTOSAVE
        name = None
        if BL.fresh_save(d, clock, autosave, t.save_wait_s):
            name = f"SOAK_{self.plan.name}_leg{n + 1}.hoi4"
            copy_shared(autosave, self.rig.save_dir / name)
        kinds = sorted({str(c.get("kind") or "") for c in down.values()} - {""})
        resets = [c["reset"] for c in down.values() if isinstance(c.get("reset"), (int, float))]
        leg["offline"] = {"countries": sorted(down), "kind": ", ".join(kinds), "date": date,
                          "why": next((str(c.get("why") or "") for c in down.values()), ""),
                          "reset": max(resets) if resets else None,
                          "reset_words": next((str(c.get("reset_words") or "") for c in down.values()
                                               if c.get("reset_words")), ""),
                          "save": name}
        back = llm_status.when_back(down)
        saved = f"saved as {name}" if name else "NOT saved (no fresh autosave)"
        return (f"the LLM went offline for {', '.join(sorted(down))} at {date or leg['start_date']} "
                f"({', '.join(kinds)}; expected back: {back}): the game was paused, {saved} and "
                "ended; go on with --resume")

    def _look(self, now: float, date: str | None) -> None:
        """The live channels, every poll: a loss is logged and put in the report at once."""
        try:
            lost = self.channels.sample(now, date)
        except Exception as exc:  # noqa: BLE001 - the run goes on; the report says what it has
            self.log(f"soak: channels not read ({type(exc).__name__}: {exc})")
            return
        for row in lost:
            self.log(f"soak {self.plan.name}: LLM online LOST: {describe(row)[:400]}")
        if lost:
            self._write()

    def _rate(self, n: int, pid: int, date: str | None, warm: bool = False) -> None:
        """One row of rate.jsonl (never raises: a sample is a note)."""
        try:
            game, busy, cores = getattr(self.driver, "cpu", cpu_times)(pid)
            row = {"ts": round(self.driver.now(), 2), "wall": round(time.time(), 2), "leg": n,
                   "date": date, "game_cpu_s": game, "busy_cpu_s": busy, "cores": cores}
            if warm:
                row["warm"] = True
            with (self.run_dir / RATE_FILE).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
        except Exception as exc:  # noqa: BLE001
            self.log(f"soak: rate sample not written ({type(exc).__name__}: {exc})")

    def _watch(self, n: int, pid: int, date: str | None, acks: AckCount) -> dict:
        """One row of watch.jsonl (never raises: a sample is a note)."""
        row: dict = {"ts": round(self.driver.now(), 2), "wall": round(time.time(), 2), "leg": n,
                     "date": date}
        try:
            row["game"] = getattr(self.driver, "memory", memory_mb)(pid)
            disk = getattr(self.driver, "disk_free", None)
            free = disk() if disk else shutil.disk_usage(self.rig.save_dir).free
            row["disk_free_gb"] = round(free / 2**30, 2)
            wall = time.time()
            countries = {}
            for tag in self.plan.ais:
                folder = self.session / tag.lower()
                ready, queued = channel_state(self.session, tag)
                last = _last_ts(folder / "timeline.jsonl")
                try:
                    chat_kb = round((folder / "chat.out").stat().st_size / 1024)
                except OSError:
                    chat_kb = None
                countries[tag] = {"ready": ready, "queued": queued, "chat_out_kb": chat_kb,
                                  "timeline_age_s": None if last is None else round(wall - last)}
            row["countries"] = countries
            row["acks"] = acks.read()
            row["chat"] = chat_counts(self.session)
            with (self.run_dir / WATCH_FILE).open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(row) + "\n")
        except Exception as exc:  # noqa: BLE001
            self.log(f"soak: watch row not written ({type(exc).__name__}: {exc})")
        self.now_at = {"leg": n, "date": date, "at": time.strftime("%Y-%m-%d %H:%M:%S")}
        self._write_report()
        return row

    # --- the report ---------------------------------------------------------------------------

    def _so_far(self) -> list[str]:
        """A running leg's lines: where it is, and every criterion already lost."""
        at = self.now_at
        if not at:
            return []
        rows = speed5.read_jsonl(self.run_dir / WATCH_FILE)
        checks = v1_verdict(self.state, rows, self.run_dir, self.timing)["checks"]
        lost = [f"{name}: {checks[name]['detail']}"
                for name in ("LLM online", "nobody stepped in", "disk") if not checks[name]["ok"]]
        if self.state["legs"]:
            lost.insert(0, f"no crash: {len(self.state['legs'])} restart(s), the last because "
                           f"{self.state['legs'][-1]['why']}")
        return [f"Running: leg {at['leg']} at {at['date'] or 'no date yet'}, written {at['at']} "
                "(a minute or two old at most while the runner lives).",
                "So far: " + ("FAIL, " + "; ".join(lost) if lost else "no criterion lost") + ".", "",
                *(self.channels.table() + [""] if self.channels else [])]

    def report(self) -> str:
        s = self.state
        lines = [f"# Soak {self.plan.name}", "",
                 f"{', '.join(self.plan.ais)} from `{self.plan.save}` to {self.plan.end_date}"
                 + (", nobody in a seat" if not self.plan.seat else f", {self.plan.seat} in the seat")
                 + (", the launcher's mods" if not self.plan.vanilla else ", vanilla")
                 + (", graded against the v1 criteria" if self.plan.strict else "") + ", speed "
                 f"{self.plan.speed}, `--clock-hold {self.plan.clock_hold}`"
                 + (f", `--plan-gather {self.plan.plan_gather_s:g}`" if self.plan.plan_gather_s else "")
                 + ".", "",
                 f"Status: {s.get('status') or 'running'}" + (f" ({s['why']})" if s.get("why") else ""), "",
                 *([f"**WARNING: {s['seat_warning']}.**", ""] if s.get("seat_warning") else []),
                 *([f"Save snapshots: {shots['kept']} kept, {shots['failed_copies']} failed copies"
                    + (f" (last: {shots['last_error']})" if shots.get("last_error") else "") + ".", ""]
                   if (shots := s.get("snapshots")) else []),
                 *self._so_far(),
                 "| leg | save | from | to | game days | wall min | nudges | ended because |",
                 "|---|---|---|---|---|---|---|---|"]
        for leg in s["legs"]:
            lines.append(f"| {leg['n']} | {leg['save']} | {leg.get('start_date')} | {leg.get('end_date')} | "
                         f"{_days(leg.get('start_date'), leg.get('end_date'))} | "
                         f"{(leg.get('wall_s') or 0) / 60:.1f} | {leg.get('nudges', 0)} | {leg['why']} |")
        warmed = [leg for leg in s["legs"] if leg.get("warm_s") is not None]
        if warmed:
            lines += ["", "Speed 1 at the start of a leg, until the live channels were ready: "
                      + ", ".join(f"leg {leg['n']} {leg['warm_s']:.0f} s ({leg.get('warm_why')})"
                                  for leg in warmed) + "."]
        verdict = s.get("verdict")
        if verdict:
            lines += ["", "## v1 criteria: " + ("PASS" if verdict["pass"] else "FAIL"), "",
                      "| criterion | held | evidence |", "|---|---|---|"]
            lines += [f"| {name} | {'yes' if c['ok'] else 'NO'} | {c['detail']} |"
                      for name, c in verdict["checks"].items()]
        drops = stretch_lines(s.get("channel") or [])
        if drops:
            lines += [""] + drops
        watched = watch_summary(speed5.read_jsonl(self.run_dir / WATCH_FILE))
        if watched:
            lines += [""] + watched
        rate = rate_summary(speed5.read_jsonl(self.run_dir / RATE_FILE))
        if rate:
            line = (f"Pace by the poll samples ({rate['samples']} samples, {rate['wall_s'] / 60:.1f} "
                    f"minutes with the date moving): {rate['days_per_s']:g} game days a wall second")
            if "game_cores" in rate:
                line += (f"; the game used {rate['game_cores']:g} of a core, every other process "
                         f"{rate['other_cores']:g} cores of {rate['cores']}. With the others at "
                         f"{rate['quiet']['other_cores']:g} cores: {rate['quiet']['days_per_s']:g} "
                         f"days a second; at {rate['busy']['other_cores']:g}: "
                         f"{rate['busy']['days_per_s']:g}")
            lines += ["", line + "."]
        from .startup_clock import TARGET_S, report_lines

        starts = (report_lines([self.session / t.lower() for t in self.plan.ais])
                  if self.session.is_dir() else [])
        if starts:
            # #823: process start to the chat open, each responder start of the session
            lines += ["", f"## Responder starts (target {TARGET_S:g} s)", ""] + [f"- {x}" for x in starts]
        rep = speed5.report(self.session) if self.session.is_dir() else {}
        if rep:
            lines += ["", "## Speed 5", "", "```", speed5.text(rep).rstrip(), "```"]
        return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    """``hoi4-harness soak``: plan (print the first leg's command), run, report."""
    # every play-ai leg this starts inherits it: a soak never runs with -debug_mode
    os.environ["HOI4_SOAK_LEG"] = "1"
    ap = argparse.ArgumentParser(prog="hoi4-harness soak", description=__doc__.split("\n\n")[0])
    ap.add_argument("step", choices=("plan", "run", "report", "grade"))
    ap.add_argument("--rig", type=Path, default=Path("C:/dev/hoi4-rehearse"))
    ap.add_argument("--out", type=Path, default=None, help="the run folder (default <rig>/speed5/<name>)")
    ap.add_argument("--name", default="soak")
    ap.add_argument("--save", help="the start save's name in the rig's save folder")
    ap.add_argument("--ai", help="the LLM countries, comma separated")
    ap.add_argument("--me", help="the save's player seat (never AI-run)")
    ap.add_argument("--no-person", dest="no_person", action="store_true",
                    help="nobody holds a seat: --ai names every LLM country (instead of --me)")
    ap.add_argument("--playset", action="store_true",
                    help="load the mods the rig's launcher enables, not vanilla")
    ap.add_argument("--strict", action="store_true",
                    help="grade the run against the v1 criteria: any restart fails it")
    ap.add_argument("--watch", type=float, default=Timing.watch_s, help="seconds between watch rows")
    ap.add_argument("--disk-floor", dest="disk_floor", type=float, default=Timing.disk_floor_gb,
                    help="GB free under which the run ends")
    ap.add_argument("--snapshot-days", dest="snapshot_days", type=int,
                    default=soak_saves.EVERY_DAYS,
                    help="game days between the autosaves kept, gzipped, with the run (0: none)")
    ap.add_argument("--end", help="the end date, YYYY-MM-DD (default: the END_DATE the game loads)")
    ap.add_argument("--detach", action="store_true",
                    help="run as a process of its own that outlives this terminal")
    ap.add_argument("--speed", type=int, default=5, choices=range(1, 6), metavar="1-5")
    ap.add_argument("--clock-hold", dest="clock_hold", default="urgent",
                    choices=("pause", "slow", "urgent", "off"))
    ap.add_argument("--plan-gather", dest="plan_gather", type=float, default=30.0)
    ap.add_argument("--start", choices=("1936", "1939"), default=None,
                    help="the bookmark the first leg plans from (play-ai --start)")
    ap.add_argument("--dll", type=Path, default=None, help="the built llmb_cmd.dll")
    ap.add_argument("--game-dir", type=Path, default=None)
    ap.add_argument("--stall", type=float, default=Timing.stall_s, help="seconds without a date change")
    ap.add_argument("--max-legs", type=int, default=Timing.max_legs)
    ap.add_argument("--warm-up", dest="warm_up", type=float, default=240.0,
                    help="seconds a leg may run at speed 1 until every LLM country's live channel "
                         "is ready (0: the plan's speed at once)")
    ap.add_argument("--resume", action="store_true", help="go on from the run folder's soak.json")
    ap.add_argument("extra", nargs="*", help="after --: more play-ai arguments")
    argv = list(sys.argv[1:] if argv is None else argv)
    args = ap.parse_args(argv)
    out = args.out or args.rig / "speed5" / args.name
    if args.step == "grade":
        verdict = regrade(out)
        if verdict is None:
            print(f"no {out / STATE_FILE}")
            return 2
        print("v1 criteria: " + ("PASS" if verdict["pass"] else "FAIL"))
        for name, c in verdict["checks"].items():
            print(f"- {name}: {'yes' if c['ok'] else 'NO'}: {c['detail']}")
        return 0 if verdict["pass"] else 1
    if args.step == "report":
        path = out / REPORT_FILE
        print(path.read_text(encoding="utf-8") if path.is_file() else f"no {path}")
        return 0 if path.is_file() else 2
    if args.step == "grade":
        text, flags = effects.grade(out, effects.saves_in(out, None))
        (out / "effects.md").write_text(text, encoding="utf-8")
        print(text)
        return 1 if flags else 0
    missing = [f"--{k}" for k in ("save", "ai") if not getattr(args, k)]
    if not args.me and not args.no_person:
        missing.append("--me (or --no-person)")
    if missing:
        ap.error("needs " + ", ".join(missing))
    if args.me and args.no_person:
        ap.error("--me and --no-person: one or the other")
    mods, mod_dirs = [], []
    if args.playset:
        from .playset_files import enabled_mod_dirs

        mods, mod_dirs = enabled_mod_dirs(args.rig / "user")
    from .setup_model import find_install

    loaded = defines_end_date(args.game_dir or find_install(), mod_dirs)
    if args.end is None:
        if loaded is None:
            ap.error("no END_DATE found in the game's or the mods' defines: pass --end")
        args.end = loaded[0]
        print(f"soak: end date {args.end}, from {loaded[1]}")
    elif loaded and loaded[0] != args.end:
        print(f"soak: note: --end is {args.end}, the game's END_DATE is {loaded[0]} ({loaded[1]})")
    if speed5.game_hours(args.end) is None:
        ap.error("--end is a date, YYYY-MM-DD")
    if not [t for t in args.ai.split(",") if t.strip()]:
        ap.error("--ai names no country (e.g. --ai GER or --ai GER,SOV)")
    plan = Plan(save=args.save, ais=[t.strip().upper() for t in args.ai.split(",") if t.strip()],
                seat=args.me.upper() if args.me else None, end_date=args.end, speed=args.speed,
                clock_hold=args.clock_hold,
                plan_gather_s=args.plan_gather, name=args.name,
                extra=(["--start", args.start] if args.start else []) + list(args.extra),
                vanilla=not args.playset, strict=args.strict,
                snapshot_days=args.snapshot_days)
    rig = BL.RigPaths(user_dir=args.rig / "user", dll=args.dll or Path("<llmb_cmd.dll>"),
                      game_dir=args.game_dir)
    if args.step == "plan":
        print(" ".join(play_ai_argv(plan, plan.save, rig, out / "session", first=True)))
        if args.playset:
            print("the launcher's mods: " + (", ".join(mods) or "none"))
        warning = seat_warning(plan, rig.save_dir / plan.save)
        if warning:
            print(f"WARNING: {warning}")
        past = past_end(rig.save_dir / plan.save, plan.end_date)
        if past:
            print(f"soak plan: {past}", file=sys.stderr)
            return 1
        return 0
    if args.dll is None or not args.dll.is_file():
        ap.error("run needs --dll, a built llmb_cmd.dll")
    if not (rig.save_dir / plan.save).is_file():
        ap.error(f"no save {plan.save} in {rig.save_dir}")
    if args.playset and not mods:
        ap.error(f"--playset: the launcher in {rig.user_dir} enables no mod (set the playset up first)")
    soak = Soak(plan, rig, out, timing=Timing(stall_s=args.stall, max_legs=args.max_legs,
                                              warm_s=args.warm_up, watch_s=args.watch,
                                              disk_floor_gb=args.disk_floor))
    if args.resume and not soak.load():
        ap.error(f"--resume: no {STATE_FILE} in {out}")
    if args.detach:
        cut = argv.index("--") if "--" in argv else len(argv)
        child, free = detach([a for a in argv[:cut] if a != "--detach"] + argv[cut:], out)
        warning = seat_warning(plan, rig.save_dir / plan.save)
        if warning:
            print(f"WARNING: {warning}")
        try:
            code = child.wait(timeout=8)
        except subprocess.TimeoutExpired:
            code = None
        if code is not None:
            print(f"soak: the detached run ended at once (exit {code}); see {out / 'soak.out'}")
            return 1
        print(f"soak: running on its own, pid {child.pid}\nrun folder {out}\n"
              f"report {out / REPORT_FILE}\noutput {out / 'soak.out'}")
        if not free:
            print("WARNING: it could not leave this terminal's job: closing it may end the run")
        return 0
    os.environ.pop("ANTHROPIC_API_KEY", None)        # the responders run on the subscription
    state = soak.run(resume=args.resume)
    print((out / REPORT_FILE).read_text(encoding="utf-8"))
    return 0 if state["status"] == DONE else 1


if __name__ == "__main__":
    sys.exit(main())
