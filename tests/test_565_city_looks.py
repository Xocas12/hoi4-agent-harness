"""#565: a chat question naming a city looks at the state that holds its victory point."""

from __future__ import annotations

from contextlib import nullcontext

import pytest

from hoi4_harness import prelook, world_sight
from hoi4_harness.identifiers import IdentifierIndex, Playset

VP = """l_english:
 VICTORY_POINTS_11506: "Paris"
 VICTORY_POINTS_6380: "Moscow"
 VICTORY_POINTS_9508: "Łódź"
 VICTORY_POINTS_100: "Split"
 VICTORY_POINTS_200: "Birmingham"
 VICTORY_POINTS_300: "Birmingham"
 VICTORY_POINTS_400: "Brandenburg"
 VICTORY_POINTS_500: "Van"
 POL_VICTORY_POINTS_6380: "Moskwa"
"""
#: state id -> (name, provinces)
STATES = {16: ("Île-de-France", "11506"), 219: ("Moskovskaya Oblast", "6380"),
          10: ("Lodzkie", "9508"), 109: ("Dalmatia", "100"), 128: ("Midlands", "200"),
          367: ("Alabama", "300"), 5: ("Saxony", "400"), 64: ("Brandenburg", "1 500")}


@pytest.fixture(scope="module")
def index(tmp_path_factory) -> IdentifierIndex:
    root = tmp_path_factory.mktemp("game")
    names = "l_english:\n" + "".join(f' STATE_{sid}:0 "{name}"\n' for sid, (name, _) in STATES.items())
    files = {"common/country_tags/00_tags.txt": 'GER = "countries/GER.txt"\n',
             "localisation/english/state_names_l_english.yml": names,
             "localisation/english/victory_points_l_english.yml": VP}
    for sid, (_, provinces) in STATES.items():
        files[f"history/states/{sid}.txt"] = (
            f'state = {{ id = {sid} name = "STATE_{sid}" provinces = {{ {provinces} }} }}\n')
    for rel, text in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8-sig")
    return IdentifierIndex.build(Playset.from_paths(root))


@pytest.mark.parametrize("text, states", [
    ("who holds Paris now?", [16]), ("who holds paris now?", [16]), ("is Paris's garrison gone", [16]),
    ("what about Moscow?", [219]), ("and Moskwa?", [219]), ("lodz or Łódź?", [10]),
    ("is Birmingham safe", [128, 367]), ("Paris, then Moscow", [16, 219]),
])
def test_565_a_city_in_free_text_is_its_state(index, text, states):
    assert prelook.states_in(text, index) == states


@pytest.mark.parametrize("text", ["pact", "we should sign a pact", "split the army",
                                  "send the van", "parisian food"])
def test_565_negative_control_words_that_are_no_place_look_up_nothing(index, text):
    assert prelook.states_in(text, index) == []


def test_565_a_state_name_wins_over_a_city_name(index):
    assert prelook.states_in("is Brandenburg held?", index) == [64]


def test_565_an_explicit_look_takes_a_city_name(index):
    sight = world_sight.LiveSight("GER", None, lambda seq: None, index=index)
    assert sight.resolve("Paris") == ("states", [16], None)
    assert sight.resolve("Moscow") == ("states", [219], None)
    assert sight.resolve("Split") == ("states", [109], None)          # no stop list when asked outright
    assert sight.resolve("Brandenburg") == ("states", [64], None)     # the state, not the city
    assert sight.resolve("Birmingham")[2]                             # two of them: say which
    assert sight.resolve("pact")[2]


class Sight:
    """Answers a states look the way LiveSight does, and keeps what was asked."""

    def __init__(self):
        self.asked: list[str] = []

    def peeking(self, why=""):
        return nullcontext()

    def look(self, ident, fallback=None, peek=False):
        self.asked.append(ident)
        rows = [{"state": int(i), "name": STATES[int(i)][0], "controller": "GER"}
                for i in ident.split(",")]
        return {"states": rows, "as_of": "game hour 1939.10.19"}


def test_565_who_holds_paris_now_produces_a_look_at_state_16(index):
    sight = Sight()
    looks = prelook.TurnLooks(sight, "GER", index=index)
    looks.before(["who holds Paris now?"])
    assert sight.asked == ["16"]
    assert "states 16 (live," in looks.log_line()
    block = looks.prompt()
    assert "Île-de-France (state 16): controlled by you" in block
    assert "Paris is in state 16." in block


def test_565_pact_looks_at_nothing(index):
    sight = Sight()
    looks = prelook.TurnLooks(sight, "GER", index=index)
    looks.before(["pact"])
    assert sight.asked == [] and looks.prompt() == ""
