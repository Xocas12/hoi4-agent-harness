"""#1585 (U1573B): an order the game took in part says so and keeps that part; an order the last
save proves cannot take is refused before it is posted.

ENG's 9-wing region order went in two parts: the first was taken, the second (wing 540 was on
its way to base 110) was refused by the game's check, and the answer said the whole order was
refused. Four wings held the region, had lost their mission to it, and no claim or follow-up
named them. SOV's task force 564 was given an area twice while in reserve; each was posted and
never took."""

import pytest

from hoi4_harness import airnavy_cmd as anc
from hoi4_harness import cmdchannel
from test_1084_airnavy_route import save
from test_1459_unit_filter import Game
from test_1568_wing_order_ends import _on_its_way

IDS = list(range(100, 112))


def _many(text: str) -> str:
    """The save with wing 28 replaced by wings 100..111 on the same base, mission and region."""
    start = text.index("\t\t\tair_wings={\n", text.index("GER={"))
    end = text.index("\t\t\t}\n", text.index("allow_mission_type=2053", start)) + len("\t\t\t}\n")
    one = text[start:end]
    return text[:start] + "".join(one.replace("id=28 ", f"id={i} ") for i in IDS) + text[end:]


class Half(Game):
    """The game's check refuses a command that names wing 111 (in transfer, as 540 was)."""

    def post_wait(self, recipe, timeout=5.0, **kw):
        ack = super().post_wait(recipe, timeout, **kw)
        if recipe.flags & cmdchannel.FLAG_AI_FILTER:
            return ack
        handles = cmdchannel.journal_detail(recipe)["fields"].get("+0x28") or []
        if any(h >> 32 == 111 for h in handles):
            return cmdchannel.Ack(ack.seq, posted=False, guard=True, line=ack.line)
        return ack


def _route(texts):
    """test_1459's route, with the game that refuses the half holding wing 111."""
    from pathlib import Path
    from types import SimpleNamespace

    from hoi4_harness import deskcmd

    game = Half()
    r = deskcmd.AirNavyRoute("GER", lambda order, rule=None: SimpleNamespace(ok=True),
                             lambda: game, Path("x"), lambda: {"GER": 5}, None,
                             unproven=("air", "navy"), filtered=("air", "navy"),
                             clock=lambda: 0.0, sleep=lambda s: None, hold_deploys=False)
    reads = iter(texts)
    r._save = lambda channel: next(reads)                      # noqa: SLF001
    return r, game


def test_1585_an_order_taken_in_part_names_both_parts_claims_and_follows_the_taken_part():
    text = _many(save())
    assert set(anc.world(text, "GER").wings) == set(IDS)
    r, game = _route([text] * 6)
    got = r({"name": "wing_order", "arguments": {"action": "region", "wings": IDS, "region": 7}})
    assert got.ok, got.text
    assert "not posted for wing(s) [106, 107, 108, 109, 110, 111]" in got.text, got.text
    assert "the part above went in" in got.text
    claimed = sorted(k[1] for k in r.book.claims if k[2] == "region")
    assert claimed == [100, 101, 102, 103, 104, 105], r.book.claims
    names = [recipe for recipe in game.commands()]
    follows = [s for s in names if "SetMission" in s.name]
    assert follows, [s.name for s in names]
    set_for = sorted(h >> 32 for s in follows
                     for h in cmdchannel.journal_detail(s)["fields"]["+0x28"])
    assert set_for == [100, 101, 102, 103, 104, 105]


def test_1585_a_region_for_a_wing_in_transfer_is_refused_before_it_is_posted():
    w = anc.world(_on_its_way(save()), "GER")
    assert w.wings[28].transferring == 9
    with pytest.raises(anc.Refused, match=r"wing\(s\) \[28\] are on their way to a new base"):
        anc.plan_wing({"action": "region", "wing": 28, "region": 7}, w)


def test_1585_an_area_for_a_fleet_in_reserve_is_refused_before_it_is_posted():
    w = anc.world(save(tf_mission=8), "GER")
    for action in ("set_regions", "add_region"):
        with pytest.raises(anc.Refused, match="is in reserve, and a fleet in reserve keeps no "
                                              "mission area: give it a mission"):
            anc.plan_fleet({"action": action, "task_force": 7156, "region": 30}, w)
    plan = anc.plan_fleet({"action": "set_regions", "task_force": 7156, "region": 30},
                          anc.world(save(tf_mission=1), "GER"))
    assert plan.command == "CNavalMissionSetRegionsCommand"
