"""A whole game in as many legs as it takes, unattended and with no input (#654).

``hoi4-harness soak run --save NAME --ai TAG --me SEAT --end YYYY-MM-DD --dll PATH`` plays a game
from a save to an end date. A leg is one game process:

1. play-ai starts with ``--continue-save`` (the game loads the save from its command line), the
   harness's clock and the way of holding it that was asked for (the default is the speed-5 one:
   ``--clock-hold urgent --plan-gather 30``, docs/speed5.md);
2. once the game's pid is in the session's pids.json and the DLL gate has passed, the clock is
   resumed and the speed set through ``hoi4-harness clock`` (the command DLL);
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
``hoi4-harness speed5`` figures and the verdict against the target.

What it never does: start while another hoi4.exe runs, or go on when one appears that it did not
start (the person may be playing: its own game is paused, saved and ended by its pid, and the run
stops); send a key or a click; end a process it did not start. The rig seams are bench_live's
(``Rig``: play-ai as a child, ``hoi4-harness clock``, the process list), so the loop is tested
without a game.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import bench_live as BL
from . import speed5
from .play_session import matchup_name

STATE_FILE, REPORT_FILE = "soak.json", "report.md"
DONE, STOPPED = "done", "stopped"


@dataclass
class Plan:
    save: str                       # the start save's name in the rig's save folder
    ais: list[str]
    seat: str
    end_date: str                   # YYYY-MM-DD
    speed: int = 5
    clock_hold: str = "urgent"
    plan_gather_s: float = 30.0
    name: str = "soak"
    extra: list[str] = field(default_factory=list)      # more play-ai arguments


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


def play_ai_argv(plan: Plan, save_name: str, rig: BL.RigPaths, runs: Path, *, first: bool) -> list[str]:
    argv = [sys.executable, "-m", "hoi4_harness.cli", "play-ai", "--me", plan.seat,
            "--ai", ",".join(plan.ais), "--clock", "harness", "--clock-hold", plan.clock_hold,
            "--command-dll", str(Path(rig.dll).resolve()), "--continue-save", save_name,
            "--user-dir", str(Path(rig.user_dir).resolve()), "--hook-docs", "--vanilla",
            "--runs", str(Path(runs).resolve()), "--talk", "quiet", "--no-debrief"]
    if plan.plan_gather_s > 0:
        argv += ["--plan-gather", f"{plan.plan_gather_s:g}"]
    if rig.game_dir:
        argv += ["--game-dir", str(Path(rig.game_dir).resolve())]
    if first:
        argv += ["--new"]           # a first leg plans afresh; later legs keep the session's plans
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


def _days(a: str | None, b: str | None) -> int:
    ha, hb = speed5.game_hours(a), speed5.game_hours(b)
    return (hb - ha) // 24 if ha is not None and hb is not None else 0


def _save_iso(path: Path) -> str | None:
    """A text save's date, ISO (its header's ``date=``); None when it cannot be read."""
    return BL._date_of(path)


class Soak:
    def __init__(self, plan: Plan, rig: BL.RigPaths, run_dir: Path, driver: BL.Rig | None = None,
                 timing: Timing | None = None, log: Callable[[str], None] = print):
        self.plan, self.rig, self.run_dir = plan, rig, Path(run_dir).resolve()
        self.driver, self.timing, self.log = driver or BL.RealRig(), timing or Timing(), log
        self.runs = self.run_dir / "session"
        self.session = self.runs / matchup_name(plan.seat, plan.ais)
        self.state: dict = {"plan": asdict(plan), "legs": [], "status": "", "why": ""}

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
        tmp.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        tmp.replace(self.run_dir / STATE_FILE)
        try:
            (self.run_dir / REPORT_FILE).write_text(self.report(), encoding="utf-8")
        except Exception as exc:  # noqa: BLE001 - the report is a note; the run goes on
            self.log(f"soak: report not written ({type(exc).__name__}: {exc})")

    def _stop(self, status: str, why: str) -> dict:
        self.state["status"], self.state["why"] = status, why
        self._write()
        self.log(f"soak {self.plan.name}: {status}: {why}")
        return self.state

    # --- the legs -----------------------------------------------------------------------------

    def _next_save(self, n: int) -> str | None:
        """The save leg ``n`` starts from: the plan's for leg 1, else the newest autosave copied
        under the leg's name (the game overwrites ``autosave.hoi4`` itself)."""
        if n == 1:
            return self.plan.save
        autosave = self.rig.save_dir / BL.AUTOSAVE
        if not autosave.is_file():
            return None
        name = f"SOAK_{self.plan.name}_leg{n}.hoi4"
        shutil.copyfile(autosave, self.rig.save_dir / name)
        return name

    def run(self, resume: bool = False) -> dict:
        legs = self.state["legs"]
        if resume and self.state.get("status") == DONE:
            return self.state
        self.run_dir.mkdir(parents=True, exist_ok=True)
        # the furthest date any leg reached: a leg that starts from an older autosave and dies
        # before it gets past that has gained nothing
        best = max([str(leg.get("end_date") or "") for leg in legs] + [""])
        no_gain = 0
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
        argv = play_ai_argv(self.plan, save, self.rig, self.runs, first=n == 1 and not self.session.is_dir())
        self.log(f"soak {self.plan.name}: leg {n} from {save} ({leg['start_date']}), to {self.plan.end_date}")
        wall0 = time.time()
        proc = d.spawn(argv, self.run_dir / f"play-ai-leg{n}.out")
        t0 = d.now()
        pid = None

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
            while not (d.clock(**clock, args=["resume"])
                       and d.clock(**clock, args=["speed", str(self.plan.speed)])):
                if not d.alive(pid):
                    return done("the game exited before it took the clock")
                if d.now() - asked > t.load_wait_s:
                    return done("the command DLL did not take resume/speed", kill=True, fatal=True)
                leg["clock_retries"] = leg.get("clock_retries", 0) + 1
                d.sleep(t.retry_s)
            took = time.time() - 1.0
            date, changed, nudged = None, d.now(), False
            while True:
                if not d.alive(pid):
                    return done(f"the game exited at {date or leg['start_date']}")
                strangers = [p for p in d.games_since(wall0) if p != pid]
                if strangers:
                    # a game this run did not start: the person may be playing. Put ours away.
                    d.clock(**clock, args=["pause"])
                    BL.fresh_save(d, clock, self.rig.save_dir / BL.AUTOSAVE, t.save_wait_s)
                    return done(f"another game started (pid {strangers[0]}): this run's game was "
                                "paused, saved and ended", kill=True, fatal=True)
                if proc.poll() is not None:
                    return done(f"play-ai exited at {date or leg['start_date']}", kill=True)
                got = read_date(self.session, took)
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
                shutil.copyfile(autosave, self.run_dir / "end.hoi4")
            return done("end date", kill=True)
        finally:
            deadline = d.now() + t.exit_wait_s
            while proc.poll() is None and d.now() < deadline:
                d.sleep(5.0)
            if proc.poll() is None:
                proc.terminate()                       # ours: the play-ai this leg started
                leg["play_ai"] = "terminated: it did not exit after its game ended"
            BL._copy_logs(self.rig, self.run_dir)

    # --- the report ---------------------------------------------------------------------------

    def report(self) -> str:
        s = self.state
        lines = [f"# Soak {self.plan.name}", "",
                 f"{', '.join(self.plan.ais)} from `{self.plan.save}` to {self.plan.end_date}, speed "
                 f"{self.plan.speed}, `--clock-hold {self.plan.clock_hold}`"
                 + (f", `--plan-gather {self.plan.plan_gather_s:g}`" if self.plan.plan_gather_s else "")
                 + ".", "",
                 f"Status: {s.get('status') or 'running'}" + (f" ({s['why']})" if s.get("why") else ""), "",
                 "| leg | save | from | to | game days | wall min | nudges | ended because |",
                 "|---|---|---|---|---|---|---|---|"]
        for leg in s["legs"]:
            lines.append(f"| {leg['n']} | {leg['save']} | {leg.get('start_date')} | {leg.get('end_date')} | "
                         f"{_days(leg.get('start_date'), leg.get('end_date'))} | "
                         f"{(leg.get('wall_s') or 0) / 60:.1f} | {leg.get('nudges', 0)} | {leg['why']} |")
        rep = speed5.report(self.session) if self.session.is_dir() else {}
        if rep:
            lines += ["", "## Speed 5", "", "```", speed5.text(rep).rstrip(), "```"]
        return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    """``hoi4-harness soak``: plan (print the first leg's command), run, report."""
    ap = argparse.ArgumentParser(prog="hoi4-harness soak", description=__doc__.split("\n\n")[0])
    ap.add_argument("step", choices=("plan", "run", "report"))
    ap.add_argument("--rig", type=Path, default=Path("C:/dev/hoi4-rehearse"))
    ap.add_argument("--out", type=Path, default=None, help="the run folder (default <rig>/speed5/<name>)")
    ap.add_argument("--name", default="soak")
    ap.add_argument("--save", help="the start save's name in the rig's save folder")
    ap.add_argument("--ai", help="the LLM countries, comma separated")
    ap.add_argument("--me", help="the save's player seat (never AI-run)")
    ap.add_argument("--end", help="the end date, YYYY-MM-DD")
    ap.add_argument("--speed", type=int, default=5)
    ap.add_argument("--clock-hold", dest="clock_hold", default="urgent",
                    choices=("pause", "slow", "urgent", "off"))
    ap.add_argument("--plan-gather", dest="plan_gather", type=float, default=30.0)
    ap.add_argument("--start", choices=("1936", "1939"), default=None,
                    help="the bookmark the first leg plans from (play-ai --start)")
    ap.add_argument("--dll", type=Path, default=None, help="the built llmb_cmd.dll")
    ap.add_argument("--game-dir", type=Path, default=None)
    ap.add_argument("--stall", type=float, default=Timing.stall_s, help="seconds without a date change")
    ap.add_argument("--max-legs", type=int, default=Timing.max_legs)
    ap.add_argument("--resume", action="store_true", help="go on from the run folder's soak.json")
    ap.add_argument("extra", nargs="*", help="after --: more play-ai arguments")
    args = ap.parse_args(argv)
    out = args.out or args.rig / "speed5" / args.name
    if args.step == "report":
        path = out / REPORT_FILE
        print(path.read_text(encoding="utf-8") if path.is_file() else f"no {path}")
        return 0 if path.is_file() else 2
    missing = [f"--{k}" for k in ("save", "ai", "me", "end") if not getattr(args, k)]
    if missing:
        ap.error("needs " + ", ".join(missing))
    if speed5.game_hours(args.end) is None:
        ap.error("--end is a date, YYYY-MM-DD")
    plan = Plan(save=args.save, ais=[t.strip().upper() for t in args.ai.split(",") if t.strip()],
                seat=args.me.upper(), end_date=args.end, speed=args.speed, clock_hold=args.clock_hold,
                plan_gather_s=args.plan_gather, name=args.name,
                extra=(["--start", args.start] if args.start else []) + list(args.extra))
    rig = BL.RigPaths(user_dir=args.rig / "user", dll=args.dll or Path("<llmb_cmd.dll>"),
                      game_dir=args.game_dir)
    if args.step == "plan":
        print(" ".join(play_ai_argv(plan, plan.save, rig, out / "session", first=True)))
        return 0
    if args.dll is None or not args.dll.is_file():
        ap.error("run needs --dll, a built llmb_cmd.dll")
    if not (rig.save_dir / plan.save).is_file():
        ap.error(f"no save {plan.save} in {rig.save_dir}")
    soak = Soak(plan, rig, out, timing=Timing(stall_s=args.stall, max_legs=args.max_legs))
    if args.resume and not soak.load():
        ap.error(f"--resume: no {STATE_FILE} in {out}")
    state = soak.run(resume=args.resume)
    print((out / REPORT_FILE).read_text(encoding="utf-8"))
    return 0 if state["status"] == DONE else 1


if __name__ == "__main__":
    sys.exit(main())
