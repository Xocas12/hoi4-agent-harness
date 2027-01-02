"""The live benchmark (#572): the LLM against the plain game AI over seeds, with no input.

``bench.py`` (#296) played through ``play --campaign`` and loaded saves by a menu walk; under
#568 no agent clicks, so that route cannot run. This one runs scenarios x arms x seeds:

1. the scenario's start save is copied into the rig's save folder as
   ``BENCH_<scenario>_s<seed>.hoi4`` with the seed written into its header (save_prep);
2. play-ai starts with ``--continue-save`` (the game loads it from its command line),
   ``--clock harness`` and ``--command-dll``, and the arm: ``--arm llm`` (the model plays the
   country), ``plain`` (no model and no plan: the game's own AI) or ``reflex`` (an empty plan:
   the mod's reflexes, no model);
3. once the game's pid is in the session's pids.json and the DLL gate has passed, the runner
   resumes the clock and sets the speed with ``hoi4-harness clock`` (the command DLL), then polls
   the game date by a DLL autosave and the autosave's header;
4. at the scenario's end date: the clock is paused, one more autosave is taken and copied into
   the run folder, and the game process is ended by its pid (play-ai then tidies the playset);
5. the start and end saves are scored (territory, divisions, factories, casualties, own and
   enemy capitulations, wars won), one row per run goes to ``results.jsonl``, and the report
   gives per scenario and arm the mean, standard deviation, range and n of each metric, and the
   llm and reflex arms' difference from plain with an interval.

Nothing here sends a key or a click: the game is started by play-ai, driven by the command
DLL (``hoi4-harness clock``), and stopped by its pid. docs/benchmark.md is the runbook.
"""

from __future__ import annotations

import json
import math
import re
import shutil
import statistics
import subprocess
import sys
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

from . import save_prep
from .shared_read import copy_shared, text_shared

ARMS = ("llm", "plain", "reflex")
#: The front micro arms (#734): the model plays the country with only the fronts in its hands
#: (``--control general,strategy=ai``), its front intents carried by steering alone (``steer``) or
#: by unit orders beside the steering (``micro``, ``micro=command``). Both are play-ai's ``llm``
#: arm with a control profile; ``plain`` is the game's AI with no model.
MICRO_ARMS = ("micro", "steer", "micro_free", "micro_conc")
ALL_ARMS = ARMS + MICRO_ARMS
#: arm -> (play-ai --arm, --control)
ARM_CONTROL = {"micro": ("llm", "general,strategy=ai,micro=command"),
               "steer": ("llm", "general,strategy=ai"),
               # #798: the same unit orders, posted once, with no hold pass after them
               "micro_free": ("llm", "general,strategy=ai,micro=command,nohold=micro"),
               # #923: the hold pass keeps force in the destination's sector, not on the state
               "micro_conc": ("llm", "general,strategy=ai,micro=command,conc=micro")}
BASE_ARM = "plain"
#: The control an arm without its own profile is run with: ``commander``, play-ai's default
#: before it became commander,micro=ai, so runs before and after compare.
PINNED_CONTROL = "commander"
#: Wall seconds a run waits for a game it did not start to close before it is skipped (the rig is
#: shared: another session's game must never be touched, and only one game runs on the PC).
RIG_WAIT_S = 3 * 3600.0
REPO = Path(__file__).resolve().parents[2]
SCENARIOS_FILE = Path(__file__).resolve().parent / "data" / "bench_live.json"
AUTOSAVE = "autosave.hoi4"

#: Metrics the report shows: the change from the start save for the counts, the end value for
#: the rest (casualties and capitulations are counted from the start of the run).
DELTA_METRICS = ("owned_states", "controlled_states", "controlled_provinces", "divisions", "mil",
                 "civ")
END_METRICS = ("own_casualties", "enemy_casualties", "enemy_capitulations", "own_capitulated",
               "wars_won",   # over the run (outcome())
               "casualty_ratio", "own_cut_off", "enemy_cut_off", "own_cut_off_max",
               "enemy_cut_off_max",   # the front's own measures (#734, FrontTracker)
               "sector_provinces")    # #923: ground won in the run's own sector (sector_delta)
#: Metrics scored on a sector of states (#923): a pair is scored on the first arm's sector.
SECTOR_METRICS = ("sector_provinces",)
#: Metrics whose values are fractions, shown with two decimals (#734): a casualty ratio of 0.94
#: is not "+1".
FINE_METRICS = ("casualty_ratio",)


def _p(metric_name: str) -> int:
    """Decimals for a metric's mean, interval and sd in the report."""
    return 2 if metric_name in FINE_METRICS else 1


@dataclass
class Scenario:
    key: str
    save: str                   # the start save: a text save, path or name in the source folder
    llm: str                    # the country the arm plays (never the save's player seat)
    end_date: str               # YYYY-MM-DD: every run of this scenario stops here
    start: str = "1939"         # play-ai --start (the bookmark the plans are made for)
    historical: bool | None = None   # None: the save's own setting
    speed: int = 5
    note: str = ""
    #: What the model is told before the game (play-ai ``--tell``), the same in every model arm.
    tell: str = ""


@dataclass
class Plan:
    scenarios: list[Scenario]
    arms: tuple[str, ...] = ARMS
    seeds: tuple[int, ...] = (1, 2, 3, 4, 5)


def load_plan(path: Path = SCENARIOS_FILE) -> Plan:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    scns = [Scenario(**row) for row in data["scenarios"]]
    arms = tuple(data.get("arms") or ARMS)
    bad = [a for a in arms if a not in ALL_ARMS]
    if bad:
        raise ValueError(f"unknown arm(s) {bad}: one of {', '.join(ALL_ARMS)}")
    return Plan(scns, arms, tuple(int(s) for s in data.get("seeds") or (1, 2, 3, 4, 5)))


@dataclass
class RigPaths:
    """Where the rig keeps the game and its user folder (C:/dev/hoi4-rehearse for rehearsals)."""

    user_dir: Path
    dll: Path
    game_dir: Path | None = None
    source_dir: Path | None = None      # where scenario saves named without a path are found

    @property
    def save_dir(self) -> Path:
        return Path(self.user_dir) / "save games"

    def source(self, scn: Scenario) -> Path:
        p = Path(scn.save)
        if p.is_absolute():
            return p
        return Path(self.source_dir or self.save_dir) / p


# --- the rig: how the runner touches the game (faked in tests) ------------------------------------


class Proc(Protocol):
    pid: int

    def poll(self) -> int | None: ...
    def terminate(self) -> None: ...
    def kill(self) -> None: ...


