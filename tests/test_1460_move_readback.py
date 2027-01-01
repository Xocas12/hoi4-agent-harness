"""#1460 (#1235): a move is read back from the next save, and the game's refusal of one says why.

P10R3: the game refused a move after the fleet's home base had moved (the task force's own check:
"none of the navies were able to move to the target"), and the LLM was told only "refused by the
game's own check". P10R4: the move was taken, but the route said "the next save is not read for
this one". Now the plan claims the route (a path ending at the target, or the task force there),
the route reads it back, and a move is never posted again as a standing order.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import deskcmd

INDEX = SimpleNamespace(states={})


def world(path=(), location=2309) -> anc.World:
    return anc.World(task_forces={585: anc.TaskForce(585, 912, "TF", "Flotta", 1, [206, 207],
                                                     location, 6389, 0, 5, tuple(path))})


def plan(w=None):
    return anc.plan_fleet({"action": "move", "task_forces": [585], "province": 2382},
                          w or world(), INDEX)


def test_1460_a_move_claims_the_route_to_its_target():
    p = plan()
    assert p.command == "CNavalMissionMoveCommand"
    assert (p.kind, p.ids, p.check) == ("task_force", (585,), ("moving_to", 2382))


def test_1460_the_save_shows_a_move_by_its_path_or_its_place():
    check = ("moving_to", 2382)
    assert anc.shows(world(path=(2333, 2382)), "task_force", 585, check) is True
    assert anc.shows(world(location=2382), "task_force", 585, check) is True
    assert anc.shows(world(path=(2256,)), "task_force", 585, check) is False


def test_1460_a_move_is_not_a_standing_order():
    book = anc.Standing()
    book.claim(plan(), 100, world())
    assert book.claims == {}


def _route(saves):
    r = deskcmd.AirNavyRoute.__new__(deskcmd.AirNavyRoute)
    r.tag = "GER"
    it = iter(saves)
    r._save = lambda channel: next(it)                  # noqa: SLF001
    return r


def test_1460_after_a_move_the_route_says_what_the_next_save_shows(monkeypatch):
    shown = {"ok": world(path=(2333, 2382)), "no": world(path=(2256,))}
    monkeypatch.setattr(anc, "world", lambda text, tag: shown[text])
    assert _route(["ok"])._after(None, plan()) == "the next save shows it"     # noqa: SLF001
    said = _route(["no"])._after(None, plan())                                # noqa: SLF001
    assert said == "the next save shows no route to province 2382 yet for 1 of 1"


def test_1460_a_refused_move_names_the_home_base_range():
    said = deskcmd.AirNavyRoute._why_refused(plan(), world())               # noqa: SLF001
    assert "within its range of its fleet's home base (province 6389)" in said
    other = anc.Plan("CNavalMissionSetTypeCommand", {}, "x", "task_force", (585,))
    assert deskcmd.AirNavyRoute._why_refused(other, world()) == ""           # noqa: SLF001


def test_1460_the_rig_has_the_holds_plan_with_capped_waits():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import navy_live_check as nlc

    assert nlc.PLANS["holds"] is nlc.holds and nlc.HOLD_DAYS == 5
