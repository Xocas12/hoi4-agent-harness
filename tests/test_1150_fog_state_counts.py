"""#1150: the mod counts enemy divisions per whole state. A deep bordering state (enemy divisions
in provinces that do not touch ours) must not hand its whole count to any text the model gets or
to any StateForces.foe a harness reader uses, unless a player would see it: a state in full sight,
one we hold outright, or what the intel ledger shows. The live path: the mod's div and sights
lines read by logtail, live_front and world_sight, then the brief, the delta, tier A and the
look answers. The live border count (bfoe/bsum, llm_bridge_border_count.txt) is what a player
sees at the defaults; a line without it (an older mod, a token the game did not expand) leaves
the count unknown, and no reader may treat unknown as one or none. Fakes only: the four-state
layer of test_530 and a hand-written save."""

from __future__ import annotations

import json
import re

from hoi4_harness import fog, tiers, world_sight
from hoi4_harness.adapters.logtail import SCHEMA_VERSION, LogTailAdapter
from hoi4_harness.agent import policy
from hoi4_harness.live_front import LiveFrontReader
from hoi4_harness.micro import foe_sight
from hoi4_harness.observation.forces import forces_changes, forces_lines
from hoi4_harness.observation.render import render_full
from hoi4_harness.tactics.bridge import BridgeError, ControllerBridge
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


#: The live border count the mod prints for state 2: one division on the border with state 1.
BORDER = "|bfoe=1|bsum=1|bcap=0"


def div(d, sid, ctl, own, foe, foe_weak=0, cont=0, border=""):
    return (f"{stamp(d)}LLMB|v{SCHEMA_VERSION}|div|tag=GER|state={sid}|ctl={ctl}|own={own}"
            f"|own_weak=0|foe={foe}|foe_weak={foe_weak}|owner={ctl}|core=0|cont={cont}{border}\n")


def divend(d, n):
    return f"{stamp(d)}LLMB|v{SCHEMA_VERSION}|divend|tag=GER|n={n}\n"


def days(border=""):
    """Day 19: our state 1 (2 of ours, 1 enemy landed), SOV's state 2 (the deep count, 4 weak).
    Day 20: the same with one more enemy division deep in state 2."""
    d19 = [state_line(19), div(19, 1, "GER", 2, 1), div(19, 2, "SOV", 1, DEEP, 4, border=border),
           divend(19, 2)]
    d20 = [state_line(20), div(20, 1, "GER", 2, 1), div(20, 2, "SOV", 1, DEEP + 1, 4, border=border),
           divend(20, 2)]
    return d19, d20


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


def sights_block(foe=DEEP, border=""):
    lines = ["[x][1942.07.19.12]: LLMB|v5|sight|tag=GER|k=front",
             f"[x][1942.07.19.12]: LLMB|v5|div|tag=GER|state=2|ctl=SOV|own=1|own_weak=0|foe={foe}"
             f"|foe_weak=4|owner=SOV|core=0|cont=0{border}",
             "[x][1942.07.19.12]: LLMB|v5|divend|tag=GER|n=1",
             f"[x][1942.07.19.12]: LLMB|v5|sights|tag=GER|state=2|ctl=SOV|owner=SOV|core=0|cont=0"
             f"|vis=1|own=1|own_weak=0|own_org=0|ally=0|foe={foe}|foe_weak=4|other=0{border}"]
    return world_sight.parse(lines)


def model_texts(tmp_path, intel_sight=None, border="") -> list[str]:
    """Every text the model gets that carries the front counts: the brief, the delta between
    the two days, tier A's front lines, and the look answers for the state and the front."""
    d19, d20 = days(border)
    s19 = read(tmp_path, d19)
    s20 = read(tmp_path, d19 + d20)
    texts = ["\n".join(forces_lines(s20)), render_full(s20), "\n".join(forces_changes(s19, s20))]
    texts.append("\n".join(tiers.front_lines(live_front(tmp_path, d19 + d20), {})))
    look = sight(intel_sight)
    look._reading = look._reading_for("1942.7.19.12")
    block = sights_block(border=border)
    texts.append(json.dumps(look._front(block)))
    texts.append(json.dumps(look._state_row(block["states"][0])))
    return texts


