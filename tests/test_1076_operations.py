"""#1076: the LLM prepares, crews, launches and cancels operations itself, by the commands the
operations screen posts. The game is the fake of the #1075 tests; the last test reads real rig saves
when this PC has them: every operation the game itself prepares there must pass these checks."""

from __future__ import annotations

from pathlib import Path

import pytest

from hoi4_harness import espionage, spy_ops, spy_plan
from test_1075_intelligence_orders import Game, index, order, remember, route  # noqa: F401

READY = {"kind": "operation_infiltrate", "id": 500, "done": 60, "started": False, "target": "ENG",
         "slots": [100, 101]}


def test_1076_preparing_creates_the_operation_and_seats_its_operatives(tmp_path, index):  # noqa: F811
    game = Game(tmp_path)
    got = route(game, index)(order("prepare_operation", operation="operation_infiltrate",
                                   target="ENG", operatives=[101, 100]))
    assert got.ok, got.text
    assert [n for n, _v in game.posted] == ["CCreateOperationCommand",
                                            *["CReserveOperativeForOperationCommand"] * 2]
    assert game.posted[0][1] == {"country": 1, "target": 2, "operation": "operation_infiltrate",
                                 "auto_commence": 0, "repeat": 0}
    assert game.posted[1][1] == {"country": 1, "operative_type": 4713, "operative_id": 101,
                                 "slot": 0, "resume_mission": 1, "operation_type": 4713,
                                 "operation_id": 500}
    assert game.agency["running"][0]["slots"] == [101, 100]
    assert "operation 500" in got.text and "2 of 2 operatives" in got.text
    assert "before it can be launched: civilian factory work 0 of 60" in got.text


def test_1076_a_place_is_named_by_its_state(tmp_path, index):  # noqa: F811
    game = Game(tmp_path)
    r = route(game, index)
    for state, why in ((None, "select a target state"), (2, "controlled by ENG, not GER"),
                       (99, "there is no state 99")):
        with pytest.raises(spy_plan.Refused, match=why):
            w = spy_plan.World("GER", controllers={2: "ENG", 6: "GER"})
            spy_ops._province(state or 0, "GER", spy_ops.Shape("state"), w, index)
    got = r(order("prepare_operation", operation="operation_contacts", target="ENG", state=2))
    assert not got.ok and "has no resistance" in got.text and not game.posted
    w = spy_plan.World("ENG", controllers={6: "GER"}, resisting={6})
    assert spy_ops._province(6, "GER", spy_ops.Shape("state", True), w, index) == 61


@pytest.mark.parametrize("name,args,why", [
    ("prepare_operation", dict(operation="nope", target="ENG"), "no operation 'nope'"),
    ("prepare_operation", dict(operation="operation_french", target="ENG"), "not an operation GER can"),
    ("prepare_operation", dict(operation="operation_infiltrate", target="FRA"),
     "required network strength of 40 in FRA (you have 25)"),
    ("prepare_operation", dict(operation="operation_infiltrate", target="SWE"), "(you have 0)"),
    ("prepare_operation", dict(operation="operation_steal", target="ENG"), "it needs token_army in ENG"),
    ("prepare_operation", dict(operation="operation_infiltrate", target="ENG", operatives=[102]),
     "Clara is captured"),
    ("prepare_operation", dict(operation="operation_infiltrate", target="ENG", operatives=[7]),
     "7 is not an operative of yours"),
    ("prepare_operation", dict(operation="operation_infiltrate", target="ENG",
                               operatives=[100, 101, 103]), "3 operatives for 2 slot(s)"),
    ("crew_operation", dict(operation=1, operatives=[100]), "1 is not an operation of yours"),
    ("launch_operation", dict(operation=1), "(yours: none)"),
    ("cancel_operation", dict(operation=1), "(yours: none)"),
])
def test_1076_refused_as_the_screen_would(tmp_path, index, name, args, why):  # noqa: F811
    from test_1075_intelligence_orders import agency, op

    game = Game(tmp_path, ops=[*agency()["ops"], op(103, "Dirk")])
    got = route(game, index)(order(name, **args))
    assert not got.ok and why in got.text, got.text
    assert not game.posted


