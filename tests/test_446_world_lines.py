"""#446 (parity wave 4a: D7, P9, D9): the world-wide lines of llm_bridge_world_on_actions.txt, run
through the world VM, and what the harness makes of them (world_news, war_ledger, mod_docs,
bridge_check)."""

from __future__ import annotations

import itertools
from pathlib import Path

from hoi4_harness import bridge_check, mod_docs, world_news
from hoi4_harness.modcontext.script import parse
from hoi4_harness.war_ledger import WarLedger
from world_vm import MOD, World

ON_ACTIONS = MOD / "common" / "on_actions" / "llm_bridge_on_actions.txt"
GAME = Path(__file__).parent / "fixtures" / "playset" / "game"


def _world() -> World:
    """GER the harness country at war with POL; ENG, FRA, ITA, SOV, FIN and two far minors."""
    w = World()
    w.add("GER", harness=True, major=True, leader="GER")
    w.add("ITA", major=True, leader="GER")
    w.add("ENG", major=True, leader="ENG", party="Conservative Party", ideology="Conservatism")
    w.add("FRA", major=True, leader="ENG")
    w.add("SOV", major=True)
    for tag in ("POL", "FIN", "PRU", "ECU", "BUL"):
        w.add(tag)
    w.countries["ECU"].party, w.countries["ECU"].ideology = "Partido Liberal Radical", "Liberalism"
    w.war("GER", "POL")
    w.tick(7)                                  # first looks: silent
    assert w.lines() == [] and w.unknown == []
    return w


def _kind21_limit() -> list:
    """The limit of evt kind 21's on_war_relation_added block in llm_bridge_on_actions.txt."""
    for key, _, value in parse(ON_ACTIONS.read_text(encoding="utf-8-sig")):
        if key == "on_actions":
            body = next(b for on, _, b in value if on == "on_war_relation_added")
            effect = next(v for k, _, v in body if k == "effect")
            branch = next(v for k, _, v in effect if k == "if")
            return next(v for k, _, v in branch if k == "limit")
    raise KeyError("on_war_relation_added")


def _stamp(line: str, day: str = "1939.09.03") -> str:
    return f"[15:09:19][{day}.01]: {line}"


# --- clause 1: every war pair, the complement of evt 21 ----------------------------------------

def test_446_a_war_between_others_prints_one_world_line_with_the_attackers_side_first():
    w = _world()
    w.war("SOV", "FIN")
    w.fire("on_war_relation_added", "SOV", "FIN")
    assert w.lines() == ["LLMB|v5|diplo|k=war|tag=SOV|other=FIN|on=1"]
    assert w.unknown == []


def test_446_a_pair_evt_21_already_prints_gets_no_world_line():
    w = _world()
    for root, frm in (("GER", "FRA"), ("ENG", "GER"), ("ENG", "BUL")):
        # GER either side; then ENG entering against POL's enemy GER: GER is ENG's enemy (kind 21).
        w.war(root, frm)
        w.fire("on_war_relation_added", root, frm)
        assert w.lines() == [], (root, frm)
    # FRA joining POL's war against GER (call to arms): FRA is GER's enemy, so kind 21 has it.
    w.war("FRA", "ITA")
    w.fire("on_war_relation_added", "ITA", "FRA")
    assert w.lines() == []


def test_446_the_world_line_and_evt_21_cover_every_pair_exactly_once():
    """For every role a pair can have (either side the harness country, at war with it, or
    neither), exactly one of the two limits holds: the kind 21 one in llm_bridge_on_actions.txt
    or the world line's."""
    limit21 = _kind21_limit()
    w = _world()
    world_limit = next(v for k, _, v in next(v for k, _, v in w.on_actions["on_war_relation_added"]
                                               if k == "if") if k == "limit")
    w.war("ENG", "ITA")                        # ITA, GER's ally, at war with ENG: not GER's enemy
    tags = list(w.countries)
    for a, b in itertools.permutations(tags, 2):
        ctx = {"THIS": w.countries[a], "ROOT": w.countries[a], "PREV": None, "FROM": w.countries[b]}
        assert w._all(ctx, limit21) != w._all(ctx, world_limit), (a, b)
    assert w.unknown == []


def test_446_the_ledger_lists_a_third_country_answering_a_call_to_arms():
    ledger = WarLedger("GER")
    ledger.line("state", {"tag": "GER"}, "1939-09-01")
    ledger.line("war", {"tag": "GER", "enemy": "POL", "border": "1"}, "1939-09-01")
    ledger.line("divend", {"tag": "GER"}, "1939-09-01")
    # Between others: SOV attacking FIN. Against our enemy: ROM entering against POL.
    for tag, other in (("SOV", "FIN"), ("ROM", "POL")):
        f = world_news._fields(f"k=war|tag={tag}|other={other}|on=1")
        ledger.line("diplo", f, "1939-11-30")
    text = ledger.text()
    assert "SOV at war with FIN (SOV on the attacking side)" in text, text
    assert "Also fighting your enemies: ROM" in text, text


