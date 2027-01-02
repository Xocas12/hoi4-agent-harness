"""A country's start, read ahead in its own process while its model writes the plan (#1093).

A play-ai start read the game's files in the planning threads and a second time in each
country's helper. On a total conversion that is minutes of CPU per country, the countries'
threads taking turns in one interpreter, most of it after the model had answered. Almost none
of that work depends on the plan.

This module is that work. play-ai starts ``python -m hoi4_harness.start_warmup`` once per AI
country, and once more for what every country shares, as soon as it knows the playset. Each
calls the functions the start calls, with the start's own arguments and an empty plan, so every
result lands in the generated-files cache (gencache.py) under the key the start will ask for.
The start then finds it there, whichever process asks.

It decides nothing and writes no file the game reads: only cache entries, and a small stage
file play-ai follows (what it is doing, for the progress line, and what is done, so a planning
thread waits for the read it needs rather than do the same read beside it). A warm-up that
fails, is slow or never ran leaves the start what it was: play-ai computes what is not in the
cache.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections.abc import Callable
from pathlib import Path

#: ``HOI4_START_WARMUP=0``: play-ai starts no warm-up (everything is read where it always was).
ENV = "HOI4_START_WARMUP"
#: The name that stands for the playset-wide warm-up where a country's tag would be.
SHARED = "shared"
#: A country's stages in order, and what each reads.
INDEX, TEXTS, COMPILE, LIVE = "index", "texts", "compile", "live"
#: The shared warm-up's stages after the index: what is the same work for every country, so it
#: is done by one process, not once per country side by side.
EVENTS, STEER = "events", "steer"
#: What a stage is, in the words of play-ai's progress line.
WORDS = {INDEX: "the playset's ids", TEXTS: "its focus tree and situation",
         COMPILE: "what a plan compiles against", LIVE: "its project and organisation files",
         EVENTS: "the playset's event files", STEER: "the files the countries' live orders steer"}
#: How long a planning thread waits for one stage of a warm-up that is still running. Past it
#: the thread reads for itself, as it did before there was a warm-up, and no thread waits for
#: that warm-up again. (A stage took 28 to 53 s on KaiserreduX with an empty cache.)
WAIT_CAP_S = 300.0
STAGE_FILE = "warmup.json"
KIND = "start_warmup"
#: ``HOI4_START_WARMUP_MAX``: the most warm-ups play-ai starts for one session (0: none).
MAX_ENV = "HOI4_START_WARMUP_MAX"
#: What one warm-up may take at its peak, in MB the system has to back. Measured on
#: KaiserreduX, the largest playset tried (game 1.20, FRA, RUS and the shared one, empty
#: cache): 1220 to 1557 MB committed at the peak, 748 to 1082 MB of it in use at once.
PROCESS_MB = 1600
#: Memory left alone for whatever else runs while the models plan.
RESERVE_MB = 2048
#: The most warm-ups where the system does not say how much memory is free.
DEFAULT_MAX = 3


def free_mb() -> int | None:
    """Physical memory that is free now, in MB; None where the system does not say."""
    return _free("ullAvailPhys", "MemAvailable:")


def free_commit_mb() -> int | None:
    """Memory the processes may still ask the system for (physical and page file), in MB; None
    where the system does not say. With nothing left every program's next request fails."""
    return _free("ullAvailPageFile", "MemAvailable:")


