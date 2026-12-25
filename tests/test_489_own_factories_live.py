"""#489: the country's own factory counts came from the states it owns (74/108/19 in the 1943
fact-check) while the production screen and the log's state line showed 166/159/26."""

from hoi4_harness import world as W
from hoi4_harness.types import GameState, ProductionLine


def _world() -> W.World:
    """GER owns three states (the fact-check's owned counts) and controls an occupied fourth."""
    states = {1: W.StatePicture(1, "GER", civ=40, mil=60, dock=10),
              2: W.StatePicture(2, "GER", civ=34, mil=48, dock=9),
              3: W.StatePicture(3, "FRA", civ=50, mil=30, dock=7, controller="GER")}
    line = ProductionLine("infantry_equipment_2", 50, 0.9)
    line.requested, line.active, line.short = 50, 47, {}
    return W.World("1943-07-01", None, "GER", states=states,
                   countries={"GER": W.CountryPicture("GER", production=[line])})


def _state(**kw) -> GameState:
    return GameState(country="GER", date="1943-07-01", civilian_factories=166, military_factories=159,
                     dockyards=26, **kw)


def test_489_save_counts_are_labelled_owned_states_only():
    pic = W.picture(_world(), "GER", {}, None)
    assert pic.industry == {"civ": 74, "mil": 108, "dock": 19}
    text = "\n".join(W._industry_lines(pic, None))
    assert "Industry (save, states you own only: factories in occupied states are not counted" in text


def test_489_the_state_line_puts_the_production_screen_numbers_in():
    pic = W.picture(_world(), "GER", {}, None)
    W.live_industry(pic, _state())
    assert pic.industry == {"civ": 166, "mil": 159, "dock": 26}
    text = "\n".join(W._industry_lines(pic, None))
    assert "Industry (production screen, log 1943-07-01): 166 civ / 159 mil / 26 dock" in text
    assert "74 civ" not in text


def test_489_the_observer_applies_the_live_numbers_to_its_picture():
    obs = W.WorldObserver("GER", None)
    world = _world()
    obs.refresh = lambda state: world
    pic = obs.picture(_state())
    assert pic.industry["mil"] == 159 and pic.industry_source.startswith("production screen")


def test_489_a_state_without_a_state_line_leaves_the_save_counts():
    pic = W.picture(_world(), "GER", {}, None)
    W.live_industry(pic, GameState(country="GER", unknown_fields=["date"]))
    W.live_industry(pic, GameState(country="GER", date="1943-07-01"))      # zeros: never read
    assert pic.industry == {"civ": 74, "mil": 108, "dock": 19}
    assert pic.industry_source == W.SAVE_FACTORIES


def test_489_the_country_tables_say_where_your_factories_come_from():
    from types import SimpleNamespace

    from hoi4_harness.world_file import _own_factories_note

    pic = W.picture(_world(), "GER", {}, None)
    assert "states you own only" in _own_factories_note(SimpleNamespace(pic=pic))
    W.live_industry(pic, _state())
    assert _own_factories_note(SimpleNamespace(pic=pic)) == \
        "Your own factories: production screen, log 1943-07-01."
