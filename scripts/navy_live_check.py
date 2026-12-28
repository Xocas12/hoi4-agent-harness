"""The one rig session for the static navy and air layouts (#1235): every order goes through
deskcmd.AirNavyRoute, the route the LLM's fleet_order and wing_order take. Each order is judged by
what a later save shows, never by the DLL's ack alone.

    python scripts/navy_live_check.py --pid N --pids <run>/pids.json --dll <dir>/llmb_cmd.dll ^
        --user-dir C:/dev/hoi4-rehearse/user --out C:/dev/hoi4-rehearse/livechecks/P10

Start it once the game is loaded (R10_S4c_1941.hoi4, GER run by the game's AI) and running at speed
1 or 2. Everything it finds goes to ``--out``:

- ``report.json``: per step, the pass, the route's own words, and the dates it ran between;
- ``steps/NN-*.txt``: GER's task forces and wings as the save shows them after each step;
- whole saves at the start, at the end and at each failure.

Run it again with the same ``--out`` and it goes on after the last passed step. Exit 0: all passed;
1: some failed; 2: it could not run. Rig only: never the person's game.
"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import time
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from hoi4_harness import airnavy_cmd as anc  # noqa: E402
from hoi4_harness import cmdchannel, deskcmd  # noqa: E402
from hoi4_harness.prodcmd import NotNow  # noqa: E402

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
TAG = "GER"


def day(text: str) -> date:
    y, m, d = (int(x) for x in text.split(".")[:3])
    return date(y, m, min(d, 28) if m == 2 else d)


class Stop(Exception):
    """The session cannot go on."""


class Session:
    def __init__(self, order, save, out: Path, *, sleep=time.sleep, clock=time.monotonic,
                 say=print, poll_s: float = 20.0, stuck_s: float = 900.0):
        self._order, self._save, self.out = order, save, out
        self.sleep, self.clock, self.say = sleep, clock, say
        self.poll_s, self.stuck_s = poll_s, stuck_s
        self.text = ""
        self.report: dict = {"steps": {}, "notes": []}
        out.mkdir(parents=True, exist_ok=True)
        (out / "steps").mkdir(exist_ok=True)
        old = out / "report.json"
        if old.is_file():
            self.report = json.loads(old.read_text(encoding="utf-8"))

    def save(self) -> str:
        self.text = self._save()
        return self.text

    def world(self) -> anc.World:
        return anc.world(self.text, TAG)

    @property
    def date(self) -> str:
        found = re.search(r'\ndate="?([\d.]+)', self.text[:4096])
        return found.group(1) if found else ""

    def wait(self, days: int, until=None) -> bool:
        """Saves now and then until ``days`` game days have passed, or ``until()`` is true."""
        if not self.text:
            self.save()
        start, last, since = day(self.date), self.date, self.clock()
        while (day(self.date) - start).days < days:
            if until is not None and until():
                return True
            self.sleep(self.poll_s)
            self.save()
            if self.date != last:
                last, since = self.date, self.clock()
            elif self.clock() - since > self.stuck_s:
                raise Stop(f"the game's clock has not moved from {last}: let it run")
        return until is None or bool(until())

    def order(self, name: str, **args) -> tuple[bool, str]:
        got = self._order({"name": name, "arguments": args})
        self.save()                       # the route read one before the post; this is after it
        return bool(got.ok), str(got.text)

    def step(self, name: str, run) -> bool:
        if self.report["steps"].get(name, {}).get("pass"):
            return True
        began = self.date
        try:
            ok, says = run()
        except Stop:
            raise
        except Exception as exc:  # noqa: BLE001 - a step that breaks is a failed step
            ok, says = False, f"{type(exc).__name__}: {exc}"
        number = len(self.report["steps"]) + 1
        self.report["steps"][name] = {"pass": bool(ok), "from": began, "to": self.date, "says": says}
        (self.out / "steps" / f"{number:02d}-{name}.txt").write_text(self.picture(),
                                                                     encoding="utf-8")
        if not ok:
            self.keep(f"FAIL_{name}")
        self.write()
        self.say(f"{'PASS' if ok else 'FAIL'} {name} ({self.date}): {says}")
        return bool(ok)

    def trial(self, name: str, run) -> None:
        """Recorded, never a pass or a fail (what the game's AI does on its own)."""
        try:
            self.report["notes"].append({name: run()[1], "date": self.date})
        except Exception as exc:  # noqa: BLE001 - only a note
            self.report["notes"].append({name: f"{type(exc).__name__}: {exc}"})
        self.write()

    def picture(self) -> str:
        w = self.world() if self.text else anc.World()
        lines = [f"date {self.date}"]
        lines += [f"task force {t.id} fleet {t.fleet} home {t.home} at {t.location} mission "
                  f"{t.mission} regions {t.regions}" for t in w.task_forces.values()]
        lines += [f"wing {x.id} base {x.base} {x.kind} x{x.planes} mission {x.mission} region "
                  f"{x.region}" for x in w.wings.values()]
        return "\n".join(lines) + "\n"

    def keep(self, name: str) -> None:
        if self.text:
            (self.out / f"{name}.hoi4").write_text(self.text, encoding="utf-8", newline="\n")

    def write(self) -> None:
        (self.out / "report.json").write_text(json.dumps(self.report, indent=1), encoding="utf-8")


# --- the proofs -------------------------------------------------------------------------------


def tf(s: Session, ident: int):
    return s.world().task_forces.get(ident)


def wing(s: Session, ident: int):
    return s.world().wings.get(ident)


def posted(s: Session, order: str, proof, days: int = 0, **args):
    """An order the route must post, and what a save after it must show (within ``days``)."""
    def run():
        ok, text = s.order(order, **args)
        shown = bool(proof()) or (days > 0 and s.wait(days, proof))
        return ok and shown, text + ("" if shown else " | THE SAVE DOES NOT SHOW IT")
    return run


def refused(s: Session, order: str, unchanged, **args):
    """An order that must be refused, and a save after it that shows nothing changed."""
    def run():
        before = unchanged()
        ok, text = s.order(order, **args)
        same = unchanged() == before
        return (not ok) and same, text + ("" if same else " | THE SAVE CHANGED")
    return run


def vanilla(s: Session) -> None:
    """R10_S4c_1941.hoi4 (1941.1.10), GER. Task forces 585 and 599 (fleet 'Flotta 5', home 241)
    hold with no regions, at sea off the Cape of Africa (585 at 2519, 599 at 8504, both region 65);
    590, 593 and 596 patrol 173, 206 and 207, so those three are regions GER's own AI uses.
    Wings: 40 (base 13, 100 fighters, no mission), 28 (base 13), 36 (base 221, 11 fighters).
    3552 is GER's other naval base (the reserve fleet's home, in Western France); 8504 is a sea
    province, so no base."""
    s.step("patrol", posted(s, "fleet_order", lambda: tf(s, 585).mission == 1,
                            action="mission", task_force=585, mission="patrol"))
    s.step("set_regions", posted(s, "fleet_order", lambda: tf(s, 585).regions == [206],
                                 action="set_regions", task_force=585, region=206))
    s.step("add_region", posted(s, "fleet_order", lambda: 207 in tf(s, 585).regions,
                                action="add_region", task_force=585, region=207))
    s.step("remove_region", posted(s, "fleet_order", lambda: tf(s, 585).regions == [207],
                                   action="remove_region", task_force=585, region=206))
    s.step("refuse_land_region", refused(s, "fleet_order", lambda: tf(s, 585).regions,
                                         action="add_region", task_force=585, region=6))
    s.step("home_base", posted(s, "fleet_order", lambda: tf(s, 585).home == 3552
                               and tf(s, 599).home == 3552,
                               action="home_base", task_force=585, province=3552))
    s.step("refuse_home_base", refused(s, "fleet_order", lambda: tf(s, 585).home,
                                       action="home_base", task_force=585, province=8504))
    s.step("move", posted(s, "fleet_order", lambda: tf(s, 599).location == 2519, days=5,
                          action="move", task_forces=[599], province=2519))
    def split():
        was = set(s.world().wings)
        return posted(s, "wing_order", lambda: wing(s, 40).planes == 50 and any(
            x.id not in was and x.base == 13 and x.planes == 50 for x in s.world().wings.values()),
            action="split", wing=40, planes=50)()
    s.step("split", split)
    s.step("refuse_split", refused(s, "wing_order", lambda: wing(s, 40).planes,
                                   action="split", wing=40, planes=500))

    def rebase_then_cancel():
        ok, text = s.order("wing_order", action="rebase", wing=28, base=141)
        if not ok:
            return False, "the rebase itself was not posted: " + text
        if wing(s, 28).base == 141:
            return False, ("the rebase was already done in the save read straight after it, so "
                           "there was nothing to cancel: " + text)
        ok, text2 = s.order("wing_order", action="cancel_rebase", wing=28)
        s.wait(2)
        kept = wing(s, 28).base == 13
        return ok and kept, f"{text} / {text2} | base after 2 days: {wing(s, 28).base}"
    s.step("rebase_then_cancel", rebase_then_cancel)
    s.step("disband", posted(s, "wing_order", lambda: wing(s, 36) is None, days=1,
                             action="disband", wing=36))
    s.step("refuse_disband", refused(s, "wing_order", lambda: sorted(s.world().wings),
                                     action="disband", wing=999999))
    def held_10_days():
        """Part two of the air and navy pass (#1235): the orders still hold 10 game days on, or
        each change is explained by repair or fuel. Each day records who changed what on the
        units the run ordered; nothing is posted here, so a change is the game's. Mission,
        engagement and repair moving together is the military minister's naval AI (0x114be50,
        under CAIMilitaryMinister slots 13 and 14); a task force that only moves is the engine's
        repair or refuel. Expected to fail for navy while the game's AI is not held."""
        def snap():
            w = s.world()
            out = {f"tf {i}": (t.mission, tuple(t.regions), t.engagement, t.repair, t.location)
                   for i, t in w.task_forces.items() if i in (585, 590, 599)}
            out.update({f"wing {i}": (x.mission, x.region, x.base, x.period)
                        for i, x in w.wings.items() if i in (28, 40)})
            return out
        last, lines, ai = snap(), [], 0
        for _day in range(10):
            s.wait(1)
            now = snap()
            for unit, was in last.items():
                cur = now.get(unit)
                if cur == was:
                    continue
                if cur is None:
                    who = "gone"
                elif unit.startswith("tf") and cur[4] != was[4] and cur[:4] == was[:4]:
                    who = "moved only (engine: repair or refuel, or a move under way)"
                elif unit.startswith("tf") and cur[0] != was[0] and cur[2:4] != was[2:4]:
                    who = "game AI (mission, engagement and repair together)"
                    ai += 1
                else:
                    who = "game AI or engine, not told apart"
                    ai += 1
                lines.append(f"{s.date} {unit}: {was} -> {cur} [{who}]")
            last = now
        says = "; ".join(lines) or f"nothing changed in 10 days ({s.date})"
        return ai == 0, says
    s.step("held_10_days", held_10_days)


PLANS = {"vanilla": vanilla}


def run(s: Session, plan) -> int:
    try:
        s.save()
        if not s.report["steps"]:
            s.keep("START")
        plan(s)
        s.keep("END")
    except (Stop, NotNow) as exc:
        s.report["stopped"] = str(exc)
        s.keep("STOPPED")
        s.write()
        s.say(f"STOPPED: {exc}")
        return 2
    s.report.pop("stopped", None)
    s.write()
    bad = [n for n, x in s.report["steps"].items() if not x["pass"]]
    s.say(f"{len(s.report['steps']) - len(bad)} of {len(s.report['steps'])} passed"
          + (f"; failed: {', '.join(bad)}" if bad else ""))
    return 1 if bad else 0


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    for name in ("--pids", "--dll", "--user-dir", "--out"):
        ap.add_argument(name, type=Path, required=True)
    ap.add_argument("--pid", type=int, required=True)
    ap.add_argument("--game-dir", type=Path, default=INSTALL)
    ap.add_argument("--plan", choices=sorted(PLANS), default="vanilla")
    a = ap.parse_args(argv)
    from hoi4_harness import baked, prodcmd
    from hoi4_harness.playset_files import enabled_mod_dirs

    autosave = a.user_dir / "save games" / "autosave.hoi4"
    channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=autosave, dll=a.dll.resolve())
    mods = [m for m in enabled_mod_dirs(a.user_dir)[1] if m.is_dir()]

    def indexes():
        return prodcmd.tag_indexes(a.game_dir, mods)
    index = baked.offline_channel(a.game_dir, TAG).index
    a.out.mkdir(parents=True, exist_ok=True)
    log = a.out / "orders.log"

    def note(line: str) -> None:
        with log.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    route = deskcmd.AirNavyRoute(TAG, lambda order, rule=None: None, lambda: channel, autosave,
                                 indexes, index, domains=("air", "navy"),
                                 unproven=("air", "navy"), log=note)
    shutil.copy2(a.pids, a.out / "pids.json")
    session = Session(route, lambda: route._save(channel), a.out)   # noqa: SLF001
    return run(session, PLANS[a.plan])


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
