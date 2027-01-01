"""How long a responder takes from its process start to answering (#823).

A responder start is a run of stages (the index, the plan compile, the mod install, the live
tables, the chat thread); each :meth:`Timeline.mark` closes one. :meth:`Timeline.line` is the
start log's one line, and :meth:`Timeline.save` writes ``startup.json`` in the run dir for the
grader and the soak report (:func:`report_lines`). The target is :data:`TARGET_S` from process
start to the chat being open, for a start whose plan and playset are unchanged (the disk cache,
gencache.py, warm: no output computed afresh); the grader holds only those starts to it."""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

#: Seconds from process start to the chat open, for a restart with nothing changed: one
#: country took 17 to 23 s offline, three restarting at once beside a running game 24 to 45 s
#: (12-27, on a PC the game and other sessions kept at full load).
TARGET_S = 60.0
FILE = "startup.json"
#: The file a responder keeps the stage it has reached in while it starts (#1093), named by
#: :data:`STAGE_ENV` in its environment: play-ai reads it for the progress line of its wait.
STAGE_FILE = "startup_stage.json"
STAGE_ENV = "HOI4_STARTUP_STAGE_FILE"
#: The stages of ``baked --chat`` in order, as cli.py marks them: the one after the last mark
#: is the one being worked on.
ORDER = ("imports", "playset index", "world sight", "plan compile", "plan install",
         "control profile", "live tables", "live link", "responder", "decision desk", "chat thread")
#: A stage in the words of the progress line.
WORDS = {"imports": "loading", "playset index": "reading the playset's ids",
         "world sight": "reading the world", "plan compile": "compiling its plan",
         "plan install": "installing its plan", "control profile": "reading its control settings",
         "live tables": "writing its live order tables (one country at a time)",
         "live link": "opening its live link", "responder": "starting its responder",
         "decision desk": "starting its decision desk", "chat thread": "opening its chat"}


