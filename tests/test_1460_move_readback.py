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


def test_1460_after_a_move_the_route_says_what_the_next_save_shows(monkeypatch):
    from test_1084_airnavy_route import route

    shown = {"ok": world(path=(2333, 2382)), "no": world(path=(2256,))}
    monkeypatch.setattr(anc, "world", lambda text, tag: shown[text])
    # #1557: the answer does not wait for the save; the standing pass reads the move back from
    # the next one, and the LLM is told again only when that save does not show the route
    told = {}
    for text in shown:
        r, _ch = route([text], [])
        assert r._after(None, plan(), "fleet_order").startswith(               # noqa: SLF001
            "it is read back from the next save, and you are told if that save does not show it")
        (line,) = r.keep()
        assert line.startswith(f"fleet_order {plan().what}: the save of an unknown date ")
        told[text] = (line.split("unknown date ")[1], r.take_news())
    assert told["ok"] == ("shows it", [])
    assert told["no"][0] == "shows no route to province 2382 yet for 1 of 1"
    assert len(told["no"][1]) == 1 and told["no"][1][0].endswith(told["no"][0])


def test_1460_a_refused_move_lists_the_causes_and_does_not_guess_one():
    said = deskcmd.AirNavyRoute._why_refused(plan(), world())               # noqa: SLF001
    assert "a sea province or a port you may use" in said and "does not say which" in said
    assert "its range of its fleet's home base (province 6389)" in said
    other = anc.Plan("CNavalMissionSetTypeCommand", {}, "x", "task_force", (585,))
    assert deskcmd.AirNavyRoute._why_refused(other, world()) == ""           # noqa: SLF001


def test_1460_the_rig_has_the_holds_plan_with_capped_waits():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import navy_live_check as nlc

    assert nlc.PLANS["holds"] is nlc.holds and nlc.HOLD_DAYS == 5


KINDS = {2282: "sea", 2230: "sea", 408: "land", 241: "land", 2500: "land", 9000: "lake"}


def ports_world() -> anc.World:
    w = world()
    w.naval_bases = {408: 1, 241: 10}
    w.states = {124: ("SWE", ""), 1: ("GER", "")}
    w.friends = {"GER"}
    return w


def _map(monkeypatch):
    from hoi4_harness import air_navy as an
    from hoi4_harness import raid_plan

    monkeypatch.setattr(an, "province_kinds", lambda index: KINDS)
    monkeypatch.setattr(raid_plan, "province_state", lambda index: {408: 124, 241: 1})


def move_to(prov, w):
    return anc.plan_fleet({"action": "move", "task_forces": [585], "province": prov}, w, INDEX)


def test_1460_a_move_to_a_foreign_port_is_refused_before_posting(monkeypatch):
    """P11: 408 is Visby, the Swedish port on Gotland, listed in sea region 206."""
    _map(monkeypatch)
    import pytest

    with pytest.raises(anc.Refused, match="held by SWE"):
        move_to(408, ports_world())
    with pytest.raises(anc.Refused, match="land with no naval base"):
        move_to(2500, ports_world())
    with pytest.raises(anc.Refused, match="is a lake"):
        move_to(9000, ports_world())
    assert move_to(2282, ports_world()).values["province"] == 2282
    assert move_to(241, ports_world()).values["province"] == 241          # its own port


def test_1460_the_view_lists_the_ports_you_may_use(monkeypatch):
    _map(monkeypatch)
    assert anc.ports_you_may_use(ports_world(), INDEX) == [241]


def test_1460_the_rig_picks_sea_provinces_not_land_listed_in_a_sea_region():
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    import navy_live_check as nlc

    t = world(path=(2282,), location=2230).task_forces[585]
    where = {2230: (3086.0, 1693.0), 408: (3099.0, 1685.0), 2282: (3071.0, 1649.0),
             2256: (3060.0, 1700.0)}
    region = {2230: 206, 408: 206, 2282: 206, 2256: 206}
    assert nlc.near_sea(t, where, region, {206}) == 408                  # P11's pick
    kinds = {2230: "sea", 408: "land", 2282: "sea", 2256: "sea"}
    assert nlc.near_sea(t, where, region, {206}, kinds) == 2256
