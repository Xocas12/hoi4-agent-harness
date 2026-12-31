"""#1393: the game's log names the DLCs it loaded from dlc/ and leaves out the ones built into the base
game, which are on for everyone."""

import json
from types import SimpleNamespace

from hoi4_harness import dlc, projectcmd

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
