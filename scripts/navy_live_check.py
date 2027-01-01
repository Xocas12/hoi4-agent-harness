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
                 say=print, poll_s: float = 20.0, stuck_s: float = 900.0, tick=None, filt=None):
        self._order, self._save, self.out = order, save, out
        #: called on every poll and after every order: the AI filter's lease (#1275)
        self.tick = tick or (lambda: None)
        #: switches the AI filter on (True) or off (False); None on a tree without it
        self.filt = filt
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
            self.tick()
            self.save()
            if self.date != last:
                last, since = self.date, self.clock()
            elif self.clock() - since > self.stuck_s:
                raise Stop(f"the game's clock has not moved from {last}: let it run")
        return until is None or bool(until())

    def order(self, name: str, **args) -> tuple[bool, str]:
        got = self._order({"name": name, "arguments": args})
        self.tick()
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
    """An order that must be refused, and a save after it that shows nothing changed. Refused by
    our own check, nothing was posted, so a change in the save is the game's AI or the engine,
    recorded but not a fail (P10N's refuse_split: the AI merged a wing back meanwhile)."""
    def run():
        before = unchanged()
        ok, text = s.order(order, **args)
        same = unchanged() == before
        ours = not ok and posted_nothing(text)
        note = "" if same else (" | the save changed (not ours: nothing was posted)" if ours
                                else " | THE SAVE CHANGED")
        return (not ok) and (same or ours), text + note
    return run


def posted_nothing(text: str) -> bool:
    """The route's words for an order nothing was posted for: all but the game's own refusal
    (deskcmd.AirNavyRoute: "... refused by the game's own check")."""
    return "refused by the game's own check" not in text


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
    s.step("split", split_step(s, 40))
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
    # held against what was ordered (patrol over 207 after remove_region), not day against day:
    # P10N's pass compared the AI's hold with itself (#1235, withdrawn 12-30)
    s.step("held_10_days", held_step(s, {585: (1, [207])}, {}))


# --- shared steps (P10N's fixes) ---------------------------------------------------------------


def split_step(s: Session, ident: int):
    """Half the wing split off: the old wing keeps the rest and a new wing at the same base (the
    base it has when the order goes; in P10N the AI had moved wing 40 from 13 to 131) has half."""
    def run():
        x = wing(s, ident)
        if x is None or x.planes < 2:
            return False, f"SETUP: wing {ident} is gone or has under 2 planes"
        was, base, planes = set(s.world().wings), x.base, x.planes
        half = planes // 2
        return posted(s, "wing_order", lambda: wing(s, ident).planes == planes - half and any(
            y.id not in was and y.base == base and y.planes == half
            for y in s.world().wings.values()), action="split", wing=ident, planes=half)()
    return run


def claims_of(s: Session, tfs: dict, wings: dict) -> list[tuple[str, str, object, object]]:
    """Each claimed field next to what the save shows now: (unit, field, claimed, shown)."""
    w, out = s.world(), []
    for i, (mission, regions) in tfs.items():
        t = w.task_forces.get(i)
        out += [(f"tf {i}", "mission", mission, t.mission if t else None),
                (f"tf {i}", "regions", sorted(regions), sorted(t.regions) if t else None)]
    for i, (mission, region) in wings.items():
        x = w.wings.get(i)
        out += [(f"wing {i}", "mission", mission, x.mission if x else None),
                (f"wing {i}", "region", region, x.region if x else None)]
    return out


def held_step(s: Session, tfs: dict, wings: dict, days: int = 10):
    """Part two of the pass (#1235), as P10N should have checked it: the orders are given at day
    0, must show in the save at day 0, and every day after is compared with them, not with the
    day before (P10N compared the AI's hold with the AI's hold: TF 585's patrol had been reset 11
    days before its window). ``tfs``: task force -> (mission, regions); ``wings``: wing ->
    (mission bits, region), the values the day-0 orders claimed."""
    def run():
        start = claims_of(s, tfs, wings)
        off = [f"{u} {f}: ordered {c}, save shows {v}" for u, f, c, v in start if c != v]
        if off:
            return False, f"SETUP: the day-0 orders do not show at {s.date}: " + "; ".join(off)
        lost: dict = {}
        for _day in range(days):
            s.wait(1)
            for u, f, c, v in claims_of(s, tfs, wings):
                if c != v and (u, f) not in lost:
                    lost[(u, f)] = f"{s.date} {u} {f}: ordered {c}, save shows {v}"
        says = "; ".join(lost.values()) or f"all {len(start)} ordered values held to {s.date}"
        return not lost, says
    return run


