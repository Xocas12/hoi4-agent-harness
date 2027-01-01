"""The one rig session that proves the intelligence orders and the hold on the game's spy AI
(#1073 to #1076): every order through spycmd.SpyRoute, the route the LLM's orders take, each judged
by what a later save shows, never by the DLL's ack alone.

    python scripts/spy_live_check.py --pid N --pids <run>/pids.json --dll <dir>/llmb_cmd.dll ^
        --user-dir C:/dev/hoi4-rehearse/user --out C:/dev/hoi4-rehearse/livechecks/P8 ^
        [--plan kx|spymaster|handover|rest|advisor|again|load] [--skip step,step]

Start it with the game loaded and still paused: its first act is the hold, before the game's AI has
had a day. It then says when to let the clock run. Everything it finds goes to ``--out``:
``report.json`` (per step: pass, the order's own text, what the save showed), ``steps/NN-*.txt`` (the
country's agency and operations as the save writes them, after each step), and whole saves at the
start, at the end and at each failure. Run again with the same ``--out`` it goes on after the last
passed step. Exit 0: all passed; 1: some failed; 2: it could not run.

Plans: ``vanilla`` (R10_S4d_1941.hoi4: GER, SPR), ``kx`` (KX_1936_GER.hoi4: GER),
``spymaster`` (V1B_1941-05-16.hoi4 or V1B_1941-07-03.hoi4: USA),
``handover`` (V1B_1942-01-12.hoi4: ITA asks GER; USA is refused), ``rest`` (the same save: ENG gives
every order no other plan has given, then handover's steps, then ITA asks for a second post),
``advisor`` (the same save: an advisor out of a post and back in; needs the DLL of #1300),
``again`` (the same save, started afresh: what ``rest`` could not show in P8R),
``load`` (the same save, started afresh, with no hold and no order: what a load alone does).
Rig only.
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

from hoi4_harness import cmdchannel, spy_ops, spy_plan, spycmd  # noqa: E402
from hoi4_harness.prodcmd import NotNow  # noqa: E402

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
#: The hold is asked for again before every step; a dead script loses it after this long.
HOLD_S = 1800


def day(text: str) -> date:
    y, m, d = (int(x) for x in text.split(".")[:3])
    return date(y, m, min(d, 28) if m == 2 else d)


class Stop(Exception):
    """The session cannot go on."""


class Side:
    """One country as the last save shows it."""

    def __init__(self, text: str, tag: str):
        self.w, self.b = spy_plan.world(text, tag), spy_ops.board(text, tag)

    def spies(self) -> dict:
        """What only an order, or the AI, changes: compared across the held month."""
        return {"missions": {str(o.id): f"{o.mission} {o.target} {o.state or ''}".strip()
                             for o in self.w.operatives.values() if o.status not in spy_plan.BUSY},
                "ciphers": sorted(c.target for c in self.w.ciphers.values() if c.working),
                "queue": list(self.w.queue), "operations": sorted(self.b.ops)}


class Session:
    def __init__(self, route_of, save, hold, out: Path, *, sleep=time.sleep, clock=time.monotonic,
                 say=print, poll_s: float = 20.0, stuck_s: float = 900.0):
        self.route_of, self._save, self._hold = route_of, save, hold
        self.out, self.sleep, self.clock, self.say = out, sleep, clock, say
        self.poll_s, self.stuck_s = poll_s, stuck_s
        self.text = ""
        self.report = {"steps": {}, "notes": []}
        self.tags: set[str] = set()
        self.skip: set[str] = set()
        for route in route_of.values():         # every save a route asks for is this session's too
            route._save = self._kept(route._save)                               # noqa: SLF001
        out.mkdir(parents=True, exist_ok=True)
        (out / "steps").mkdir(exist_ok=True)
        old = out / "report.json"
        if old.is_file():
            self.report = json.loads(old.read_text(encoding="utf-8"))

    def _kept(self, save):
        def fn(channel):
            self.text = save(channel)
            return self.text
        return fn

    # --- the game ---
    def save(self) -> str:
        self.text = self._save()
        return self.text

    def side(self, tag: str) -> Side:
        return Side(self.text, tag)

    @property
    def date(self) -> str:
        found = re.search(r'\ndate="?([\d.]+)', self.text[:4096])
        return found.group(1) if found else ""

    def hold(self, seconds: int = HOLD_S) -> dict:
        said = {}
        for tag in sorted(self.tags):
            ack = self._hold(tag, seconds)
            if not ack or ack.refused or ack.held is None:
                raise Stop(f"no hold for {tag}: {getattr(ack, 'refused', '') or 'no answer'}")
            said[tag] = {"held": ack.held, "skipped": ack.skipped}
        return said

    def wait(self, days: int, until=None) -> bool:
        """Saves now and then until ``days`` game days have passed, or ``until()`` is true."""
        start, last, since = day(self.date), self.date, self.clock()
        while (day(self.date) - start).days < days:
            if until is not None and until():
                return True
            self.sleep(self.poll_s)
            if self.tags:
                self.hold()
            self.save()
            if self.date != last:
                last, since = self.date, self.clock()
            elif self.clock() - since > self.stuck_s:
                raise Stop(f"the game's clock has not moved from {last}: let it run")
        return until is None or bool(until())

    def order(self, tag: str, name: str, **args) -> tuple[bool, str]:
        got = self.route_of[tag]({"name": name, "arguments": args})
        return got.ok, got.text

    # --- the record ---
    def step(self, name: str, tag: str, run) -> bool:
        if self.report["steps"].get(name, {}).get("pass"):
            return True
        if name in self.skip:
            self.report["steps"][name] = {"pass": False, "skipped": True, "says": "left out (--skip)"}
            self.write()
            return False
        began = self.date
        try:
            if self.tags:
                self.hold()
            ok, says = run()
        except Stop:
            raise
        except Exception as exc:  # noqa: BLE001 - a step that breaks is a failed step
            ok, says = False, f"{type(exc).__name__}: {exc}"
        number = len(self.report["steps"]) + 1
        self.report["steps"][name] = {"pass": bool(ok), "from": began, "to": self.date, "says": says}
        blocks = "\n".join(self.raw(tag, key) for key in ("intelligence_agency", "operations"))
        (self.out / "steps" / f"{number:02d}-{name}.txt").write_text(blocks, encoding="utf-8")
        if not ok:
            self.keep(f"FAIL_{name}")
        self.write()
        self.say(f"{'PASS' if ok else 'FAIL'} {name} ({self.date}): {says}")
        return bool(ok)

    def trial(self, name: str, tag: str, run) -> None:
        """An order tried for the record; it does not count (the state may not allow it)."""
        try:
            self.report["notes"].append({name: run()[1], "date": self.date})
        except Exception as exc:  # noqa: BLE001 - only a note
            self.report["notes"].append({name: f"{type(exc).__name__}: {exc}"})
        self.write()

    def raw(self, tag: str, key: str) -> str:
        at = self.text.find(f"\n\t{tag}={{")
        start = self.text.find(f"\n\t\t{key}={{", at)
        end = self.text.find("\n\t\t}", start)
        nxt = self.text.find("\n\t}\n", at)
        return self.text[start:end + 4] if 0 <= at < start < (nxt if nxt > 0 else start + 1) else ""

    def keep(self, name: str) -> None:
        (self.out / f"{name}.hoi4").write_text(self.text, encoding="utf-8", newline="\n")

    def write(self) -> None:
        (self.out / "report.json").write_text(json.dumps(self.report, indent=1), encoding="utf-8")


# --- the proofs -------------------------------------------------------------------------------


def doing(s: Session, tag: str, ident: int, mission: str, state: int = 0, target: str = "") -> bool:
    one = s.side(tag).w.operatives.get(ident)
    return (one is not None and one.mission == mission and (not state or one.state == state)
            and (not target or one.target == target))


def simple(s: Session, tag: str, order: str, proof, **args):
    """An order, and a proof read from the save after it."""
    def run():
        ok, text = s.order(tag, order, **args)
        shown = bool(proof(s.side(tag)))
        return ok and shown, text + ("" if shown else " | THE SAVE DOES NOT SHOW IT")
    return run


def refused(s: Session, tag: str, why: str, order: str, **args):
    """An order the harness must refuse by itself, with this reason."""
    def run():
        ok, text = s.order(tag, order, **args)
        return not ok and why in text, text
    return run


def later(s: Session, days: int, proof, what: str):
    def run():
        ok = s.wait(days, proof)
        return ok, f"{what}: {'yes' if ok else 'NO'}, by {s.date}"
    return run


def prepare(s: Session, tag: str, note: str, **args):
    """Prepare an operation and remember its id under ``note``."""
    def run():
        had = set(s.side(tag).b.ops)
        ok, text = s.order(tag, "prepare_operation", **args)
        new = [o for i, o in s.side(tag).b.ops.items() if i not in had]
        s.report[note] = new[0].id if new else None
        crewed = bool(new) and set(args.get("operatives", ())) <= set(new[0].slots)
        return ok and crewed, text
    return run


def moved(s: Session, tag: str, ident: int, state: int):
    """An operation aimed at another state: the save's target province is one of that state's."""
    def run():
        was = s.side(tag).b.ops[ident].provinces
        ok, text = s.order(tag, "change_operation", operation=ident, change="move", state=state)
        now = s.side(tag).b.ops[ident].provinces
        return ok and bool(now) and now != was, f"{text} | target_provinces {was} -> {now}"
    return run


def runs(s: Session, tag: str, ident: int | None, days: int):
    """An operation aimed at a state starts within ``days`` and is still under way a week later,
    aimed where our order aimed it: the game took the province (#1326)."""
    def run():
        first = s.side(tag).b.ops.get(ident)
        if first is None:
            return False, f"operation {ident} is not in the save"
        started = s.wait(days, lambda: ident not in s.side(tag).b.ops or s.side(tag).b.ops[ident].started)
        begun = s.date
        if not started or ident not in s.side(tag).b.ops:
            return False, f"{first.id} {first.text}: not started by {begun}"
        s.wait(7)
        now = s.side(tag).b.ops.get(ident)
        return now is not None and now.started and now.provinces == first.provinces, (
            f"started by {begun}; on {s.date}: {now.text if now else 'gone'}, target_provinces "
            f"{first.provinces} -> {now.provinces if now else ()}")
    return run


def quiet_from_here(s: Session, tag: str) -> None:
    """The held days ``undisturbed`` judges start now, so that later waits count towards them."""
    s.report.setdefault("quiet", {"from": s.date, "was": s.side(tag).spies(),
                                  "skipped": s.hold()[tag]["skipped"]})
    s.write()


def undisturbed(s: Session, tag: str, days: int):
    """Nobody but the orders moves a held country's spies: what stood at ``quiet_from_here`` (or
    stands now) has not changed when ``days`` have passed since."""
    def run():
        quiet_from_here(s, tag)
        was, first = s.report["quiet"]["was"], s.report["quiet"]["skipped"]
        s.wait(days - (day(s.date) - day(s.report["quiet"]["from"])).days)
        now, last = s.side(tag).spies(), s.hold()[tag]["skipped"]
        left = {k: v for k, v in was["missions"].items() if k in now["missions"]}
        same = (all(now["missions"][k] == v for k, v in left.items())
                and set(now["ciphers"]) <= set(was["ciphers"])      # one can be finished
                and set(now["operations"]) <= set(was["operations"])
                and set(now["queue"]) <= set(was["queue"]))
        return same and last > first, (f"{days} days held, calls held back {first} -> {last}; "
                                       f"was {json.dumps(was)}; is {json.dumps(now)}")
    return run


def handed_back(s: Session, tag: str, idle: int, days: int):
    """The hold is what stops the AI: a free operative stays free under it for ``days`` (on the
    counter-intelligence at home the game gives it, #1339) and is given work by the AI soon after
    the hold is let go."""
    def free() -> bool:
        one = s.side(tag).w.operatives.get(idle)
        return one is not None and spy_plan.at_home(one, tag)

    def at_work() -> bool:
        one = s.side(tag).w.operatives.get(idle)
        return one is not None and (one.status == "on_operation" or (
            one.status not in spy_plan.BUSY and not spy_plan.at_home(one, tag)))

    def run():
        roster = s.side(tag).w.operatives
        if idle not in roster:
            return False, f"operative {idle} was not hired, so there is no idle one to watch"
        if not free():
            ok, text = s.order(tag, "set_operative_mission", operatives=[idle], mission="none")
        else:
            ok, text = True, ""
        if not ok:
            return False, text
        s.wait(days)
        if not free():
            one = s.side(tag).w.operatives.get(idle)
            return False, f"no longer free under the hold: {one.doing if one else 'gone'}"
        before, tags = s.date, set(s.tags)
        s.hold(0)
        s.tags = set()
        worked = s.wait(20, at_work)
        s.tags = tags
        one = s.side(tag).w.operatives.get(idle)
        return worked, (f"free under the hold until {before}; released, then "
                        + (f"the AI gave it work by {s.date}" if worked else "no work after 20 days")
                        + f": {one.doing if one else 'gone'}")
    return run


def vanilla(s: Session) -> None:
    """R10_S4d_1941.hoi4 (1941.9.14). GER: 7 of 7 operatives, ENG's cipher used in July, operation
    43243 one factory day short of ready. SPR: no agency."""
    g, sp = "GER", "SPR"
    s.tags = {g, sp}
    s.step("mission", g, simple(s, g, "set_operative_mission", lambda x: doing(
        s, g, 19698, "build_intel_network", 361), operatives=[19698], mission="build_intel_network",
        state=361))
    s.step("mission_counter", g, simple(s, g, "set_operative_mission", lambda x: doing(
        s, g, 17769, "counter_intelligence"), operatives=[17769], mission="counter_intelligence"))
    # GER used ENG's cipher in July and is half way again: refused before the game is asked (#1334)
    s.step("cipher_used_up", g, refused(s, g, "is not fully decrypted yet: 12375 of 24750",
                                        "run_decryption", target="ENG", action="use"))
    s.step("cipher_stop", g, simple(s, g, "run_decryption", lambda x: not x.w.ciphers["SOV"].working,
                                    target="SOV", action="stop"))
    s.step("cipher_start", g, simple(s, g, "run_decryption", lambda x: x.w.ciphers["SOV"].working,
                                     target="SOV", action="start"))
    s.step("upgrade_cancel", g, simple(
        s, g, "run_agency", lambda x: x.w.upgrading != "upgrade_crypto_strength_2",
        action="cancel_upgrade"))
    for up in ("upgrade_portable_radios", "upgrade_diplo_training"):
        s.step(f"upgrade_queue_{up[8:]}", g, simple(
            s, g, "run_agency", lambda x, up=up: up in (x.w.upgrading, *x.w.queue),
            action="queue_upgrade", upgrade=up))
    s.step("upgrade_unqueue", g, simple(
        s, g, "run_agency", lambda x: "upgrade_diplo_training" not in x.w.queue,
        action="unqueue_upgrade", upgrade="upgrade_diplo_training"))
    s.step("found", sp, simple(s, sp, "run_agency", lambda x: x.w.founding, action="found"))
    s.step("found_cancel", sp, simple(s, sp, "run_agency", lambda x: not x.w.founding,
                                      action="cancel_founding"))
    s.step("found_again", sp, simple(s, sp, "run_agency", lambda x: x.w.founding, action="found"))
    s.step("operation_prepare", g, prepare(s, g, "first", operation="operation_infiltrate_civilian",
                                           target="SOV", operatives=[17769]))
    s.step("operation_crew", g, simple(
        s, g, "crew_operation", lambda x: {17769, 9541} <= set(
            x.b.ops[s.report["first"]].slots), operation=s.report.get("first"),
        operatives=[17769, 9541]))
    s.step("operation_cancel", g, simple(
        s, g, "cancel_operation", lambda x: s.report["first"] not in x.b.ops,
        operation=s.report.get("first")))
    # a second one, prepared and left alone: the AI would crew it, launch it or drop it
    s.step("operation_left", g, prepare(s, g, "second", target="SOV", operatives=[17769],
                                        operation="operation_infiltrate_armed_forces_airforce"))
    s.step("operation_ready", g, later(s, 15, lambda: not spy_ops.lacks(
        s.side(g).b.ops[43243], s.side(g).w, None), "operation 43243 has its factories and operatives"))
    s.step("operation_launch", g, simple(s, g, "launch_operation",
                                         lambda x: x.b.ops[43243].started, operation=43243))
    s.step("dismiss", g, simple(s, g, "dismiss_operative", lambda x: 9541 not in x.w.operatives
                                or x.w.operatives[9541].status == "on_disband", operative=9541))
    quiet_from_here(s, g)               # the last order to these spies: the waits below run inside it

    def hire():
        s.wait(40, lambda: len(s.side(g).w.operatives) < s.side(g).w.slots)
        ok, text = s.order(g, "hire_operative", operative=1020)
        return ok and 1020 in s.side(g).w.operatives, text
    s.step("hire", g, hire)
    s.step("network_grows", g, later(s, 30, lambda: s.side(g).w.networks.get("USA", {}).get(361, 0)
                                     > 0, "operative 19698 has built a network in Maryland (361)"))
    s.step("upgrade_builds", g, later(s, 35, lambda: s.side(g).w.upgrades.get(
        "upgrade_portable_radios", 0) > 0, "upgrade_portable_radios is done"))
    s.step("founded", sp, later(s, 35, lambda: s.side(sp).w.founded, "SPR's agency is founded"))
    s.step("hold_quiet_month", g, undisturbed(s, g, 30))
    s.step("hold_released", g, handed_back(s, g, 1020, 5))
    # SWE's faction has no spy master and SWE is 0.08 initiative short in the save. Its AI may take
    # the seat first, so this is a note; the spymaster plan is the step that counts.
    s.trial("spy_master_SWE", "SWE", take_seat(s, "SWE", 15))


def take_seat(s: Session, tag: str, days: int = 0):
    """The faction's empty spy master seat, taken by the order and paid for in initiative."""
    def run():
        s.save()
        s.wait(days, lambda: s.side(tag).w.initiative >= 1 or bool(s.side(tag).w.spy_master))
        was = s.side(tag).w
        if was.spy_master:
            return False, f"{was.spy_master} held the seat before the order"
        ok, text = s.order(tag, "run_agency", action="become_spy_master")
        now = s.side(tag).w
        paid = was.initiative - now.initiative
        return ok and now.spy_master == tag and paid > 0.5, (
            f"{text} | seat: {now.spy_master or 'empty'}, initiative {was.initiative:g} -> "
            f"{now.initiative:g}")
    return run


def spymaster(s: Session) -> None:
    """V1B_1941-05-16.hoi4 or V1B_1941-07-03.hoi4: USA leads a faction whose seat is empty, with
    19 different upgrades and 16 initiative."""
    s.tags = {"USA"}
    s.step("spy_master", "USA", take_seat(s, "USA"))

    def stays():
        s.wait(3)
        return s.side("USA").w.spy_master == "USA", f"seat: {s.side('USA').w.spy_master} on {s.date}"
    s.step("spy_master_stays", "USA", stays)


def kx(s: Session) -> None:
    """KX_1936_GER.hoi4 (1936.1.1): GER has an agency, three recruits and no slot open yet."""
    g = "GER"
    s.tags = {g}
    s.step("upgrade_queue", g, simple(
        s, g, "run_agency", lambda x: "upgrade_passive_defense" in (x.w.upgrading, *x.w.queue),
        action="queue_upgrade", upgrade="upgrade_passive_defense"))

    def hire():
        s.wait(45, lambda: s.side(g).w.slots > 0)
        ok, text = s.order(g, "hire_operative", operative=350)
        return ok and 350 in s.side(g).w.operatives, text
    s.step("hire", g, hire)
    s.step("mission", g, simple(s, g, "set_operative_mission", lambda x: doing(
        s, g, 350, "counter_intelligence"), operatives=[350], mission="counter_intelligence"))
    s.step("upgrade_builds", g, later(s, 35, lambda: s.side(g).w.upgrades.get(
        "upgrade_passive_defense", 0) > 0, "upgrade_passive_defense is done"))
    s.step("hold_quiet", g, undisturbed(s, g, 10))
    s.step("hold_released", g, handed_back(s, g, 350, 5))


def ask_for_seat(s: Session, tag: str, days: int):
    """The seat asked of the ally who holds it. Passes on the answer: the seat is ours and paid for.
    A no has not been seen in a save before, so both sides' diplomacy is kept at every look, and
    the step does not pass on it."""
    def run():
        s.save()
        was = s.side(tag).w

        def diplomacy(name: str) -> None:
            for one in (tag, was.spy_master):
                (s.out / "steps" / f"handover-{name}-{one}.txt").write_text(
                    s.raw(one, "diplomacy") + "\n" + s.raw(one, "incoming_diplomatic_action"),
                    encoding="utf-8")

        def answered() -> bool:
            diplomacy(s.date)
            return s.side(tag).w.spy_master == tag
        diplomacy("before")
        ok, text = s.order(tag, "run_agency", action="ask_for_spy_master")
        diplomacy("asked")
        if not ok and "sent, not confirmed" not in text:
            return False, text
        s.wait(days, answered)
        now = s.side(tag).w
        return now.spy_master == tag and was.initiative - now.initiative > 0.5, (
            f"{text} | seat: {now.spy_master}, initiative {was.initiative:g} -> {now.initiative:g}, "
            f"request listed in the save: {spy_plan.HANDOVER in now.asked}")
    return run


def handover(s: Session) -> None:
    """V1B_1942-01-12.hoi4: GER has held the Axis seat since 1941.2.27 and ITA can pay for it (9
    different upgrades, 4.5 initiative). USA, in ENG's faction, has 0.05 initiative."""
    s.tags = s.tags | {"ITA"}

    def refused():
        was = s.side("USA").w.spy_master
        ok, text = s.order("USA", "run_agency", action="ask_for_spy_master")
        return not ok and "refused" in text and "initiative" in text and was == "ENG", text
    s.step("handover_refused", "USA", refused)

    s.step("handover_answered", "ITA", ask_for_seat(s, "ITA", 30))


#: The missions no other plan gives, each possible for ENG in V1B_1942-01-12.hoi4.
MISSIONS = (("quiet_network", {"state": 6, "others_go_home": True}), ("propaganda", {"state": 6}),
            ("boost_ideology", {"state": 6}), ("root_out_resistance", {"state": 116}),
            ("control_trade", {"target": "SWE"}), ("diplomatic_pressure", {"target": "SWE"}))


def takes_post(s: Session, tag: str, post: str, order: str = "take_faction_post", days: int = 0):
    """A faction post taken, or asked of the ally who holds it: ours in the save, and paid for."""
    def run():
        s.save()
        number, was = spy_plan.POSTS[post], s.side(tag).w
        ok, text = s.order(tag, "run_agency", action=order, post=post)
        if not ok and "sent, not confirmed" not in text:
            return False, text
        if days:
            s.wait(days, lambda: s.side(tag).w.posts[number].owner == tag)
        now = s.side(tag).w
        paid = was.initiative - now.initiative
        return now.posts[number].owner == tag and paid > 0.5, (
            f"{text} | {post}: {was.posts[number].owner or 'empty'} -> "
            f"{now.posts[number].owner or 'empty'}, initiative {was.initiative:g} -> "
            f"{now.initiative:g}, operative slots {was.slots_max} -> {now.slots_max}")
    return run


def rescue(s: Session, e: str) -> None:
    """ENG's 10257 goes for the captive in GER; the game is to start it with no order to launch."""
    def mine(x):
        return x.b.ops.get(s.report.get("rescue"))
    s.step("rescue_prepare", e, prepare(s, e, "rescue", operation="operation_rescue_operative",
                                        target="GER", operatives=[10257]))
    s.step("rescue_auto_launch", e, simple(
        s, e, "change_operation", lambda x: mine(x) is not None and (mine(x).auto or mine(x).started),
        operation=s.report.get("rescue"), change="auto_launch", on=True))
    s.step("rescue_starts_by_itself", e, later(
        s, 15, lambda: mine(s.side(e)) is not None and mine(s.side(e)).started,
        "the game launched the rescue with no order to launch"))


def rest(s: Session) -> None:
    """V1B_1942-01-12.hoi4 (1942.1.17). ENG: operation 49552 (resistance, against GER) is in
    preparation, 18704 is GER's captive, networks of 100 in GER and 90 in ITA. GER is not held: its
    AI must answer ITA. No two steps use the same operative or operation, but for the missions,
    which 10572 does in turn."""
    e, it = "ENG", "ITA"
    s.tags = {e, it}
    for mission, where in MISSIONS:
        s.step(f"mission_{mission}", e, simple(
            s, e, "set_operative_mission", lambda x, m=mission, w=where: doing(s, e, 10572, m, **w),
            operatives=[10572], mission=mission, **where))
    boost = 49552
    # ROM's cipher stands at 12000 of 12000 in the save; using it halves that (#1334)
    s.step("cipher_use", e, simple(
        s, e, "run_decryption", lambda x: x.w.ciphers["ROM"].in_use
        and x.w.ciphers["ROM"].amount < 7000, target="ROM", action="use"))
    s.step("operation_move", e, moved(s, e, boost, 6))
    for on in (True, False):
        s.step(f"operation_repeat_{'on' if on else 'off'}", e, simple(
            s, e, "change_operation", lambda x, on=on: x.b.ops[boost].repeat == on,
            operation=boost, change="repeat", on=on))
    for word in ("normal", "high"):
        s.step(f"operations_priority_{word}", e, simple(
            s, e, "run_agency", lambda x, w=word: x.w.priority == spy_plan.PRIORITIES[w],
            action="operations_priority", priority=word))
    s.step("faction_post", e, takes_post(s, e, "operations"))
    # one that needs a token: prepared, seen, taken back. One aimed at a state: left to start (#1326)
    s.step("operation_token", e, prepare(s, e, "token", operation="operation_steal_tech_army",
                                         target="GER"))
    s.step("operation_token_cancel", e, simple(
        s, e, "cancel_operation", lambda x: s.report.get("token") not in x.b.ops,
        operation=s.report.get("token")))
    s.step("operation_state", e, prepare(
        s, e, "state", operation="operation_make_resistance_contacts", target=it, state=1,
        operatives=[20570, 35683], auto_launch=True))
    s.step("operation_moved_auto_launch", e, simple(
        s, e, "change_operation", lambda x: boost in x.b.ops
        and (x.b.ops[boost].auto or x.b.ops[boost].started),
        operation=boost, change="auto_launch", on=True))
    rescue(s, e)
    handover(s)
    s.step("post_answered", it, takes_post(s, it, "operations", "ask_for_faction_post", 30))
    s.step("operation_moved_runs", e, runs(s, e, boost, 45))
    s.step("operation_state_runs", e, runs(s, e, s.report.get("state"), 75))
    # 35 days and a chance of failing: what became of the captive is a note
    s.trial("rescue_ended", e, later(
        s, 45, lambda: s.side(e).w.operatives.get(18704) is not None
        and s.side(e).w.operatives[18704].status != "on_capture", "operative 18704 is free"))


def advisor(s: Session) -> None:
    """V1B_1942-01-12.hoi4, alone or after ``again`` in the same game: ENG's cryptology post (#1300)."""
    e = "ENG"
    # P8ADV: leaving gives up the post, so it is taken again (1 initiative) before Turing goes in
    s.step("post_left", e, simple(
        s, e, "run_agency", lambda x: x.w.posts[1].owner != e,
        action="leave_faction_post", post="cryptology"))
    s.step("post_taken_again", e, simple(
        s, e, "run_agency", lambda x: x.w.posts[1].owner == e,
        action="take_faction_post", post="cryptology"))
    s.step("post_advisor_in", e, simple(
        s, e, "run_agency", lambda x: x.w.posts[1].advisor == "ENG_alan_turing",
        action="appoint_post_advisor", post="cryptology", advisor="eng_alan_turing"))
    s.wait(3)           # P8ADV2 judged the next step on the save he was put in with
    s.step("post_advisor_stays", e, later(
        s, 0, lambda: s.side(e).w.posts[1].advisor == "ENG_alan_turing", "he is still there"))


def first_hour(s: Session, tag: str):
    """Who still has the mission the save was loaded with, once the game has run an hour with no
    order of ours. In P8R four of ENG's were home by then (#1367)."""
    def run():
        was, since = s.side(tag).w.operatives, s.date
        ran = s.wait(1, lambda: s.date != since)
        now = s.side(tag).w.operatives
        s.keep("HOUR1")
        lost = [f"{i} {o.doing} -> {now[i].doing if i in now else 'gone'}" for i, o in was.items()
                if i not in now or now[i].doing != o.doing]
        return ran and not lost, f"{since} to {s.date}: " + ("; ".join(lost) or "every mission stands")
    return run


def moved_alone(s: Session, tag: str, ident: int, name: str, mission: str, state: int):
    """One operative gets another mission; the others must keep theirs. In P8R three of ENG's in
    the same country were home an hour after such an order (#1367)."""
    def run():
        was, since = s.side(tag).w.operatives, s.date
        ok, text = s.order(tag, "set_operative_mission", operatives=[ident], mission=mission,
                           state=state, others_go_home=True)
        s.keep(name)
        shown = doing(s, tag, ident, mission, state=state)
        now = s.side(tag).w.operatives
        lost = [f"{i} {o.doing} -> {now[i].doing if i in now else 'gone'}" for i, o in was.items()
                if i != ident and (i not in now or now[i].doing != o.doing)]
        return ok and shown and not lost, (f"{since} to {s.date}: "
                                           + ("; ".join(lost) or "the others keep theirs") + " | " + text)
    return run


def one_moves(s: Session) -> None:
    """V1B_1942-01-12.hoi4: at load, before the clock runs (P8R's first order again). The
    save's record of ENG's network in GER names other states than its operatives do; GER's in ENG
    agrees, so GER's 33710 is the control."""
    s.step("eng_one_moves", "ENG", moved_alone(s, "ENG", 10572, "ENG_MOVED", "quiet_network", 6))
    s.step("ger_one_moves", "GER", moved_alone(s, "GER", 33710, "GER_MOVED", "quiet_network", 126))


def with_others(s: Session, name: str, ident: int, mission: str, home: set[int], **args):
    """An order to one of ENG's: exactly ``home`` of the others are home after it, the rest keep
    theirs, and the answer names those (#1378)."""
    def run():
        was, since = s.side("ENG").w.operatives, s.date
        ok, text = s.order("ENG", "set_operative_mission", operatives=[ident], mission=mission,
                           state=6, **args)
        s.keep(name)
        now = s.side("ENG").w.operatives
        moved = {i: f"{i} {o.doing} -> {now[i].doing if i in now else 'gone'}" for i, o in was.items()
                 if i != ident and (i not in now or now[i].doing != o.doing)}
        right = (set(moved) == home and all(spy_plan.at_home(now[i], "ENG") for i in home)
                 and all(str(i) in text for i in home))
        return ok and right and doing(s, "ENG", ident, mission, state=6), (
            f"{since} to {s.date}: " + ("; ".join(moved.values()) or "the others keep theirs")
            + " | " + text)
    return run


def quiet(s: Session) -> None:
    """V1B_1942-01-12.hoi4 (#1378). ENG's 8846, 9932, 10257 and 10572 are on one network in GER."""
    e, three = "ENG", {8846, 9932, 10257}
    s.step("active_leaves_others", e, with_others(s, "ACTIVE", 10572, "propaganda", set()))
    s.step("quiet_refused", e, refused(
        s, e, "sends home your others on it", "set_operative_mission", operatives=[10572],
        mission="quiet_network", state=6))
    s.step("quiet_accepted", e, with_others(s, "QUIET", 10572, "quiet_network", three,
                                            others_go_home=True))
    s.step("active_on_quiet_refused", e, refused(
        s, e, "with an active mission the game sends home your others on it", "set_operative_mission",
        operatives=[10257], mission="build_intel_network", state=6))
    s.step("active_on_quiet_accepted", e, with_others(
        s, "WOKEN", 10257, "build_intel_network", {10572}, others_go_home=True))


def one_moves_later(s: Session) -> None:
    """``one_moves`` on a fresh copy of the same save, once the clock has run some hours."""
    s.trial("first_hour", "ENG", first_hour(s, "ENG"))
    one_moves(s)


def load(s: Session) -> None:
    """The control for ``again``: nothing held, nothing ordered."""
    s.trial("first_hour", "ENG", first_hour(s, "ENG"))
    s.wait(1)


def again(s: Session) -> None:
    """V1B_1942-01-12.hoi4, ENG: what P8R could not show. There the four operatives on the network
    in GER were home within the first hour, and an operation cannot use a network nobody is on: so
    one goes back first. No operative here is one of operation 49552's."""
    e = "ENG"
    s.trial("first_hour", e, first_hour(s, e))
    s.step("network_manned", e, simple(
        s, e, "set_operative_mission", lambda x: doing(s, e, 10572, "build_intel_network", state=6),
        operatives=[10572], mission="build_intel_network", state=6))
    s.step("network_counts", e, later(
        s, 5, lambda: s.side(e).w.strength.get("GER", 0) >= 50, "the network in GER is at 50 or more"))
    s.step("mission_root_out_resistance", e, simple(
        s, e, "set_operative_mission",
        lambda x: doing(s, e, 20570, "root_out_resistance", state=116),
        operatives=[20570], mission="root_out_resistance", state=116))
    s.step("operation_token", e, prepare(s, e, "token", operation="operation_steal_tech_army",
                                         target="GER"))
    s.step("operation_token_cancel", e, simple(
        s, e, "cancel_operation", lambda x: s.report.get("token") not in x.b.ops,
        operation=s.report.get("token")))
    rescue(s, e)


PLANS = {"vanilla": vanilla, "kx": kx, "spymaster": spymaster, "handover": handover, "rest": rest,
         "advisor": advisor, "again": again, "load": load,
         "one_moves": one_moves, "one_moves_later": one_moves_later,
         "quiet": quiet}


def run(s: Session, plan) -> int:
    try:
        plan_tags = {"vanilla": {"GER", "SPR"}, "kx": {"GER"}, "spymaster": {"USA"},
                     "handover": {"ITA"}, "rest": {"ENG", "ITA"},
                     "advisor": {"ENG"}, "again": {"ENG"}, "load": set(),
                     "one_moves": {"ENG", "GER"},
                     "one_moves_later": {"ENG", "GER"},
                     "quiet": {"ENG"}}[plan.__name__]
        s.tags = plan_tags
        if plan is kx:
            s.save()                    # a mod's country numbers are read from this game's save
        if plan in (again, load, one_moves, one_moves_later, quiet) and not s.report["steps"]:
            s.save()
            s.keep("LOADED")            # before the hold: what the save itself says
        s.report["hold"] = s.hold()
        s.say(f"held: {s.report['hold']}. Let the clock run now.")
        s.save()
        if not s.report["steps"]:
            s.keep("START")
        plan(s)
        s.keep("END")
        s.hold(0)
    except (Stop, NotNow) as exc:                       # NotNow: no country number, no save
        s.report["stopped"] = str(exc)
        if s.text:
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
    ap.add_argument("--skip", default="", help="steps to leave out, comma separated")
    ap.add_argument("--plan", choices=sorted(PLANS), default="vanilla")
    a = ap.parse_args(argv)
    from types import SimpleNamespace

    from hoi4_harness import baked, prodcmd
    from hoi4_harness.playset_files import enabled_mod_dirs

    autosave = a.user_dir / "save games" / "autosave.hoi4"
    channel = cmdchannel.connect(a.pid, pid_files=[a.pids], save=autosave, dll=a.dll.resolve())
    mods = [m for m in enabled_mod_dirs(a.user_dir)[1] if m.is_dir()]
    try:
        from hoi4_harness import country_index  # 1198: a mod's own country numbers
        indexes = country_index.for_session(a.game_dir, a.user_dir, SimpleNamespace(pid=a.pid),
                                            log=print)
    except ImportError:
        def indexes():
            return prodcmd.tag_indexes(a.game_dir, mods)
    index = playset_index(a.game_dir, mods) if a.plan == "kx" else \
        baked.offline_channel(a.game_dir, "GER").index
    log = (a.out / "orders.log")
    a.out.mkdir(parents=True, exist_ok=True)

    def note(line: str) -> None:
        with log.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    routes = {t: spycmd.SpyRoute(t, lambda order, rule=None: None, lambda: channel, autosave, indexes,
                                 index, unproven=True, log=note) 
              for t in ("GER", "SPR", "SWE", "USA", "ITA", "ENG")}

    def hold(tag: str, seconds: int):
        return channel.post_wait(cmdchannel.hold(spycmd.WHAT, indexes()[tag], seconds,
                                                 allow_static=True), 10.0)
    shutil.copy2(a.pids, a.out / "pids.json")
    session = Session(routes, lambda: routes["GER"]._save(channel), hold, a.out)    # noqa: SLF001
    session.skip = {name.strip() for name in a.skip.split(",") if name.strip()}
    return run(session, PLANS[a.plan])


def playset_index(game_dir: Path, mods: list[Path]):
    from hoi4_harness.identifiers import IdentifierIndex, Playset

    return IdentifierIndex.build(Playset.from_paths(game_dir, mods))


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
