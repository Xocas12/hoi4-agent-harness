"""#1393: the game's log names the DLCs it loaded from dlc/ and leaves out the ones built into the base
game, which are on for everyone."""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import dlc, projectcmd
from hoi4_harness.identifiers import IdentifierIndex, Playset

GAME = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
needs_game = pytest.mark.skipif(not (GAME / "integrated_dlc").is_dir(), reason="needs the 1.20 install")
#: what the game wrote to system.log at the start of the rig run of 2027-01-01, all of it
RIG = (
    "Allied Armor Pack",
    "Anniversary Pack",
    "Arms Against Tyranny",
    "Battle for the Bosporus",
    "British Tanks Unit Pack",
    "By Blood Alone",
    "French Tanks Unit Pack",
    "German Tanks Unit Pack",
    "Gotterdammerung",
    "Heavy Cruisers Unit Pack",
    "Historical German Portraits",
    "La Resistance",
    "No Compromise, No Surrender",
    "No Step Back",
    "No Step Back Preorder Bonus",
    "Poland: United and Ready",
    "Rocket Launcher Unit Pack",
    "Soviet Tanks Unit Pack",
    "US Tanks Unit Pack",
)

LOG = ("[00:09:21][no_game_date]: Active DLC Count: 1\n"
       "[00:09:21][no_game_date]: Active DLC: La Resistance\n"
       "[00:09:22][no_game_date]: something else\n")


def _game(tmp_path, disabled=()):
    for base, folder, name in (("dlc", "dlc028_la_resistance", "La Resistance"),
                               ("dlc", "dlc036_by_blood_alone", "By Blood Alone"),
                               ("integrated_dlc", "dlc023_man_the_guns", "Man the Guns")):
        at = tmp_path / base / folder
        at.mkdir(parents=True)
        (at / f"{folder[:6]}.dlc").write_text(f'name = "{name}"\n', encoding="utf-8")
    user = tmp_path / "user"
    (user / "logs").mkdir(parents=True)
    (user / "logs" / "system.log").write_text(LOG, encoding="utf-8")
    (user / "dlc_load.json").write_text(json.dumps({"disabled_dlcs": list(disabled)}), encoding="utf-8")
    return dlc.detect(tmp_path, user)


def test_1393_the_integrated_dlcs_are_on_beside_the_games_own_list(tmp_path):
    found = _game(tmp_path)
    assert found.source == "game log"
    assert found.active == {"La Resistance", "Man the Guns"}     # not By Blood Alone: not loaded


def test_1393_one_the_launcher_disabled_stays_off(tmp_path):
    assert _game(tmp_path, ["integrated_dlc/dlc023_man_the_guns/dlc023.dlc"]).active == {"La Resistance"}


def test_1393_a_project_is_judged_by_its_man_the_guns_technology(tmp_path):
    state = SimpleNamespace(techs=frozenset({"improved_ship_hull_submarine"}), doctrines=frozenset())
    definition = {"conditions": 'FROM = { if = { limit = { has_dlc = "Man the Guns" } '
                                "has_tech = improved_ship_hull_submarine } "
                                "else = { has_tech = improved_submarine } }"}
    assert projectcmd.conditions(state, definition, _game(tmp_path).active)[0] is True
    assert projectcmd.conditions(state, definition, frozenset({"La Resistance"}))[0] is False


@pytest.fixture(scope="module")
def rig(tmp_path_factory):
    """The installed game with the log of the rig run."""
    user = tmp_path_factory.mktemp("user")
    (user / "logs").mkdir()
    (user / "logs" / "system.log").write_text(
        f"[00:09:21][no_game_date]: Active DLC Count: {len(RIG)}\n"
        + "".join(f"[00:09:21][no_game_date]: Active DLC: {n}\n" for n in RIG), encoding="utf-8")
    return IdentifierIndex.build(Playset.from_paths(GAME, (), dlc.detect(GAME, user)))


@needs_game
def test_1393_with_the_rigs_log_usa_may_start_the_fleet_submarine(rig):
    # USA in the rig's save of 1942-07-29 has the first of the two technologies and not the second
    state = SimpleNamespace(techs=frozenset({"improved_ship_hull_submarine"}), doctrines=frozenset())
    definition = projectcmd.specializations(rig)["sp_naval_fleet_submarine"]
    assert "improved_submarine" in definition["conditions"]
    assert projectcmd.conditions(state, definition, rig.playset.dlcs)[0] is True


@needs_game
@pytest.mark.parametrize(("tag", "tree"), [
    ("CAN", "canadian_focus"), ("RAJ", "indian_focus"), ("HOL", "netherlands_focus"),
    ("MEX", "mexico_focus_tree"), ("ROM", "romanian_focus"), ("YUG", "yugoslavian_focus")])
def test_1393_a_country_keeps_its_own_focus_tree(rig, tag, tree):
    assert [t.id for t in rig.trees_for(tag)] == [tree]