class Rig(Protocol):
    def spawn(self, argv: list[str], log: Path) -> Proc: ...
    def clock(self, *, session: Path, dll: Path, user_dir: Path, args: list[str]) -> bool: ...
    def alive(self, pid: int) -> bool: ...
    def games_since(self, wall: float) -> list[int]: ...
    def kill(self, pid: int) -> None: ...
    def now(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...


class RealRig:
    """play-ai as a child process, the clock through hoi4-harness clock (the command DLL), the
    game stopped by pid. No window is touched."""

    def spawn(self, argv: list[str], log: Path) -> Proc:
        log.parent.mkdir(parents=True, exist_ok=True)
        handle = open(log, "a", encoding="utf-8")   # noqa: SIM115 - kept open for the child's life
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.Popen(argv, stdout=handle, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=str(REPO), creationflags=flags)

    def clock(self, *, session: Path, dll: Path, user_dir: Path, args: list[str]) -> bool:
        """``hoi4-harness clock <args> --run <session>``: the engine's own command through the
        command DLL (clock.for_session), never a key."""
        cmd = [sys.executable, "-m", "hoi4_harness.cli", "clock", *args, "--run", str(session),
               "--command-dll", str(dll), "--user-dir", str(user_dir)]
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=120,
                                  cwd=str(REPO)).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def alive(self, pid: int) -> bool:
        from .session_pids import list_processes

        try:
            return any(p == pid for p, _created in list_processes())
        except Exception:  # noqa: BLE001 - unknown is treated as alive; the date poll decides
            return True

    def games_since(self, wall: float) -> list[int]:
        """hoi4.exe processes created at or after ``wall`` (a game play-ai started but never
        recorded in pids.json)."""
        from .session_pids import list_processes

        try:
            return [p for p, created in list_processes() if created >= wall - 5]
        except Exception:  # noqa: BLE001
            return []

    def games(self) -> list[int]:
        """Every hoi4.exe running on the PC (the rig gate)."""
        from .session_pids import list_processes

        try:
            return [p for p, _created in list_processes()]
        except Exception:  # noqa: BLE001 - unknown is not busy: the pid wait still guards the run
            return []

    def kill(self, pid: int) -> None:
        from .play_session import kill_pid

        kill_pid(pid)

    def now(self) -> float:
        return time.time()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


# --- one run ----------------------------------------------------------------------------------------


@dataclass
class Timing:
    gate_s: float = 90.0          # after the game's pid appears: the DLL's 60 s gate and the load
    pid_wait_s: float = 600.0     # play-ai's setup (plans for llm) and the game's start
    poll_s: float = 60.0          # one DLL autosave per poll to read the date
    near_days: int = 45           # this close to the end date: speed 3 and short polls
    near_speed: int = 3
    near_poll_s: float = 15.0
    min_poll_s: float = 5.0       # near the end, a poll is shortened to half the time the measured
                                  # pace needs to reach the end date, but never below this (#734)
    save_wait_s: float = 30.0     # the autosave is written after the ack: wait for the new file
    stall_s: float = 900.0        # no date change this long: one resume is posted (logged)
    run_cap_s: float = 12 * 3600.0
    exit_wait_s: float = 180.0    # play-ai's tidy-up after the game ends
    rig_wait_s: float = RIG_WAIT_S  # a game this run did not start: wait this long for it to close
    rig_poll_s: float = 60.0
    rig_gap_s: float = 300.0      # between two locked runs: the lock stays free this long (#734)
    clock_wait_s: float = 420.0   # the first resume is asked again this long while the save loads
    clock_retry_s: float = 15.0
    # #734: stop at the end date itself, not 0-9 days past it. Inside the end window the wait
    # between polls watches game.log's newest stamped hour; from exact_slow_days before the end
    # the game runs at speed 1 and is paused as soon as the log shows the end date.
    exact_end: bool = True
    exact_slow_days: int = 2
    exact_step_s: float = 0.5
    exact_speed_every_s: float = 5.0
    exact_cap_s: float = 600.0
    front_every_days: int = 15    # the front tracker's pockets read, every this many game days


def run_name(scn: Scenario, arm: str, seed: int) -> str:
    return f"{scn.key}-{arm}-s{seed}"


def play_ai_argv(scn: Scenario, arm: str, *, seat: str, save_name: str, rig: RigPaths,
                 runs: Path) -> list[str]:
    # an arm with no profile of its own runs the old play-ai default, named: play-ai's default
    # moved to commander,micro=ai, and a benchmark's arms must not move with it
    play_arm, control = ARM_CONTROL.get(arm, (arm, PINNED_CONTROL))
    argv = [sys.executable, "-m", "hoi4_harness.cli", "play-ai", "--me", seat, "--ai", scn.llm,
            "--arm", play_arm, "--new", "--start", scn.start, "--clock", "harness",
            # a benchmark's arms are compared as they always were: every turn holds the clock
            "--clock-hold", "pause",
            "--command-dll", str(Path(rig.dll).resolve()), "--continue-save", save_name,
            "--user-dir", str(Path(rig.user_dir).resolve()), "--hook-docs", "--vanilla",
            "--runs", str(Path(runs).resolve()),
            "--talk", "quiet", "--no-debrief"]
    argv += ["--control", control]
    if scn.tell and play_arm == "llm":
        argv += ["--tell", f"{scn.llm}:{scn.tell}"]
    if rig.game_dir:
        argv += ["--game-dir", str(Path(rig.game_dir).resolve())]
    return argv


