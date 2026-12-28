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
