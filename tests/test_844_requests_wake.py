"""#844: requests a human gets a popup for (a faction invitation, a call to arms, military access,
lend-lease, a guarantee) wake the LLM live, saying who asked what of whom, whether it was answered
and, where the game's AI answered for it, which lever leans that answer."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness import mod_docs
from hoi4_harness import perception as P
from hoi4_harness.adapters.logtail import EVENT_CODES
from hoi4_harness.alerts import WAKE
from world_vm import World

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_world_on_actions.txt"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def _world() -> World:
    w = World()
    w.add("GER", harness=True, leader="GER")
    w.add("ITA", leader="GER")
    w.add("ENG", leader="ENG")
    w.add("ROM")
    w.add("SWE")
    w.tick(3)
    w.lines()
    return w


def _evt(w: World) -> list[str]:
    return [x for x in w.lines() if "|evt|" in x]


# --- the mod -------------------------------------------------------------------------------------


def test_844_the_mod_logs_a_faction_offer_touching_a_harness_country_after_the_join_line():
    w = _world()
    w.countries["ROM"].leader = "GER"                   # add_to_faction already moved it
    w.fire("on_offer_join_faction", "GER", "ROM")       # ROOT the leader, FROM the invitee
    assert w.lines() == ["LLMB|v5|diplo|k=faction_join|tag=ROM|other=GER|on=1",
                         "LLMB|v5|evt|tag=GER|other=ROM|kind=60|detail=0"]
    w.fire("on_offer_join_faction", "ENG", "GER")       # GER invited
    assert _evt(w) == ["LLMB|v5|evt|tag=ENG|other=GER|kind=60|detail=0"]
    w.fire("on_offer_join_faction", "ENG", "SWE")       # no harness country: nothing
    assert _evt(w) == [] and w.unknown == []


def test_844_the_mod_logs_a_call_to_arms_answered_by_or_for_a_harness_country():
    w = _world()
    w.fire("on_call_allies", "GER", "ITA")              # ROOT the caller, FROM the joiner
    w.fire("on_call_allies", "ITA", "GER")
    w.fire("on_call_allies", "ENG", "SWE")
    assert _evt(w) == ["LLMB|v5|evt|tag=GER|other=ITA|kind=61|detail=0",
                       "LLMB|v5|evt|tag=ITA|other=GER|kind=61|detail=0"]
    assert w.unknown == []


def test_844_the_hooks_pass_the_mod_static_checks_and_the_codes_are_known():
    checker = mod_docs.check(MOD)
    assert checker.missing == [], checker.missing[:10]
    assert "on_call_allies" in mod_docs.VANILLA_ON_ACTIONS
    assert EVENT_CODES["60"][0] == "faction_offer" and EVENT_CODES["61"][0] == "call_to_arms_answered"
    hooks = set(re.findall(r"^\t(on_\w+) = \{", ON_ACTIONS.read_text(encoding="utf-8-sig"), re.M))
    assert {"on_offer_join_faction", "on_call_allies"} <= hooks


def test_844_vanilla_hooks_on_call_allies_with_the_scopes_the_mod_reads():
    import pytest

    if not INSTALL.exists():
        pytest.skip("needs the HOI4 install (read only)")
    text = (INSTALL / "common" / "on_actions" / "16_taog_on_actions.txt").read_text(
        encoding="utf-8-sig", errors="replace")
    assert "ROOT is the country which called, FROM is the country that joined" in text
    assert re.search(r"^\ton_call_allies = \{", text, re.M)


# --- the harness ---------------------------------------------------------------------------------

STAMP = "[22:03:31][{day}.04]: "


def _line(body: str, day: str = "1939.03.02") -> str:
    return STAMP.format(day=day) + "LLMB|v5|" + body


def _ger() -> P.Perception:
    p = P.Perception(None, "GER", interest=lambda: {"GER"})
    p.feed([_line("diplo|k=faction_create|tag=GER|on=1", "1939.03.01"),
            _line("diplo|k=faction_join|tag=ITA|other=GER|on=1", "1939.03.01")])
    p.take(WAKE)
    return p


def _texts(p: P.Perception) -> list[str]:
    got = p.take(WAKE)
    assert all(a.severity == WAKE and a.kind == "request" for a in got), got
    return [a.text for a in got]


def test_844_a_faction_invitation_wakes_with_who_asked_and_how_it_was_answered():
    p = _ger()
    p.feed([_line("evt|tag=ENG|other=GER|kind=60|detail=0")])
    assert _texts(p) == [
        "ENG invited you into its faction; your country's AI answered for you and you are not in it "
        "(yet): a faction_join line follows if it accepts; set_ai_directive ally, target ENG, leans "
        "it towards an alliance"]
    sov = P.Perception(None, "SOV", interest=lambda: {"SOV"})
    sov.feed([_line("diplo|k=faction_create|tag=SOV|on=1"),
              _line("diplo|k=faction_join|tag=MON|other=SOV|on=1"),
              _line("evt|tag=SOV|other=MON|kind=60|detail=0"),
              _line("evt|tag=JAP|other=GER|kind=60|detail=0")])          # not SOV's business
    assert [a.text for a in sov.take(WAKE) if a.kind == "request"] == [
        "you offered MON a place in your faction: it joined"]


def test_844_a_faction_join_answered_for_us_names_leave_faction():
    p = P.Perception(None, "ROM", interest=lambda: {"ROM"})
    p.feed([_line("diplo|k=faction_join|tag=ROM|other=GER|on=1"),
            _line("evt|tag=GER|other=ROM|kind=60|detail=0")])
    assert [a.text for a in p.take(WAKE) if a.kind == "request"] == [
        "GER invited you into its faction; your country's AI answered for you and you joined it "
        "(the diplomacy action leave_faction takes you out)"]


def test_844_a_call_to_arms_wakes_both_sides_with_the_lever_for_the_one_answered_for():
    p = _ger()
    p.feed([_line("evt|tag=GER|other=ITA|kind=61|detail=0"),
            _line("evt|tag=JAP|other=GER|kind=61|detail=0")])
    assert _texts(p) == [
        "ITA answered your call to arms and joined your war",
        "JAP called you to arms and you joined its war: your country's AI answers JAP's requests "
        "for you (military access, docking, air bases, calls to arms): lean it with "
        "set_ai_directive accept_requests or refuse_requests, target JAP"]


def test_844_access_lend_lease_and_guarantees_given_to_or_by_us_wake():
    p = _ger()
    p.feed([_line("diplo|k=access|tag=HUN|other=GER|on=1"),
            _line("diplo|k=access|tag=GER|other=BUL|on=1"),
            _line("diplo|k=lendlease|tag=USA|other=GER|on=1"),
            _line("diplo|k=guarantee|tag=JAP|other=GER|on=1")])
    assert _texts(p) == [
        "HUN got military access through your country: your country's AI answers HUN's requests "
        "for you (military access, docking, air bases, calls to arms): lean it with "
        "set_ai_directive accept_requests or refuse_requests, target HUN",
        "BUL gave you military access through its country",
        "USA is sending you lend-lease",
        "JAP now guarantees your independence"]


def test_844_others_relations_endings_and_our_own_offers_do_not_wake():
    p = _ger()
    p.feed([_line("diplo|k=access|tag=HUN|other=ROM|on=1"),        # not ours
            _line("diplo|k=access|tag=HUN|other=GER|on=0"),        # an ending
            _line("diplo|k=lendlease|tag=GER|other=ITA|on=1"),     # our own lend-lease
            _line("diplo|k=guarantee|tag=GER|other=ROM|on=1"),     # our own guarantee
            _line("evt|tag=ENG|other=FRA|kind=61|detail=0")])
    assert p.take(WAKE) == []


def test_844_a_lend_lease_that_comes_and_goes_wakes_once():
    """Rehearsal logs: JOR to ENG 24 times in one game, some a week apart."""
    p = _ger()
    for day in ("1939.03.02", "1939.03.09", "1939.04.20", "1939.06.01"):
        p.feed([_line("diplo|k=lendlease|tag=USA|other=GER|on=0", day),
                _line("diplo|k=lendlease|tag=USA|other=GER|on=1", day)])
    assert _texts(p) == ["USA is sending you lend-lease"]
    p.feed([_line("diplo|k=lendlease|tag=USA|other=GER|on=1", "1940.01.01")])   # months later
    assert _texts(p) == ["USA is sending you lend-lease"]
