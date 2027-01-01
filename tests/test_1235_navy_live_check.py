"""#1235 scripts/navy_live_check.py: every step is judged by the save read after the order, never
by the route's answer alone, and a refusal passes only when nothing changed."""

from __future__ import annotations

import importlib.util
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

SPEC = importlib.util.spec_from_file_location(
    "navy_live_check", Path(__file__).resolve().parents[1] / "scripts" / "navy_live_check.py")
nlc = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(nlc)


class Game:
    """GER's task forces and wings; ``apply`` False: every order is acked and nothing changes."""

    def __init__(self, apply=True):
        self.apply, self.day = apply, 10
        TF = nlc.anc.TaskForce
        self.tfs = {i: TF(i, 912, "", "", 0, [], loc, 241, None, None)
                    for i, loc in ((585, 2519), (599, 8504))}
        W = nlc.anc.Wing
        self.wings = {i: W(i, "", "fighter", n, b, 0, 0, 2, 0)
                      for i, n, b in ((40, 100, 13), (28, 100, 13), (36, 11, 221))}
        self.rebasing = None

    def text(self):
        self.day += 1
        when = date(1941, 1, 1) + timedelta(days=self.day)
        return f'HOI4txt\ndate="{when.year}.{when.month}.{when.day}.12"\n'

    def world(self, text, tag):
        return SimpleNamespace(task_forces=dict(self.tfs), wings=dict(self.wings))

    def order(self, order):
        a = order["arguments"]
        act, refuse = a["action"], (a.get("region") == 6 or a.get("province") == 8504
                                    or a.get("planes") == 500 or a.get("wing") == 999999)
        if refuse:
            return SimpleNamespace(ok=False, text="refused")
        if self.apply:
            t = self.tfs.get(a.get("task_force"))
            if act == "mission":
                t.mission = 1
            elif act == "set_regions":
                t.regions = [a["region"]]
            elif act == "add_region":
                t.regions.append(a["region"])
            elif act == "remove_region":
                t.regions.remove(a["region"])
            elif act == "home_base":
                for x in self.tfs.values():
                    x.home = a["province"]
            elif act == "move":
                self.tfs[a["task_forces"][0]].location = a["province"]
            elif act == "split":
                self.wings[40].planes = 50
                self.wings[77] = nlc.anc.Wing(77, "", "fighter", 50, 13, 0, 0, 2, 0)
            elif act == "rebase":
                self.rebasing = 141
            elif act == "cancel_rebase":
                self.rebasing = None
            elif act == "disband":
                self.wings.pop(a["wing"], None)
        return SimpleNamespace(ok=True, text=f"{act} posted")


@pytest.fixture
def session(tmp_path, monkeypatch):
    def make(game):
        monkeypatch.setattr(nlc.anc, "world", game.world)
        return nlc.Session(game.order, game.text, tmp_path, sleep=lambda s: None, say=lambda m: None,
                           stuck_s=0.5)
    return make


def test_1235_every_step_passes_when_the_save_shows_it(session):
    s = session(Game())
    assert nlc.run(s, nlc.vanilla) == 0
    assert all(x["pass"] for x in s.report["steps"].values())
    assert {"set_regions", "add_region", "remove_region", "home_base", "move", "split",
            "rebase_then_cancel", "disband", "refuse_land_region", "refuse_home_base",
            "refuse_split", "refuse_disband"} <= set(s.report["steps"])


def test_1235_an_ack_without_the_change_fails(session):
    s = session(Game(apply=False))
    assert nlc.run(s, nlc.vanilla) == 1
    steps = s.report["steps"]
    for name in ("set_regions", "home_base", "move", "split", "disband"):
        assert not steps[name]["pass"] and "THE SAVE DOES NOT SHOW IT" in steps[name]["says"]
    assert steps["refuse_split"]["pass"]           # refused and unchanged: the refusal case


def test_1235_a_rerun_goes_on_after_the_passed_steps(session, tmp_path):
    first = session(Game(apply=False))
    nlc.run(first, nlc.vanilla)
    again = session(Game())
    assert nlc.run(again, nlc.vanilla) == 0


# --- P10N's faults in the proofs (12-30) ------------------------------------------------------


