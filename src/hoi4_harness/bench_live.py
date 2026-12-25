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
   resumes the clock and sets the speed through the command DLL, then polls the game date by a
   DLL autosave and the autosave's header;
4. at the scenario's end date: the clock is paused, one more autosave is taken and copied into
   the run folder, and the game process is ended by its pid (play-ai then tidies the playset);
5. the start and end saves are scored (territory, divisions, factories, casualties, own and
   enemy capitulations, wars won), one row per run goes to ``results.jsonl``, and the report
   gives per scenario and arm the mean, standard deviation, range and n of each metric, and the
   llm and reflex arms' difference from plain with an interval.

Nothing here sends a key or a click: the game is started by play-ai, driven by the command
DLL (scripts/cmdpost.py ``clock``), and stopped by its pid. docs/benchmark.md is the runbook.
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
               "wars_won")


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
    def clock(self, *, pid: int, pids: Path, save: Path, dll: Path, args: list[str]) -> bool: ...
    def alive(self, pid: int) -> bool: ...
    def kill(self, pid: int) -> None: ...
    def now(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...


class RealRig:
    """play-ai as a child process, the clock through scripts/cmdpost.py (the command DLL), the
    game stopped by pid. No window is touched."""

    def spawn(self, argv: list[str], log: Path) -> Proc:
        log.parent.mkdir(parents=True, exist_ok=True)
        handle = open(log, "a", encoding="utf-8")   # noqa: SIM115 - kept open for the child's life
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        return subprocess.Popen(argv, stdout=handle, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                cwd=str(REPO), creationflags=flags)

    def clock(self, *, pid: int, pids: Path, save: Path, dll: Path, args: list[str]) -> bool:
        cmd = [sys.executable, str(REPO / "scripts" / "cmdpost.py"), "--pid", str(pid), "--pids",
               str(pids), "--save", str(save), "--dll", str(dll), "clock", *args]
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=120).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def alive(self, pid: int) -> bool:
        from .session_pids import list_processes

        try:
            return any(getattr(p, "pid", None) == pid for p in list_processes())
        except Exception:  # noqa: BLE001 - unknown is treated as alive; the date poll decides
            return True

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
    stall_s: float = 900.0        # no date change this long: one resume is posted (logged)
    run_cap_s: float = 12 * 3600.0
    exit_wait_s: float = 180.0    # play-ai's tidy-up after the game ends


def run_name(scn: Scenario, arm: str, seed: int) -> str:
    return f"{scn.key}-{arm}-s{seed}"


def play_ai_argv(scn: Scenario, arm: str, *, seat: str, save_name: str, rig: RigPaths,
                 runs: Path) -> list[str]:
    argv = [sys.executable, "-m", "hoi4_harness.cli", "play-ai", "--me", seat, "--ai", scn.llm,
            "--arm", arm, "--new", "--start", scn.start, "--clock", "harness",
            "--command-dll", str(rig.dll), "--continue-save", save_name,
            "--user-dir", str(rig.user_dir), "--hook-docs", "--vanilla", "--runs", str(runs),
            "--talk", "quiet", "--no-debrief"]
    if rig.game_dir:
        argv += ["--game-dir", str(rig.game_dir)]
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


