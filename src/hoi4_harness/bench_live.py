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

ARMS = ("llm", "plain", "reflex")
BASE_ARM = "plain"
REPO = Path(__file__).resolve().parents[2]
SCENARIOS_FILE = Path(__file__).resolve().parent / "data" / "bench_live.json"
AUTOSAVE = "autosave.hoi4"

#: Metrics the report shows: the change from the start save for the counts, the end value for
#: the rest (casualties and capitulations are counted from the start of the run).
DELTA_METRICS = ("owned_states", "controlled_states", "divisions", "mil", "civ")
END_METRICS = ("own_casualties", "enemy_casualties", "enemy_capitulations", "own_capitulated",
               "wars_won")   # over the run (outcome())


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


@dataclass
class Plan:
    scenarios: list[Scenario]
    arms: tuple[str, ...] = ARMS
    seeds: tuple[int, ...] = (1, 2, 3, 4, 5)


def load_plan(path: Path = SCENARIOS_FILE) -> Plan:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    scns = [Scenario(**row) for row in data["scenarios"]]
    arms = tuple(data.get("arms") or ARMS)
    bad = [a for a in arms if a not in ARMS]
    if bad:
        raise ValueError(f"unknown arm(s) {bad}: one of {', '.join(ARMS)}")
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
    save_wait_s: float = 30.0     # the autosave is written after the ack: wait for the new file
    stall_s: float = 900.0        # no date change this long: one resume is posted (logged)
    run_cap_s: float = 12 * 3600.0
    exit_wait_s: float = 180.0    # play-ai's tidy-up after the game ends


def run_name(scn: Scenario, arm: str, seed: int) -> str:
    return f"{scn.key}-{arm}-s{seed}"


def play_ai_argv(scn: Scenario, arm: str, *, seat: str, save_name: str, rig: RigPaths,
                 runs: Path) -> list[str]:
    argv = [sys.executable, "-m", "hoi4_harness.cli", "play-ai", "--me", seat, "--ai", scn.llm,
            "--arm", arm, "--new", "--start", scn.start, "--clock", "harness",
            # a benchmark's arms are compared as they always were: every turn holds the clock
            "--clock-hold", "pause",
            "--command-dll", str(Path(rig.dll).resolve()), "--continue-save", save_name,
            "--user-dir", str(Path(rig.user_dir).resolve()), "--hook-docs", "--vanilla",
            "--runs", str(Path(runs).resolve()),
            "--talk", "quiet", "--no-debrief"]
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


def _days_between(a: str, b: str) -> int:
    import datetime as dt

    return (dt.date.fromisoformat(b) - dt.date.fromisoformat(a)).days


def run_one(scn: Scenario, arm: str, seed: int, *, rig: RigPaths, runs_root: Path, driver: Rig,
            timing: Timing | None = None, scorer: Callable[..., dict] | None = None,
            log: Callable[[str], None] = print) -> dict:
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
        shutil.copyfile(start_save, run_dir / "start.hoi4")
    except (OSError, save_prep.SaveRefused) as exc:
        return _finish(row, run_dir, f"start save: {exc}", log)
    row["seat"] = seat
    argv = play_ai_argv(scn, arm, seat=seat, save_name=save_name, rig=rig, runs=run_dir / "session")
    (run_dir / "argv.json").write_text(json.dumps(argv, indent=1), encoding="utf-8")
    session = run_dir / "session" / f"play-{seat.lower()}-vs-{scn.llm.lower()}"
    autosave = rig.save_dir / AUTOSAVE
    if autosave.is_file():
        # The last game's autosave would read as this run's date: kept aside in the run folder.
        shutil.move(str(autosave), str(run_dir / "autosave.before.hoi4"))
    log(f"bench-live {name}: starting play-ai ({save_name}, to {scn.end_date})")
    wall0 = time.time()
    proc = driver.spawn(argv, run_dir / "play-ai.out")
    t0 = driver.now()
    pid = None
    wars = WarTracker(scn.llm)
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
        started = driver.clock(**clock, args=["resume"])
        if not (started and driver.clock(**clock, args=["speed", str(scn.speed)])):
            return _finish(row, run_dir, "the command DLL did not take resume/speed", log, kill=(driver, pid))
        date, changed, near = None, driver.now(), False
        while True:
            if not driver.alive(pid):
                return _finish(row, run_dir, f"the game exited at {date}", log)
            if driver.now() - t0 > timing.run_cap_s:
                return _finish(row, run_dir, f"wall cap reached at {date}", log, kill=(driver, pid))
            got = _date_of(autosave) if fresh_save(driver, clock, autosave, timing.save_wait_s) else None
            if got:
                wars.update(autosave)
            if got and got != date:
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
            driver.sleep(timing.near_poll_s if near else timing.poll_s)
        driver.clock(**clock, args=["pause"])
        end = run_dir / "end.hoi4"
        if fresh_save(driver, clock, autosave, timing.save_wait_s):
            shutil.copyfile(autosave, end)
        else:
            shutil.copyfile(autosave, end)     # the last poll's save, already past the end date
            row["end_save_note"] = "no fresh save after the pause: the last poll's"
        row["end_save_date"] = _date_of(end)
        row["overshoot_days"] = _days_between(scn.end_date, row["end_save_date"]) \
            if row["end_save_date"] else None
        driver.kill(pid)
        _copy_logs(rig, run_dir)
        try:
            wars.update(end)
            row["start"] = scorer(run_dir / "start.hoi4", scn.llm)
            row["end"] = scorer(end, scn.llm, also=tuple(sorted(wars.ever)))
            row.update(outcome(scn.llm, row["start"], row["end"], wars))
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
            log: Callable[[str], None] = print) -> list[dict]:
    """Every scenario x arm x seed not yet in results.jsonl with status ok, seeds outermost so
    a night cut short still has every arm of the first seeds."""
    driver = driver or RealRig()
    done = {(r["key"], r["arm"], r["seed"]) for r in read_results(runs_root) if r.get("status") == "ok"}
    # A run that raises anything else (a bug) is not caught: it is not a result to record.
    keys = set(only)
    rows = []
    for seed in plan.seeds:
        for scn in plan.scenarios:
            if keys and scn.key not in keys:
                continue
            for arm in plan.arms:
                if (scn.key, arm, seed) in done:
                    continue
                try:
                    rows.append(run_one(scn, arm, seed, rig=rig, runs_root=runs_root, driver=driver,
                                        timing=timing, scorer=scorer, log=log))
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

    def update(self, save: Path) -> None:
        from .front_eval import war_casualties

        try:
            text = Path(save).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        now = war_casualties(text, self.tag)
        self.last = set(now)
        self.ever |= self.last
        for enemy, (own, theirs) in now.items():
            old = self.casualties.get(enemy, (0.0, 0.0))
            self.casualties[enemy] = (max(old[0], own), max(old[1], theirs))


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


