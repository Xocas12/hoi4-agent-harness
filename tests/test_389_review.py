"""#389 review of the #388 chat round 2: plan talk that is not ours, a joined war read as ours,
the quiet's "has not written since" after the person wrote, and the front's quiet taken for ours.
"""

from __future__ import annotations

from hoi4_harness import chat_facts as F
from hoi4_harness import initiative as ini
from hoi4_harness import perception as P
from hoi4_harness.initiative import Initiative
from test_323_chat_initiative import Clock
from test_371_war_ledger import _tick
from test_388_chat_round2 import GREECE_ON_US, LOG, _ger_seen

AT_WAR = {"SOV", "ENG", "FRA", "POL"}


# --- an enemy's offensive is not a stale plan of ours ---------------------------------------------


def test_389_an_enemy_act_is_not_our_plan():
    for line in ("the soviets are coming for warsaw, need help", "the brits are going after our convoys",
                 "the soviets are going to attack us"):
        assert F.plan_talk(line, "GER", AT_WAR) == [], line
    # Our own acts still count, as do targets named as next.
    assert F.plan_talk("after poland we turn on the soviets", "GER", AT_WAR)[0][1] == "stale"
    assert F.plan_talk("the soviets are next", "GER", AT_WAR)[0][1] == "stale"
    assert F.plan_talk("we will be heading into norway", "GER", AT_WAR)[0][1:] == ("next", ("NOR",))


def test_389_a_warning_about_the_enemy_reaches_the_person(tmp_path, monkeypatch):
    warning = "the soviets are coming for warsaw, need help"

    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": warning}], "wants_plan_change": False}

    _w, r, _p = _ger_seen(tmp_path, monkeypatch, chat, "1941-05-28", "SOV")
    sent, refused = r._send_own([{"to": "person", "text": warning}], ["person"], final=True)
    assert [s.message.text for s in sent] == [warning] and refused == []


def test_389_a_line_left_empty_by_the_stale_cut_is_recorded(tmp_path, monkeypatch):
    _w, r, _p = _ger_seen(tmp_path, monkeypatch, lambda *a, **k: {}, "1941-05-28", "SOV")
    line = "the soviets are next"
    sent, refused = r._send_own([{"to": "global", "text": line}], [], final=True)
    assert sent == []
    assert [(x.to, x.text) for x in refused] == [("global", line)]
    assert "still to come" in refused[0].reason
    assert any("still to come" in f for f in r.feedback)


# --- a war another country joined is not one we started ---------------------------------------------


def test_389_a_joined_war_is_not_the_war_turned_around():
    # Rehearsal 5: GER/ENG kind 21 on 1939-08-30, no ENG declaration.
    p = P.Perception(None, "GER", interest=lambda: {"GER"})
    fra = ["[14:48:57][1939.08.30.24]: LLMB|v5|evt|tag=GER|other=FRA|kind=21|detail=0"]
    p.feed(LOG["POL"] + LOG["ENG"] + fra + _tick("1939.09.10", {"POL": 0, "ENG": 0, "FRA": 0}))
    facts = p.war_text()
    assert "your side is the attacker" in facts
    text = "britain and france declared on us over poland. we hold the west fine."
    assert F.unsupported(text, facts, "GER") == []
    assert F.drop_unsupported(text, facts, "GER") == text
    news = ("[1939-08-30] war: GER declared war on POL; war: GER and ENG at war (GER on the attacking side); "
            "war: GER and FRA at war (GER on the attacking side)")
    # Our own declaration on Poland named in the same line is no turned-around war either.
    assert F.unsupported(text, news, "GER") == []
    # The same words of a country we declared on are still the war turned around.
    assert F.unsupported("poland declared on us", facts, "GER") == [("poland", "on_us")]


def test_389_greece_alone_is_not_flagged():
    p = P.Perception(None, "GER", interest=lambda: {"GER"})
    p.feed(LOG["GRE"] + _tick("1940.11.07", {"GRE": 0}))
    assert F.unsupported(GREECE_ON_US, p.war_text(), "GER") == []


# --- the quiet ------------------------------------------------------------------------------------


def test_389_the_person_writing_during_the_quiet_ends_the_after_quiet_care():
    clock = Clock(1_797_602_150.0)
    i = Initiative("GER", None, clock=clock, gap_s=0)
    i.set_quiet("1940-07-28", 30)
    i.person_spoke("1940-08-07")                         # 10 of the 30 game days gone
    assert i.hushed("1940-08-07")                        # the game days still hold
    assert i.after_quiet("1940-08-28") is None           # but the person has written since
    kept, held = i.admit([{"to": "person", "text": "i've been quiet a while, the balkans are a mess"}],
                         "1940-08-28")
    assert len(kept) == 1 and held == []


def test_389_the_front_being_quiet_is_not_announcing_the_return():
    clock = Clock(1_797_602_150.0)
    i = Initiative("GER", None, clock=clock, gap_s=0)
    i.set_quiet("1940-07-28", 30)
    clock.t += ini.QUIET_MIN_WALL_S + 1
    front = "the western front has been quiet for weeks, moving divisions east"
    kept, held = i.admit([{"to": "faction:axis", "text": front}], "1940-11-07")
    assert [m["text"] for m in kept] == [front] and held == []
    for own in ("yeah ok i'm back", "i've been quiet a while", "we went quiet for a bit",
                "sorry for going quiet"):
        assert ini.RETURN.search(own), own


def test_389_other_countries_moves_and_next_as_time_or_place_name_no_operation():
    for line in ("romania is coming in on our side next month", "italy is heading into greece now",
                 "sweden is next to us and staying out"):
        assert F.plan_talk(line, "GER", AT_WAR) == [], line
    assert F.plan_talk("next month we hit sweden", "GER", AT_WAR)[0][1:] == ("next", ("SWE",))