def _pid_from(pids: Path) -> int | None:
    try:
        rows = json.loads(Path(pids).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    rows = rows if isinstance(rows, list) else rows.get("games") or []
    rows = [r for r in rows if isinstance(r, dict) and isinstance(r.get("pid"), int)]
    live = [r for r in rows if str(r.get("status", "")).lower() not in ("gone", "exited", "dead")]
    return live[-1]["pid"] if live else None


def _date_of(path: Path) -> str | None:
    from .rehearsal_grade import save_date

    return save_date(path) if Path(path).is_file() else None


class Unfinished(RuntimeError):
    """play-ai did not exit after its game ended, so its tidy-up (the playset put back) did not
    run: later runs would find a modded playset and a game maybe still running. The night stops."""


def _stamp(path: Path) -> tuple[int, int] | None:
    try:
        st = Path(path).stat()
    except OSError:
        return None
    return st.st_mtime_ns, st.st_size


def fresh_save(driver: Rig, clock: dict, autosave: Path, wait_s: float) -> bool:
    """Post a DLL autosave and wait until the file has been written again (the ack comes before
    the write). False when no new file came within ``wait_s``."""
    before = _stamp(autosave)
    if not driver.clock(**clock, args=["save"]):
        return False
    waited = 0.0
    while waited <= wait_s:
        now = _stamp(autosave)
        if now is not None and now != before:
            driver.sleep(2.0)                  # the game writes a temp file and renames it
            return _stamp(autosave) is not None
        driver.sleep(1.0)
        waited += 1.0
    return False


def watch_log(driver, game_log: Path, wait_s: float, stop_hour: int, step_s: float,
              read=None) -> bool | None:
    """Sleep up to ``wait_s`` in ``step_s`` steps, watching game.log's newest stamped game hour
    (``watch.log_hour``). True as soon as it reaches ``stop_hour``; False when the wait ran out
    first; None, at once and without sleeping, when the log shows no hour (the caller keeps its
    old timing)."""
    from .watch import log_hour

    read = read or log_hour
    waited = 0.0
    while True:
        hour = read(game_log)
        if hour is None and waited == 0.0:
            return None
        if hour is not None and hour >= stop_hour:
            return True
        if waited >= wait_s:
            return False
        driver.sleep(step_s)
        waited += step_s


def _days_between(a: str, b: str) -> int:
    from .game_calendar import days_between

    return days_between(a, b)


#: The shared rig's lock (C:/dev/hoi4-rehearse/RIG.lock): one session launches at a time. It is
#: created atomically before anything in the rig is touched and removed once play-ai has tidied up.
LOCK_NAME = "RIG.lock"
LOCK_ROLE = "micro"


def lock_path(rig: RigPaths) -> Path:
    return Path(rig.user_dir).parent / LOCK_NAME


def take_lock(path: Path, driver, timing: Timing, log: Callable[[str], None], name: str) -> bool:
    """Create ``path`` atomically (O_CREAT | O_EXCL), waiting up to ``timing.rig_wait_s`` while
    another session holds it. False when it never came free."""
    import os

    waited, told = 0.0, False
    while True:
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if waited >= timing.rig_wait_s:
                return False
            if not told:
                try:
                    held = path.read_text(encoding="utf-8", errors="replace").strip()
                except OSError:
                    held = "?"
                log(f"bench-live {name}: the rig is locked ({held}); waiting")
                told = True
            driver.sleep(timing.rig_poll_s)
            waited += timing.rig_poll_s
            continue
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(f"{LOCK_ROLE} {time.strftime('%Y-%m-%dT%H:%M:%S')} bench-live {name} runner "
                     f"{os.getpid()}\n")
        return True


def note_lock(path: Path, pid: int) -> None:
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"play-ai {pid}\n")
    except OSError:
        pass


def drop_lock(path: Path) -> None:
    try:
        Path(path).unlink()
    except OSError:
        pass


def rig_free(driver, timing: Timing, log: Callable[[str], None], name: str) -> bool:
    """True when no hoi4.exe runs on the PC (``driver.games()``), waiting up to
    ``timing.rig_wait_s`` for one to close. The rig is shared: a game this runner did not start is
    another session's, never touched, and only one game can run at a time. A driver without
    ``games`` (the old fakes) has no gate."""
    games = getattr(driver, "games", None)
    if games is None:
        return True
    waited, told = 0.0, False
    while True:
        busy = games()
        if not busy:
            return True
        if waited >= timing.rig_wait_s:
            return False
        if not told:
            log(f"bench-live {name}: a game this runner did not start is running (pid "
                f"{', '.join(map(str, busy))}); waiting for it to close")
            told = True
        driver.sleep(timing.rig_poll_s)
        waited += timing.rig_poll_s