def day0_orders(s: Session, tf_id: int, regions: list[int], wing_id: int, wing_region: int):
    """Patrol over ``regions`` for the task force, then the region and air superiority for the
    wing, as the LLM gives them. Returns the claims, or None and the first order that did not go."""
    steps = [("fleet_order", {"action": "mission", "task_force": tf_id, "mission": "patrol"}),
             ("fleet_order", {"action": "set_regions", "task_force": tf_id, "region": regions[0]})]
    steps += [("fleet_order", {"action": "add_region", "task_force": tf_id, "region": r})
              for r in regions[1:]]
    steps += [("wing_order", {"action": "region", "wing": wing_id, "region": wing_region}),
              ("wing_order", {"action": "mission", "wing": wing_id, "mission": "air_superiority"})]
    for name, args in steps:
        ok, text = s.order(name, **args)
        if not ok:
            return None, f"{name} {args}: {text}"
    s.wait(1, lambda: tf(s, tf_id) is not None and tf(s, tf_id).mission == 1
           and sorted(tf(s, tf_id).regions) == sorted(regions))
    return ({tf_id: (1, list(regions))}, {wing_id: (1, wing_region)}), ""


# --- the P10N retest (P10R): only P10N's failed steps, plus P10F's filter run ------------------

#: sea regions tried one by one (add, then remove) on two task forces: the game's own check wants
#: a per-region value (map region +0xa8 > 0, 0xdbf6a0) that is not in the save
SWEEP = (206, 207, 173, 174, 16, 42, 43, 65)


_STACK_ROW = re.compile(r"^(\d+);0;(-?[\d.]+);-?[\d.]+;(-?[\d.]+);", re.M)


def positions(game_dir: Path) -> dict[int, tuple[float, float]]:
    """Province -> where the game stands its units (map/unitstacks.txt, type 0), map pixels."""
    try:
        text = (game_dir / "map" / "unitstacks.txt").read_text(encoding="utf-8-sig",
                                                               errors="replace")
    except OSError:
        return {}
    return {int(m.group(1)): (float(m.group(2)), float(m.group(3)))
            for m in _STACK_ROW.finditer(text)}


