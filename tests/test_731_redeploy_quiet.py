"""#731: the game refuses a strategic redeployment whose destination province has a land battle in
it (rig probe 2026-12-26: 0 of 5 such posts taken, 10 of 10 to provinces without one). The
controller sends a redeployment to a province of the destination state with no battle in the save
the divisions came from, and as a march when every province has one. The battles are read from the
same units-only save read. Fakes only: the layer, transport and desk of test_530."""

from __future__ import annotations

import os
import time

from hoi4_harness.micro import own_units, tactical
from test_530_front_intent import MOVE_RVA, REDEPLOY_RVA, Layer, Transport, decode, div, make_desk, rows
from test_639_micro_lands import save_text


def sent(t):
    return [(decode(m)["unit_id"], "move" if decode(m)["ctor"] == MOVE_RVA else "redeploy",
             decode(m)["province"]) for m in t.sent]


COMBAT = ("combat={\n\tland_combat={\n\t\tid={ id=7573 type=62 }\n\t\tlocation=30\n\t\tday=45\n"
          "\t\tattacker={\n\t\t\tunit={ id=928 type=51 }\n\t\t}\n\t}\n"
          "\tland_combat={\n\t\tid={ id=7574 type=62 }\n\t\tlocation=31\n\t\tday=2\n\t}\n"
          "\tnaval_combat={\n\t\tid={ id=7575 type=62 }\n\t\tlocation=40\n\t}\n}\n")


def test_731_target_of_sends_a_redeployment_to_a_province_with_no_battle():
    layer = Layer()
    divs = [div(1, 10), div(2, 30), div(3, 30), div(4, 32)]
    # without battles: where most own divisions stand (30)
    assert tactical.target_of(divs, 3, layer, tactical.REDEPLOY) == (30, tactical.REDEPLOY, "")
    province, kind, note = tactical.target_of(divs, 3, layer, tactical.REDEPLOY, battles={30})
    assert (province, kind) == (32, tactical.REDEPLOY)       # the quiet province with own divisions
    assert "not 30: a battle is fought there" in note
    # no own division in a quiet province: the lowest quiet land province
    got = tactical.target_of(divs, 3, layer, tactical.REDEPLOY, battles={30, 32})
    assert got[:2] == (31, tactical.REDEPLOY)


def test_731_every_province_in_battle_goes_as_a_march_and_a_march_keeps_its_province():
    layer = Layer()
    divs = [div(1, 10), div(2, 30)]
    province, kind, note = tactical.target_of(divs, 3, layer, tactical.REDEPLOY, battles={30, 31, 32})
    assert (province, kind) == (30, tactical.MOVE) and "every province of the state has a battle" in note
    # a CMoveCommand's check does not test battles: the usual province, unchanged
    assert tactical.target_of(divs, 3, layer, tactical.MOVE, battles={30}) == (30, tactical.MOVE, "")


def test_731_the_desk_posts_the_redeployment_to_the_quiet_province(tmp_path):
    t = Transport()
    divisions = [div(1, 10, org=90), div(2, 30), div(3, 30), div(4, 32)]
    desk, _, _ = make_desk(tmp_path, divisions, transport=t)
    # the desk's division source carries the battles of the same save
    source = desk.controller.divisions
    desk.controller.divisions = lambda: source()
    desk.controller.divisions.battles = frozenset({30})
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})   # 1 and 3 do not touch
    desk.tick()
    assert sent(t) == [(1, "redeploy", 32)]
    (posted,) = rows(tmp_path, "posted")
    assert posted["command"] == "CStrategicRedeploymentCommand" and posted["province"] == 32
    assert "a battle is fought there" in posted["reason"]


def test_731_without_battles_the_desk_keeps_its_old_target(tmp_path):
    t = Transport()
    desk, _, _ = make_desk(tmp_path, [div(1, 10, org=90), div(2, 30), div(4, 32)], transport=t)
    desk.call({"action": "move", "state": 1, "to_state": 3, "divisions": 1})
    desk.tick()
    assert [decode(m)["ctor"] for m in t.sent] == [REDEPLOY_RVA] and sent(t)[0][2] == 30


def test_731_the_battles_come_from_the_same_save_read(tmp_path):
    text = save_text("1942.7.19.9", {"GER": [(1, 51, 10, 50.0)]}) + COMBAT
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(text.encode())
    date, units, battles = own_units.read_picture(path, "GER")
    assert date == "1942.7.19.9" and [u.key for u in units] == ["1:51"]
    assert battles == frozenset({30, 31})                    # land battles only, not the naval one
    assert own_units.battles_of(save_text("1942.7.19.9", {"GER": []}).encode()) == frozenset()
    # read_units is unchanged
    assert own_units.read_units(path, "GER")[0] == "1942.7.19.9"


def test_731_the_source_keeps_the_battles_of_the_save_it_read(tmp_path):
    from hoi4_harness.watch import game_hour

    saves = tmp_path / "save games"
    saves.mkdir()
    path = saves / "autosave.hoi4"
    path.write_bytes((save_text("1942.7.19.9", {"GER": [(1, 51, 10, 50.0)]}) + COMBAT).encode())
    old = time.time() - 30
    os.utime(path, (old, old))
    src = own_units.Source(saves, "GER", now=lambda: game_hour("1942.7.19.9"), layer=Layer(), bound_s=5.0)
    assert [d.key for d in src()] == ["1:51"]
    assert src.battles == frozenset({30, 31})