def _free(field: str, line_of: str) -> int | None:
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes

            class Status(ctypes.Structure):
                _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

            row = Status()
            row.dwLength = ctypes.sizeof(Status)
            if not ctypes.WinDLL("kernel32").GlobalMemoryStatusEx(ctypes.byref(row)):
                return None
            return int(getattr(row, field) // 2**20)
        for line in Path("/proc/meminfo").read_text(encoding="ascii", errors="replace").splitlines():
            if line.startswith(line_of):
                return int(line.split()[1]) // 1024
    except Exception:  # noqa: BLE001 - not known
        return None
    return None


def cores() -> int:
    return os.cpu_count() or 2


def process_limit(wanted: int) -> int:
    """How many of ``wanted`` warm-ups play-ai starts. Each is a process of its own that reads
    a playset into memory (``PROCESS_MB``) and keeps a core busy for a minute or two, so "one
    per AI country and one more" is too many on a small PC with many countries: no more than
    the free memory holds beside ``RESERVE_MB``, and one core is left for the rest.
    ``HOI4_START_WARMUP_MAX`` sets the number instead. The countries past it read their files
    as they start, as every country did before there was a warm-up."""
    raw = (os.environ.get(MAX_ENV) or "").strip()
    if raw:
        try:
            return max(0, min(wanted, int(raw)))
        except ValueError:
            pass
    free = free_mb()
    by_memory = DEFAULT_MAX if free is None else int((free - RESERVE_MB) // PROCESS_MB)
    return max(0, min(wanted, by_memory, max(1, cores() - 1)))


def stages_for(tag: str, texts: bool = True, live: bool = True) -> tuple[str, ...]:
    if tag == SHARED:
        return tuple(s for s, on in ((INDEX, True), (EVENTS, True), (STEER, live)) if on)
    return tuple(s for s, on in ((INDEX, True), (TEXTS, texts), (COMPILE, True), (LIVE, live)) if on)


def marker_key(playset_hash: str | None, tag: str, start: str | None, stages) -> str | None:
    """The cache entry a finished warm-up leaves: this playset, country, bookmark and stages are
    read. Holds the code version (gencache.digest), like the entries it stands for. None when
    the playset has no hash."""
    if not playset_hash:
        return None
    from . import gencache

    return gencache.digest(KIND, str(playset_hash), tag.upper() if tag != SHARED else SHARED,
                           str(start or ""), list(stages))


def done_before(playset_hash: str | None, tag: str, start: str | None, stages) -> bool:
    """A warm-up of these stages (or of more) finished for this playset and code: nothing to
    read ahead."""
    from . import gencache

    every = stages_for(tag)
    return any(gencache.held(KIND, marker_key(playset_hash, tag, start, s))
               for s in {tuple(stages), every})


# --- the stage file ----------------------------------------------------------------------------


class Stages:
    """What a warm-up process has done and is doing, written to ``path`` at each change."""

    def __init__(self, path: Path | None, tag: str, stages, clock: Callable[[], float] = time.time):
        self.path, self.tag, self.clock = (Path(path) if path else None), tag, clock
        self.state = {"pid": os.getpid(), "tag": tag, "stages": list(stages), "done": [],
                      "now": None, "since": clock(), "started": clock(), "ended": None,
                      "error": None, "took": {}}
        self.write()

    def begin(self, stage: str) -> None:
        self.state.update(now=stage, since=self.clock())
        self.write()

    def end(self, stage: str, error: str | None = None) -> None:
        self.state["took"][stage] = round(self.clock() - self.state["since"], 2)
        if error is None:
            self.state["done"].append(stage)
        else:
            self.state["error"] = f"{stage}: {error}"
        self.state.update(now=None, since=self.clock())
        self.write()

    def close(self) -> None:
        self.state.update(now=None, ended=self.clock())
        self.write()

    def write(self) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
            tmp.write_text(json.dumps(self.state), encoding="utf-8")
            os.replace(tmp, self.path)
        except OSError:
            pass


def read_stages(path: Path) -> dict:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


class Handle:
    """play-ai's side of one warm-up: the process and its stage file."""

    def __init__(self, tag: str, child, path: Path, stages):
        self.tag, self.child, self.path, self.stages = tag, child, Path(path), tuple(stages)
        #: A wait ran out: the process is slower than reading here, so nobody waits for it again.
        self.given_up = False

    def state(self) -> dict:
        return read_stages(self.path)

    def running(self) -> bool:
        try:
            return self.child.poll() is None
        except Exception:  # noqa: BLE001 - a stand-in child (tests)
            return False

    def done(self, stage: str) -> bool:
        state = self.state()
        return state.get("pid") == getattr(self.child, "pid", None) and stage in (state.get("done") or [])

    def doing(self, now: float | None = None) -> str | None:
        """``reading its focus tree and situation, 12 s`` while it runs; None once it has ended."""
        if not self.running():
            return None
        state = self.state()
        stage = state.get("now") if state.get("pid") == getattr(self.child, "pid", None) else None
        if stage is None:
            return "starting"
        since = state.get("since")
        spent = f", {max(0.0, (now if now is not None else time.time()) - since):.0f} s" \
            if isinstance(since, (int, float)) else ""
        return f"reading {WORDS.get(stage, stage)}{spent}"

    def wait(self, stage: str, cap: float = WAIT_CAP_S, sleep: Callable[[float], None] = time.sleep,
             clock: Callable[[], float] = time.monotonic) -> bool:
        """Until the process has finished ``stage``, has ended, or ``cap`` seconds have gone.
        True when the stage is done (its results are in the cache)."""
        if stage not in self.stages:
            return False
        started = clock()
        while True:
            if self.done(stage):
                return True
            if not self.running():
                return self.done(stage)          # it may have finished between the two reads
            if self.given_up:
                return False
            if clock() - started >= cap:
                self.given_up = True
                return False
            sleep(0.25)


def command(python: str, tag: str, *, game_dir: Path, mod_folders=(), start: str | None,
            stage_file: Path, stages, player: str | None = None, llm_tags=(),
            control: str | None = None, decide: str | None = None,
            command_route: str | None = None, playset_hash: str | None = None) -> list[str]:
    """The command line of one warm-up (``tag``: a country, or :data:`SHARED`)."""
    argv = [python, "-m", "hoi4_harness.start_warmup", "--tag", tag, "--game-dir", str(game_dir),
            "--stage-file", str(stage_file), "--stages", ",".join(stages)]
    for folder in mod_folders or ():
        argv += ["--mod", str(folder)]
    if start:
        argv += ["--start", str(start)]
    if player:
        argv += ["--player", player]
    if llm_tags:
        argv += ["--llm-tags", ",".join(llm_tags)]
    for flag, value in (("--control", control), ("--decide", decide),
                        ("--command-route", command_route), ("--playset-hash", playset_hash)):
        if value:
            argv += [flag, str(value)]
    return argv


# --- the process -------------------------------------------------------------------------------


def _kinds(args) -> tuple[tuple[str, ...] | None, bool]:
    """The steer_patch kinds and plan copies the country's helper will ask for (its control
    profile, resolved as the helper resolves it); the defaults when it cannot be resolved."""
    try:
        from . import control_profile as CP

        profile = CP.resolve(args.control, None, args.decide, args.command_route)
        return tuple(profile.patch_kinds()), bool(profile.plan_copies())
    except Exception:  # noqa: BLE001 - the helper says why; here the defaults are read ahead
        return None, True


def read_index(args):
    from . import baked, playset_text

    mods = [Path(m) for m in args.mod or ()]
    tag = args.tag if args.tag != SHARED else (args.llm_tags.split(",")[0] if args.llm_tags else "GER")
    channel = (baked.offline_channel(Path(args.game_dir), tag, mods) if mods
               else baked.offline_channel(Path(args.game_dir), tag))
    # one game per process, set before anything is read, as baked.make_plan and the helper's
    # live install set it: what is read here is read for the same playset as there
    playset_text.use(getattr(channel.index, "playset", None))
    return channel


def read_texts(args, channel) -> None:
    """What ``baked.set_goals`` and ``baked.make_plan`` read before they ask the model."""
    from . import baked, focus_tree, situation

    index, tag = channel.index, args.tag
    done = situation.start_completed(index, tag, args.start)
    for read in (lambda: focus_tree.tree_text(index, tag, completed=done),
                 lambda: situation.situation_text(index, tag, args.start),
                 lambda: baked.reference(index, tag, start=args.start)):
        try:
            read()
        except Exception:  # noqa: BLE001 - the start reads it again and says what is wrong
            pass


def read_compile(args, channel) -> None:
    """What ``baked.compile_plan`` reads whatever the plan says: an empty plan compiled (the
    surface items, the steer catalog and the country's rows), the country's focus files and the
    event catalog (read only for a plan that names a focus or an event)."""
    from . import baked, event_steer, focus_steer

    index, tag = channel.index, args.tag
    watch = (args.player,) if args.player else ()
    baked.compile_plan({"rules": []}, tag, channel, watch)
    for read in (lambda: focus_steer.tree_files(index, tag), lambda: event_steer.catalog(index)):
        try:
            read()
        except Exception:  # noqa: BLE001
            pass


def read_live(args, channel) -> None:
    """What the helper's live install reads for this country whatever the plan says: the
    project and MIO files."""
    from . import mio, projects_raids

    index, tag = channel.index, args.tag
    for read in (lambda: projects_raids.live_mod_files(index, tag),
                 lambda: mio.live_mod_files(index, tag, {"rules": []})):
        try:
            read()
        except Exception:  # noqa: BLE001
            pass


def read_steer(args, channel) -> None:
    """steer_patch's copies for every LLM country's files, as the helpers' live installs ask
    for them. A copy is kept by file (the same for any set of countries), so the first helper,
    which asks for its own country's alone, finds them too; the last one asks for exactly this
    set."""
    from . import steer_patch

    tags = sorted({t.strip().upper() for t in (args.llm_tags or "").split(",") if t.strip()})
    if not tags:
        return
    kinds, plans = _kinds(args)
    steer_patch.generate_files(channel.index, tags, kinds or steer_patch.KINDS, [], plans)


def read_events(args, channel) -> None:
    """Every event file of the playset composed with no answer in it: what ``baked.install``
    writes for every file no plan answers, the same for every country."""
    from . import event_steer

    event_steer.mod_files(channel.index, {}, [], tags=())


READERS = {TEXTS: read_texts, COMPILE: read_compile, LIVE: read_live, EVENTS: read_events,
           STEER: read_steer}
#: How often a stage's results are offered to the cache before the stage is called done (each
#: try waits gencache.BUSY_WAIT_S for a bundle another process is writing).
FLUSH_TRIES = 6


def run(args, clock: Callable[[], float] = time.time) -> int:
    from . import gencache

    stages = [s for s in (args.stages or "").split(",") if s] or list(stages_for(args.tag))
    told = Stages(Path(args.stage_file) if args.stage_file else None, args.tag, stages, clock)
    if not gencache.enabled():
        told.close()
        return 0
    channel = None
    try:
        for stage in stages:
            told.begin(stage)
            try:
                if stage == INDEX:
                    channel = read_index(args)
                elif channel is None:
                    raise RuntimeError("no index")
                else:
                    READERS[stage](args, channel)
            except Exception as exc:  # noqa: BLE001 - the next stages may still be worth reading
                gencache.flush(FLUSH_TRIES)
                told.end(stage, f"{type(exc).__name__}: {exc}")
                if stage == INDEX:
                    return 1
                continue
            # written before the stage is called done: the process that waited for it reads them
            gencache.flush(FLUSH_TRIES)
            told.end(stage)
        if not told.state["error"]:
            key = marker_key(args.playset_hash, args.tag, args.start, stages)
            gencache.memo(KIND, key, lambda: {"at": clock(), "took": dict(told.state["took"])})
    finally:
        told.close()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="hoi4_harness.start_warmup", description=__doc__)
    parser.add_argument("--tag", required=True, type=lambda s: s if s == SHARED else s.upper())
    parser.add_argument("--game-dir", required=True)
    parser.add_argument("--mod", action="append", default=[])
    parser.add_argument("--start", default=None)
    parser.add_argument("--player", default=None, type=lambda s: s.upper())
    parser.add_argument("--llm-tags", default="")
    parser.add_argument("--stage-file", default=None)
    parser.add_argument("--stages", default="")
    parser.add_argument("--control", default=None)
    parser.add_argument("--decide", default=None)
    parser.add_argument("--command-route", default=None)
    parser.add_argument("--playset-hash", default=None)
    return run(parser.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
