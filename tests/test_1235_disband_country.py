"""#1235 wing_order disband reaches the game: CDeleteAirWingCommand carries the owner's country
index, which the route did not pass, so every disband failed before it was posted."""

from __future__ import annotations

from hoi4_harness import cmdchannel
from test_1084_airnavy_route import route, save


def test_1235_the_disband_recipe_carries_the_country_index():
    r, ch = route([save(), save()], [])
    got = r({"name": "wing_order", "arguments": {"action": "disband", "wing": 28}})
    assert ch.recipes, got.text
    recipe = ch.recipes[0]
    want = cmdchannel.recipe_for("CDeleteAirWingCommand", allow_static=True, class_tests=True,
                                 wing_type=[69], wing_id=[28], country=5)
    assert recipe.ctor_rva == want.ctor_rva and recipe.pack(1) == want.pack(1)


def test_1235_a_command_without_a_country_field_is_unchanged():
    r, ch = route([save(), save()], [])
    r({"name": "wing_order", "arguments": {"action": "split", "wing": 28, "planes": 10}})
    want = cmdchannel.recipe_for("CStratAirSplitCommand", allow_static=True, class_tests=True,
                                 wing_id=28, split_amount=10)
    assert ch.recipes and ch.recipes[0].pack(1) == want.pack(1)