def _run_one(scn: Scenario, arm: str, seed: int, *, rig: RigPaths, runs_root: Path, driver: Rig,
            timing: Timing | None = None, scorer: Callable[..., dict] | None = None,
            log: Callable[[str], None] = print, on_spawn=None) -> dict:
    """One scenario, one arm, one seed. Returns the result row, also appended to results.jsonl.
    A run that does not reach its end date is a row with ``status`` saying why and no score.
    Raises Unfinished when play-ai had to be terminated (its tidy-up did not run)."""
    timing = timing or Timing()
    scorer = scorer or score_save
    name = run_name(scn, arm, seed)
    runs_root = Path(runs_root).resolve()
    run_dir = runs_root / name
    run_dir.mkdir(parents=True, exist_ok=True)
    row: dict = {"key": scn.key, "arm": arm, "seed": seed, "country": scn.llm, "end_date": scn.end_date,
                 "run": name, "started": time.strftime("%Y-%m-%d %H:%M"), "commit": _commit(), "nudges": 0}
    if not rig_free(driver, timing, log, name):
        return _finish(row, run_dir, "the rig was busy: a game this runner did not start was running",
                       log)
    source = rig.source(scn)
    try:
        head = save_prep.header(save_prep.read_text_save(source)[:save_prep.HEAD_SCAN])
        seat = head.get("player") or ""
        if not seat or seat == scn.llm:
            raise save_prep.SaveRefused(f"{source.name}: its player seat is {seat or 'unknown'}; the "
                                        f"arm's country {scn.llm} must be another (a player seat is "
                                        "never AI-run)")
        save_name = f"BENCH_{scn.key}_s{seed}.hoi4"
        start_save = rig.save_dir / save_name
        save_prep.prepare(source, start_save, historical=scn.historical, seed=seed)
        # a new file, never a write into an old one: run folders' start saves may be hard links
        # to one copy per seed (disk guard, #734)
        (run_dir / "start.hoi4").unlink(missing_ok=True)
        copy_shared(start_save, run_dir / "start.hoi4")
        wars_base = run_dir / "start.hoi4"
    except (OSError, save_prep.SaveRefused) as exc:
        return _finish(row, run_dir, f"start save: {exc}", log)
    row["seat"] = seat
    argv = play_ai_argv(scn, arm, seat=seat, save_name=save_name, rig=rig, runs=run_dir / "session")
    (run_dir / "argv.json").write_text(json.dumps(argv, indent=1), encoding="utf-8")
    session = run_dir / "session" / f"play-{seat.lower()}-vs-{scn.llm.lower()}"
    stale = session / "pids.json"
    if stale.is_file():
        # a run tried before in this folder: its dead game's pid must not be read as this one's
        shutil.move(str(stale), str(run_dir / f"pids.before-{int(time.time())}.json"))
    autosave = rig.save_dir / AUTOSAVE
    if autosave.is_file():
        # The last game's autosave would read as this run's date: kept aside in the run folder.
        shutil.move(str(autosave), str(run_dir / "autosave.before.hoi4"))
    log(f"bench-live {name}: starting play-ai ({save_name}, to {scn.end_date})")
    if not rig_free(driver, Timing(**{**timing.__dict__, "rig_wait_s": 0.0}), log, name):
        # checked again right before the launch: a game started since the first look
        return _finish(row, run_dir, "the rig was busy at launch: a game this runner did not start",
                       log)
    wall0 = time.time()
    proc = driver.spawn(argv, run_dir / "play-ai.out")
    if on_spawn is not None:
        on_spawn(proc.pid)
    t0 = driver.now()
    pid = None
    wars = WarTracker(scn.llm)
    wars.baseline(wars_base)
    front = FrontTracker(scn.llm, rig.game_dir, every_days=timing.front_every_days)
    try:
        while pid is None:
            pid = _pid_from(session / "pids.json")
            if pid is None:
                if proc.poll() is not None:
                    return _finish(row, run_dir, "play-ai exited before the game started", log)
                if driver.now() - t0 > timing.pid_wait_s:
                    for stray in driver.games_since(wall0):
                        driver.kill(stray)
                    return _finish(row, run_dir, "no game pid in pids.json", log)
                driver.sleep(5.0)
        row["game_pid"] = pid
        driver.sleep(timing.gate_s)
        clock = dict(session=session, dll=Path(rig.dll).resolve(), user_dir=Path(rig.user_dir).resolve())
        # A 1942 save takes minutes to load after the pid appears: the DLL is not in the game yet
        # (the clock is refused), so the first resume is asked again until clock_wait_s (#734).
        waited, ok = 0.0, False
        while True:
            ok = driver.clock(**clock, args=["resume"]) and driver.clock(
                **clock, args=["speed", str(scn.speed)])
            if ok or waited >= timing.clock_wait_s or not driver.alive(pid):
                break
            row["clock_retries"] = row.get("clock_retries", 0) + 1
            driver.sleep(timing.clock_retry_s)
            waited += timing.clock_retry_s
        if not ok:
            return _finish(row, run_dir, "the command DLL did not take resume/speed", log, kill=(driver, pid))
        date, changed, near = None, driver.now(), False
        pace = None   # game days per wall second, from the last two dates seen (#734)
        from .watch import game_hour

        game_log = Path(rig.user_dir) / "logs" / "game.log"
        end_hour = game_hour(scn.end_date)
        exact = bool(getattr(timing, "exact_end", False)) and end_hour is not None
        row["end_rule"] = "exact" if exact else "poll"
        while True:
            if not driver.alive(pid):
                return _finish(row, run_dir, f"the game exited at {date}", log)
            if driver.now() - t0 > timing.run_cap_s:
                return _finish(row, run_dir, f"wall cap reached at {date}", log, kill=(driver, pid))
            began = driver.now()
            got = _date_of(autosave) if fresh_save(driver, clock, autosave, timing.save_wait_s) else None
            if got:
                wars.update(autosave)
                if not near:
                    # The pockets read takes seconds on a 1942 save, and the game runs meanwhile:
                    # none inside the end window, where the end save's own read is forced (#734).
                    front.update(autosave, got)
            if got and got != date:
                if date and driver.now() > changed:
                    pace = _days_between(date, got) / (driver.now() - changed)
                date, changed = got, driver.now()
            elif driver.now() - changed > timing.stall_s:
                # A hold the model forgot, or a load that came up paused: one resume, counted.
                driver.clock(**clock, args=["resume"])
                row["nudges"] += 1
                changed = driver.now()
            if date and date >= scn.end_date:
                break
            if date and _days_between(date, scn.end_date) <= timing.near_days:
                # Close to the end: slower, polled often, so every run stops within a few days of
                # it. Posted on every poll: the llm arm's model may set its own speed meanwhile.
                near = driver.clock(**clock, args=["speed", str(timing.near_speed)]) or near
            wait = timing.near_poll_s if near else timing.poll_s
            if near and pace and pace > 0:
                # A plain arm at speed 3 still covers days in one 15 s poll: aim at half way to
                # the end date, so it stops within a day or two of it like the slower arms.
                # The poll's own work (the save, the reads) runs on game time too.
                left, work = _days_between(date, scn.end_date), driver.now() - began
                wait = max(timing.min_poll_s, min(wait, 0.5 * left / pace - work))
            if exact and near:
                slow = end_hour - 24 * timing.exact_slow_days
                hit = watch_log(driver, game_log, wait, slow, timing.exact_step_s)
                if hit:
                    # the last days at speed 1, paused on the first line of the end date; the
                    # speed is posted again now and then, since an llm arm may set its own
                    row["exact_slow_at"] = driver.now() - t0
                    spent = 0.0
                    while spent < timing.exact_cap_s and driver.alive(pid):
                        driver.clock(**clock, args=["speed", "1"])
                        got = watch_log(driver, game_log, timing.exact_speed_every_s, end_hour,
                                        timing.exact_step_s)
                        spent += timing.exact_speed_every_s
                        if got is not False:
                            break
                    break
                if hit is None:
                    driver.sleep(wait)
                continue
            driver.sleep(wait)
        driver.clock(**clock, args=["pause"])
        end = run_dir / "end.hoi4"
        if fresh_save(driver, clock, autosave, timing.save_wait_s):
            copy_shared(autosave, end)
        else:
            copy_shared(autosave, end)         # the last poll's save, already past the end date
            row["end_save_note"] = "no fresh save after the pause: the last poll's"
        row["end_save_date"] = _date_of(end)
        row["overshoot_days"] = _days_between(scn.end_date, row["end_save_date"]) \
            if row["end_save_date"] else None
        driver.kill(pid)
        _copy_logs(rig, run_dir)
        try:
            wars.update(end)
            front.update(end, row["end_save_date"] or "", force=True)
            kw = {"layer": front.layer()} if scorer is score_save else {}
            row["start"] = scorer(run_dir / "start.hoi4", scn.llm, **kw)
            row["end"] = scorer(end, scn.llm, also=tuple(sorted(wars.ever)), **kw)
            row.update(outcome(scn.llm, row["start"], row["end"], wars))
            row.update(front.result())
            row["sector"] = sector_of(run_dir, scn.llm, front.layer())
        except Exception as exc:  # noqa: BLE001 - an unreadable save costs this run, not the night
            return _finish(row, run_dir, f"scoring failed: {type(exc).__name__}: {exc}", log)
        row["status"] = "ok"
        row["wall_s"] = round(driver.now() - t0, 1)
        _append(runs_root, row)
        log(f"bench-live {name}: done at {row['end_save_date']} in {row['wall_s']:.0f} s")
        return row
    finally:
        deadline = driver.now() + timing.exit_wait_s
        while proc.poll() is None and driver.now() < deadline:
            driver.sleep(5.0)
        if proc.poll() is None:
            proc.terminate()
            if sys.exc_info()[0] is not None:
                raise                          # the run's own error first; the night stops on it
            raise Unfinished(f"{name}: play-ai did not exit within {timing.exit_wait_s:.0f} s of its "
                             "game ending and was terminated, so the playset was not put back")