def score_save(path: Path, tag: str, also: tuple[str, ...] = ()) -> dict:
    """What decides a war, from one text save: states owned and controlled, divisions, factories,
    the enemies at war, own capitulation, and how each of ``also`` (the countries it fought)
    stands (fought_status)."""
    from collections import Counter

    from .adapters.savegame import read_text
    from .world import read_world

    tag = tag.upper()
    world = read_world(Path(path), tag)
    own = world.countries.get(tag)
    factories = world.factories(tag)
    owned = Counter(st.owner for st in world.states.values())
    return {
        "date": world.date,
        "owned_states": owned.get(tag, 0),
        "controlled_states": sum(1 for st in world.states.values() if (st.controller or st.owner) == tag),
        "divisions": len(own.divisions) if own is not None else 0,
        "civ": factories.get("civ", 0), "mil": factories.get("mil", 0),
        "capitulated": bool(getattr(own, "capitulated", False)),
        "enemies": sorted(world.enemies),
        "fought": fought_status(read_text(Path(path)), owned, also) if also else {},
    }


def outcome(tag: str, start: dict, end: dict, wars: WarTracker) -> dict:
    """From the saves and the run's war record (not game.log, whose capitulation lines the mod
    writes only for a country it marks, so never in the plain arm):

    * ``enemy_capitulations``: countries it fought that ended capitulated or gone (annexed);
    * ``wars_won``: those of them it is no longer at war with, while it stands itself;
    * ``own_capitulated``; ``own_casualties`` / ``enemy_casualties``: each war's highest reading
      over the run, summed."""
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
        "own_casualties": round(sum(a for a, _b in wars.casualties.values())),
        "enemy_casualties": round(sum(b for _a, b in wars.casualties.values())),
    }


# --- the report -----------------------------------------------------------------------------------------


def read_results(runs_root: Path) -> list[dict]:
    path = Path(runs_root) / "results.jsonl"
    if not path.is_file():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x.strip()]


def metric(row: dict, name: str) -> float | None:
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
        arms = [a for a in ARMS if any(r["arm"] == a for r in mine)]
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
                cells.append("-" if st is None else
                             f"{st.mean:+.1f}, sd {st.sd:.1f}, [{st.lo:+.0f}..{st.hi:+.0f}], n={st.n}")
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
                cells.append("-" if d is None else f"{d[0]:+.1f} [{d[1]:+.1f}, {d[2]:+.1f}]")
            out.append(f"| {m} | " + " | ".join(cells) + " |")
        out.append("")
    return "\n".join(out)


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
    rows = run_all(plan, rig=rig, runs_root=runs, only=args.only)
    print(report(read_results(runs)))
    return 0 if all(r.get("status") == "ok" for r in rows) else 1
