"""#1130: the war and diplomacy rows read from the save state the save's date in what the model
reads. Every look through the live path (baked.GameSight over a WorldWatch) carries the save's
date (``save_date``), and the save-read wakes carry it in the line the model reads (Alert.line).
With a fresh save within a game week (#1082, fresh_save.WEEK_DAYS), these rows follow the
save-age rule. Synthetic save and game folder (test_world_file's)."""

from __future__ import annotations

import pytest

from hoi4_harness import baked, fog, fresh_save, hooks, world_public
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.world_public import WorldWatch
from test_949_held_looks import MARCH, watched
from test_world_file import game as world_game

game = world_game  # the fixture, under its own name

#: The views the rows use: B17/F7 pockets, F8 battles, F9 odds, A28/A37/A29/F20/A38/F19 navy and
#: task_forces, F1 divisions, G32/G39 diplomacy and public, G33 claims, G41/B8 peace, G43 faction
#: and faction_detail, B25 proposals.
OWN_VIEWS = ("pockets", "battles", "odds", "navy", "divisions", "diplomacy", "faction")
PLUGIN_VIEWS = ("claims", "peace", "faction_detail", "proposals", "task_forces", "public")


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)


def _sight(game):
    own, _observer = watched(game)
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE", own_query=own.query)
    assert watch.check(settle_seconds=0)
    sight = baked.GameSight(watch, None, own)
    sight.ready.set()
    return sight


def test_1130_every_look_the_rows_use_names_the_save_it_is_from(game):
    hooks.load()
    sight = _sight(game)
    for view in OWN_VIEWS + PLUGIN_VIEWS:
        out = sight.lookup(view, None)
        assert "error" not in out, (view, out)
        assert out["save_date"] == MARCH, view


def test_1130_the_save_read_wakes_carry_the_saves_date_in_the_line():
    from front_fakes import picture, sid
    from hoi4_harness import navy_page
    from hoi4_harness.pockets import Encirclement, Pocket
    from test_front_alerts import FA, _m
    from test_t9a_navy_air import ctx, make_save

    before = ctx(make_save(spot="", ger_cruiser_loc=950))
    after = ctx(make_save(sov_ships=("battleship", "destroyer"), dominance_sov="200",
                          convoys_lost=30, combat_date="1941.5.1.6"))
    got = {a.kind: a for a in navy_page.detect(before, after)}
    for kind in ("naval_battle", "convoy_losses", "enemy_fleet_spotted"):
        alert = got[kind]
        assert alert.game_date and alert.line().endswith(f"({alert.game_date})"), kind
    pic = picture(own={sid(1, 1): 3}, foe={})
    enc = Encirclement(own_pockets=[Pocket({60}, 3, [sid(1, 1)], out_of_supply_days=2)])
    after_model = _m(pic=pic, enc=enc)
    (pocket,) = FA.detect_pockets(_m(pic=pic), after_model)
    assert pocket.kind == "pocket_forming" and pocket.game_date == after_model.date
    assert pocket.line().endswith(f"({after_model.date})")


def test_1130_a_fresh_save_is_due_within_a_game_week():
    assert fresh_save.WEEK_DAYS == 7
    assert "on_demand" in fresh_save.MODES and "weekly" in fresh_save.MODES