def run_one(scn: Scenario, arm: str, seed: int, *, rig: RigPaths, runs_root: Path, driver: Rig,
            timing: Timing | None = None, scorer: Callable[[Path, str], dict] | None = None,
            log: Callable[[str], None] = print) -> dict:
    """One scenario, one arm, one seed. Returns the result row, also appended to results.jsonl.
    A run that does not reach its end date is a row with ``status`` saying why and no score."""
    timing = timing or Timing()
    scorer = scorer or score_save
    name = run_name(scn, arm, seed)
    run_dir = Path(runs_root) / name
    run_dir.mkdir(parents=True, exist_ok=True)
    source = rig.source(scn)
    head = save_prep.header(save_prep.read_text_save(source)[:save_prep.HEAD_SCAN])
    seat = head.get("player") or ""
    if not seat or seat == scn.llm:
        raise save_prep.SaveRefused(f"{source.name}: its player seat is {seat or 'unknown'}; the arm's "
                                    f"country {scn.llm} must be another (a player seat is never AI-run)")
    save_name = f"BENCH_{scn.key}_s{seed}.hoi4"
    start_save = rig.save_dir / save_name
    save_prep.prepare(source, start_save, historical=scn.historical, seed=seed)
    shutil.copyfile(start_save, run_dir / "start.hoi4")
    argv = play_ai_argv(scn, arm, seat=seat, save_name=save_name, rig=rig, runs=run_dir / "session")
    (run_dir / "argv.json").write_text(json.dumps(argv, indent=1), encoding="utf-8")
    session = run_dir / "session" / f"play-{seat.lower()}-vs-{scn.llm.lower()}"
    autosave = rig.save_dir / AUTOSAVE
    row: dict = {"key": scn.key, "arm": arm, "seed": seed, "country": scn.llm, "seat": seat,
                 "end_date": scn.end_date, "run": name, "started": time.strftime("%Y-%m-%d %H:%M"),
                 "commit": _commit(), "nudges": 0}
    if autosave.is_file():
        # The last game's autosave would read as this run's date: kept aside in the run folder.
        shutil.move(str(autosave), str(run_dir / "autosave.before.hoi4"))
    log(f"bench-live {name}: starting play-ai ({save_name}, to {scn.end_date})")
    proc = driver.spawn(argv, run_dir / "play-ai.out")
    t0 = driver.now()
    pid = None
    try:
        while pid is None:
            pid = _pid_from(session / "pids.json")
            if pid is None:
                if proc.poll() is not None:
                    return _finish(row, run_dir, "play-ai exited before the game started", log)
                if driver.now() - t0 > timing.pid_wait_s:
                    return _finish(row, run_dir, "no game pid in pids.json", log)
                driver.sleep(5.0)
        row["game_pid"] = pid
        driver.sleep(timing.gate_s)
        clock = dict(pid=pid, pids=session / "pids.json", save=start_save, dll=rig.dll)
        started = driver.clock(**clock, args=["resume"])
        if not (started and driver.clock(**clock, args=["speed", str(scn.speed)])):
            return _finish(row, run_dir, "the command DLL did not take resume/speed", log, kill=(driver, pid))
        date, changed = None, driver.now()
        while True:
            if not driver.alive(pid):
                return _finish(row, run_dir, f"the game exited at {date}", log)
            if driver.now() - t0 > timing.run_cap_s:
                return _finish(row, run_dir, f"wall cap reached at {date}", log, kill=(driver, pid))
            driver.clock(**clock, args=["save"])
            got = _date_of(autosave)
            if got and got != date:
                date, changed = got, driver.now()
            elif driver.now() - changed > timing.stall_s:
                # A hold the model forgot, or a load that came up paused: one resume, counted.
                driver.clock(**clock, args=["resume"])
                row["nudges"] += 1
                changed = driver.now()
            if date and date >= scn.end_date:
                break
            driver.sleep(timing.poll_s)
        driver.clock(**clock, args=["pause"])
        driver.clock(**clock, args=["save"])
        end = run_dir / "end.hoi4"
        shutil.copyfile(autosave, end)
        row["end_save_date"] = _date_of(end)
        driver.kill(pid)
        _copy_logs(rig, run_dir)
        row["start"] = scorer(run_dir / "start.hoi4", scn.llm)
        row["end"] = scorer(end, scn.llm)
        row.update(events_from_log(run_dir / "game.log", scn.llm, row["start"], row["end"]))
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
    keys = set(only)
    rows = []
    for seed in plan.seeds:
        for scn in plan.scenarios:
            if keys and scn.key not in keys:
                continue
            for arm in plan.arms:
                if (scn.key, arm, seed) in done:
                    continue
                rows.append(run_one(scn, arm, seed, rig=rig, runs_root=runs_root, driver=driver,
                                    timing=timing, scorer=scorer, log=log))
    return rows


# --- scoring --------------------------------------------------------------------------------------------