def process_start() -> float:
    """The process's creation time (epoch seconds); this module's import time when unknown."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            kernel = ctypes.WinDLL("kernel32", use_last_error=True)
            kernel.GetCurrentProcess.restype = wintypes.HANDLE
            kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
            kernel.GetProcessTimes.restype = wintypes.BOOL
            times = [wintypes.FILETIME() for _ in range(4)]
            if kernel.GetProcessTimes(kernel.GetCurrentProcess(), *[ctypes.byref(t) for t in times]):
                ticks = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
                return ticks / 1e7 - 11644473600.0
        except Exception:  # noqa: BLE001
            pass
    else:
        try:
            with open("/proc/self/stat", encoding="ascii") as handle:
                fields = handle.read().rsplit(")", 1)[1].split()
            start_ticks = int(fields[19])
            with open("/proc/uptime", encoding="ascii") as handle:
                uptime = float(handle.read().split()[0])
            return time.time() - uptime + start_ticks / os.sysconf("SC_CLK_TCK")
        except Exception:  # noqa: BLE001
            pass
    return _IMPORTED


_IMPORTED = time.time()


class Timeline:
    def __init__(self, tag: str = "", *, start: float | None = None, clock=time.time,
                 cpu=time.process_time):
        self.tag = tag
        self._clock, self._cpu = clock, cpu
        self._cpu_last = 0.0 if start is None else cpu()
        #: CPU seconds per stage (every thread of the process): on a machine the game keeps busy
        #: the wall time swings, the work does not
        self.cpu: list[tuple[str, float]] = []
        self.start = process_start() if start is None else start
        self._last = self.start
        self.stages: list[tuple[str, float]] = []
        self.ready_s: float | None = None
        self.events: dict[str, float] = {}
        #: Where each mark is told (STAGE_ENV), or None.
        self.stage_file = os.environ.get(STAGE_ENV) or None
        self._told(None)

    def mark(self, stage: str) -> float:
        """Close ``stage`` (the time since the last mark). Returns its seconds."""
        now, cpu = self._clock(), self._cpu()
        took = max(0.0, now - self._last)
        self._last = now
        self.stages.append((stage, round(took, 2)))
        self.cpu.append((stage, round(max(0.0, cpu - self._cpu_last), 2)))
        self._cpu_last = cpu
        self._told(stage)
        return took

    def _told(self, last: str | None) -> None:
        """Write the last finished stage to the stage file (nothing without one; a file that
        cannot be written is only a progress line less)."""
        if not self.stage_file:
            return
        try:
            tmp = f"{self.stage_file}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({"pid": os.getpid(), "tag": self.tag, "last": last, "at": self._clock(),
                           "ready": self.ready_s is not None}, handle)
            os.replace(tmp, self.stage_file)
        except OSError:
            pass

    def ready(self) -> float:
        self.ready_s = round(max(0.0, self._clock() - self.start), 2)
        self._told(self.stages[-1][0] if self.stages else None)
        return self.ready_s

    def event(self, name: str) -> float:
        """A moment after the start that is not a stage (the live channel attached)."""
        at = round(max(0.0, self._clock() - self.start), 2)
        self.events.setdefault(name, at)
        return at

    def line(self, target_s: float = TARGET_S, cache: dict | None = None) -> str:
        total = self.ready_s if self.ready_s is not None else round(self._clock() - self.start, 2)
        verdict = "within" if total <= target_s else "OVER"
        parts = ", ".join(f"{name} {secs:.1f}" for name, secs in self.stages)
        hits = ""
        if cache:
            hits = f"; cache {cache.get('hits', 0)} hit(s), {cache.get('misses', 0)} miss(es)"
            if cache.get("waited"):
                hits += f", {cache['waited']} from another process"
        cpu = sum(secs for _name, secs in self.cpu)
        return (f"startup: ready in {total:.1f} s from process start ({verdict} the {target_s:g} s "
                f"target; {cpu:.1f} s of CPU): {parts}{hits}")

    def to_dict(self, target_s: float = TARGET_S, cache: dict | None = None) -> dict:
        return {"tag": self.tag, "started": self.start, "ready_s": self.ready_s,
                "target_s": target_s, "stages": [list(s) for s in self.stages],
                "cpu": [list(s) for s in self.cpu],
                "events": dict(self.events), "cache": dict(cache or {})}

    def save(self, run_dir: Path, target_s: float = TARGET_S, cache: dict | None = None) -> Path | None:
        """Append this start to ``<run_dir>/startup.json`` (the last 20 starts are kept)."""
        path = Path(run_dir) / FILE
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
            starts = old.get("starts") if isinstance(old, dict) else None
            starts = starts if isinstance(starts, list) else []
        except (OSError, ValueError):
            starts = []
        mine = self.to_dict(target_s, cache)
        starts = [s for s in starts if not (isinstance(s, dict) and s.get("started") == self.start)]
        starts.append(mine)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text(json.dumps({"starts": starts[-20:]}, indent=1), encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            return None
        return path


def stage_now(path: Path, pid: int | None = None, now: float | None = None) -> str | None:
    """What the responder that writes the stage file ``path`` is doing, in words and with the
    seconds it has been at it: ``compiling its plan (12 s)``. None when the file is missing,
    unreadable or another process's (``pid`` given and not the file's)."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or (pid is not None and data.get("pid") != pid):
        return None
    last, at = data.get("last"), data.get("at")
    if data.get("ready"):
        return "ready"
    if last is None:
        stage = ORDER[0]
    elif last in ORDER and ORDER.index(last) + 1 < len(ORDER):
        stage = ORDER[ORDER.index(last) + 1]
    else:
        return f"past \"{last}\""
    spent = (f" ({max(0.0, (now if now is not None else time.time()) - at):.0f} s)"
             if isinstance(at, (int, float)) else "")
    return f"{WORDS.get(stage, stage)}{spent}"


def load(run_dir: Path) -> list[dict]:
    try:
        raw = json.loads((Path(run_dir) / FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    starts = raw.get("starts") if isinstance(raw, dict) else None
    return [s for s in starts if isinstance(s, dict)] if isinstance(starts, list) else []


def report_lines(run_dirs) -> list[str]:
    """One line per responder start found under ``run_dirs`` (the grader's and soak's section):
    the time to ready against its target, the slowest stage, and the live attach when seen."""
    out = []
    for run_dir in run_dirs:
        for start in load(run_dir):
            line = start_line(start.get("tag") or Path(run_dir).name, start)
            if line:
                out.append(line)
    return out


def start_line(tag: str, start: dict) -> str | None:
    """One saved start as a line (None when it never got ready)."""
    ready, target = start.get("ready_s"), start.get("target_s") or TARGET_S
    if not isinstance(ready, (int, float)):
        return None
    stages = [s for s in start.get("stages") or [] if isinstance(s, list) and len(s) == 2]
    slow = max(stages, key=lambda s: s[1]) if stages else None
    when = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(start.get("started") or 0))
    line = (f"{str(tag).upper()} start {when}: ready in {ready:.1f} s "
            f"({'ok' if ready <= target else 'OVER'}, target {target:g} s)")
    if slow:
        line += f"; slowest stage {slow[0]} {slow[1]:.1f} s"
    attached = (start.get("events") or {}).get("live channel attached")
    if isinstance(attached, (int, float)):
        line += f"; live channel attached at {attached:.1f} s"
    return line
