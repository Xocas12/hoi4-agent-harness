"""The perception-lag benchmark: replay a war-time game.log at the line rate of a game speed and
measure, per stage, how long a line takes to become an alert and a refreshed tier A.

``python -m hoi4_harness.perception_bench --hps 7 16 --seconds 20`` (docs/perception.md has the
numbers and where the game-hours-per-second figures come from). Nothing here starts the game.

The log is synthetic but in the mod's own line formats (the real 1941 lines in
tests/fixtures/live_front are the templates): every harness country's telemetry tick (state,
army, war, research, focus, div ... divend, intelb), the world's ``ctl`` flips, ``evt`` lines,
the hourly mailbox beacon and some engine noise; once into the replay a pocket collapses and the
harness country loses twelve states in one game hour, four of them cores. A writer thread
appends each game hour's lines at ``t0 + hour / hps`` and records when each state's ``ctl`` line
was written; the pipeline under test records when that state first appears in an alert and in a
refreshed tier A. Lag is the difference, in wall milliseconds and in game hours (x hps).

Two pipelines:

* ``old`` - the responder as it was at 7c66298: every 2 s (``time.sleep(2.0)`` after each tick)
  GameNews.read, the live-front poll and the world tree's log pass (``sight.on_log_lines``),
  then ``Responder.line_alerts`` and the debounce. Tier A (the tree's INDEX) is refreshed by the
  tree pass of the same tick.
* ``new`` - perception.Perception's thread (25 ms reads, coalescing, lanes) and a consumer
  thread taking the lanes, as Responder.start_perception wires them; the situation text is the
  fast tier and is refreshed in the same batch; the tree pass still runs on the tick, at most
  every TREE_MIN_S.

The tree pass needs a save and a map: with ``tree=True`` the benchmark builds the synthetic
Swedish game the world-file tests use (tests/orders_helpers.py, tests/test_world_full.py, so it
needs the repo's tests folder); without it that stage is left out and said so.
"""

from __future__ import annotations

import json
import random
import statistics
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

ME, ENEMY = "SWE", "GER"
HARNESS = (ME, ENEMY, "SOV")
#: Game hours a wall second, from the evidence in docs/perception.md.
SPEEDS = {"3 (cap 5 h/s)": 5.0, "4 (war, measured 4.8 h/s)": 4.8, "4 (cap 10 h/s)": 10.0,
          "5 (war 1941 DX11, 7 h/s)": 7.0, "5 (war 1940 OpenGL, 16 h/s)": 16.0}
OLD_TICK_S = 2.0
FRONT_STATES = 30
ENEMIES = 8
INTEL_TARGETS = 10


