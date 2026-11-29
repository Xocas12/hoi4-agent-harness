"""A resource sent to the equipment market is refused with where resources come from. Live 11-29
the model sent steer_market buy rubber and buy tungsten in a resource crisis."""

from hoi4_harness.steering import refusal


def test_a_resource_is_pointed_at_trade_not_just_refused():
    known = {"archetype": {"infantry_equipment", "light_tank_chassis"}}
    why = refusal("market", "buy", "rubber", "more", known)
    assert why.startswith("'rubber' is a resource, not equipment")
    assert "steer_market trade_desire <TAG>" in why and "trade law" in why


def test_an_unknown_equipment_name_is_still_refused_as_before():
    known = {"archetype": {"infantry_equipment"}}
    assert refusal("market", "buy", "laser_rifle", "more", known) == (
        "'laser_rifle' is not an equipment archetype id in this playset")