def test_446_a_declaration_of_the_same_pair_still_says_who_started_it():
    ledger = WarLedger("GER")
    ledger.line("declare", {"for": "GER", "tag": "SOV", "target": "FIN"}, "1939-11-30")
    ledger.line("diplo", {"k": "war", "tag": "SOV", "other": "FIN", "on": "1"}, "1939-11-30")
    assert ledger.others == {("SOV", "FIN"): ("1939-11-30", "declared")}
    other = WarLedger("GER")                   # the other order
    other.line("diplo", {"k": "war", "tag": "SOV", "other": "FIN", "on": "1"}, "1939-11-30")
    other.line("declare", {"for": "GER", "tag": "SOV", "target": "FIN"}, "1939-11-30")
    assert other.others == {("SOV", "FIN"): ("1939-11-30", "declared")}
    alone = WarLedger("GER")                   # the world line alone: the sides, not who declared
    alone.line("diplo", {"k": "war", "tag": "SOV", "other": "FIN", "on": "1"}, "1939-11-30")
    assert alone.others == {("SOV", "FIN"): ("1939-11-30", "sides")}


def test_446_the_world_war_line_stays_out_of_the_world_news_section_and_the_speak_notes():
    line = _stamp("LLMB|v5|diplo|k=war|tag=SOV|other=FIN|on=1")
    items = world_news.parse(line, "GER")
    assert [(it.kind, it.key, it.tags) for it in items] == [("war", "evt|21|SOV|FIN", ("SOV", "FIN"))]
    assert items[0].text == "war: SOV and FIN at war (SOV on the attacking side)"
    feed = world_news.WorldNews("GER")
    assert feed.line(line) == [] and feed.text() == ""
    assert world_news.note_text(line, "GER") is None
    # Malformed: no other side, or the same country twice.
    assert world_news.parse(_stamp("LLMB|v5|diplo|k=war|tag=SOV|on=1"), "GER") == []
    assert world_news.parse(_stamp("LLMB|v5|diplo|k=war|tag=SOV|other=SOV|on=1"), "GER") == []


# --- clause 2: government changes anywhere, naming the party ----------------------------------

def test_446_a_government_change_anywhere_prints_the_party_and_ideology():
    w = _world()
    w.fire("on_ruling_party_change", "ECU")
    assert w.lines() == ["LLMB|v5|diplo|k=government|tag=ECU|party=Partido Liberal Radical"
                         "|ideology=Liberalism|on=1"]
    assert w.unknown == []


def test_446_the_world_news_item_names_the_country_the_party_and_the_ideology():
    line = _stamp("LLMB|v5|diplo|k=government|tag=ECU|party=Partido Liberal Radical|ideology=Liberalism|on=1")
    feed = world_news.WorldNews("GER")
    added = feed.line(line)
    assert [it.text for it in added] == [
        "ECU changed its ruling party: Partido Liberal Radical (Liberalism) now governs"]
    assert "ECU changed its ruling party: Partido Liberal Radical (Liberalism) now governs" in feed.text()
    mine = world_news.parse(_stamp("LLMB|v5|diplo|k=government|tag=GER|party=NSDAP|ideology=Nazism"), "GER")
    assert mine[0].text == "you changed your ruling party: NSDAP (Nazism) now governs"
    # A party the game did not expand reads as no party.
    bare = world_news.parse(_stamp("LLMB|v5|diplo|k=government|tag=ECU|party=[THIS.GetRulingParty]"), "GER")
    assert bare[0].text == "ECU changed its ruling party (a new government)"
    assert world_news.note_text(line, "GER") is None


def test_446_the_named_item_replaces_evt_38s_for_the_same_change_whatever_the_order():
    evt = _stamp("LLMB|v5|evt|tag=DEN|kind=38|detail=ruling_party", "1940.02.21")
    named = _stamp("LLMB|v5|diplo|k=government|tag=DEN|party=Venstre|ideology=Liberalism|on=1",
                   "1940.02.21")
    want = "DEN changed its ruling party: Venstre (Liberalism) now governs"
    for order in ((evt, named), (named, evt)):
        feed = world_news.WorldNews("GER")
        for line in order:
            feed.line(line)
        texts = [it.text for it in feed.current()]
        assert texts == [want], (order, texts)
    # The same change logged again the next evening is still one item.
    feed.line(named.replace("1940.02.21", "1940.02.22"))
    assert [it.text for it in feed.current()] == [want]