def _prefix(hour: int, base=(1941, 6, 22)) -> str:
    from .game_calendar import from_number, ymd_number

    year, month, day = from_number(ymd_number(*base) + hour // 24).split("-")
    h = hour % 24 + 1                       # the engine stamps hours 1..24
    return f"[12:00:00][{year}.{month}.{day}.{h:02d}]: "


@dataclass
class Synth:
    """The synthetic log: lines per game hour, and the hour each tracked state flips."""
    hours: list[list[str]] = field(default_factory=list)
    tracked: dict[int, int] = field(default_factory=dict)     # state -> hour of its ctl line
    llmb_lines: int = 0
    all_lines: int = 0

    def per_hour(self) -> dict:
        counts = [len(h) for h in self.hours]
        return {"mean": statistics.fmean(counts), "p90": sorted(counts)[int(0.9 * (len(counts) - 1))],
                "max": max(counts), "llmb_share": self.llmb_lines / max(1, self.all_lines)}


def synth(hours: int = 400, telemetry_hours: int = 24, seed: int = 7, world_ctl_per_hour: float = 1.5,
          own_loss_per_hour: float = 0.4, burst_at: int | None = 120, burst_states: int = 12) -> Synth:
    """A war-time log for ``hours`` game hours (see the module docstring)."""
    rnd = random.Random(seed)
    out = Synth()
    next_state = 1000
    tags = ["ENG", "FRA", "ITA", "JAP", "CHI", "USA", "HUN", "ROM", "FIN", "BUL", "YUG", "GRE"]
    for hour in range(hours):
        p = _prefix(hour)
        lines: list[str] = []
        for _ in range(_poisson(rnd, world_ctl_per_hour)):
            a, b = rnd.sample(tags, 2)
            lines.append(p + f"LLMB|v5|ctl|state={rnd.randint(1, 900)}|to={a}|from={b}|owner={b}")
        losses = _poisson(rnd, own_loss_per_hour)
        if burst_at is not None and hour == burst_at:
            losses += burst_states
        for n in range(losses):
            state = next_state
            next_state += 1
            out.tracked[state] = hour
            lines.append(p + f"LLMB|v5|ctl|state={state}|to={ENEMY}|from={ME}|owner={ME}")
            kind = 27 if n % 3 == 0 else 26
            lines.append(p + f"LLMB|v5|evt|tag={ENEMY}|other={ME}|kind={kind}|detail=State {state}")
        for tag in HARNESS:
            lines.append(p + f"LLMB|v5|mb|b|tag={tag}|b={rnd.randint(1, 99)}|seq=3|ack=3")
        if hour % telemetry_hours == telemetry_hours - 1:
            for tag in HARNESS:
                lines += _tick(p, tag, rnd)
        for _ in range(_poisson(rnd, 2.0)):
            lines.append(p.split("]: ")[0][:10] + "[unitcontroller.cpp:812]: engine line")
        out.hours.append(lines)
        out.all_lines += len(lines)
        out.llmb_lines += sum(1 for line in lines if "LLMB|v" in line)
    return out


def _tick(p: str, tag: str, rnd: random.Random) -> list[str]:
    lines = [p + f"LLMB|v5|state|date=x|tag={tag}|pp={rnd.uniform(50, 900):.3f}|stab=76.92|ws=64.731"
             f"|civ=30|mil=40|doc=0|owned=40|mp=738572|ai=1|techs=88|built_civ=22|built_mil=39"
             f"|built_dock=0|built_infra=18|fuel_k=120|max_fuel_k=500|convoys=40|cthreat=0.1"
             f"|mp_k={rnd.uniform(100, 900):.1f}|cas_k=40|cp=55|avail_civ=10|cstates=40|ostates=2"
             "|rslots=3|surr=0",
             p + f"LLMB|v5|army|tag={tag}|divisions={rnd.randint(40, 500)}|delegated=0"]
    lines += [p + f"LLMB|v5|war|tag={tag}|enemy=E{n:02d}|divs={rnd.randint(0, 500)}|border={n % 2}|surr=0"
              for n in range(ENEMIES)]
    lines += [p + f"LLMB|v5|research|tag={tag}|id=tech_{n}" for n in range(2)]
    lines.append(p + f"LLMB|v5|focus|tag={tag}|id=focus_x")
    lines += [p + f"LLMB|v5|div|tag={tag}|state={200 + n}|ctl={tag}|own={rnd.randint(0, 9)}|own_weak=0"
              f"|foe={rnd.randint(0, 30)}|foe_weak=0" for n in range(FRONT_STATES)]
    lines.append(p + f"LLMB|v5|divend|tag={tag}|n={FRONT_STATES}")
    lines += [p + f"LLMB|v5|intelb|tag={tag}|of=E{n:02d}|civ=2|army=3|navy=1|air=2"
              for n in range(INTEL_TARGETS)]
    return lines


def _poisson(rnd: random.Random, lam: float) -> int:
    n, limit, prod = 0, pow(2.718281828, -lam), rnd.random()
    while prod > limit:
        n += 1
        prod *= rnd.random()
    return n


# --- the replay ------------------------------------------------------------------------------------


def _write(path: str, data: Synth, hps: float, out: str) -> None:
    """The writer process (the game's stand-in): each game hour's lines at t0 + hour / hps, then
    the wall time each tracked state's line was written, as JSON in ``out``."""
    by_hour: dict[int, list[int]] = {}
    for state, hour in data.tracked.items():
        by_hour.setdefault(hour, []).append(state)
    written: dict[int, float] = {}
    t0 = time.perf_counter()
    with open(path, "a", encoding="utf-8", newline="\n") as fh:
        for hour, lines in enumerate(data.hours):
            pause = t0 + hour / hps - time.perf_counter()
            if pause > 0:
                time.sleep(pause)
            fh.write("\n".join(lines) + "\n")
            fh.flush()
            now = time.perf_counter()
            for state in by_hour.get(hour, ()):
                written[state] = now
    Path(out).write_text(json.dumps(written), encoding="utf-8")


class Writer:
    """Runs :func:`_write` in its own process, as the game is one: the reader's timings do not
    share a GIL with it. perf_counter is the system-wide monotonic clock on Windows and Linux,
    so the two processes' times compare."""

    def __init__(self, path: Path, data: Synth, hps: float):
        import multiprocessing

        self.out = Path(str(path) + ".written.json")
        ctx = multiprocessing.get_context("spawn")
        self.proc = ctx.Process(target=_write, args=(str(path), data, hps, str(self.out)), daemon=True)
        self.written: dict[int, float] = {}
        self.done = SimpleNamespace(is_set=self._done)

    def start(self) -> None:
        self.proc.start()

    def _done(self) -> bool:
        if self.proc.is_alive():
            return False
        if not self.written and self.out.exists():
            self.written = {int(k): v for k, v in json.loads(self.out.read_text(encoding="utf-8")).items()}
        return True


@dataclass
class Result:
    pipeline: str
    hps: float
    alert_ms: list[float] = field(default_factory=list)
    tier_ms: list[float] = field(default_factory=list)
    fast_tier_ms: list[float] = field(default_factory=list)
    stages: dict[str, list[float]] = field(default_factory=dict)
    cpu_s: float = 0.0
    wall_s: float = 0.0
    missed: int = 0
    notes: list[str] = field(default_factory=list)
    extra: dict = field(default_factory=dict)
    #: (read started, tree pass done) per pass: a line written before the read is in that pass.
    tree_passes: list[tuple[float, float]] = field(default_factory=list)

    def stage(self, name: str, seconds: float) -> None:
        self.stages.setdefault(name, []).append(seconds * 1000)

    def table(self) -> dict:
        def pct(values: list[float]) -> dict:
            if not values:
                return {}
            s = sorted(values)
            at = lambda q: s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))]  # noqa: E731
            return {"n": len(s), "p50_ms": round(at(0.5), 1), "p90_ms": round(at(0.9), 1),
                    "max_ms": round(s[-1], 1), "p50_h": round(at(0.5) / 1000 * self.hps, 2),
                    "p90_h": round(at(0.9) / 1000 * self.hps, 2), "max_h": round(s[-1] / 1000 * self.hps, 2)}

        return {"pipeline": self.pipeline, "hps": self.hps, "line_to_alert": pct(self.alert_ms),
                "line_to_fast_tier": pct(self.fast_tier_ms), "line_to_tier_a": pct(self.tier_ms),
                "stages_ms": {k: {"calls": len(v), "p50": round(statistics.median(v), 2),
                                  "p90": round(sorted(v)[int(0.9 * (len(v) - 1))], 2),
                                  "max": round(max(v), 2)} for k, v in self.stages.items() if v},
                "cpu_pct_of_core": round(100 * self.cpu_s / max(self.wall_s, 1e-9), 1),
                "missed": self.missed, "notes": self.notes, **self.extra}