def test_1076_too_few_operatives_and_a_second_of_the_same(tmp_path, index):  # noqa: F811
    game = Game(tmp_path, strength={"ENG": 95})
    got = route(game, index)(order("prepare_operation", operation="operation_heist", target="ENG"))
    assert "takes 5 operatives and you have 3" in got.text
    game = Game(tmp_path, running=[dict(READY)])
    got = route(game, index)(order("prepare_operation", operation="operation_infiltrate",
                                   target="ENG"))
    assert "you have it already: operation 500" in got.text and not game.posted


def test_1076_a_token_opens_the_operation_that_needs_it(tmp_path, index):  # noqa: F811
    game = Game(tmp_path, tokens={"ENG": "token_army"})
    got = route(game, index)(order("prepare_operation", operation="operation_steal", target="ENG",
                                   auto_launch=True))
    assert got.ok and game.posted[0][1]["auto_commence"] == 1
    assert "2 operative(s) not assigned" in got.text


def test_1076_an_operative_the_game_leaves_out_is_said(tmp_path, index):  # noqa: F811
    """The reserve command says nothing when it fails: the next save does."""
    game = Game(tmp_path, running=[{**READY, "slots": [100, 0]}])
    game.unwilling = {101}
    got = route(game, index)(order("crew_operation", operation=500, operatives=[100, 101]))
    assert not got.ok and "not assigned: Bruno" in got.text
    assert [v["slot"] for _n, v in game.posted] == [1]
    game.unwilling = set()
    got = route(game, index)(order("crew_operation", operation=500, operatives=[100, 101]))
    assert got.ok and game.agency["running"][0]["slots"] == [100, 101]


def test_1076_a_failed_creation_seats_nobody(tmp_path, index):  # noqa: F811
    game = Game(tmp_path)
    game.guard = True
    got = route(game, index)(order("prepare_operation", operation="operation_infiltrate",
                                   target="ENG", operatives=[100]))
    assert not got.ok and got.guard and "own conditions do not hold" in got.text
    assert len(game.posted) == 1
    game.guard, game.deaf = False, True
    got = route(game, index)(order("prepare_operation", operation="operation_infiltrate",
                                   target="ENG", operatives=[100]))
    assert not got.ok and "no such operation is in preparation" in got.text and len(game.posted) == 2


def test_1076_launch_when_ready_and_never_cancel_after(tmp_path, index):  # noqa: F811
    game = Game(tmp_path, running=[{**READY, "done": 54, "slots": [100, 0]}])
    got = route(game, index)(order("launch_operation", operation=500))
    assert ("civilian factory work 54 of 60; 1 operative(s) not assigned") in got.text
    assert not game.posted
    game.agency["running"] = [dict(READY)]
    r = route(game, index)
    got = r(order("launch_operation", operation=500))
    assert got.ok and "started" in got.text
    assert game.posted == [("CLaunchOperationCommand",
                            {"country": 1, "operation_type": 4713, "operation_id": 500})]
    for name, why in (("cancel_operation", "cannot cancel an operation that has already started"),
                      ("launch_operation", "in progress already")):
        assert why in r(order(name, operation=500)).text
    assert "has started" in r(order("crew_operation", operation=500, operatives=[100])).text
    assert len(game.posted) == 1


def test_1076_cancel_before_it_starts(tmp_path, index):  # noqa: F811
    game = Game(tmp_path, running=[dict(READY)])
    got = route(game, index)(order("cancel_operation", operation=500))
    assert got.ok and "no longer among your operations" in got.text and not game.agency["running"]


RIG = Path("C:/dev/hoi4-rehearse/user/save games")
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


@pytest.mark.skipif(not (RIG / "R10_S4c_1941.hoi4").is_file() or not INSTALL.is_dir(),
                    reason="needs the rig's saves and the game")
def test_1076_the_operations_of_a_real_save_pass_the_checks():
    from hoi4_harness.baked import offline_channel

    real = offline_channel(INSTALL, "GER").index
    text = (RIG / "R10_S4c_1941.hoi4").read_text(encoding="utf-8", errors="replace")
    w, b = spy_plan.world(text, "GER"), spy_ops.board(text, "GER")
    assert {o.kind for o in b.ops.values()} == {"operation_infiltrate_armed_forces_airforce",
                                                "operation_collaboration_government"}
    assert "token_airforce" in b.tokens["FRA"]
    for o in b.ops.values():
        assert espionage.catalog(real).operations[o.kind].operatives == len(o.slots)
        spy_ops.prepare({"operation": o.kind, "target": o.target}, w,
                        spy_ops.Board({}, b.tokens), real, lambda tag: 1)