def run_one(scn: Scenario, arm: str, seed: int, *, rig: RigPaths, runs_root: Path, driver: Rig,
            timing: Timing | None = None, scorer: Callable[..., dict] | None = None,
            log: Callable[[str], None] = print, lock: bool = False) -> dict:
    """One scenario, one arm, one seed (``_run_one``). With ``lock`` the shared rig's lock is taken
    first (waiting while another session holds it) and dropped once play-ai has tidied up, so the
    rig is held for one arm at a time. A play-ai that did not tidy up (Unfinished) keeps the lock:
    the playset is not back, and nobody else should launch on it."""
    timing = timing or Timing()
    if not lock:
        return _run_one(scn, arm, seed, rig=rig, runs_root=runs_root, driver=driver, timing=timing,
                        scorer=scorer, log=log)
    path, name = lock_path(rig), run_name(scn, arm, seed)
    if not take_lock(path, driver, timing, log, name):
        run_dir = Path(runs_root).resolve() / name
        run_dir.mkdir(parents=True, exist_ok=True)
        row = {"key": scn.key, "arm": arm, "seed": seed, "run": name, "nudges": 0}
        return _finish(row, run_dir, "the rig lock was held by another session", log)
    try:
        row = _run_one(scn, arm, seed, rig=rig, runs_root=runs_root, driver=driver, timing=timing,
                       scorer=scorer, log=log, on_spawn=lambda pid: note_lock(path, pid))
    except Unfinished:
        log(f"bench-live {name}: the rig lock {path} is kept: play-ai did not tidy up")
        raise
    except BaseException:
        drop_lock(path)
        raise
    drop_lock(path)
    return row


def _finish(row: dict, run_dir: Path, why: str, log, *, kill=None) -> dict:
    if kill is not None:
        driver, pid = kill
        driver.kill(pid)
    row["status"] = why
    _append(run_dir.parent, row)
    log(f"bench-live {row['run']}: NOT SCORED: {why}")
    return row


