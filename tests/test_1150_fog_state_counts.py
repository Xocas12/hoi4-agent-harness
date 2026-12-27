"""#1150: the mod counts enemy divisions per whole state. A deep bordering state (enemy divisions
in provinces that do not touch ours) must not hand its whole count to any text the model gets or
to any StateForces.foe a harness reader uses, unless a player would see it: a state in full sight,
one we hold outright, or what the intel ledger shows. The live path: the mod's div and sights
lines read by logtail, live_front and world_sight, then the brief, the delta, tier A and the
look answers. Fakes only: the four-state layer of test_530 and a hand-written save."""

from __future__ import annotations

import json
import re

import pytest

from hoi4_harness import fog, tiers, world_sight
from hoi4_harness.adapters.logtail import SCHEMA_VERSION, LogTailAdapter
from hoi4_harness.live_front import LiveFrontReader
from hoi4_harness.micro import foe_sight
from hoi4_harness.observation.forces import forces_changes, forces_lines
from hoi4_harness.observation.render import render_full
from hoi4_harness.types import GameState
from hoi4_harness.watch import game_hour
from test_530_front_intent import Layer

# Layer: state 1 (10-12, GER, ours) borders state 2 (20-22, SOV) only through 12-20.
# SOV: one division at 20 (on the border), twelve at 22 (deep): the mod's count for state 2 is 13.
DEEP = 13
SAVE = (
    b'HOI4txt\r\nplayer="GER"\r\ndate="1942.7.19.9"\r\n'
    b"states={\r\n"
    b"\t1={\r\n\t\towner=\"GER\"\r\n\t}\r\n"
    b"\t2={\r\n\t\towner=\"SOV\"\r\n\t}\r\n"
    b"\t3={\r\n\t\towner=\"SOV\"\r\n\t}\r\n"
    b"}\r\n"
    b"countries={\r\n"
    b"\tGER={\n\t\tunits={\n"
    b"\t\t\tdivision={\n\t\t\t\tid={ id=1 type=51 }\n\t\t\t\tlocation=11\n\t\t\t}\n"
    b"\t\t}\n\t}\n"
    b"\tSOV={\n\t\tunits={\n"
    + b"".join(b"\t\t\tdivision={\n\t\t\t\tid={ id=%d type=51 }\n\t\t\t\tlocation=%d\n\t\t\t}\n"
               % (7 + i, 20 if i == 0 else 22) for i in range(DEEP))
    + b"\t\t}\n\t}\n"
    b"}\r\n"
)
HOUR = game_hour("1942.7.19.9")


def stamp(d):
    return f"[11:04:29][1942.07.{d:02d}.12]: "


def state_line(d):
    return (f"{stamp(d)}LLMB|v{SCHEMA_VERSION}|state|date= 12:00, {d} July, 1942|tag=GER"
            "|pp=1|stab=80|ws=50|civ=9|mil=3|doc=3|mp=5\n")


def div(d, sid, ctl, own, foe, foe_weak=0, cont=0):
    return (f"{stamp(d)}LLMB|v{SCHEMA_VERSION}|div|tag=GER|state={sid}|ctl={ctl}|own={own}"
            f"|own_weak=0|foe={foe}|foe_weak={foe_weak}|owner={ctl}|core=0|cont={cont}\n")


def divend(d, n):
    return f"{stamp(d)}LLMB|v{SCHEMA_VERSION}|divend|tag=GER|n={n}\n"


# Day 19: our state 1 (2 of ours, 1 enemy landed), SOV's state 2 (the deep count, 4 of them weak).
# Day 20: the same with one more enemy division deep in state 2.
DAY19 = [state_line(19), div(19, 1, "GER", 2, 1), div(19, 2, "SOV", 1, DEEP, foe_weak=4), divend(19, 2)]
DAY20 = [state_line(20), div(20, 1, "GER", 2, 1), div(20, 2, "SOV", 1, DEEP + 1, foe_weak=4),
         divend(20, 2)]


def read(tmp_path, lines) -> GameState:
    path = tmp_path / "game.log"
    path.write_text("".join(lines), encoding="utf-8")
    return LogTailAdapter(path, country="GER").read_state()


def live_front(tmp_path, lines):
    path = tmp_path / "live.log"
    path.write_text("".join(lines), encoding="utf-8")
    return LiveFrontReader(path, "GER").poll()


def sight(intel=None):
    out = object.__new__(world_sight.LiveSight)
    out.tag = "GER"
    out._reading = None
    out.intel = lambda: intel or {}
    out._name = lambda sid: None
    return out


def sights_block(foe=DEEP):
    lines = ["[x][1942.07.19.12]: LLMB|v5|sight|tag=GER|k=front",
             f"[x][1942.07.19.12]: LLMB|v5|div|tag=GER|state=2|ctl=SOV|own=1|own_weak=0|foe={foe}"
             f"|foe_weak=4|owner=SOV|core=0|cont=0",
             "[x][1942.07.19.12]: LLMB|v5|divend|tag=GER|n=1",
             f"[x][1942.07.19.12]: LLMB|v5|sights|tag=GER|state=2|ctl=SOV|owner=SOV|core=0|cont=0"
             f"|vis=1|own=1|own_weak=0|own_org=0|ally=0|foe={foe}|foe_weak=4|other=0"]
    return world_sight.parse(lines)