def test_1235_held_is_judged_against_the_order_not_the_day_before(session):
    """P10N passed held_10_days while TF 585's patrol had been reset: it compared each day with
    the day before, so a reset before the window looked like a hold."""
    g = Game()
    s = session(g)
    g.tfs[585].mission, g.tfs[585].regions = 0, []          # the AI reset it before day 0
    ok, says = nlc.held_step(s, {585: (1, [207])}, {})()
    assert not ok and "SETUP" in says and "mission" in says
    g.tfs[585].mission, g.tfs[585].regions = 1, [207]
    calls = {"n": 0}
    real = g.text

    def text():
        calls["n"] += 1
        if calls["n"] == 4:                                 # the AI resets it on day 3
            g.tfs[585].mission = 0
        return real()
    s._save = text
    ok, says = nlc.held_step(s, {585: (1, [207])}, {})()
    assert not ok and "tf 585 mission: ordered 1, save shows 0" in says


def test_1235_held_passes_when_every_ordered_value_stays(session):
    g = Game()
    s = session(g)
    g.tfs[585].mission, g.tfs[585].regions = 1, [207]
    g.wings[28].mission, g.wings[28].region = 1, 8
    ok, says = nlc.held_step(s, {585: (1, [207])}, {28: (1, 8)})()
    assert ok and "all 4 ordered values held" in says


def test_1235_split_proof_uses_the_base_the_wing_has_now(session):
    """P10N: the AI had moved wing 40 from base 13 to 131; the split worked, the proof asked 13."""
    g = Game()
    g.wings[40].base = 131
    s = session(g)

    def split(order):
        g.wings[40].planes = 50
        g.wings[77] = nlc.anc.Wing(77, "", "fighter", 50, 131, 0, 0, 2, 0)
        return SimpleNamespace(ok=True, text="split posted")
    s._order = split
    ok, says = nlc.split_step(s, 40)()
    assert ok, says


def test_1235_a_refusal_before_posting_passes_even_if_the_ai_changes_the_save(session):
    """P10N refuse_split: we refused before posting; the AI merged a wing back meanwhile."""
    g = Game()
    s = session(g)

    def ours(order):
        g.wings[40].planes = 75                              # the AI, not us
        return SimpleNamespace(ok=False, text="wing_order refused: split needs planes")
    s._order = ours
    ok, says = nlc.refused(s, "wing_order", lambda: g.wings[40].planes, action="split",
                           wing=40, planes=500)()
    assert ok and "not ours" in says

    def game(order):
        g.wings[40].planes = 60
        return SimpleNamespace(ok=False, text="wing_order x refused by the game's own check")
    s._order = game
    ok, says = nlc.refused(s, "wing_order", lambda: g.wings[40].planes, action="split",
                           wing=40, planes=500)()
    assert not ok and "THE SAVE CHANGED" in says


class AIGame(Game):
    """The retest's game: regions the game takes, moves that plan a path, a transfer under way,
    and an AI that resets the patrol and the wing's mission every third day unless filtered."""

    def __init__(self, takes=(16, 42), apply=True):
        super().__init__(apply)
        self.takes, self.filter, self.resets = set(takes), False, 0
        self.tfs[585].fleet = self.tfs[599].fleet = 5790
        self.tfs[590] = nlc.anc.TaskForce(590, 912, "", "", 1, [173, 206, 207], 2256, 241, 0, 5)
        self.wings[40].base = 13

    def text(self):
        out = super().text()
        if not self.filter and self.day % 3 == 0:
            for t in self.tfs.values():
                t.mission = 0
            for x in self.wings.values():
                x.mission = 0
            self.resets += 1
        return out

    def order(self, order):
        a = order["arguments"]
        act = a["action"]
        mine = {173, 206, 207} if a.get("task_force") == 590 else set()   # within its reach
        if act in ("add_region", "set_regions") and a["region"] not in self.takes | mine:
            return SimpleNamespace(ok=False, guard=True,
                                   text=f"fleet_order {act} refused by the game's own check")
        if act == "home_base" and a["province"] == 8504:
            return SimpleNamespace(ok=False, text="fleet_order refused: province 8504 has no "
                                                  "naval base")
        if act == "rebase":
            self.wings[a["wing"]].transferring = a["base"]
            return SimpleNamespace(ok=True, text="rebase posted")
        if act == "cancel_rebase":
            x = self.wings[a["wing"]]
            if x.transferring is None:
                return SimpleNamespace(ok=False, text="wing_order refused: not being transferred")
            x.transferring = None
            return SimpleNamespace(ok=True, text="cancel posted")
        if act == "split" and a["planes"] >= self.wings[a["wing"]].planes:
            return SimpleNamespace(ok=False, text="wing_order refused: split needs planes")
        if act in ("engagement", "repair"):
            for i in a["task_forces"]:
                setattr(self.tfs[i], act, a["rule" if act == "engagement" else "mode"])
            return SimpleNamespace(ok=True, text=f"{act} posted")
        if act == "period":
            self.wings[a["wing"]].period = {"day": 0, "night": 1, "both": 2}[a["period"]]
            return SimpleNamespace(ok=True, text="period posted")
        if act == "region":
            self.wings[a["wing"]].region = a["region"]
            return SimpleNamespace(ok=True, text="region posted")
        if act == "mission" and "wing" in a:
            self.wings[a["wing"]].mission |= 1
            return SimpleNamespace(ok=True, text="mission posted")
        if act == "split":
            w = self.wings[a["wing"]]
            w.planes -= a["planes"]
            self.wings[77] = nlc.anc.Wing(77, "", "fighter", a["planes"], w.base, 0, 0, 2, 0)
            return SimpleNamespace(ok=True, text="split posted")
        if act == "home_base":
            fleet = self.tfs[a["task_force"]].fleet
            for t in self.tfs.values():
                if t.fleet == fleet:
                    t.home = a["province"]
            return SimpleNamespace(ok=True, text="home posted")
        return super().order(order)