def _append(runs_root: Path, row: dict) -> None:
    with open(Path(runs_root) / "results.jsonl", "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _copy_logs(rig: RigPaths, run_dir: Path) -> None:
    for name in ("game.log", "error.log"):
        src = Path(rig.user_dir) / "logs" / name
        if src.is_file():
            shutil.copyfile(src, run_dir / name)


def _commit() -> str | None:
    try:
        out = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def run_all(plan: Plan, *, rig: RigPaths, runs_root: Path, driver: Rig | None = None,
            only: Iterable[str] = (), timing: Timing | None = None, scorer=None,
            log: Callable[[str], None] = print, lock: bool = False) -> list[dict]:
    """Every scenario x arm x seed not yet in results.jsonl with status ok, seeds outermost so
    a night cut short still has every arm of the first seeds."""
    driver = driver or RealRig()
    done = {(r["key"], r["arm"], r["seed"]) for r in read_results(runs_root) if r.get("status") == "ok"}
    # A run that raises anything else (a bug) is not caught: it is not a result to record.
    keys = set(only)
    rows = []
    ran = False
    for seed in plan.seeds:
        for scn in plan.scenarios:
            if keys and scn.key not in keys:
                continue
            for arm in plan.arms:
                if (scn.key, arm, seed) in done:
                    continue
                if lock and ran:
                    # The lock was dropped a moment ago: leave it free a while, so a session
                    # waiting on it (another agent's soak) gets a turn between arms.
                    driver.sleep(timing.rig_gap_s if timing else Timing().rig_gap_s)
                ran = True
                try:
                    rows.append(run_one(scn, arm, seed, rig=rig, runs_root=runs_root, driver=driver,
                                        timing=timing, scorer=scorer, log=log, lock=lock))
                except Unfinished as exc:
                    # The playset was not put back: the next run would refuse to start or start
                    # on a modded playset. Stop the night and say so.
                    log(f"bench-live: STOPPED: {exc}. Put the playset back (play-ai's restore "
                        "command in its output) before running again.")
                    # The run's own row is already written; this one marks the stop, as a
                    # "stopped" row that the report lists but does not count as a run.
                    _append(Path(runs_root).resolve(), {"key": scn.key, "arm": arm, "seed": seed,
                                                        "run": run_name(scn, arm, seed), "stop": str(exc)})
                    rows.append({"run": run_name(scn, arm, seed), "status": f"stopped: {exc}"})
                    return rows
    return rows


# --- scoring --------------------------------------------------------------------------------------------


class WarTracker:
    """The country's wars as the run's autosaves show them, one read per poll: every country it
    was at war with at any poll, and each war's casualties at their highest. A war ended by peace
    leaves the end save's ``war_relation`` blocks, so the end save alone would lose its dead."""

    def __init__(self, tag: str):
        self.tag = tag.upper()
        self.ever: set[str] = set()
        self.casualties: dict[str, tuple[float, float]] = {}
        self.last: set[str] = set()
        #: each war's casualties in the start save (#734): a run that starts at war counts only
        #: what fell during the run. A war that began during the run starts at 0.
        self.base: dict[str, tuple[float, float]] = {}

    def baseline(self, save: Path) -> None:
        from .front_eval import war_casualties

        try:
            text = text_shared(Path(save))       # a save: never in the game's way (#1554)
        except OSError:
            return
        self.base = {k: (float(a), float(b)) for k, (a, b) in war_casualties(text, self.tag).items()}

    def during(self) -> dict[str, tuple[float, float]]:
        """Each war's casualties over the run: its highest reading less the start save's."""
        out = {}
        for enemy, (own, theirs) in self.casualties.items():
            b = self.base.get(enemy, (0.0, 0.0))
            out[enemy] = (max(0.0, own - b[0]), max(0.0, theirs - b[1]))
        return out

    def update(self, save: Path) -> None:
        from .front_eval import war_casualties

        try:
            text = text_shared(Path(save))
        except OSError:
            return
        now = war_casualties(text, self.tag)
        self.last = set(now)
        self.ever |= self.last
        for enemy, (own, theirs) in now.items():
            old = self.casualties.get(enemy, (0.0, 0.0))
            self.casualties[enemy] = (max(old[0], own), max(old[1], theirs))


def _layer_for(game_dir):
    """The map of the install, or None (no install named, or it cannot be read)."""
    if not game_dir:
        return None
    try:
        from .mapdata import MapLayer, Playset

        return MapLayer.load(Playset(Path(game_dir)))
    except Exception:  # noqa: BLE001 - the front measures are extra: a run is scored without them
        return None


def cut_off(path: Path, tag: str, layer) -> tuple[int, int]:
    """``(own, enemy)`` divisions standing in a pocket in the save: land a side controls that no
    path over its own (and its allies') land reaches a capital or a port from (pockets.py, the
    same reading the brief gives the model)."""
    from . import pockets
    from .world import allies_of, read_world

    world = read_world(Path(path), tag, layer=layer)
    me = world.countries.get(tag)
    if me is None:
        return 0, 0
    friends = {tag} | set(allies_of(world, tag))
    enemies = set(world.enemies) - {t for t, c in world.countries.items()
                                    if getattr(c, "capitulated", False)}
    caps = {t: getattr(c, "capital", None) for t, c in world.countries.items()}
    own_divs = list(me.divisions)
    foe_divs = [d for t in enemies if t in world.countries for d in world.countries[t].divisions]
    mine = pockets.theatre_for(world, layer, friends, own_divs,
                               {caps[t] for t in friends if caps.get(t)})
    foe = pockets.theatre_for(world, layer, enemies, foe_divs,
                              {caps[t] for t in enemies if caps.get(t)})
    return (sum(p.divisions for p in pockets.find_pockets(mine, layer)),
            sum(p.divisions for p in pockets.find_pockets(foe, layer)))


class FrontTracker:
    """The front's measures over a run (#734): divisions in pockets, own and enemy, read from an
    autosave every ``every_days`` game days and at the end, and the most seen at any read."""

    def __init__(self, tag: str, game_dir=None, *, every_days: int = 15, read=cut_off, layer=None):
        self.tag, self.game_dir, self.every_days, self.read = tag.upper(), game_dir, every_days, read
        self._layer = layer
        self._loaded = layer is not None
        self.last_date: str | None = None
        self.reads: list[tuple[str, int, int]] = []
        self.error = ""

    def layer(self):
        if not self._loaded:
            self._layer, self._loaded = _layer_for(self.game_dir), True
        return self._layer

    def update(self, save: Path, date: str, *, force: bool = False) -> None:
        if not date or (not force and self.last_date
                        and _days_between(self.last_date[:10], date[:10]) < self.every_days):
            return
        layer = self.layer()
        if layer is None:
            self.error = "no map: the install was not named or could not be read"
            return
        try:
            own, enemy = self.read(Path(save), self.tag, layer)
        except Exception as exc:  # noqa: BLE001 - a bad read costs this measure, not the run
            self.error = f"{type(exc).__name__}: {exc}"
            return
        self.last_date = date
        self.reads.append((date, int(own), int(enemy)))

    def result(self) -> dict:
        if not self.reads:
            return {"front_note": self.error or "no pockets read"} if self.error else {}
        _d, own, enemy = self.reads[-1]
        out = {"own_cut_off": own, "enemy_cut_off": enemy,
               "own_cut_off_max": max(r[1] for r in self.reads),
               "enemy_cut_off_max": max(r[2] for r in self.reads), "front_reads": len(self.reads)}
        if self.error:
            out["front_note"] = self.error
        return out


def fought_status(text: str, owned: dict[str, int], tags: Iterable[str]) -> dict[str, str]:
    """For each country fought, read straight from the save (never through read_world's capped
    country list): ``gone`` when it owns no state (annexed), ``capitulated`` when its block has
    ``diplomacy={ capitulated=yes }``, ``unread`` when no block is found, else ``standing``. A
    country puppeted after its peace reads as standing (not counted as beaten)."""
    from .adapters.savegame import country_block
    from .world import _capitulated

    out = {}
    for tag in tags:
        if not owned.get(tag):
            out[tag] = "gone"
            continue
        block = country_block(text, tag)
        out[tag] = "unread" if block is None else "capitulated" if _capitulated(block) else "standing"
    return out


def score_save(path: Path, tag: str, also: tuple[str, ...] = (), layer=None) -> dict:
    """What decides a war, from one text save: states owned and controlled, divisions, factories,
    the enemies at war, own capitulation, and how each of ``also`` (the countries it fought)
    stands (fought_status)."""
    from collections import Counter

    from .adapters.savegame import read_text
    from .world import read_world

    tag = tag.upper()
    world = read_world(Path(path), tag, layer=layer) if layer is not None else read_world(Path(path), tag)
    own = world.countries.get(tag)
    factories = world.factories(tag)
    owned = Counter(st.owner for st in world.states.values())
    return {
        "date": world.date,
        "owned_states": owned.get(tag, 0),
        "controlled_states": sum(1 for st in world.states.values() if (st.controller or st.owner) == tag),
        "divisions": len(own.divisions) if own is not None else 0,
        # ground at province grain: a front that moves inside its states shows here (#734)
        **({"controlled_provinces": sum(1 for p, prov in layer.provinces.items()
                                        if prov.kind == "land" and world.controller_of(p, layer) == tag)}
           if layer is not None else {}),
        # by state, for the sector score (#923): any run's sector can be scored on any save
        **({"state_provinces": state_provinces(world, layer, tag)}
           if layer is not None and hasattr(layer, "state_of") else {}),
        "civ": factories.get("civ", 0), "mil": factories.get("mil", 0),
        "capitulated": bool(getattr(own, "capitulated", False)),
        "enemies": sorted(world.enemies),
        "fought": fought_status(read_text(Path(path)), owned, also) if also else {},
    }


def state_provinces(world, layer, tag: str) -> dict[str, int]:
    """``{state id: land provinces of it ``tag`` controls}``, for the states where it controls
    any (#923). Keys are strings: the row is JSON."""
    from collections import Counter

    got = Counter(layer.state_of(p) for p, prov in layer.provinces.items()
                  if prov.kind == "land" and world.controller_of(p, layer) == tag)
    return {str(s): n for s, n in sorted(got.items(), key=lambda kv: str(kv[0])) if s is not None}


#: A move intent's words in micro_decisions.jsonl (front_intent.Intent.words).
_INTENT_TO = re.compile(r"\bto state (\d+)")


def sector_of(run_dir: Path, tag: str, layer) -> list[int]:
    """The states of the run's sector (#923): the destination of every move or pull back the
    model gave (its ``intent`` rows in micro_decisions.jsonl) and the states bordering them.
    Empty for a run with no intent (plain)."""
    dests: set[int] = set()
    for f in Path(run_dir).glob(f"session/*/{tag.lower()}/micro_decisions.jsonl"):
        for line in f.read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("what") == "intent" and (m := _INTENT_TO.search(str(row.get("words", "")))):
                dests.add(int(m.group(1)))
    out = set(dests)
    states = getattr(layer, "states", {}) or {}
    for s in dests:
        for p in getattr(states.get(s), "provinces", None) or ():
            for n in layer.neighbours(p):
                st = layer.state_of(n)
                if st is not None:
                    out.add(int(st))
    return sorted(out)


def sector_delta(row: dict, sector) -> float | None:
    """Provinces gained (lost: negative) inside ``sector`` between the row's start and end saves
    (#923). None when the sector is empty or a save has no state breakdown."""
    if not sector:
        return None
    start = (row.get("start") or {}).get("state_provinces")
    end = (row.get("end") or {}).get("state_provinces")
    if start is None or end is None:
        return None
    return float(sum(end.get(str(s), 0) - start.get(str(s), 0) for s in sector))


def outcome(tag: str, start: dict, end: dict, wars: WarTracker) -> dict:
    """From the saves and the run's war record (not game.log, whose capitulation lines the mod
    writes only for a country it marks, so never in the plain arm):

    * ``enemy_capitulations``: countries it fought that ended capitulated or gone (annexed);
    * ``wars_won``: those of them it is no longer at war with, while it stands itself;
    * ``own_capitulated``; ``own_casualties`` / ``enemy_casualties``: each war's highest reading
      over the run, summed."""
    during = wars.during() if hasattr(wars, "during") else wars.casualties
    own_dead = sum(a for a, _b in during.values())
    enemy_dead = sum(b for _a, b in during.values())
    fought = end.get("fought") or {}
    beaten = sorted(t for t, how in fought.items() if how in ("capitulated", "gone"))
    standing = not end.get("capitulated")
    at_war = set(end.get("enemies") or ())
    return {
        "enemies_fought": sorted(wars.ever),
        "capitulated_enemies": beaten,
        "enemy_capitulations": len(beaten),
        "wars_won": len([t for t in beaten if t not in at_war]) if standing else 0,
        "own_capitulated": int(not standing),
        "own_casualties": round(own_dead),
        "enemy_casualties": round(enemy_dead),
        # enemy losses per own loss over the run's wars (#734); None with no own loss
        "casualty_ratio": round(enemy_dead / own_dead, 3) if own_dead else None,
    }


# --- the report -----------------------------------------------------------------------------------------


def read_results(runs_root: Path) -> list[dict]:
    path = Path(runs_root) / "results.jsonl"
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def metric(row: dict, name: str) -> float | None:
    if name in SECTOR_METRICS:
        return sector_delta(row, row.get("sector"))
    start, end = row.get("start") or {}, row.get("end") or {}
    if name in DELTA_METRICS:
        if name in start and name in end:
            return float(end[name]) - float(start[name])
        return None
    value = row.get(name)
    return None if value is None else float(value)


@dataclass
class Stats:
    n: int
    mean: float
    sd: float
    lo: float
    hi: float
    values: list[float] = field(default_factory=list)


def stats(values: list[float]) -> Stats | None:
    if not values:
        return None
    sd = statistics.stdev(values) if len(values) > 1 else 0.0
    return Stats(len(values), statistics.fmean(values), sd, min(values), max(values), list(values))


#: Two-sided 95% t quantiles by whole degrees of freedom.
_T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262,
        10: 2.228, 11: 2.201, 12: 2.179, 13: 2.160, 14: 2.145, 15: 2.131, 16: 2.120, 17: 2.110,
        18: 2.101, 19: 2.093, 20: 2.086, 25: 2.060, 30: 2.042, 40: 2.021, 60: 2.000, 120: 1.980}