def score_save(path: Path, tag: str) -> dict:
    """What decides a war, from one text save: states owned and controlled, divisions, factories,
    the enemies at war, own capitulation, and casualties of every war the country is in."""
    from .front_eval import war_casualties
    from .world import read_world

    tag = tag.upper()
    world = read_world(Path(path), tag)
    own = world.countries.get(tag)
    factories = world.factories(tag)
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    cas = war_casualties(text, tag)
    return {
        "date": world.date,
        "owned_states": sum(1 for st in world.states.values() if st.owner == tag),
        "controlled_states": sum(1 for st in world.states.values() if (st.controller or st.owner) == tag),
        "divisions": len(own.divisions) if own is not None else 0,
        "civ": factories.get("civ", 0), "mil": factories.get("mil", 0),
        "capitulated": bool(getattr(own, "capitulated", False)),
        "enemies": sorted(world.enemies),
        "own_casualties": round(sum(a for a, _b in cas.values())),
        "enemy_casualties": round(sum(b for _a, b in cas.values())),
    }


def events_from_log(game_log: Path, tag: str, start: dict, end: dict) -> dict:
    """Capitulations in the run's game.log (``LLMB|v5|evt|tag=X|kind=2``, logged in the
    capitulating country): the arm's own, and those of countries it was at war with at the
    start or the end; wars won = enemies at the start that capitulated, plus 1 when it ends at
    peace with every start enemy beaten (a white peace counts there too)."""
    import re

    caps: list[str] = []
    try:
        for line in Path(game_log).read_text(encoding="utf-8", errors="replace").splitlines():
            m = re.search(r"LLMB\|v5\|evt\|tag=(\w+)\|kind=2\|", line)
            if m:
                caps.append(m[1])
    except OSError:
        return {"log_read": False, "enemy_capitulations": None, "own_capitulated": None,
                "wars_won": None}
    enemies = set(start.get("enemies") or ()) | set(end.get("enemies") or ())
    beaten = sorted({c for c in caps if c in enemies})
    start_enemies = set(start.get("enemies") or ())
    won = len(start_enemies & set(beaten))
    return {"log_read": True, "enemy_capitulations": len(beaten), "capitulated_enemies": beaten,
            "own_capitulated": int(tag.upper() in caps or bool(end.get("capitulated"))),
            "wars_won": won}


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
    if name in ("own_casualties", "enemy_casualties"):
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


#: Two-sided 95% t quantiles by degrees of freedom; 1.96 past the table.
_T95 = {1: 12.706, 2: 4.303, 3: 3.182, 4: 2.776, 5: 2.571, 6: 2.447, 7: 2.365, 8: 2.306, 9: 2.262,
        10: 2.228, 12: 2.179, 15: 2.131, 20: 2.086, 25: 2.060, 30: 2.042}


def t95(df: float) -> float:
    if df < 1:
        return float("inf")
    for k in sorted(_T95):
        if df <= k:
            return _T95[k]
    return 1.96


def difference(a: Stats, b: Stats) -> tuple[float, float, float] | None:
    """mean(a) - mean(b) with a Welch 95% interval. None with fewer than two runs on a side (no
    variance to read: one run per arm is an anecdote)."""
    if a.n < 2 or b.n < 2:
        return None
    va, vb = a.sd ** 2 / a.n, b.sd ** 2 / b.n
    d = a.mean - b.mean
    se = math.sqrt(va + vb)
    if se == 0:
        return d, d, d
    df = (va + vb) ** 2 / ((va ** 2) / (a.n - 1) + (vb ** 2) / (b.n - 1))
    h = t95(df) * se
    return d, d - h, d + h


def report(rows: list[dict]) -> str:
    ok = [r for r in rows if r.get("status") == "ok"]
    out = ["# Live benchmark", "",
           f"{len(ok)} scored run(s) of {len(rows)}; not scored: "
           + (", ".join(f"{r['run']} ({r.get('status')})" for r in rows if r.get("status") != "ok")
              or "none"), ""]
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
        out += ["", f"Difference from {BASE_ARM} (mean, Welch 95% interval; '-' with fewer than 2 runs):",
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