PICK = {"tf_far": 585, "tf_patrol": 590, "home": 6389, "move": (599, 2764), "split": 40,
        "rebase": (28, 13, 199), "air": (36, 274), "why": []}


#: task force 599 lies at 8504; 2764 is the sea province nearest it, off its path (#1235 P10R3:
#: the move goes to a nearby sea province, not one on the path the AI already set)
WHERE = {8504: (0.0, 0.0), 2764: (5.0, 0.0), 2519: (50.0, 0.0)}


def retest(session, monkeypatch, g, filt=True):
    from hoi4_harness import air_navy

    monkeypatch.setattr(nlc, "choose", lambda s, index, where=None: dict(PICK))
    monkeypatch.setattr(air_navy, "region_map",
                        lambda index: ({2764: 206, 2519: 207, 8504: 206}, {}, {206, 207}))
    s = session(g)
    if filt:
        s.filt = lambda on: setattr(g, "filter", on)
    nlc.run(s, lambda s: nlc.retest(s, None, WHERE))
    return s


def test_1235_retest_holds_with_the_filter_and_records_the_ai_without_it(session, monkeypatch):
    g = AIGame()
    s = retest(session, monkeypatch, g)
    steps, notes = s.report["steps"], s.report["notes"]
    bad = {k: v["says"] for k, v in steps.items() if not v["pass"]}
    # aggressiveness cannot show in a save that has no key for it (the fake writes none)
    assert set(bad) <= {"aggressiveness"}, bad
    assert {"set_regions", "add_region", "remove_region", "home_base", "refuse_home_base", "move",
            "split", "refuse_split", "rebase_then_cancel", "refuse_cancel_rebase",
            "held_10_days_filter_on", "engagement", "repair", "disband"} <= set(steps)
    off = next(n["held_10_days_filter_off"] for n in notes if "held_10_days_filter_off" in n)
    assert "ordered 1, save shows 0" in off                  # the AI took them back unfiltered
    sweep = next(n["region_sweep_tf585"] for n in notes if "region_sweep_tf585" in n)
    assert "16: TAKEN" in sweep and "206: refused" in sweep
    control = next(n["region_sweep_tf590"] for n in notes if "region_sweep_tf590" in n)
    assert "206: held, removed yes" in control and "206: TAKEN" in control


def test_1235_retest_without_the_filter_cannot_pass_held(session, monkeypatch):
    s = retest(session, monkeypatch, AIGame(), filt=False)
    assert not s.report["steps"]["held_10_days_filter_on"]["pass"]


def test_1235_retest_says_setup_when_the_game_takes_no_region(session, monkeypatch):
    s = retest(session, monkeypatch, AIGame(takes=()))
    says = s.report["steps"]["set_regions"]["says"]
    assert not s.report["steps"]["set_regions"]["pass"] and "region_sweep" in says