def t95(df: float) -> float:
    """The quantile for the whole df at or below ``df`` (a Welch df is fractional): rounding down
    widens the interval, never narrows it."""
    if df < 1:
        return float("inf")
    below = [k for k in _T95 if k <= df]
    return _T95[max(below)] if df < 200 else 1.96


def difference(a: Stats, b: Stats) -> tuple[float, float, float] | None:
    """mean(a) - mean(b) with a Welch 95% interval. None with fewer than two runs on a side (no
    variance to read: one run per arm is an anecdote)."""
    if a.n < 2 or b.n < 2:
        return None
    va, vb = a.sd ** 2 / a.n, b.sd ** 2 / b.n
    d = a.mean - b.mean
    se = math.sqrt(va + vb)
    if se == 0:
        return None                        # no spread on either side: no interval to claim
    df = (va + vb) ** 2 / ((va ** 2) / (a.n - 1) + (vb ** 2) / (b.n - 1))
    h = t95(df) * se
    return d, d - h, d + h


def report(rows: list[dict]) -> str:
    stops = [r for r in rows if "stop" in r]
    rows = [r for r in rows if "stop" not in r]
    ok = [r for r in rows if r.get("status") == "ok"]
    out = ["# Live benchmark", "",
           f"{len(ok)} scored run(s) of {len(rows)}; not scored: "
           + (", ".join(f"{r['run']} ({r.get('status')})" for r in rows if r.get("status") != "ok")
              or "none"), ""]
    out += [f"STOPPED after {r['run']}: {r['stop']}" for r in stops] + ([""] if stops else [])
    metrics = DELTA_METRICS + END_METRICS
    for key in sorted({r["key"] for r in ok}):
        mine = [r for r in ok if r["key"] == key]
        arms = [a for a in ALL_ARMS if any(r["arm"] == a for r in mine)]
        commits = sorted({str(r.get("commit")) for r in mine})
        out += [f"## {key}", "", f"commits: {', '.join(commits)}"
                + (" (MIXED: compare with care)" if len(commits) > 1 else ""), "",
                "Per arm: mean, sd, [min..max], n. Counts are the change from the start save.", "",
                "| metric | " + " | ".join(arms) + " |", "|---|" + "---|" * len(arms)]
        table = {}
        for m in metrics:
            cells = []
            for arm in arms:
                st = stats([v for r in mine if r["arm"] == arm and (v := metric(r, m)) is not None])
                table[(m, arm)] = st
                k, e = _p(m), _p(m) - 1
                cells.append("-" if st is None else
                             f"{st.mean:+.{k}f}, sd {st.sd:.{k}f}, [{st.lo:+.{e}f}..{st.hi:+.{e}f}], "
                             f"n={st.n}")
            out.append(f"| {m} | " + " | ".join(cells) + " |")
        out += ["", f"Difference from {BASE_ARM} (mean, Welch 95% interval; '-' with under 2 runs a side "
                "or no spread on either):",
                "", "| metric | " + " | ".join(a for a in arms if a != BASE_ARM) + " |",
                "|---|" + "---|" * len([a for a in arms if a != BASE_ARM])]
        for m in metrics:
            cells = []
            for arm in arms:
                if arm == BASE_ARM:
                    continue
                a, b = table.get((m, arm)), table.get((m, BASE_ARM))
                d = difference(a, b) if a and b else None
                k = _p(m)
                cells.append("-" if d is None else f"{d[0]:+.{k}f} [{d[1]:+.{k}f}, {d[2]:+.{k}f}]")
            out.append(f"| {m} | " + " | ".join(cells) + " |")
        out.append("")
        out += paired_lines(mine, metrics)
    return "\n".join(out)