def numbers(text: str) -> set[int]:
    return {int(n) for n in re.findall(r"(?<![\d.])\d+(?![\d.])", text)}


def picture(tmp_path, border=""):
    d19, d20 = days(border)
    return {f.state: f for f in read(tmp_path, d19 + d20).state_forces}


def no_whole_count(texts):
    for text in texts:
        assert DEEP not in numbers(text) and DEEP + 1 not in numbers(text), text


def test_1150_the_live_border_count_is_what_the_model_sees_at_the_defaults(tmp_path):
    texts = model_texts(tmp_path, border=BORDER)
    no_whole_count(texts)
    assert all("1 on the border with your lines (live)" in t for t in texts[:2] + texts[3:]), texts
    pic = picture(tmp_path, BORDER)
    assert (pic[2].foe, pic[2].foe_basis, pic[2].foe_weak) == (1, "border", 0)
    front = live_front(tmp_path, sum(days(BORDER), [])).front
    assert [(f.state, f.foe, f.foe_basis) for f in front] == [(1, 1, "exact"), (2, 1, "border")]


def test_1150_a_border_count_over_several_of_our_states_is_a_range_at_its_high_end(tmp_path):
    got = foe_sight.fog_count(2, "SOV", DEEP, None, me="GER", border=(2, 3, 0))
    assert (got.count, got.basis) == (3, "border") and got.shown.startswith("2-3 on the border")
    capped = foe_sight.fog_count(2, "SOV", DEEP, None, me="GER", border=(12, 12, 1))
    assert capped.shown.startswith("at least 12") and capped.count == 12
    # never above the mod's whole-state count; -1 (no state of ours beside it) is no count
    assert foe_sight.fog_count(2, "SOV", 2, None, me="GER", border=(5, 7, 0)).count == 2
    assert foe_sight.border_fields({"bfoe": "-1", "bsum": "-1", "bcap": "0"}) is None
    assert foe_sight.border_fields({"bfoe": "[?llmb_f_bmax]", "bsum": "1"}) is None


def test_1150_unknown_without_a_border_count_a_save_read_or_intel(tmp_path):
    no_whole_count(model_texts(tmp_path))
    pic = picture(tmp_path)
    assert (pic[2].foe, pic[2].foe_basis, pic[2].foe_weak) == (None, "present", 0)
    assert foe_sight.PRESENT in "\n".join(model_texts(tmp_path))
    front = live_front(tmp_path, sum(days(), [])).front
    assert [(f.state, f.foe, f.foe_basis) for f in front] == [(1, 1, "exact"), (2, None, "present")]


def test_1150_thirteen_hidden_enemies_give_no_attack_no_odds_and_keep_the_danger_wake(tmp_path):
    from test_530_front_intent import Layer as Four

    d19, d20 = days()
    now = read(tmp_path, d19 + d20)
    # the simulator refuses to plan on a guess, so the tactics layer suggests no attack
    bridge = ControllerBridge.__new__(ControllerBridge)
    bridge.layer = Four()
    try:
        bridge.build(now)
        raise AssertionError("the bridge built a world with an unknown enemy count")
    except BridgeError as exc:
        assert "not visible in state(s) 2" in str(exc)
    # the brief's total does not count the hidden state as one or none
    assert "plus 1 state(s) where how many is not visible" in "\n".join(forces_lines(now))
    # contact with an unknown count is contact: "the fighting stopped" does not fire
    before = read(tmp_path, d19)
    assert policy._contact_ended(now, before) is None
    # an order into the state is still an attack on enemies, not a walk into an empty state
    assert foe_sight.present(next(f for f in now.state_forces if f.state == 2))


def test_1150_a_fresh_save_read_shows_only_the_divisions_next_to_our_lines(tmp_path):
    reading = foe_sight.read(SAVE, "GER", Layer(), HOUR)
    assert reading.seen == {2: 1} and 2 not in reading.full and 1 in reading.full
    foe_sight.publish(reading)
    no_whole_count(model_texts(tmp_path))
    pic = picture(tmp_path)
    assert (pic[2].foe, pic[2].foe_basis, pic[2].foe_weak) == (1, "seen", 1)


