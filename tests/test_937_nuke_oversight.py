"""#937: a nuclear bomb wakes the countries a player in their seat would stop for: on us or an
ally (urgent), by an ally or in one of our wars (wake); between others it is a note, heard once
as the world hears it. F3: another country's ideas, advisors among them, show at any intel."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import nuclear
from hoi4_harness import perception as P
from hoi4_harness.alerts import NOTE, URGENT, WAKE
from hoi4_harness.world_news import parse

DROP = ("[x][1945.8.6.10]: LLMB|v5|evt|tag=USA|other=JAP|owner=JAP|kind=36|state=545"
        "|detail=Hiroshima|left=1")
WAR = "[x][1945.1.1.1]: LLMB|v5|evt|tag={a}|other={b}|kind=1"
DEFINES = (Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")
           / "common" / "defines" / "00_defines.lua")


def _nukes(me: str, *lines: str):
    p = P.Perception(None, me)
    p.feed(list(lines))
    return [a for a in p.take(NOTE) if a.kind == "nuke"]


def test_937_a_bomb_between_others_is_a_note_with_who_where_and_whose():
    (alert,) = _nukes("GER", DROP)
    assert alert.severity == NOTE
    assert alert.text.startswith("USA dropped a nuclear bomb on Hiroshima (state 545), JAP's")
    assert "1 bomb" not in alert.text                    # USA's stock is not GER's to know
    # the world news line still carries it, once, for anyone
    assert parse(DROP, "GER")[0].text.startswith("USA dropped a nuclear bomb on Hiroshima")


def test_937_another_harness_countrys_bomb_is_not_urgent_by_itself():
    drop = nuclear.from_fields({"tag": "USA", "other": "JAP", "owner": "JAP", "kind": "36",
                                "state": "545", "detail": "Hiroshima"})
    # USA is an LLM country too (in GER's interest set), but neither ally nor enemy of GER
    assert nuclear.lane(drop, "GER", {"GER", "USA"}, lambda t: t == "GER") == "note"


def test_937_a_bomb_in_our_war_wakes_and_one_on_us_is_urgent():
    (enemy_bomb,) = _nukes("GER", WAR.format(a="GER", b="JAP"), DROP)        # our enemy was struck
    assert enemy_bomb.severity == WAKE and "on Hiroshima (state 545), JAP's" in enemy_bomb.text
    (by_enemy,) = _nukes("GER", WAR.format(a="USA", b="GER"), DROP)          # our enemy dropped it
    assert by_enemy.severity == WAKE
    (on_us,) = _nukes("JAP", DROP)
    assert on_us.severity == URGENT and "Hiroshima (state 545), yours" in on_us.text
    (ours,) = _nukes("USA", DROP)
    assert ours.severity == URGENT and ours.text.startswith("you dropped a nuclear bomb on Hiroshima")


def test_937_a_bomb_by_an_ally_wakes():
    drop = nuclear.from_fields({"tag": "ITA", "other": "FRA", "owner": "FRA", "kind": "36",
                                "state": "16", "detail": "Paris"})
    assert nuclear.lane(drop, "GER", (), lambda t: t in ("GER", "ITA")) == "wake"


def test_937_ideas_and_advisors_show_at_any_intel():
    if not DEFINES.exists():
        return
    text = DEFINES.read_text(encoding="utf-8", errors="replace")
    assert re.search(r"INTEL_TO_SHOW_IDEAS = \{ 0\.0, 0\.0, 0\.0, 0\.0 \}", text)
    from hoi4_harness import leader_info

    assert "at any intel" in leader_info.__doc__