#: The comparisons made seed by seed: each seed's arms start from the same save (#734).
PAIRS = (("micro", "steer"), ("micro", "plain"), ("steer", "plain"), ("micro_free", "micro"),
         ("micro_free", "steer"), ("micro_free", "plain"), ("micro_conc", "micro"),
         ("micro_conc", "plain"), ("llm", "plain"), ("reflex", "plain"))


def paired(rows: list[dict], arm: str, other: str, name: str) -> tuple[list[float], Stats | None]:
    """Per seed with both arms scored, ``metric(arm) - metric(other)``, and their statistics. A
    sector metric scores both runs on ``arm``'s sector (#923): the plain AI has none of its own."""
    by = {(r["arm"], r["seed"]): r for r in rows if r.get("status") == "ok"}
    diffs = []
    for (a, seed), row in sorted(by.items(), key=lambda kv: str(kv[0])):
        if a != arm or (other, seed) not in by:
            continue
        if name in SECTOR_METRICS:
            x, y = sector_delta(row, row.get("sector")), sector_delta(by[(other, seed)], row.get("sector"))
        else:
            x, y = metric(row, name), metric(by[(other, seed)], name)
        if x is not None and y is not None:
            diffs.append(x - y)
    return diffs, stats(diffs)


def paired_lines(rows: list[dict], metrics) -> list[str]:
    """The seed-paired table: mean difference, a 95% t interval over the seeds, and how many
    seeds came out above, equal and below. '-' with under 2 pairs or no spread."""
    present = {r["arm"] for r in rows if r.get("status") == "ok"}
    pairs = [(a, b) for a, b in PAIRS if a in present and b in present]
    if not pairs:
        return []
    out = ["Paired by seed (each seed's arms start from the same save): mean difference, 95% t "
           "interval over the seeds, seeds above/equal/below.", "",
           "| metric | " + " | ".join(f"{a} - {b}" for a, b in pairs) + " |",
           "|---|" + "---|" * len(pairs)]
    for m in metrics:
        cells = []
        for a, b in pairs:
            diffs, st = paired(rows, a, b, m)
            if st is None:
                cells.append("-")
                continue
            tally = (f"{sum(d > 0 for d in diffs)}/{sum(d == 0 for d in diffs)}/"
                     f"{sum(d < 0 for d in diffs)}")
            k = _p(m)
            if st.n < 2 or st.sd == 0:
                cells.append(f"{st.mean:+.{k}f} (n={st.n}, {tally})")
                continue
            h = t95(st.n - 1) * st.sd / math.sqrt(st.n)
            cells.append(f"{st.mean:+.{k}f} [{st.mean - h:+.{k}f}, {st.mean + h:+.{k}f}] "
                         f"(n={st.n}, {tally})")
        out.append(f"| {m} | " + " | ".join(cells) + " |")
    out.append("")
    return out


# --- the command line --------------------------------------------------------------------------------

USAGE = """The live benchmark (#572): scenarios x arms x seeds, unattended, with no input.

    hoi4-harness bench-live plan   --rig C:/dev/hoi4-rehearse [--scenarios FILE]
    hoi4-harness bench-live run    --rig C:/dev/hoi4-rehearse --dll <built llmb_cmd.dll>
                                        [--runs DIR] [--only ger_1939] [--source DIR]
    hoi4-harness bench-live report [--runs DIR] [--md FILE]

``plan`` prints every run's play-ai command and writes nothing. ``run`` plays each scenario x arm
x seed not yet scored in ``<runs>/results.jsonl`` (seeds outermost), one after the other, and can
be stopped and started again. ``report`` prints the per-arm statistics and the differences from
the plain AI. docs/benchmark.md is the runbook. Never run against a game a person is playing.
"""

DEFAULT_RUNS = "bench-live"


def main(argv=None) -> int:
    """``hoi4-harness bench-live`` and ``scripts/bench_live.py``: plan, run, report."""
    import argparse

    ap = argparse.ArgumentParser(prog="hoi4-harness bench-live", description=USAGE.split("\n\n")[0])
    ap.add_argument("step", choices=("plan", "run", "report"))
    ap.add_argument("--rig", type=Path, default=Path("C:/dev/hoi4-rehearse"))
    ap.add_argument("--scenarios", type=Path, default=SCENARIOS_FILE)
    ap.add_argument("--runs", type=Path, default=None, help=f"default <rig>/{DEFAULT_RUNS}")
    ap.add_argument("--dll", type=Path, default=None, help="the built llmb_cmd.dll")
    ap.add_argument("--game-dir", type=Path, default=None)
    ap.add_argument("--source", type=Path, default=None,
                    help="where scenario saves named without a path are (default: the rig's save games)")
    ap.add_argument("--only", action="append", default=[], help="a scenario key (repeatable)")
    ap.add_argument("--md", type=Path, default=None, help="report: also write it here")
    args = ap.parse_args(argv)
    runs = args.runs or args.rig / DEFAULT_RUNS
    if args.step == "report":
        text = report(read_results(runs))
        print(text)
        if args.md:
            args.md.write_text(text + "\n", encoding="utf-8")
        return 0
    plan = load_plan(args.scenarios)
    rig = RigPaths(user_dir=args.rig / "user", dll=args.dll or Path("<llmb_cmd.dll>"),
                   game_dir=args.game_dir, source_dir=args.source)
    if args.step == "plan":
        for seed in plan.seeds:
            for scn in plan.scenarios:
                if args.only and scn.key not in args.only:
                    continue
                head = save_prep.header(save_prep.read_text_save(rig.source(scn))[:save_prep.HEAD_SCAN])
                for arm in plan.arms:
                    name = run_name(scn, arm, seed)
                    cmd = play_ai_argv(scn, arm, seat=head.get("player", "?"),
                                       save_name=f"BENCH_{scn.key}_s{seed}.hoi4", rig=rig,
                                       runs=runs / name / "session")
                    print(f"{name}: to {scn.end_date}\n  " + " ".join(cmd))
        return 0
    if args.dll is None or not args.dll.is_file():
        ap.error("run needs --dll, a built llmb_cmd.dll")
    rows = run_all(plan, rig=rig, runs_root=runs, only=args.only, lock=True)
    print(report(read_results(runs)))
    return 0 if all(r.get("status") == "ok" for r in rows) else 1
