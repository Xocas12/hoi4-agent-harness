"""#635: a refused ``less`` names what does lower the thing, and ship names point to the units ids."""

from hoi4_harness import steering


def test_635_build_less_points_to_divisions_less():
    why = steering.refusal("army", "build", None, "less")
    assert why.startswith("build has no level 'less': one of more, much_more, clear")
    assert "steer_army divisions less" in why
    # The steer the hint names exists, with that level.
    assert "less" in steering.spec_for("army", "divisions").levels


def test_635_building_less_says_none_lowers_and_what_to_raise():
    why = steering.refusal("production", "building", "industrial_complex", "less")
    assert "no steer lowers a building" in why and "building more" in why


def test_635_raiding_less_says_clear_takes_back_a_raise():
    why = steering.refusal("navy", "raiding", "ENG", "less")
    assert "clear takes back a raise" in why


def test_635_cruiser_is_screen_or_capital():
    why = steering.refusal("production", "units", "cruiser", "less")
    assert "light cruisers are screen_ship" in why and "heavy cruisers capital_ship" in why
    assert "one of screen_ship" in why


def test_635_no_hint_where_less_exists_or_another_level_was_asked():
    assert steering.refusal("army", "divisions", None, "less") is None
    assert steering.refusal("production", "units", "submarine", "less") is None
    why = steering.refusal("army", "build", None, "lots")
    assert why == "build has no level 'lots': one of more, much_more, clear"


def test_635_no_new_level_values():
    for area, kind in steering.LESS_HINTS:
        assert "less" not in steering.spec_for(area, kind).levels