def model_texts(tmp_path, intel_sight=None) -> list[str]:
    """Every text the model gets that carries the front counts: the brief, the delta between
    the two days, tier A's front lines, and the look answers for the state and the front."""
    s19 = read(tmp_path, DAY19)
    s20 = read(tmp_path, DAY19 + DAY20)
    texts = ["\n".join(forces_lines(s20)), render_full(s20), "\n".join(forces_changes(s19, s20))]
    texts.append("\n".join(tiers.front_lines(live_front(tmp_path, DAY19 + DAY20), {})))
    look = sight(intel_sight)
    look._reading = look._reading_for("1942.7.19.12")
    block = sights_block()
    texts.append(json.dumps(look._front(block)))
    texts.append(json.dumps(look._state_row(block["states"][0])))
    return texts


def numbers(text: str) -> set[int]:
    return {int(n) for n in re.findall(r"(?<![\d.])\d+(?![\d.])", text)}


def picture(tmp_path):
    return {f.state: f for f in read(tmp_path, DAY19 + DAY20).state_forces}


def test_1150_presence_only_without_a_save_read_or_intel(tmp_path):
    for text in model_texts(tmp_path):
        assert DEEP not in numbers(text) and DEEP + 1 not in numbers(text), text
    pic = picture(tmp_path)
    assert (pic[2].foe, pic[2].foe_basis, pic[2].foe_weak) == (1, "present", 0)
    assert foe_sight.PRESENT in "\n".join(model_texts(tmp_path))
    front = live_front(tmp_path, DAY19 + DAY20).front
    assert [(f.state, f.foe, f.foe_basis) for f in front] == [(1, 1, "exact"), (2, 1, "present")]


def test_1150_a_fresh_save_read_shows_only_the_divisions_next_to_our_lines(tmp_path):
    reading = foe_sight.read(SAVE, "GER", Layer(), HOUR)
    assert reading.seen == {2: 1} and 2 not in reading.full and 1 in reading.full
    foe_sight.publish(reading)
    for text in model_texts(tmp_path):
        assert DEEP not in numbers(text) and DEEP + 1 not in numbers(text), text
    pic = picture(tmp_path)
    assert (pic[2].foe, pic[2].foe_basis, pic[2].foe_weak) == (1, "seen", 1)


def test_1150_enemies_only_allied_divisions_next_to_the_border_do_not_count(tmp_path):
    reading = foe_sight.Reading("GER", HOUR, {2: 3}, seen_by={2: {"SOV": 1, "ITA": 2}})
    got = foe_sight.fog_count(2, "SOV", DEEP, reading, me="GER", enemies={"SOV"})
    assert (got.count, got.basis) == (1, "seen")
    # the look has no war list of its own: it uses the one the live lines last gave
    foe_sight.note_enemies("GER", {"SOV"})
    assert foe_sight.fog_count(2, "SOV", DEEP, reading, me="GER").count == 1


def test_1150_the_intel_ledger_gives_a_range_not_the_count(tmp_path):
    partial = {"civilian": 0.5, "army": 0.5, "navy": 0.5, "air": 0.5}
    got = foe_sight.fog_count(2, "SOV", DEEP, None, me="GER", intel=partial, seed="1942-07-19")
    expected = fog.show("divisions", DEEP, "SOV", partial, "1942-07-19")
    assert got.basis == "intel" and got.shown.startswith(expected) and "-" in expected
    assert got.count <= DEEP
    out: dict = {}
    sight({"SOV": partial})._foe({"foe": str(DEEP), "own": "1", "ctl": "SOV", "cont": "0"}, 2, out)
    assert out["enemy"].startswith(expected)
    # no intel at all: presence only
    none = {"civilian": 0.0, "army": 0.0, "navy": 0.0, "air": 0.0}
    assert foe_sight.fog_count(2, "SOV", DEEP, None, me="GER", intel=none).basis == "present"


def test_1150_exact_where_every_province_is_in_sight_or_the_state_is_ours_outright(tmp_path):
    whole = foe_sight.Reading("GER", HOUR, {2: 1}, full=frozenset({1, 2}))
    foe_sight.publish(whole)
    pic = picture(tmp_path)
    assert (pic[2].foe, pic[2].foe_basis, pic[2].foe_weak) == (DEEP + 1, "exact", 4)
    foe_sight.clear()
    pic = picture(tmp_path)
    assert (pic[1].foe, pic[1].foe_basis) == (1, "exact")           # our state, cont=0
    partly = read(tmp_path, [state_line(19), div(19, 1, "GER", 2, 3, cont=1), divend(19, 1)])
    assert partly.state_forces[0].foe_basis == "present"           # ours, part held by another


def test_1150_weak_counts_are_never_above_the_fogged_count(tmp_path):
    foe_sight.publish(foe_sight.read(SAVE, "GER", Layer(), HOUR))
    pic = picture(tmp_path)
    assert pic[2].foe_weak <= pic[2].foe
    foe_sight.clear()
    assert picture(tmp_path)[2].foe_weak == 0


@pytest.mark.parametrize("foe", [0])
def test_1150_none_in_the_state_is_shown_as_none(foe):
    got = foe_sight.fog_count(2, "SOV", foe, None, me="GER")
    assert (got.count, got.basis) == (0, "none")
