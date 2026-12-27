"""#840: enemy division counts gated by what a player sees. A state that only borders ours shows
the foreign divisions in the provinces next to the ones we hold or stand in, not the whole state's
count; contact states and our own keep the live count. Fakes only: the four-state layer of
test_530, a hand-written save."""

from __future__ import annotations

import os

from hoi4_harness import world_sight
from hoi4_harness.adapters import logtail
from hoi4_harness.micro import foe_sight, own_units
from hoi4_harness.types import StateForces
from hoi4_harness.watch import game_hour
from test_530_front_intent import Layer

# States 1 (10-12), 2 (20-22), 3 (30-32); 12 borders 20, 22 borders 30.
SAVE = (
    b'HOI4txt\r\nplayer="GER"\r\nuser="SECRET_USER_FIELD"\r\ndate="1942.7.19.9"\r\n'
    b"provinces={\r\n\t21={\n\t\tcontroller=\"SOV\"\n\t}\n}\r\n"
    b"states={\r\n"
    b"\t1={\r\n\t\towner=\"GER\"\r\n\t}\r\n"
    b"\t2={\r\n\t\towner=\"POL\"\r\n\t\tcontroller=\"SOV\"\r\n\t}\r\n"
    b"\t3={\r\n\t\towner=\"SOV\"\r\n\t}\r\n"
    b"}\r\n"
    b"countries={\r\n"
    b"\tGER={\n\t\tunits={\n"
    b"\t\t\tdivision={\n\t\t\t\tid={ id=1 type=51 }\n\t\t\t\tlocation=11\n\t\t\t}\n"
    b"\t\t}\n\t}\n"
    b"\tSOV={\n\t\tunits={\n"
    b"\t\t\tdivision={\n\t\t\t\tid={ id=7 type=51 }\n\t\t\t\tlocation=20\n\t\t\t}\n"
    b"\t\t\tdivision={\n\t\t\t\tid={ id=8 type=51 }\n\t\t\t\tlocation=21\n\t\t\t}\n"
    b"\t\t\tdivision={\n\t\t\t\tid={ id=9 type=51 }\n\t\t\t\tlocation=22\n\t\t\t}\n"
    b"\t\t\tdivision={\n\t\t\t\tid={ id=10 type=51 }\n\t\t\t\tlocation=31\n\t\t\t}\n"
    b"\t\t}\n\t}\n"
    b"}\r\n"
    b"combat={\n}\n"
)
HOUR = game_hour("1942.7.19.9")


def setup_function(_):
    foe_sight.clear()


def test_840_a_the_seen_count_is_the_foreign_divisions_next_to_what_we_hold_or_stand_in():
    layer = Layer()
    ctl = foe_sight.controllers(SAVE, layer)
    # state 1 by its owner, state 2 by its controller (not its owner POL), 21 explicitly
    assert [ctl[p] for p in (10, 11, 12, 20, 21, 22, 30)] == ["GER"] * 3 + ["SOV"] * 4
    assert foe_sight.divisions_by_country(SAVE) == {"GER": [11], "SOV": [20, 21, 22, 31]}
    got = foe_sight.read(SAVE, "ger", layer, HOUR)
    # we see 10-12 and their neighbours: 20 across the border, not 21, 22 or anything of state 3
    assert got.tag == "GER" and got.seen == {2: 1} and got.hour == HOUR
    assert got.provinces == 4                                      # 10, 11, 12, 20


def test_840_b_every_state_not_in_full_sight_is_capped_never_raised():
    # #1150 changed this: our or an ally's divisions in a state no longer pass its whole count
    reading = foe_sight.Reading("GER", HOUR, {2: 1})
    assert foe_sight.gate(2, "SOV", 0, 0, 3, reading) == (1, True)   # 3 in the state, 1 seen
    assert foe_sight.gate(3, "SOV", 0, 0, 1, reading) == (0, True)   # nothing seen there
    assert foe_sight.gate(2, "SOV", 2, 0, 3, reading) == (1, True)   # our divisions in it
    assert foe_sight.gate(2, "SOV", 0, 1, 3, reading) == (1, True)   # an ally's
    assert foe_sight.gate(2, "SOV", 0, 0, 0, foe_sight.Reading("GER", HOUR, {2: 5})) == (0, True)
    assert foe_sight.gate(2, "SOV", 0, 0, 3, None) == (3, False)
    whole = foe_sight.Reading("GER", HOUR, {2: 1}, full=frozenset({2}))
    assert foe_sight.gate(2, "SOV", 0, 0, 3, whole) == (3, True)     # every province in sight


def test_840_c_the_front_picture_is_gated_with_a_fresh_reading_and_presence_only_without():
    rows = [StateForces(2, "SOV", own=0, foe=3), StateForces(3, "SOV", own=1, foe=2, foe_weak=1),
            StateForces(1, "GER", own=4, foe=0, cont=0)]
    same = logtail._seen("GER", [StateForces(**vars(r)) for r in rows], "1942.7.20.0")
    assert [(r.foe, r.foe_basis) for r in same] == [(None, "present"), (None, "present"), (0, "exact")]
    foe_sight.publish(foe_sight.Reading("GER", HOUR, {2: 1}))
    got = logtail._seen("GER", [StateForces(**vars(r)) for r in rows], "1942.7.20.0")
    assert [(r.foe, r.foe_weak) for r in got] == [(1, 0), (0, 0), (0, 0)]
    # a reading more than FRESH_HOURS old is not used
    late = logtail._seen("GER", [StateForces(**vars(r)) for r in rows], "1942.7.25.0")
    assert [r.foe_basis for r in late] == ["present", "present", "exact"]
    assert foe_sight.FRESH_HOURS == 72


def test_840_c_the_look_answer_is_gated_and_says_so():
    sight = object.__new__(world_sight.LiveSight)
    sight.tag = "GER"
    sight._reading = None
    out: dict = {}
    sight._foe({"foe": "3", "own": "0", "ctl": "SOV"}, 2, out)
    assert out == {"enemy": foe_sight.PRESENT}
    foe_sight.publish(foe_sight.Reading("GER", HOUR, {2: 1}))
    sight._reading = sight._reading_for("1942.7.19.12")
    out = {}
    sight._foe({"foe": "3", "own": "0", "ctl": "SOV"}, 2, out)
    assert out == {"enemy": 1, "enemy_note": out["enemy_note"]} and "provinces you can see" in \
        out["enemy_note"]
    out = {}
    sight._foe({"foe": "3", "own": "2", "ctl": "SOV"}, 2, out)
    assert out["enemy"] == 1


def test_840_d_the_units_source_publishes_the_reading_from_its_save(tmp_path):
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(SAVE)
    os.utime(path, (1_000_000, 1_000_000))
    src = own_units.Source(tmp_path, "GER", now=lambda: HOUR, layer=Layer())
    src._publish_sight(path, ("1942.7.19.9", []))
    got = foe_sight.current("GER", HOUR + 5)
    assert got is not None and got.seen == {2: 1}
    assert foe_sight.current("GER", HOUR + 80) is None
    assert foe_sight.current("SOV", HOUR) is None
