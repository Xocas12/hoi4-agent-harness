"""#1289: the rig plan for the orders no other plan gives. Every mission and change is in a plan, a
step passes on the save and not on the ack, and an operation whose reward is held is refused."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

import test_1075_intelligence_orders as base
from hoi4_harness import cmdchannel, spy_ops, spy_plan
from hoi4_harness.baked import offline_channel
from test_1073_spy_live_check import live  # noqa: F401
from test_1075_intelligence_orders import index, remember, route  # noqa: F401
from test_1237_spy_master import THREE
from test_1287_faction_posts import Faction, save_with

SAVE = Path("C:/dev/hoi4-rehearse/start-saves/v1b/V1B_1942-01-12.hoi4")
GAME = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def held(live, tmp_path, index, monkeypatch, answer="yes", deaf=False):  # noqa: F811
    monkeypatch.setattr(base, "make_save", save_with)
    game = Faction(tmp_path, upgrades=THREE, posts=[("GER", "", "1941.2.1.1"), ("", "", ""),
                                                    ("ITA", "", "1940.12.1.1"),
                                                    ("ITA", "", "1940.12.1.1")])
    game.answer, game.deaf = answer, deaf
    s = live.Session({"GER": route(game, index)}, lambda: save_with(game.agency),
                     lambda tag, seconds: cmdchannel.Ack(1, posted=True, held=8, skipped=1),
                     tmp_path / "out", sleep=lambda x: None, say=lambda line: None)
    s.tags = {"GER"}
    s.save()
    return s


def test_1289_every_mission_is_given_by_a_plan(live):  # noqa: F811
    plans = "".join(inspect.getsource(p) for p in (*live.PLANS.values(), live.moved))
    given = {m for m, _where in live.MISSIONS} | {
        m for m in spy_plan.MISSIONS if f'mission="{m}"' in plans}
    assert given | {"none"} >= set(spy_plan.MISSIONS)
    for change in spy_ops.CHANGES:
        assert f'change="{change}"' in plans, change


@pytest.mark.parametrize("deaf", [False, True])
def test_1289_a_post_step_passes_only_on_a_post_taken_and_paid_for(
        live, tmp_path, index, monkeypatch, deaf):  # noqa: F811
    s = held(live, tmp_path, index, monkeypatch, deaf=deaf)
    assert s.step("faction_post", "GER", live.takes_post(s, "GER", "cryptology")) is not deaf
    says = s.report["steps"]["faction_post"]["says"]
    assert ("empty -> GER, initiative 2 -> 1" in says) is not deaf


def test_1289_an_operation_is_not_prepared_for_a_token_already_held(monkeypatch, index):  # noqa: F811
    shape = spy_ops.Shape(unless=("token_army",))
    monkeypatch.setattr(spy_ops, "shapes", lambda index: {"operation_infiltrate": shape})
    w = spy_plan.World("GER", founded=True, strength={"ENG": 90.0}, capitals={"ENG": 126, "GER": 64},
                       operatives={i: spy_plan.Operative(i, 4713, "A") for i in (1, 2)})
    args = {"operation": "operation_infiltrate", "target": "ENG"}
    assert spy_ops.prepare(args, w, spy_ops.Board(), index, lambda tag: 2)
    with pytest.raises(spy_plan.Refused, match="you have token_army in ENG already"):
        spy_ops.prepare(args, w, spy_ops.Board(tokens={"ENG": frozenset({"token_army"})}), index,
                        lambda tag: 2)


@pytest.mark.skipif(not (SAVE.is_file() and GAME.is_dir()), reason="needs the rig's save and the game")
def test_1289_the_rig_save_can_show_every_step(live):  # noqa: F811
    idx = offline_channel(GAME, "GER").index
    text = SAVE.read_text(encoding="utf-8", errors="replace")
    w, b, ita = spy_plan.world(text, "ENG"), spy_ops.board(text, "ENG"), spy_plan.world(text, "ITA")

    def number(tag):
        return 1
    for name, where in live.MISSIONS:
        spy_plan.mission({"mission": name, "operatives": [10572], **where}, w, idx, number)
    for change in ({"change": "move", "state": 6}, {"change": "repeat", "on": True}):
        spy_ops.change({"operation": 49552, **change}, w, b, idx)
    spy_plan.cipher({"action": "use", "target": "ROM"}, w, number, idx)
    for args in ({"operation": "operation_make_resistance_contacts", "target": "ITA", "state": 1,
                  "operatives": [20570, 35683]},
                 {"operation": "operation_steal_tech_army", "target": "GER"},
                 {"operation": "operation_rescue_operative", "target": "GER", "operatives": [10257]}):
        spy_ops.prepare(args, w, b, idx, number)
    assert w.operatives[18704].status == "on_capture" and w.initiative >= 1 and ita.initiative >= 2
    spy_plan.agency({"action": "take_faction_post", "post": "operations"}, w, idx)
    assert w.posts[1].owner == "ENG" and w.posts[1].advisor == "ENG_alan_turing"
    spy_plan.agency({"action": "leave_faction_post", "post": "cryptology"}, w, idx)
    seats = w.posts
    w.posts = (seats[0], spy_plan.Post(), *seats[2:])
    spy_plan.agency({"action": "take_faction_post", "post": "cryptology"}, w, idx)
    w.posts = (w.posts[0], spy_plan.Post("ENG"), *w.posts[2:])              # as after that step
    spy_plan.agency({"action": "appoint_post_advisor", "post": "cryptology",
                     "advisor": "eng_alan_turing"}, w, idx)
    spy_plan.agency({"action": "ask_for_faction_post", "post": "operations"}, ita, idx)
    spy_plan.agency({"action": "ask_for_spy_master"}, ita, idx)