def _states_in(text: str) -> list[int]:
    import re

    return [int(x) for x in re.findall(r"\b(1\d{3})\b", text)]


def _tree(tmp: Path, log: Path):
    """The world-file tests' synthetic Swedish game, its WorldFile reading ``log``."""
    tests = Path(__file__).resolve().parents[2] / "tests"
    if str(tests) not in sys.path:
        sys.path.insert(0, str(tests))
    from orders_helpers import load_layer, write_grid_game  # type: ignore[import-not-found]
    from test_world_full import full_save  # type: ignore[import-not-found]

    from . import world_file as WF

    root = tmp / "game"
    layer = load_layer(write_grid_game(root))
    saves = tmp / "save games"
    saves.mkdir()
    (saves / "autosave.hoi4").write_text(full_save(), encoding="utf-8")
    world = WF.WorldFile(tmp / "world", ME, ENEMY, save_dir=saves, log_path=log, game_dir=root, layer=layer)
    world.refresh()
    return world


def run(pipeline: str, hps: float, seconds: float = 10.0, *, telemetry_hours: int = 24, tree: bool = True,
        tmp: Path | None = None, tick_s: float = OLD_TICK_S) -> Result:
    """One replay of ``seconds`` wall seconds at ``hps`` game hours a second."""
    from .live_front import LiveFrontReader

    hours = max(40, int(seconds * hps) + 2)
    data = synth(hours=hours, telemetry_hours=telemetry_hours, burst_at=min(hours // 3, 120))
    tmpdir = tempfile.TemporaryDirectory() if tmp is None else None
    base = Path(tmpdir.name) if tmpdir else Path(tmp)
    try:
        log = base / f"game-{pipeline}-{hps:g}.log"
        log.write_text(_prefix(0) + "LLMB|v5|boot|tag=SWE|start=x\n", encoding="utf-8")
        result = Result(pipeline, hps)
        world = None
        if tree:
            try:
                world = _tree(base / f"tree-{pipeline}-{hps:g}", log)
            except Exception as exc:  # noqa: BLE001 - the stage is left out, and said so
                result.notes.append(f"tree pass left out: {type(exc).__name__}: {exc}")
        front = LiveFrontReader(log, ME)
        front.poll()
        writer = Writer(log, data, hps)
        seen_alert: dict[int, float] = {}
        seen_tier: dict[int, float] = {}
        seen_fast: dict[int, float] = {}
        cpu0, wall0 = time.process_time(), time.perf_counter()
        if pipeline == "old":
            _old(result, writer, log, front, world, seen_alert, seen_tier, tick_s)
        else:
            _new(result, writer, log, front, world, seen_alert, seen_tier, seen_fast, tick_s)
        result.cpu_s, result.wall_s = time.process_time() - cpu0, time.perf_counter() - wall0
        for state, at in writer.written.items():
            done = next((d for r, d in result.tree_passes if r >= at), None)
            if done is not None:
                seen_tier.setdefault(state, done)
            if state in seen_alert:
                result.alert_ms.append((seen_alert[state] - at) * 1000)
            else:
                result.missed += 1
            if state in seen_tier:
                result.tier_ms.append((seen_tier[state] - at) * 1000)
            if state in seen_fast:
                result.fast_tier_ms.append((seen_fast[state] - at) * 1000)
        per = data.per_hour()
        result.extra["lines_per_game_hour"] = {k: round(v, 2) for k, v in per.items()}
        result.extra["lines_per_wall_s"] = round(per["mean"] * hps, 1)
        return result
    finally:
        if tmpdir is not None:
            tmpdir.cleanup()


def _old(result, writer, log, front, world, seen_alert, seen_tier, tick_s) -> None:
    """The responder loop of 7c66298 (cli._baked_chat: tick, then sleep 2 s)."""
    from . import alerts as alerts_mod
    from .baked import GameNews
    from .responder import Responder

    news = GameNews(log, ME, ENEMY)
    news.read()
    fake = SimpleNamespace(tag=ME, _date=lambda: news.date, interest=lambda: {ME, ENEMY, "SOV"},
                           _push=lambda *a, **k: None, _log=lambda *a: None)
    debounce = alerts_mod.Debounce(600.0)
    writer.start()
    while True:
        finished = writer.done.is_set()
        t = read_at = time.perf_counter()
        news.read()
        lines = list(news.lines)
        result.stage("log tail (GameNews.read)", time.perf_counter() - t)
        t = time.perf_counter()
        front.poll()
        result.stage("live-front parse", time.perf_counter() - t)
        if world is not None and lines:
            t = time.perf_counter()
            world.on_log_lines(lines)
            world.index_text("plan")
            done = time.perf_counter()
            result.stage("tree pass + tier A (WorldFile.on_log_lines)", done - t)
            result.tree_passes.append((read_at, done))
        t = time.perf_counter()
        found = Responder.line_alerts(fake, lines)
        woke = debounce.wake(found)
        result.stage("alert detectors (line_alerts + debounce)", time.perf_counter() - t)
        now = time.perf_counter()
        for alert in woke:
            for state in _states_in(alert.text) + _states_in(alert.ident):
                seen_alert.setdefault(state, now)
        result.extra.setdefault("wakes", 0)
        result.extra["wakes"] += len(woke)
        if finished:
            break
        time.sleep(tick_s)


def _new(result, writer, log, front, world, seen_alert, seen_tier, seen_fast, tick_s) -> None:
    """perception.Perception's thread and a lane consumer; the tree pass on the tick."""
    from . import alerts as alerts_mod
    from .perception import Perception
    from .responder import TICK_S, TREE_MIN_S

    tick_s = TICK_S

    p = Perception(log, ME, interest=lambda: {ME, ENEMY, "SOV"})
    stop = threading.Event()
    debounce = alerts_mod.Debounce(600.0)
    wakes = {"n": 0}
    kick = threading.Event()

    def consume() -> None:
        while not stop.is_set():
            if not p.wakeup.wait(0.2):
                continue
            t = time.perf_counter()
            got = p.take(alerts_mod.WAKE)
            woke = debounce.wake(got)
            situation = p.situation_text("plan")
            now = time.perf_counter()
            result.stage("lane take + debounce + situation text", now - t)
            wakes["n"] += len(woke)
            if woke:
                kick.set()
            for alert in got:
                for state in _states_in(alert.text) + _states_in(alert.ident):
                    seen_alert.setdefault(state, now)
            for state in _states_in(situation):
                seen_fast.setdefault(state, now)

    original = p.feed

    def timed_feed(lines):
        t = time.perf_counter()
        out = original(lines)
        if lines:
            result.stage("classify batch (Perception.feed)", time.perf_counter() - t)
        return out

    p.feed = timed_feed  # type: ignore[method-assign]
    original_read = p.tail.read

    def timed_read():
        t = time.perf_counter()
        out = original_read()
        if out:
            result.stage("log tail (LogTail.read)", time.perf_counter() - t)
        return out

    p.tail.read = timed_read  # type: ignore[method-assign]
    consumer = threading.Thread(target=consume, daemon=True)
    p.start()
    consumer.start()
    writer.start()
    pending: list[str] = []
    tail = open(log, "rb")  # noqa: SIM115 - the tick's own tail, closed below
    tail.seek(0, 2)
    last_tree = 0.0
    try:
        while True:
            finished = writer.done.is_set()
            read_at = time.perf_counter()
            chunk = tail.read()
            if world is not None:
                pending += chunk.decode("utf-8", "replace").splitlines()
            if world is not None and pending and time.perf_counter() - last_tree >= TREE_MIN_S:
                t = time.perf_counter()
                front.poll()
                world.on_log_lines(pending)
                world.index_text("plan")
                pending = []
                last_tree = time.perf_counter()
                result.stage("tree pass + tier A (WorldFile.on_log_lines)", last_tree - t)
                result.tree_passes.append((read_at, last_tree))
            if finished and not pending:
                time.sleep(0.3)
                break
            kick.wait(tick_s if not finished else 0.05)
            kick.clear()
    finally:
        tail.close()
        stop.set()
        p.stop()
        consumer.join(1.0)
    result.extra["wakes"] = wakes["n"]
    result.extra["perception"] = p.summary()


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Replay a war-time game.log at a game speed's line rate.")
    parser.add_argument("--hps", type=float, nargs="*", default=[4.8, 7.0, 16.0],
                        help="game hours a wall second (default: speed 4 war, speed 5 DX11, speed 5 fast)")
    parser.add_argument("--seconds", type=float, default=20.0)
    parser.add_argument("--telemetry-hours", type=int, default=24)
    parser.add_argument("--pipelines", nargs="*", default=["old", "new"])
    parser.add_argument("--no-tree", action="store_true")
    parser.add_argument("--json", help="write the results here too")
    args = parser.parse_args(argv)
    rows = []
    for hps in args.hps:
        for pipeline in args.pipelines:
            r = run(pipeline, hps, args.seconds, telemetry_hours=args.telemetry_hours, tree=not args.no_tree)
            row = r.table()
            rows.append(row)
            print(json.dumps(row, indent=1), flush=True)
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