def choose(s: Session, index, where: dict[int, tuple[float, float]] | None = None) -> dict:
    """The units and targets each step uses, picked from the save in front of it and run through
    the planner the route uses, so a step fails on the game, never on a choice our own check
    refuses. What cannot be picked is None, with the reason in 'why'."""
    from hoi4_harness import air_navy as an
    from hoi4_harness import raid_plan

    w = s.world()
    why: list[str] = []
    out: dict = {}
    missed: dict[int, str] = {}

    def base_prov(base):
        """The province of an air base's building (raid_plan.base_province, #1325), or None with
        the reason kept for the SETUP message."""
        state = (w.bases.get(base) or {}).get("state")
        if not state:
            missed[base] = f"air base {base} has no state in the save"
            return None
        prov, reason = raid_plan.base_province(index, state, "air_base")
        if prov is None:
            missed[base] = reason
        return prov
    far = sorted(w.task_forces.values(), key=lambda t: (t.location == t.home, t.id))
    patrolling = [t for t in w.task_forces.values() if t.mission == 1 and t.regions]
    out["tf_far"] = far[0].id if far else None
    # the control and the second fleet's regions: a patrol in ANOTHER fleet (regions are a
    # fleet's, so one in the same fleet would repeat the first)
    other = [t for t in patrolling if not far or t.fleet != far[0].fleet]
    out["tf_patrol"] = other[0].id if other else None
    if not other:
        why.append("no task force of another fleet patrols regions now (the sweep's control)")
    t = w.task_forces.get(out["tf_far"]) if out["tf_far"] else None
    ports = []
    for p in sorted(w.naval_bases):
        held = anc.port_holder(w, p, index)
        if held in w.friends and (t is None or p != t.home):
            ports.append((held != TAG, -w.naval_bases[p], p))
    out["home"] = sorted(ports)[0][2] if ports else None
    if out["home"] is None:
        why.append("no friendly port other than the fleet's home")
    mover = next((x for x in w.task_forces.values() if len(x.path) > 2), None)
    if mover:
        out["move"] = (mover.id, mover.path[2])
    else:
        away = next((x for x in w.task_forces.values() if x.home and x.location != x.home), None)
        out["move"] = (away.id, away.home) if away else None
    if out["move"] is None:
        why.append("no task force under way or away from home")
    # idle wings first (no mission to disturb), then the largest
    wings = sorted(w.wings.values(), key=lambda x: (x.mission != 0, -x.planes, x.id))
    out["split"] = wings[0].id if wings and wings[0].planes >= 2 else None
    rest = [x for x in wings if x.id != out["split"]]
    out["rebase"] = None
    # a wing with no transfer under way: the cancel must find OUR transfer, not the AI's
    still = [x for x in rest if x.transferring is None]
    if still:
        x = still[0]
        bases = [b for b in sorted(w.usable_bases) if b != x.base and b in w.bases]

        def spot(base):
            prov = base_prov(base)
            return (where or {}).get(prov) if prov else None
        here = spot(x.base)
        if bases and here:
            # the farthest base: its transfer takes longest, so the cancel finds it under way
            # (the step still checks the save shows it under way, and says SETUP if not)
            far = max(bases, key=lambda b: ((spot(b) or here)[0] - here[0]) ** 2
                      + ((spot(b) or here)[1] - here[1]) ** 2)
            if spot(far):
                out["rebase"] = (x.id, x.base, far)
    if out["rebase"] is None:
        why.append("no second wing with another usable base"
                   + (f" ({'; '.join(sorted(set(missed.values())))})" if missed else ""))
    prov_region, _names, _sea = an.region_map(index)
    out["air"] = None
    for x in rest:
        if out["rebase"] and x.id == out["rebase"][0]:
            continue
        if x.allowed and not x.allowed & 1:
            continue
        prov = base_prov(x.base)
        rid = prov_region.get(prov) if prov else None
        if rid:
            out["air"] = (x.id, rid)
            break
    if out["air"] is None:
        why.append("no third wing that flies air superiority over a known home region"
                   + (f" ({'; '.join(sorted(set(missed.values())))})" if missed else ""))
    checks = []
    if out["home"]:
        checks.append(lambda: anc.plan_fleet({"action": "home_base", "task_force": out["tf_far"],
                                              "province": out["home"]}, w, index))
    if out["move"]:
        checks.append(lambda: anc.plan_fleet({"action": "move", "task_forces": [out["move"][0]],
                                              "province": out["move"][1]}, w, index))
    if out["split"]:
        checks.append(lambda: anc.plan_wing({"action": "split", "wing": out["split"],
                                             "planes": w.wings[out["split"]].planes // 2},
                                            w, index))
    if out["rebase"]:
        checks.append(lambda: anc.plan_wing({"action": "rebase", "wing": out["rebase"][0],
                                             "base": out["rebase"][2]}, w, index))
    if out["air"]:
        checks.append(lambda: anc.plan_wing({"action": "region", "wing": out["air"][0],
                                             "region": out["air"][1]}, w, index))
    for check in checks:
        try:
            check()
        except anc.Refused as exc:
            why.append(f"our planner refuses a choice: {exc}")
    out["why"] = why
    return out


def retest(s: Session, index=None, where=None) -> None:
    """P10R: P10N's failed steps, each target picked and pre-checked on the save in front of it.
    In order: the region sweeps, set/add/remove on two fleets, the held-orders step twice (AI
    filter off, recorded; on, graded), move, home_base, split, rebase and cancel, then the
    orders never tried live (engagement, repair, period, aggressiveness) and disband last."""
    if s.filt is not None:
        s.filt(True)
    pick = choose(s, index, where)
    s.trial("choices", lambda: (True, json.dumps(pick)))
    accepted: dict[int, list[int]] = {}

    def sweep(tf_id, readd: bool):
        """``readd``: the control. A region the task force already patrols (the AI gave it) is
        removed and given back once: refused too means the game's check refuses our posts
        whatever the region, not that this task force cannot reach it."""
        def run():
            got, control = [], readd
            for r in SWEEP:
                t = tf(s, tf_id)
                if t is None:
                    return True, f"task force {tf_id} is gone; " + "; ".join(got)
                if r in t.regions:
                    if not control:
                        got.append(f"{r}: already held")
                        continue
                    control = False
                    ok, text = s.order("fleet_order", action="remove_region", task_force=tf_id,
                                       region=r)
                    gone = ok and s.wait(1, lambda r=r: r not in tf(s, tf_id).regions)
                    got.append(f"{r}: held, removed {'yes' if gone else 'NO'} ({text})")
                    if not gone:
                        continue
                ok, text = s.order("fleet_order", action="add_region", task_force=tf_id, region=r)
                shown = ok and s.wait(1, lambda r=r: tf(s, tf_id) is not None
                                      and r in tf(s, tf_id).regions)
                got.append(f"{r}: {'TAKEN' if shown else 'refused'} ({text})")
                if shown:
                    accepted.setdefault(tf_id, []).append(r)
                    s.order("fleet_order", action="remove_region", task_force=tf_id, region=r)
            return True, "; ".join(got)
        return run
    for key in ("tf_far", "tf_patrol"):
        if pick[key]:
            s.trial(f"region_sweep_tf{pick[key]}", sweep(pick[key], key == "tf_patrol"))
    a = pick["tf_far"]
    good = accepted.get(a, [])

    def regions_on(t_id, took, suffix):
        """set, add and remove on ``t_id``'s fleet, with two regions the sweep saw it take
        (#1235 P10R4: the region orders name the fleet; a second fleet so one odd fleet does
        not decide it)."""
        if len(took) < 2:
            s.step(f"set_regions{suffix}", lambda: (False, (
                f"the game took {took} of {list(SWEEP)} on task force {t_id}'s fleet: see the "
                f"region_sweep notes")))
            return
        s.step(f"set_regions{suffix}", posted(
            s, "fleet_order", lambda: tf(s, t_id).regions == [took[0]], days=1,
            action="set_regions", task_force=t_id, region=took[0]))
        s.step(f"add_region{suffix}", posted(
            s, "fleet_order", lambda: took[1] in tf(s, t_id).regions, days=1,
            action="add_region", task_force=t_id, region=took[1]))
        s.step(f"remove_region{suffix}", posted(
            s, "fleet_order", lambda: took[0] not in tf(s, t_id).regions, days=1,
            action="remove_region", task_force=t_id, region=took[0]))

    if a and good:
        s.step("patrol", posted(s, "fleet_order", lambda: tf(s, a).mission == 1, days=1,
                                action="mission", task_force=a, mission="patrol"))
    if a:
        regions_on(a, good, "")
    b = pick["tf_patrol"]
    if b and tf(s, b) is not None and tf(s, a) is not None and tf(s, b).fleet != tf(s, a).fleet:
        regions_on(b, accepted.get(b, []), "_fleet2")
    else:
        s.step("set_regions_fleet2", lambda: (False, (
            f"SETUP: no second fleet: task force {b} is gone or in task force {a}'s fleet")))

    # held_10_days next: it needs the regions above, and a crash in a later step costs it nothing
    if not good or not pick["air"]:
        s.step("held_10_days_filter_on", lambda: (False, (
            f"SETUP: it needs a sea region the game took on task force {a} and a wing to order; "
            f"the game took {good or 'none'} of {list(SWEEP)} (see the region_sweep notes), "
            f"wing and region: {pick['air'] or 'none'} ({'; '.join(pick['why']) or 'no reason'})")))
        held = False
    else:
        held = True
        regions, (wid, rid) = good[:2], pick["air"]
        for phase, on in (("filter_off", False), ("filter_on", True)):
            if s.filt is None and on:
                s.step(f"held_10_days_{phase}",
                       lambda: (False, "this tree has no AI filter (#1279)"))
                continue
            if s.filt is not None:
                s.filt(on)
            claims, err = day0_orders(s, a, regions, wid, rid)
            run = ((lambda e=err: (False, "SETUP: " + e)) if claims is None
                   else held_step(s, *claims))
            if on:
                s.step(f"held_10_days_{phase}", run)
            else:    # expected to fail without the filter: recorded, not graded
                s.trial(f"held_10_days_{phase}", run)

    from hoi4_harness import air_navy as an

    prov_region, _names, sea = an.region_map(index)

    def near_sea(t):
        here = (where or {}).get(t.location)
        if here is None:
            return None
        skip = {t.location, *t.path}
        spots = [(((x - here[0]) ** 2 + (y - here[1]) ** 2), p) for p, (x, y) in
                 (where or {}).items() if p not in skip and prov_region.get(p) in sea]
        return min(spots)[1] if spots else None

    if pick["move"]:
        m = pick["move"][0]

        def move():
            """Before home_base (P10R3: the move came after the fleet's home was moved to 6389
            and the task force itself said it cannot reach the target). The target is the sea
            province nearest the task force now that is not on the path it already has, so the
            order is in reach and a path ending there is ours, not the AI's."""
            t = tf(s, m)
            if t is None:
                return False, f"SETUP: task force {m} is gone"
            target = near_sea(t)
            if target is None:
                return False, (f"SETUP: no sea province near task force {m}'s location "
                               f"{t.location} off its own path (map positions or regions missing)")
            # taken: the game planned the route there (the path ends at it) or it has arrived
            return posted(s, "fleet_order", lambda: tf(s, m) is not None and (
                tf(s, m).location == target or (tf(s, m).path or (None,))[-1] == target),
                days=2, action="move", task_forces=[m], province=target)()
        s.step("move", move)
    if s.filt is not None:
        s.filt(True)         # the rest with the filter on, as a commanding LLM plays
    if pick["home"] and tf(s, a) is not None:
        fleet = tf(s, a).fleet
        s.step("home_base", posted(s, "fleet_order", lambda: all(
            t.home == pick["home"] for t in s.world().task_forces.values() if t.fleet == fleet),
            days=1, action="home_base", task_force=a, province=pick["home"]))
    s.step("refuse_home_base", refused(s, "fleet_order", lambda: tf(s, a).home,
                                       action="home_base", task_force=a, province=8504))
    if pick["split"]:
        parent = pick["split"]
        before = set(s.world().wings)
        s.step("split", split_step(s, parent))

        def split_held():
            """#1426: both wings still there, apart, after one AI planning cycle (4 days) with
            the filter on: the route holds the parent at once and the new wing once a save
            shows it. In P10R3 the AI merged them back within a day."""
            new = [i for i in s.world().wings if i not in before]
            if not new:
                return False, "SETUP: the split's new wing never showed"
            s.wait(5)
            now = s.world().wings
            kept = [i for i in new if i in now]
            return parent in now and bool(kept), (
                f"after 5 days: wing {parent} {'there' if parent in now else 'GONE'} "
                f"({now[parent].planes if parent in now else 0} planes), new wing(s) {new}: "
                f"{kept or 'merged back or gone'}")
        s.step("split_held_5_days", split_held)
        s.step("refuse_split", refused(s, "wing_order", lambda: None, action="split",
                                       wing=pick["split"], planes=100000))
    if pick["rebase"]:
        r, home, far_base = pick["rebase"]

        def rebase_then_cancel():
            ok, text = s.order("wing_order", action="rebase", wing=r, base=far_base)
            if not ok:
                return False, "the rebase itself was not posted: " + text
            x = wing(s, r)
            if x is None or x.transferring != far_base:
                return False, (f"SETUP: the save after the rebase shows wing {r} at base "
                               f"{x and x.base}, transferring to {x and x.transferring}: nothing "
                               f"under way to cancel (base {far_base} too near?): {text}")
            ok, text2 = s.order("wing_order", action="cancel_rebase", wing=r)
            s.wait(2)
            x = wing(s, r)
            kept = x is not None and x.base == home and x.transferring is None
            return ok and kept, (f"{text} / {text2} | after 2 days: base {x and x.base}, "
                                 f"transferring {x and x.transferring}")
        s.step("rebase_then_cancel", rebase_then_cancel)
        s.step("refuse_cancel_rebase", refused(s, "wing_order", lambda: wing(s, r).base,
                                               action="cancel_rebase", wing=r))
    if pick["air"] and not held:
        # held_10_days gives this wing the same region and mission, so these run only without it
        wid, rid = pick["air"]
        s.step("wing_region", posted(s, "wing_order", lambda: wing(s, wid).region == rid, days=1,
                                     action="region", wing=wid, region=rid))
        s.step("wing_mission", posted(s, "wing_order", lambda: bool(wing(s, wid).mission & 1),
                                      days=1, action="mission", wing=wid,
                                      mission="air_superiority"))
    settings_steps(s, pick)
    if s.filt is not None:
        s.filt(False)
        s.trial("after_release", lambda: (True, f"filter released at {s.date}: the AI's next "
                                                "orders to the held units show in later saves"))


#: P10R4 (#1235): the orders never tried live, each set to a value other than the one in the
#: save and graded by the value in the next save
ENGAGEMENT_NEXT = {1: 2}          # rule now -> rule to set (anything else -> 1)
REPAIR_NEXT = {3: 5}              # mode now -> mode to set (anything else -> 3)


def wing_block(text: str, ident: int) -> str:
    """The save's block of air wing ``ident`` ('' when gone)."""
    at = text.find(f"\n\t\t\tair_wings={{\n\t\t\t\tid={{ id={ident} type=69 }}")
    if at < 0:
        return ""
    open_at = text.index("{", at)
    return text[open_at:anc.sg.matching_brace(text, open_at)]


def settings_steps(s: Session, pick: dict) -> None:
    """engagement and repair on a task force, period and aggressiveness on a wing, then disband
    on the smallest wing the plan does not use. Each sets a value other than the save's and
    passes only on the value the next save shows."""
    t_id = pick["tf_far"]
    t = tf(s, t_id) if t_id else None
    if t is None:
        s.step("engagement", lambda: (False, f"SETUP: task force {t_id} is gone"))
    else:
        rule = ENGAGEMENT_NEXT.get(t.engagement, 1)
        s.step("engagement", posted(s, "fleet_order", lambda: tf(s, t_id).engagement == rule,
                                    days=1, action="engagement", task_forces=[t_id], rule=rule))
        t = tf(s, t_id)
        mode = REPAIR_NEXT.get(t.repair if t else None, 3)
        s.step("repair", posted(s, "fleet_order", lambda: tf(s, t_id).repair == mode, days=1,
                                action="repair", task_forces=[t_id], mode=mode))
    used = {pick["split"], (pick["rebase"] or (None,))[0], (pick["air"] or (None,))[0]}
    w = s.world()
    fighters = sorted((x for x in w.wings.values() if x.id not in used and x.transferring is None
                       and x.kind != "transport_plane"), key=lambda x: (x.planes, x.id))
    if not fighters:
        s.step("period", lambda: (False, "SETUP: no wing the plan leaves free"))
        return
    small, other = fighters[0], fighters[-1]
    if other.id != small.id:
        name = "day" if other.period != 0 else "both"
        value = anc.PERIODS[name]
        s.step("period", posted(s, "wing_order", lambda: wing(s, other.id).period == value,
                                days=1, action="period", wing=other.id, period=name))

        def aggressiveness():
            """The save has no aggressiveness key for a wing at the default (none in P10R3's
            saves), so this passes only if one appears with the value set; otherwise it says
            the save cannot show it."""
            before = re.findall(r"\n\t+(\w*aggress\w*)=(\S+)", wing_block(s.text, other.id))
            ok, text = s.order("wing_order", action="aggressiveness", wing=other.id, level="low")
            s.wait(1)
            after = re.findall(r"\n\t+(\w*aggress\w*)=(\S+)", wing_block(s.text, other.id))
            shown = any(v.startswith("2") or v.startswith("0.5") for _k, v in after)
            return ok and shown, (f"{text} | the wing's block: before {before or 'no key'}, "
                                  f"after {after or 'no key (the save cannot show it)'}")
        s.step("aggressiveness", aggressiveness)
    # disband last, on the smallest wing the plan does not use
    s.step("disband", posted(s, "wing_order", lambda: wing(s, small.id) is None, days=1,
                             action="disband", wing=small.id))


# --- P11: the three checks not yet seen live, side by side (#1235, #1426) ---------------------

#: P11 (#1235 move, #1426 split hold, the cancel hold): from a copy of P10R4's END save
#: (1941.2.8.11), so each unit is where it must be at load and nothing waits for the AI. Expected
#: values are in docs/live-check-holds.md. Every wait is capped at HOLD_DAYS game days.
HOLD_DAYS = 5
SPLIT_WING, CANCEL_WING, CANCEL_TO, MOVE_TF = 40, 6, 199, 585


def near_sea(t, where, prov_region, sea, kinds=None, regions=None):
    """The SEA province (definition.csv) nearest task force ``t`` that is not where it is or on
    its path: a route that ends there is ours, not the one it already has. ``regions``: only in
    those strategic regions. #1460 P11: a province of a sea region is not always sea (region 206
    lists 408, Visby, a Swedish port), and the game refused it."""
    here = (where or {}).get(t.location)
    if here is None:
        return None
    skip = {t.location, *t.path}
    spots = [(((x - here[0]) ** 2 + (y - here[1]) ** 2), p) for p, (x, y) in
             (where or {}).items() if p not in skip and prov_region.get(p) in sea
             and (kinds is None or kinds.get(p) == "sea")
             and (regions is None or prov_region.get(p) in regions)]
    return min(spots)[1] if spots else None


def move_choices(w, t, index, where) -> list[tuple[str, int]]:
    """Three targets for a move, each one the planner takes (its own check), best first: the
    nearest sea province in the task force's own region; the nearest in a mission region the
    save shows in reach of its home base; its fleet's home port (a port it may use)."""
    from hoi4_harness import air_navy as an

    prov_region, _names, sea = an.region_map(index)
    kinds = an.province_kinds(index)
    here = prov_region.get(t.location)
    reach = {r for r in t.regions if r not in t.out_of_reach and r != here}
    picks = [("own region", near_sea(t, where, prov_region, sea, kinds, {here})),
             ("mission region in reach", near_sea(t, where, prov_region, sea, kinds, reach)
              if reach else None),
             ("home port", t.home if t.home and t.home != t.location else None)]
    out = []
    for label, prov in picks:
        if prov is None or prov in [p for _l, p in out]:
            continue
        try:
            anc.plan_fleet({"action": "move", "task_forces": [t.id], "province": prov}, w, index)
        except anc.Refused:
            continue
        out.append((label, prov))
    return out


def move_in_turn(s: Session, tf_id: int, choices: list[tuple[str, int]]) -> tuple[bool, str, int]:
    """Post the move to each choice in turn until the game's own check takes one. A refused
    move posts nothing, so the check is asked with no effect on the game (#1460)."""
    said = []
    for label, prov in choices:
        ok, text = s.order("fleet_order", action="move", task_forces=[tf_id], province=prov)
        said.append(f"{label} {prov}: {text}")
        if ok:
            return True, " / ".join(said), prov
    return False, " / ".join(said) or "SETUP: no target the planner takes", 0


def holds(s: Session, index=None, where=None) -> None:
    """Day 0: the move, the split and the rebase-then-cancel are posted one after another with
    the AI filter on, as a commanding LLM plays. Then one save a game day for HOLD_DAYS days,
    each kept (DAY1..), and the three graded on that timeline:

    - move: a save within 1 day shows a route ending at the target (or the task force there),
      and it is at the target by day 3 (recorded; the pass is the route);
    - split_held: the parent and the new wing both there, at the parent's base, every day to
      day 5, and the new wing on the AI filter's held list;
    - cancel_held: the wing at its base with no transfer under way every day to day 5."""
    from hoi4_harness import air_navy as an

    if s.filt is not None:
        s.filt(True)
    w = s.world()
    prov_region, _names, sea = an.region_map(index)
    route = s._order                                             # noqa: SLF001 - the route
    t = w.task_forces.get(MOVE_TF)
    choices = move_choices(w, t, index, where) if t is not None else []
    target = choices[0][1] if choices else None
    x, c = w.wings.get(SPLIT_WING), w.wings.get(CANCEL_WING)
    s.trial("choices", lambda: (True, json.dumps({
        "move": [MOVE_TF, choices, t and t.location, t and list(t.path), t and t.mission],
        "split": [SPLIT_WING, x and x.base, x and x.planes],
        "cancel": [CANCEL_WING, c and c.base, CANCEL_TO, c and c.transferring]})))
    timeline: list[dict] = []

    def look() -> dict:
        w = s.world()
        t, p, c = (w.task_forces.get(MOVE_TF), w.wings.get(SPLIT_WING), w.wings.get(CANCEL_WING))
        row = {"date": s.date,
               "move": t and [t.location, list(t.path[-1:]), t.mission],
               "split_parent": p and [p.base, p.planes],
               # a wing the day-0 save did not have, at the split wing's base: the split's
               "new_wings": {i: [y.base, y.planes] for i, y in w.wings.items()
                             if i not in first and x is not None and y.base == x.base},
               "cancel": c and [c.base, c.transferring],
               "held": sorted(f"{k} {i}" for k, i in getattr(route, "held_units", list)())}
        timeline.append(row)
        return row

    first = set(w.wings)
    said: dict[str, str] = {}

    def day0():
        nonlocal target
        if t is None or not choices:
            said["move"] = f"SETUP: task force {MOVE_TF} is gone or no target the planner takes"
        else:
            ok, text, target = move_in_turn(s, MOVE_TF, choices)
            said["move"] = ("" if ok else "NOT POSTED: ") + text
        if x is None or x.planes < 2:
            said["split"] = f"SETUP: wing {SPLIT_WING} is gone or has under 2 planes"
        else:
            ok, text = s.order("wing_order", action="split", wing=SPLIT_WING,
                               planes=x.planes // 2)
            said["split"] = ("" if ok else "NOT POSTED: ") + text
        if c is None or c.transferring is not None:
            said["cancel"] = f"SETUP: wing {CANCEL_WING} is gone or already under way"
        else:
            ok, text = s.order("wing_order", action="rebase", wing=CANCEL_WING, base=CANCEL_TO)
            y = s.world().wings.get(CANCEL_WING)
            if not ok or y is None or y.transferring != CANCEL_TO:
                said["cancel"] = (f"SETUP: the save after the rebase shows no transfer to "
                                  f"{CANCEL_TO} under way ({y and y.transferring}): {text}")
            else:
                ok2, text2 = s.order("wing_order", action="cancel_rebase", wing=CANCEL_WING)
                said["cancel"] = ("" if ok2 else "NOT POSTED: ") + f"{text} / {text2}"
        s.keep("DAY0")
        look()
        return True, "; ".join(f"{k}: {v}" for k, v in said.items())
    s.step("day0_orders", day0)
    for n in range(1, HOLD_DAYS + 1):
        s.wait(1)
        s.keep(f"DAY{n}")
        look()
    s.trial("timeline", lambda: (True, json.dumps(timeline)))

    def move_step():
        if said["move"].startswith(("SETUP", "NOT POSTED")):
            return False, said["move"]
        routed = [r["date"] for r in timeline[:2] if r["move"] and (
            r["move"][0] == target or r["move"][1] == [target])]
        there = [r["date"] for r in timeline[:4] if r["move"] and r["move"][0] == target]
        return bool(routed), (f"{said['move']} | route to {target} shown at {routed or 'NO SAVE'}"
                              f"; at {target} at {there or 'not by day 3'}")
    s.step("move", move_step)

    def split_step():
        if said["split"].startswith(("SETUP", "NOT POSTED")):
            return False, said["split"]
        new = sorted({i for r in timeline for i in r["new_wings"]})
        if not new:
            return False, f"{said['split']} | no new wing in any save to day {HOLD_DAYS}"
        kept = all(r["split_parent"] and all(i in r["new_wings"] for i in new)
                   for r in timeline[1:])
        held = all(f"wing {i}" in timeline[-1]["held"] for i in [SPLIT_WING, *new])
        days = [(r["date"], r["split_parent"], r["new_wings"]) for r in timeline]
        return kept and held, (f"{said['split']} | new wing(s) {new}; day by day parent/new: "
                               f"{days}; both held at the end: {held}")
    s.step("split_held_5_days", split_step)

    def cancel_step():
        if said["cancel"].startswith(("SETUP", "NOT POSTED")):
            return False, said["cancel"]
        home = c.base
        kept = all(r["cancel"] and r["cancel"][0] == home and r["cancel"][1] is None
                   for r in timeline[1:])
        return kept, (f"{said['cancel']} | day by day base/transfer: "
                      f"{[(r['date'], r['cancel']) for r in timeline]}")
    s.step("cancel_held_5_days", cancel_step)
    if s.filt is not None:
        s.filt(False)


def move_only(s: Session, index=None, where=None) -> None:
    """P11b (#1460): the move alone, about five minutes on the P11 start save: up to three
    targets the planner takes, tried in turn until the game's check takes one, then one game
    day for the save to show the route (or the task force there). Expected values:
    docs/live-check-holds.md."""
    w = s.world()
    t = w.task_forces.get(MOVE_TF)
    choices = move_choices(w, t, index, where) if t is not None else []
    s.trial("choices", lambda: (True, json.dumps({"move": [MOVE_TF, choices, t and t.location,
                                                           t and list(t.path), t and t.home]})))
    taken: dict = {}

    def run():
        if t is None or not choices:
            return False, f"SETUP: task force {MOVE_TF} is gone or no target the planner takes"
        ok, text, prov = move_in_turn(s, MOVE_TF, choices)
        if not ok:
            return False, "NOT POSTED: " + text
        taken["prov"] = prov
        shown = s.wait(1, lambda: tf(s, MOVE_TF) is not None and (
            tf(s, MOVE_TF).location == prov or (tf(s, MOVE_TF).path or (None,))[-1] == prov))
        s.keep("MOVE_DAY1")
        x = tf(s, MOVE_TF)
        return shown, (f"{text} | at {s.date}: location {x and x.location}, path ends "
                       f"{x and list(x.path[-1:])}" + ("" if shown else " | THE SAVE DOES NOT SHOW IT"))
    s.step("move", run)


PLANS = {"vanilla": vanilla, "retest": retest, "holds": holds, "move": move_only}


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
    import inspect

    held = "filtered" in inspect.signature(deskcmd.AirNavyRoute).parameters   # #1279's tree
    route = deskcmd.AirNavyRoute(TAG, lambda order, rule=None: None, lambda: channel, autosave,
                                 indexes, index, domains=("air", "navy"),
                                 unproven=("air", "navy"), log=note,
                                 **({"filtered": ()} if held else {}))
    tick = filt = None
    if held:
        def tick():
            # the responder's pass, as in a real game: the standing orders' review (it holds a
            # split's new wing once a save shows it, #1426), then the AI filter's list
            for line in route.keep():
                note(f"standing: {line}")
            said = route.keep_filter()
            if said:
                note(f"ai filter: {said}")

        def filt(on: bool) -> None:
            route.filtered = {"air", "navy"} if on else set()
            note(f"ai filter {'ON' if on else 'OFF'}: "
                 + (route.keep_filter() if on else route.release_filter()))
    shutil.copy2(a.pids, a.out / "pids.json")
    session = Session(route, lambda: route._save(channel), a.out,   # noqa: SLF001
                      tick=tick, filt=filt)
    plan = PLANS[a.plan]
    where = positions(a.game_dir)
    return run(session, (lambda s: plan(s, index, where)) if a.plan in ("retest", "holds", "move")
               else plan)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
