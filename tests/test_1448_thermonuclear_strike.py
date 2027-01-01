"""#1448: the thermonuclear strike from an air base is offered by default. EDIT-B2 (USA, 1945) saw
the second nukes block give up exactly 1000 at the plan of raid 555 (1013.70 in B2_B, 30.14 in
B2_C, the fission block untouched) and the launch hit SPR's state 790. The missile strike stays
refused until an order deploys a missile (#1447)."""

from __future__ import annotations

import pytest

from hoi4_harness import projects_raids, raid_plan
from hoi4_harness import savescan as S
from test_1332_bomb_count_from_save import _save

THERMO = {"thermonuclear_strike": {"command_power": 20, "nukes": 1,
                                   "nuke_type": "thermonuclear_bomb", "starts": ["air_base"]}}
MISSILE = {"nuclear_missile_strike": {"command_power": 5, "nukes": 1, "starts": ["rocket_site"]}}


@pytest.fixture(autouse=True)
def _fresh(monkeypatch):
    getattr(raid_plan, "_BOMB_SEEN", {}).clear()
    for name in ("HOI4_RIG_INFERRED_THERMO", raid_plan.MISSILE_STRIKE_ENV):
        monkeypatch.delenv(name, raising=False)


def _plan(types: dict, rtype: str, nukes: dict) -> str:
    """The refusal plan() gives; '' when it gets past every bomb and offer check."""
    w = raid_plan.World("USA", command_power=99.0, nukes=nukes)
    try:
        raid_plan.plan({"type": rtype}, w, types, None, {}, lambda t: 1)
    except raid_plan.Refused as exc:
        return str(exc)
    return ""


def test_1448_the_thermonuclear_count_is_read_without_a_rig_switch():
    # B2_B and B2_C as EDIT-B2 read them: one bomb before the plan, none after it
    before = S.SaveScan(_save("2586", "2", thermo="1013.70"))
    assert raid_plan.bomb_counts(before, "USA")["thermonuclear_bomb"] == 1
    after = S.SaveScan(_save("2586", "2", thermo="30.14"))
    assert raid_plan.bomb_counts(after, "USA")["thermonuclear_bomb"] == 0
    assert not hasattr(raid_plan, "INFERRED_THERMO_ENV")


def test_1448_a_thermonuclear_strike_is_offered_by_default():
    nukes = raid_plan.bomb_counts(S.SaveScan(_save("0", "0", thermo="1013.70")), "USA")
    why = _plan(THERMO, "thermonuclear_strike", nukes)
    # it gets past the offer and the bomb checks, and stops only at the target it was not given
    assert "not offered" not in why and "bomb" not in why and "no confirmed count" not in why
    short = _plan(THERMO, "thermonuclear_strike", {"thermonuclear_bomb": 0})
    assert short == "thermonuclear_strike: it drops a thermonuclear bomb and you have 0 in stock"


def test_1448_the_missile_strike_stays_refused_and_says_why():
    why = _plan(MISSILE, "nuclear_missile_strike", {"nuclear_bomb": 3})
    assert "is not offered yet" in why
    assert "No order of yours deploys a missile onto a rocket site yet" in why and "#1447" in why


def test_1448_the_plan_says_the_bomb_leaves_the_stock_when_planned():
    w = raid_plan.World("USA")
    note = raid_plan.launch_note(THERMO["thermonuclear_strike"], "", w)
    assert note.startswith("the thermonuclear bomb leaves your stock when the raid is planned")
    assert "not at the launch" in note
    assert raid_plan.launch_note({"command_power": 25}, "", w) == ""


def test_1448_the_nukes_view_no_longer_says_a_thermonuclear_strike_is_refused():
    view = projects_raids.nukes(S.SaveScan(_save("0", "0", thermo="1013.70")), None, "USA")
    assert "thermonuclear strike is refused" not in view["bombs_note"]
    assert "when it is planned, not when it launches" in view["bombs_note"]
    assert view["bombs"]["thermonuclear_bomb"]["bombs"] == 1
