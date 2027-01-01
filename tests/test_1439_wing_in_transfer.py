"""#1439: a wing in transfer is in the air, not at the base it left. The record is USA's wing 521
of EDIT-B1's save B1_R2b (1945.2.4.14), as the save writes it: at air base 178 (state 107) with
transferring_to=30, the STATE it goes to (as airnavy_cmd reads it, #1235), progress 176.58."""

from __future__ import annotations

import pytest

import test_1023_raid_orders as fixture
from hoi4_harness import raid_plan
from test_1023_raid_orders import index  # noqa: F401 - the fixture

WING_521 = """strategic_air={
	air_base={
		id={ id=178 type=65 }
		state=107
	}
	USA={
		air_wing_pool={
			id={ id=166303 type=4713 }
			definition=strat_bomber
			air_base={ id=178 type=65 }
			air_wings={
				id={ id=521 type=69 }
				count=81
				experience=788.54959
				transferring_to=30
				transfer_progress=176.58
				transfer_cancelled=no
				manpower=6480
			}
		}
	}
}
"""
STRIKE = {"reqs": [{"equipment": ["strat_bomber"], "min": 1, "max": None}],
          "starts": ["air_base"], "target_kinds": {"state": True}}


def _world(text=WING_521):
    w = raid_plan.World("USA")
    raid_plan._air("\n" + text, w, "USA")  # noqa: SLF001
    w.states = {107: ("SER", "USA"), 30: ("FRA", "FRA"), 338: ("ENG", "USA")}
    w.state_buildings = {s: {"air_base": 5} for s in w.states}
    w.faction = {"ENG", "FRA"}
    return w


@pytest.fixture
def _province(monkeypatch):
    monkeypatch.setattr(raid_plan, "base_province", lambda _index, state, kind: (state * 10, ""))
    monkeypatch.setattr(raid_plan, "province_state", lambda _index: {})


def _plan(args, w):
    return raid_plan.plan({"type": "oilfield_raid", "air_wing": 521, "target_state": 46, **args}, w,
                          {"oilfield_raid": STRIKE}, None, {}, lambda tag: 1)


def test_1439_the_raids_view_shows_wing_521_in_transfer_not_at_the_base_it_left():
    w = _world()
    row, = raid_plan.qualifying(STRIKE, w, {})["air_wings"]
    assert "state" not in row
    assert row["in_transfer"] == {"to_state": 30, "progress": 176.58}


def test_1439_plan_raid_does_not_offer_the_base_it_is_leaving(_province):
    for args in ({}, {"source": "air_base"}, {"source_state": 107}):
        with pytest.raises(raid_plan.Refused) as got:
            _plan(args, _world())
        said = str(got.value)
        assert "in transfer to the air base in state 30" in said and "176.58" in said
        assert "measures reach from where the wing is now" in said
    # another base may be named, and the note still says where reach is measured from
    assert _plan({"source_state": 338}, _world())["source_province"] == 3380
    note = raid_plan.transfer_note({"air_wing": 521}, _world())
    assert "measures reach from where the wing is now" in note


def test_1439_a_cancelled_transfer_leaves_the_wing_at_its_base():
    w = _world(WING_521.replace("transfer_cancelled=no", "transfer_cancelled=yes"))
    assert w.wings[521].state == 107 and w.wings[521].transfer_to is None


def test_1439_plan_raid_through_the_raid_route(tmp_path, index, monkeypatch):  # noqa: F811
    at_base = ("air_base={ id=4 type=65 }\n\t\t\tair_wings={\n\t\t\t\tid={ id=30 type=69 }\n"
               "\t\t\t\tcount=80\n")
    # it leaves state 2 (base 5) for state 1
    moving = at_base.replace("id=4 type=65", "id=5 type=65") + ("\t\t\t\ttransferring_to=1\n"
                                                          "\t\t\t\ttransfer_progress=176.58\n")
    plain = fixture.make_save

    def save(**kw):
        text = plain(**kw)
        assert at_base in text
        return text.replace(at_base, moving)

    monkeypatch.setattr(fixture, "make_save", save)
    game = fixture.Game(tmp_path)
    plan = fixture.route(game, index)
    got = plan(fixture.order("plan_raid", type="nuclear_strike", target_province=21, air_wing=30))
    assert not got.ok and "in transfer to the air base in state 1" in got.text, got.text
    assert not game.posted
    got = plan(fixture.order("plan_raid", type="nuclear_strike", target_province=21, air_wing=30,
                             source_state=1))
    assert got.ok, got.text
    assert "measures reach from where the wing is now" in got.text
