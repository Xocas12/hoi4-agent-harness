"""#835: a war goal justified against a member of the LLM country's faction is logged live and
wakes that country once per justification (alert faction_generate_wargoal); its own pairs are told
once per justification too, not on every daily pulse."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import mod_docs
from hoi4_harness import perception as P
from hoi4_harness.alerts import WAKE
from world_vm import World

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


def _world() -> World:
    w = World()
    w.add("GER", harness=True, leader="GER")
    w.add("ITA", leader="GER")
    w.add("HUN", leader="GER")
    w.add("ENG", leader="ENG")
    w.add("FRA", leader="ENG")
    w.add("SOV", harness=True)
    w.add("YUG")
    w.add("ROM")
    return w


def _evt(w: World) -> list[str]:
    return [x for x in w.lines() if "|evt|" in x]


# --- the mod -------------------------------------------------------------------------------------


def test_835_the_mod_logs_a_justification_against_a_member_of_a_harness_faction():
    w = _world()
    w.fire("on_justifying_wargoal_pulse", "YUG", "ITA")     # ROOT the justifier, FROM the target
    assert _evt(w) == ["LLMB|v5|evt|tag=YUG|other=ITA|kind=22|detail=faction"]
    assert w.unknown == []


def test_835_the_mod_leaves_harness_pairs_to_the_old_line_and_ignores_the_unaligned():
    w = _world()
    w.fire("on_justifying_wargoal_pulse", "YUG", "GER")     # target a harness country: kind 22 there
    w.fire("on_justifying_wargoal_pulse", "GER", "YUG")     # justifier a harness country: same
    w.fire("on_justifying_wargoal_pulse", "SOV", "ITA")     # SOV is a harness country itself
    w.fire("on_justifying_wargoal_pulse", "YUG", "ROM")     # ROM in no faction
    w.fire("on_justifying_wargoal_pulse", "YUG", "FRA")     # ENG's faction has no harness country
    assert _evt(w) == [] and w.unknown == []


def test_835_the_hook_uses_only_documented_keywords():
    checker = mod_docs.check(MOD)
    assert checker.missing == [], checker.missing[:10]
    for key in ("on_justifying_wargoal_pulse", "is_in_faction_with", "any_country", "is_in_faction"):
        assert key in checker.used, key


# --- the harness ---------------------------------------------------------------------------------

STAMP = "[22:03:31][{day}.04]: "


def _line(body: str, day: str = "1939.03.01") -> str:
    return STAMP.format(day=day) + "LLMB|v5|" + body


def _ger(faction=("ITA", "HUN")) -> P.Perception:
    p = P.Perception(None, "GER", interest=lambda: {"GER"})
    lines = [_line("diplo|k=faction_create|tag=GER|on=1")]
    lines += [_line(f"diplo|k=faction_join|tag={t}|other=GER|on=1") for t in faction]
    lines += [_line("diplo|k=faction_join|tag=FRA|other=ENG|on=1")]
    p.feed(lines)
    p.take(WAKE)
    return p


def _justify(a: str, b: str, day: str, detail: str = "faction") -> str:
    return _line(f"evt|tag={a}|other={b}|kind=22|detail={detail}", day)


def test_835_a_faction_member_justified_against_wakes_the_llm_with_who_and_whom():
    p = _ger()
    p.feed([_justify("YUG", "ITA", "1939.03.02")])
    got = p.take(WAKE)
    assert [a.text for a in got] == [
        "YUG is justifying a war goal against ITA, a member of your faction: a war between them "
        "would call your faction in"]
    assert got[0].severity == WAKE and got[0].kind == "relations"


def test_835_a_country_outside_our_faction_justified_against_does_not_wake_us():
    p = _ger()
    p.feed([_justify("YUG", "FRA", "1939.03.02"), _justify("YUG", "ROM", "1939.03.02")])
    assert p.take(WAKE) == []


def test_835_a_member_justifying_against_another_member_is_not_an_outside_threat():
    p = _ger()
    p.feed([_justify("HUN", "ITA", "1939.03.02")])
    assert p.take(WAKE) == []


def test_835_each_pair_wakes_once_per_justification_not_every_daily_pulse():
    p = _ger()
    days = [f"1939.03.{d:02d}" for d in range(2, 30)]
    for day in days:
        p.feed([_justify("YUG", "ITA", day), _justify("POL", "GER", day, "0")])
    assert sorted(a.text for a in p.take(WAKE)) == [
        "POL is justifying a war goal against GER",
        "YUG is justifying a war goal against ITA, a member of your faction: a war between them "
        "would call your faction in"]
    # A new justification after a quiet spell is told again.
    p.feed([_justify("YUG", "ITA", "1939.06.01")])
    assert len(p.take(WAKE)) == 1