def test_1150_enemies_only_allied_divisions_next_to_the_border_do_not_count(tmp_path):
    reading = foe_sight.Reading("GER", HOUR, {2: 3}, seen_by={2: {"SOV": 1, "ITA": 2}})
    got = foe_sight.fog_count(2, "SOV", DEEP, reading, me="GER", enemies={"SOV"})
    assert (got.count, got.basis) == (1, "seen")
    foe_sight.note_enemies("GER", {"SOV"})
    assert foe_sight.fog_count(2, "SOV", DEEP, reading, me="GER").count == 1


def test_1150_the_intel_ledger_gives_a_range_and_the_harness_uses_its_high_end(tmp_path):
    partial = {"civilian": 0.5, "army": 0.5, "navy": 0.5, "air": 0.5}
    got = foe_sight.fog_count(2, "SOV", DEEP, None, me="GER", intel=partial, seed="1942-07-19")
    expected = fog.show("divisions", DEEP, "SOV", partial, "1942-07-19")
    assert got.basis == "intel" and got.shown.startswith(expected) and "-" in expected
    assert got.count == min(DEEP, max(int(n) for n in re.findall(r"\d+", expected)))
    out: dict = {}
    sight({"SOV": partial})._foe({"foe": str(DEEP), "own": "1", "ctl": "SOV", "cont": "0"}, 2, out)
    assert out["enemy"].startswith(expected)
    none = {"civilian": 0.0, "army": 0.0, "navy": 0.0, "air": 0.0}
    assert foe_sight.fog_count(2, "SOV", DEEP, None, me="GER", intel=none).count is None


def test_1150_exact_for_our_own_states_and_where_every_province_is_in_sight(tmp_path):
    foe_sight.publish(foe_sight.Reading("GER", HOUR, {2: 1}, full=frozenset({1, 2})))
    pic = picture(tmp_path)
    assert (pic[2].foe, pic[2].foe_basis, pic[2].foe_weak) == (DEEP + 1, "exact", 4)
    foe_sight.clear()
    pic = picture(tmp_path)
    assert (pic[1].foe, pic[1].foe_basis) == (1, "exact")
    partly = read(tmp_path, [state_line(19), div(19, 1, "GER", 2, 3, cont=1), divend(19, 1)])
    assert partly.state_forces[0].foe_basis == "exact"      # ours, part held by another


def test_1150_weak_counts_are_never_above_the_fogged_count(tmp_path):
    foe_sight.publish(foe_sight.read(SAVE, "GER", Layer(), HOUR))
    pic = picture(tmp_path)
    assert pic[2].foe_weak <= pic[2].foe
    foe_sight.clear()
    assert picture(tmp_path)[2].foe_weak == 0
    assert picture(tmp_path, BORDER)[2].foe_weak == 0


def test_1150_none_in_the_state_is_said_as_none_seen_from_here():
    got = foe_sight.fog_count(2, "SOV", 0, None, me="GER")
    assert (got.count, got.basis, got.shown) == (0, "none", "none seen from here")


def test_1150_the_mod_prints_the_border_count_on_div_and_sights_lines():
    from pathlib import Path

    mod = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge" / "common" / "scripted_effects"
    effect = (mod / "llm_bridge_border_count.txt").read_text(encoding="utf-8")
    assert "llm_bridge_border_count = {" in effect
    assert "divisions_in_border_state = { state = PREV.PREV border_state = PREV size > 0 }" in effect
    assert "size > 12 }" in effect and "size > 13" not in effect          # bounded steps
    assert "limit = { is_controlled_by = ROOT }" in effect and "has_war_with = ROOT" in effect
    for name in ("llm_bridge_divisions.txt", "llm_bridge_sight.txt"):
        text = (mod / name).read_text(encoding="utf-8")
        assert "llm_bridge_border_count = yes" in text
        assert "|bfoe=[?llmb_f_bmax]|bsum=[?llmb_f_bsum]|bcap=[?llmb_f_bcap]" in text