# --- clause 3: the on_become_faction_member probe --------------------------------------------

def test_446_the_probe_logs_its_scopes_and_runs_the_faction_check():
    w = _world()
    w.countries["BUL"].leader = "GER"          # a join by add_to_faction (no on_join_faction)
    w.fire("on_become_faction_member", "BUL", "GER")
    assert w.lines() == ["LLMB|v5|probe|k=on_become_faction_member|root=BUL|from=GER",
                         "LLMB|v5|diplo|k=faction_join|tag=BUL|other=GER|on=1"]
    w.tick(3)
    assert w.lines() == []                     # the daily poll does not print the join again
    # Fired before the membership moved: the probe line only, and the poll prints the join.
    w.countries["FIN"].leader = None
    w.fire("on_become_faction_member", "FIN", "GER")
    assert w.lines() == ["LLMB|v5|probe|k=on_become_faction_member|root=FIN|from=GER"]
    w.countries["FIN"].leader = "GER"
    w.tick()
    assert [x for x in w.lines() if "|diplo|" in x] == ["LLMB|v5|diplo|k=faction_join|tag=FIN|other=GER|on=1"]
    assert w.unknown == []
    # Nothing reads the probe line as news.
    assert world_news.parse(_stamp("LLMB|v5|probe|k=on_become_faction_member|root=BUL|from=GER"), "GER") == []


def test_446_the_probe_is_accepted_as_an_engine_string_and_nothing_else_is_undocumented():
    checker = mod_docs.check(MOD)
    assert checker.missing == [], checker.missing[:5]
    for key in ("on_war_relation_added", "on_ruling_party_change", "any_enemy_country"):
        assert key in checker.used, key
    assert "on_become_faction_member" in mod_docs.PROBED_ON_ACTIONS
    assert "on_become_faction_member" not in mod_docs.load_snapshot()
    report = bridge_check.check_tokens(GAME)
    assert report.on_actions_probed == ["on_become_faction_member"]
    assert report.ok and "on_become_faction_member" not in report.on_actions_missing
    assert "probed" in report.render()


def test_446_an_unknown_hook_that_is_not_probed_is_still_missing(tmp_path):
    mod = tmp_path / "mod"
    (mod / "common" / "on_actions").mkdir(parents=True)
    (mod / "common" / "on_actions" / "x.txt").write_text(
        "on_actions = {\n\ton_become_faction_leader = { effect = { log = \"x\" } }\n}\n")
    assert [k for _, k, _ in mod_docs.check(mod).missing] == ["on_become_faction_leader"]
    assert bridge_check.check_tokens(GAME, mod).on_actions_missing == ["on_become_faction_leader"]


def test_446_the_same_change_logged_on_two_evenings_is_one_named_item_in_either_order():
    """Review of #446: evt 38 and the world line, logged again the next evening (DEN, a
    neighbour of GER's, in rehearsal 6), stay one item."""
    want = "DEN changed its ruling party: Venstre (Liberalism) now governs"
    for first_evt in (True, False):
        feed = world_news.WorldNews("GER")
        for day in ("1940.02.21", "1940.02.22"):
            evt = _stamp("LLMB|v5|evt|tag=DEN|kind=38|detail=ruling_party", day)
            named = _stamp("LLMB|v5|diplo|k=government|tag=DEN|party=Venstre|ideology=Liberalism|on=1", day)
            for line in ((evt, named) if first_evt else (named, evt)):
                feed.line(line)
        assert [it.text for it in feed.current()] == [want], first_evt
    # A different party within days is a second change, not an echo.
    feed.line(_stamp("LLMB|v5|diplo|k=government|tag=DEN|party=DNSAP|ideology=Nazism|on=1", "1940.02.23"))
    assert len(feed.current()) == 2


def test_446_evt_38s_speak_note_does_not_come_back_beside_the_named_item():
    """Review of #446: the tick's note of evt 38 reaches the feed after the perception thread
    swapped the bare item for the named one; it is the same change."""
    for tag, me in (("DEN", "GER"), ("GER", "GER")):
        evt = _stamp(f"LLMB|v5|evt|tag={tag}|kind=38|detail=ruling_party", "1940.02.21")
        named = _stamp(f"LLMB|v5|diplo|k=government|tag={tag}|party=Venstre|ideology=Liberalism|on=1",
                       "1940.02.21")
        feed = world_news.WorldNews(me)
        feed.line(evt)
        feed.line(named)
        note = world_news.note_text(evt, me)
        assert note is not None
        assert feed.note("1940.02.21", note) is None
        assert len(feed.current()) == 1, [it.text for it in feed.current()]
