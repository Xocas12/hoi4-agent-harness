"""#390: the mod reports the world's diplomacy as a player hears of it: faction joins, leaves and
new factions (also those made with add_to_faction), guarantees, pacts, access, lend-lease, peace
conferences anywhere, and pockets of the harness country's divisions.

The script runs in a small world (world_vm.py) built from the mod's own text, so these tests check
the lines the mod prints, not words in its source."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hoi4_harness import initiative, mod_docs, world_news
from hoi4_harness import perception as P
from world_vm import FILES, MOD, ON_ACTIONS, World

INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")


def _strip(text: str) -> str:
    return "\n".join(line.split("#", 1)[0] for line in text.splitlines())


def _texts() -> dict[str, str]:
    return {rel: (MOD / rel).read_text(encoding="utf-8-sig") for rel in (*FILES, ON_ACTIONS)}


def _europe() -> World:
    """GER the harness country, with the 1939 cast: two faction leaders, their members, a few
    neutrals, a pair of far-off minors."""
    w = World()
    w.add("GER", harness=True, major=True, leader="GER")
    w.add("ITA", major=True, leader="GER")
    w.add("ENG", major=True, leader="ENG")
    w.add("FRA", major=True, leader="ENG")
    w.add("SOV", major=True)
    w.add("USA", major=True)
    for tag in ("POL", "HUN", "ROM", "FIN", "SWE", "PRU", "ECU"):
        w.add(tag)
    for a, b in (("GER", "POL"), ("GER", "FRA"), ("GER", "HUN"), ("POL", "SOV"), ("POL", "ROM"),
                 ("HUN", "ROM"), ("FIN", "SOV"), ("FIN", "SWE"), ("PRU", "ECU")):
        w.border(a, b)
    w.countries["ENG"].guarantees.add("POL")
    w.tick(7)                                 # first looks, daily and weekly: silent
    assert w.lines() == [] and w.unknown == []
    return w


def _diplo(lines):
    return [line for line in lines if "|diplo|" in line]


# --- format and documentation -------------------------------------------------------------------

def _stamped(lines, day="1942.02.14"):
    """The engine's prefix, as rehearsal 5's game.log has it: '[15:09:19][1942.02.14.01]: '."""
    return [f"[15:09:19][{day}.01]: {line}" for line in lines]


def _read(lines, me="GER") -> list[str]:
    """What the harness on main makes of the lines (world_news.parse, the contract of
    docs/llmb-diplo.md): one text per line, or None where it drops one."""
    out = []
    for line in _stamped(lines):
        items = world_news.parse(line, me)
        out.append(items[0].text if len(items) == 1 else None)
    return out


def test_390_every_line_the_mod_prints_is_read_by_the_harness():
    """Clause 5, through A's parser (#392): every diplo template the mod has, filled in, makes
    exactly one World news item, of a kind docs/llmb-diplo.md lists."""
    templates = [m for text in _texts().values()
                 for m in re.findall(r'log = "(LLMB\|v5\|diplo\|[^"]*)"', _strip(text))]
    assert len(templates) >= 20
    kinds = set()
    tags = {"THIS": "HUN", "PREV": "ROM", "FROM": "FIN"}
    for template in templates:
        line = re.sub(r"\[(\w+)\.GetTag\]", lambda m: tags.get(m[1], "ITA"), template)
        assert _read([line]) != [None], template
        kinds.add(re.search(r"k=(\w+)", line)[1])
    assert kinds <= set(world_news.DIPLO) | world_news.WORLD_DIPLO
    assert kinds == (set(world_news.DIPLO) | world_news.WORLD_DIPLO) - {"supply_low", "at_peace"}
    # Not one template leaves other= blank where the contract needs it, or names the actor twice.
    for template in templates:
        tag = re.search(r"tag=([^|]*)", template)[1]
        other = re.search(r"other=([^|]*)", template)
        assert other is None or other[1] != tag, template


def test_390_the_new_script_uses_only_documented_keywords_and_hooks():
    checker = mod_docs.check(MOD)
    assert checker.missing == [], checker.missing[:10]
    for key in ("is_guaranteed_by", "gives_military_access_to", "has_non_aggression_pact_with",
                "is_lend_leasing", "is_in_faction_with", "every_other_country", "all_neighbor_state",
                "any_state_division", "on_offer_join_faction", "on_create_faction", "on_faction_formed"):
        assert key in checker.used, key


def test_390_a_var_scope_counts_as_a_scope_and_its_body_is_still_checked():
    ok = "x = { var:who = { log = \"a\" } }"
    bad = "x = { var:who = { kidnap_operative = yes } }"
    assert mod_docs.check(MOD, extra=[("common/scripted_effects/zz.txt", ok)]).missing == []
    assert [k for _, k, _ in mod_docs.check(MOD, extra=[("common/scripted_effects/zz.txt", bad)]).missing] \
        == ["kidnap_operative"]


@pytest.mark.skipif(not INSTALL.exists(), reason="HOI4 1.20 install not on this machine")
def test_390_vanilla_defines_every_hook_and_says_on_join_faction_skips_add_to_faction():
    vanilla = (INSTALL / "common" / "on_actions" / "00_on_actions.txt").read_text(encoding="utf-8-sig")
    assert "THIS DOES NOT FIRE ON ADD_TO_FACTION EFFECT! USE ON_OFFER_JOIN_FACTION!" in vanilla
    hooks = set(re.findall(r"^\t(on_\w+) = \{", _texts()[ON_ACTIONS], re.M))
    defined = set()
    for path in (INSTALL / "common" / "on_actions").glob("*.txt"):
        defined |= set(re.findall(r"^\t(on_\w+)\s*=\s*\{", path.read_text(encoding="utf-8-sig",
                                                                         errors="replace"), re.M))
    # A probed engine string (mod_docs.PROBED_ON_ACTIONS, parity D9) is defined by no vanilla file.
    assert hooks - set(mod_docs.PROBED_ON_ACTIONS) <= defined, hooks - defined
    # No trigger reads a unit's or a country's supply, which is why supply_low is never printed.
    # The two with "supply" in the name count supply hubs and truck/train stock against need.
    triggers = (INSTALL / "documentation" / "triggers_documentation.md").read_text(encoding="utf-8")
    assert set(re.findall(r"^## (\w*suppl\w*)$", triggers, re.M)) == {
        "num_of_supply_nodes", "get_supply_vehicles_temp"}


# --- faction membership ------------------------------------------------------------------------

def test_390_a_join_by_add_to_faction_prints_within_a_day_and_once():
    """Clause 1. Rehearsal 5: ~14 Axis joins, one on_join_faction line. add_to_faction fires no
    on_join_faction, so here nothing fires at all: only the daily poll can see it."""
    w = _europe()
    w.countries["HUN"].leader = "GER"           # events/Generic.txt generic.2: add_to_faction = FROM
    w.tick()
    assert _diplo(w.lines()) == ["LLMB|v5|diplo|k=faction_join|tag=HUN|other=GER|on=1"]
    w.tick(30)
    assert w.lines() == []


def test_390_a_hook_prints_the_join_on_the_same_tick_and_the_poll_does_not_repeat_it():
    w = _europe()
    w.countries["ROM"].leader = "GER"
    w.fire("on_offer_join_faction", "GER", "ROM")         # ROOT the leader, FROM the invitee
    # The offer's own evt line (kind 60, #844) follows the join: test_844_requests_wake.
    assert _diplo(w.lines()) == ["LLMB|v5|diplo|k=faction_join|tag=ROM|other=GER|on=1"]
    w.tick(3)
    assert w.lines() == []


def test_390_an_offer_not_yet_answered_prints_nothing_until_the_join():
    w = _europe()
    w.fire("on_offer_join_faction", "GER", "SWE")
    assert _diplo(w.lines()) == []
    w.countries["SWE"].leader = "GER"
    w.tick()
    assert w.lines() == ["LLMB|v5|diplo|k=faction_join|tag=SWE|other=GER|on=1"]


def test_390_leave_switch_create_and_dissolve():
    w = _europe()
    w.countries["ITA"].leader = None
    w.tick()
    assert w.lines() == ["LLMB|v5|diplo|k=faction_leave|tag=ITA|other=GER|on=0"]
    w.countries["FIN"].leader = "GER"
    w.tick()
    w.lines()
    w.countries["FIN"].leader = "ENG"             # from one faction to another between two polls
    w.tick()
    assert w.lines() == ["LLMB|v5|diplo|k=faction_leave|tag=FIN|other=GER|on=0",
                         "LLMB|v5|diplo|k=faction_join|tag=FIN|other=ENG|on=1"]
    w.countries["HUN"].leader = "GER"
    w.tick()
    w.lines()
    w.countries["HUN"].leader = "HUN"             # a member founds its own
    w.tick()
    assert w.lines() == ["LLMB|v5|diplo|k=faction_leave|tag=HUN|other=GER|on=0",
                         "LLMB|v5|diplo|k=faction_create|tag=HUN|on=1"]
    w.countries["HUN"].leader = None              # and it falls apart
    w.tick()
    assert w.lines() == ["LLMB|v5|diplo|k=faction_create|tag=HUN|on=0"]
    w.tick(10)
    assert w.lines() == [] and w.unknown == []


def test_390_a_change_of_leader_inside_one_faction_is_not_news():
    w = _europe()
    for tag in ("ENG", "FRA"):
        w.countries[tag].leader = "FRA"           # ENG hands the lead to FRA
    w.tick(3)
    assert w.lines() == []
    w.countries["ENG"].leader = "ENG"             # and gets it back
    w.countries["FRA"].leader = "ENG"
    w.tick(3)
    assert w.lines() == []
    for tag in ("ENG", "FRA"):                    # then the faction is dismantled
        w.countries[tag].leader = None
    w.tick()
    assert w.lines() == ["LLMB|v5|diplo|k=faction_create|tag=ENG|on=0",
                         "LLMB|v5|diplo|k=faction_leave|tag=FRA|other=ENG|on=0"]


def test_390_a_reload_repeats_nothing_because_the_state_lives_in_the_save():
    w = _europe()
    w.countries["HUN"].leader = "GER"
    w.countries["SOV"].guarantees.add("FIN")
    w.tick(7)
    assert len(_diplo(w.lines())) == 2
    # a reload restores the same flags and variables: the next polls find nothing new
    w.tick(14)
    assert w.lines() == []


# --- guarantees, pacts, access, lend-lease ----------------------------------------------------

def test_390_the_game_start_is_recorded_silently():
    w = _europe()
    assert "llmb_wd_gu@ENG" in w.countries["POL"].flags       # known, never printed
    assert "llmb_wd_base" in w.countries["GER"].flags and "llmb_wd_base" in w.countries["ENG"].flags


def test_390_a_harness_country_hears_its_own_pairs_the_next_day():
    w = _europe()
    w.countries["GER"].access_to.add("FIN")                   # GER may cross Finland
    w.countries["GER"].guarantees.add("HUN")
    w.nap("GER", "SOV")
    w.tick()
    assert sorted(_diplo(w.lines())) == sorted([
        "LLMB|v5|diplo|k=access|tag=GER|other=FIN|on=1",
        "LLMB|v5|diplo|k=guarantee|tag=GER|other=HUN|on=1",
        "LLMB|v5|diplo|k=nap|tag=GER|other=SOV|on=1"])
    w.tick(14)                                                # SOV's weekly pass sees the pact too
    assert w.lines() == []
    w.nap("GER", "SOV", on=False)
    w.tick()
    assert w.lines() == ["LLMB|v5|diplo|k=nap|tag=GER|other=SOV|on=0"]


def test_390_the_world_beyond_the_harness_comes_in_weekly_once_per_change():
    w = _europe()
    w.countries["ENG"].guarantees.add("ROM")
    w.countries["USA"].lendlease_to.add("ENG")
    w.nap("SOV", "FIN")
    w.countries["PRU"].guarantees.add("ECU")                  # two far-off minors: not watched
    w.tick(7)
    assert sorted(_diplo(w.lines())) == sorted([
        "LLMB|v5|diplo|k=guarantee|tag=ENG|other=ROM|on=1",
        "LLMB|v5|diplo|k=lendlease|tag=USA|other=ENG|on=1",
        "LLMB|v5|diplo|k=nap|tag=SOV|other=FIN|on=1"])
    w.countries["ENG"].guarantees.discard("POL")              # ended, seen by ENG's pass
    w.countries["USA"].lendlease_to.discard("ENG")
    w.tick(7)
    assert sorted(w.lines()) == sorted([
        "LLMB|v5|diplo|k=guarantee|tag=ENG|other=POL|on=0",
        "LLMB|v5|diplo|k=lendlease|tag=USA|other=ENG|on=0"])
    assert w.unknown == []


def test_390_a_minor_acting_on_a_watched_country_is_seen_from_the_watched_side():
    w = _europe()
    w.countries["ROM"].access_to.add("HUN")       # ROM (unwatched) crossing HUN (GER's neighbour)
    w.countries["SWE"].lendlease_to.add("FIN")    # both unwatched (no harness neighbour, minors)
    w.tick(7)
    assert _diplo(w.lines()) == ["LLMB|v5|diplo|k=access|tag=ROM|other=HUN|on=1"]


# --- peace conferences ------------------------------------------------------------------------

def test_390_a_world_conference_prints_once_per_loser_and_the_harness_pairs_are_left_to_evt():
    """Clause 2. Rehearsal 5's one conference was China's (1942.02.14), with no harness country
    in it; the old hook's limit dropped it. A pair with a harness country in it is evt kind 34/35
    (llm_bridge_on_actions.txt, #394): printed here too it would be the same news twice."""
    w = _europe()
    for tag in ("JAP", "MAN", "CHI", "GXC"):
        w.add(tag)
    for winner in ("JAP", "MAN"):
        for loser in ("CHI", "GXC"):
            w.fire("on_peaceconference_started", winner, loser)
    assert w.lines() == ["LLMB|v5|diplo|k=peace|tag=JAP|other=CHI|on=1",
                         "LLMB|v5|diplo|k=peace|tag=JAP|other=GXC|on=1"]
    for winner in ("JAP", "MAN"):
        for loser in ("CHI", "GXC"):
            w.fire("on_peaceconference_ended", winner, loser)
    assert w.lines() == ["LLMB|v5|diplo|k=peace|tag=JAP|other=CHI|on=0",
                         "LLMB|v5|diplo|k=peace|tag=JAP|other=GXC|on=0"]
    w.fire("on_peaceconference_started", "GER", "POL")
    w.fire("on_peaceconference_started", "ENG", "GER")
    w.fire("on_peaceconference_started", "FRA", "GER")
    assert w.lines() == []
    on_actions = (MOD / "common/on_actions/llm_bridge_on_actions.txt").read_text(encoding="utf-8-sig")
    assert "kind=34" in on_actions and "kind=35" in on_actions
    # The harness reads the world line as the conference it is.
    assert _read(["LLMB|v5|diplo|k=peace|tag=JAP|other=CHI|on=1"]) == [
        "peace conference began: JAP (a winner) and CHI (a loser)"]


def test_390_the_root_cause_is_written_where_the_hook_is():
    text = _texts()[ON_ACTIONS]
    note = text[text.index("Why rehearsal 5 logged no peace conference"):]
    assert "A conference opens only when a war ends (a whole side" in note
    assert "1942.02.14" in note and "old limit dropped it" in note


# --- pockets ----------------------------------------------------------------------------------

def _front(w: World) -> None:
    w.war("GER", "SOV")
    from world_vm import S
    w.states = {1: S(1, "GER"), 2: S(2, "SOV"), 3: S(3, "GER"), 4: S(4, "SOV"), 5: S(5, "SOV")}
    for a, b in ((1, 2), (2, 3), (2, 4), (2, 5), (3, 4), (4, 5)):
        w.states[a].neighbours.add(b)
        w.states[b].neighbours.add(a)


def test_390_a_pocket_of_the_harness_countrys_divisions_prints_when_it_forms_and_ends():
    """Clause 4."""
    w = _europe()
    _front(w)
    w.states[3].divisions = ["GER", "GER", "SOV"]          # state 3, GER's: SOV all round
    w.states[2].divisions = ["GER"]                        # state 2 touches GER's state 1: open
    w.tick()
    assert _diplo(w.lines()) == ["LLMB|v5|diplo|k=encircled|tag=GER|other=|on=1"]
    w.tick(5)
    assert w.lines() == []
    w.states[4].controller = "GER"                         # relieved
    w.tick()
    assert w.lines() == ["LLMB|v5|diplo|k=encircled|tag=GER|other=|on=0"]


def test_390_an_island_or_peace_is_not_a_pocket():
    w = _europe()
    _front(w)
    from world_vm import S
    w.states[9] = S(9, "GER", one_state_island=True, divisions=["GER"])
    w.tick()
    assert w.lines() == []
    w.states[3].divisions = ["GER"]
    w.peace("GER", "SOV")
    w.tick()
    assert w.lines() == []


def test_390_a_landing_or_a_spearhead_is_not_a_pocket():
    """Review of #393: a beachhead on an enemy coast (Norway, a UK invasion) or a spearhead in a
    state the enemy still holds is ringed by the enemy from the first day; neither is a pocket."""
    w = _europe()
    _front(w)
    w.states[2].divisions = ["GER"]                        # SOV's state, GER inside: a spearhead
    w.states[4].divisions = ["GER"]
    from world_vm import S
    w.states[6] = S(6, "GER", coastal=True, divisions=["GER"])     # a taken coastal state
    w.states[7] = S(7, "SOV")
    w.states[6].neighbours.add(7)
    w.states[7].neighbours.add(6)
    w.tick(3)
    assert w.lines() == [] and w.unknown == []


# --- review of #393: a country born mid-game, and the faction lines as the harness reads them --


def test_390_a_country_born_mid_game_straight_into_a_faction_prints_its_join():
    """Rehearsal 5: CRO first appears at 1940.10.26.01 (ctl state=109 to=CRO, declare for=GER
    tag=CRO target=YUG) and by .03 was in the Axis's wars. Its first look is no game start."""
    w = _europe()
    w.add("CRO", leader="GER")                     # created already in GER's faction
    w.tick(2)
    assert w.lines() == ["LLMB|v5|diplo|k=faction_join|tag=CRO|other=GER|on=1"]
    w.tick(10)
    assert w.lines() == []
    w.add("SLO")                                   # created, then invited: the hook's FROM
    w.countries["SLO"].leader = "GER"
    w.fire("on_offer_join_faction", "GER", "SLO")
    assert _diplo(w.lines()) == ["LLMB|v5|diplo|k=faction_join|tag=SLO|other=GER|on=1"]
    w.tick(5)
    assert w.lines() == []
    w.add("MEN", leader="MEN")                     # one born leading a faction of its own
    w.tick()
    assert w.lines() == ["LLMB|v5|diplo|k=faction_create|tag=MEN|on=1"]
    assert w.unknown == []


def test_390_a_mod_started_on_a_running_game_is_silent_for_its_first_two_days():
    w = World()
    w.add("GER", harness=True, major=True, leader="GER")
    w.add("ITA", major=True, leader="GER")
    w.tick()
    w.add("HUN", leader="GER")                     # first seen on day 2: still the start
    w.tick()
    assert w.lines() == []
    w.add("SLO", leader="GER")                     # day 3: news
    w.tick()
    assert w.lines() == ["LLMB|v5|diplo|k=faction_join|tag=SLO|other=GER|on=1"]


def test_390_the_faction_lines_read_as_what_happened():
    """Review of #393: B printed a dissolution as faction_leave tag=other=leader, which A's
    parser renders 'you left your faction', and a create as 'JAP created a faction with JAP'."""
    w = _europe()
    w.countries["HUN"].leader = "GER"
    w.add("JAP")
    w.tick()
    w.countries["JAP"].leader = "JAP"
    w.tick()
    for tag in ("GER", "ITA", "HUN"):
        w.countries[tag].leader = None
    w.tick()
    assert _read(w.lines()) == [
        "HUN joined your faction",
        "JAP created a faction",
        "your faction was dissolved",
        "ITA left your faction",
        "HUN left your faction"]


def test_390_the_mods_lines_reach_every_prompt_through_the_perception_feed():
    """End to end: lines the VM prints, with the engine's prefix, go through Perception.feed (the
    harness on main, #392) into the World news section and the key events."""
    w = _europe()
    w.add("CRO", leader="GER")
    w.countries["ENG"].guarantees.add("ROM")
    w.nap("GER", "SOV")
    for tag in ("JAP", "CHI"):
        w.add(tag)
    w.tick(7)
    w.fire("on_peaceconference_started", "JAP", "CHI")
    lines = w.lines()
    assert sorted(lines) == sorted([
        "LLMB|v5|diplo|k=faction_join|tag=CRO|other=GER|on=1",
        "LLMB|v5|diplo|k=nap|tag=GER|other=SOV|on=1",
        "LLMB|v5|diplo|k=guarantee|tag=ENG|other=ROM|on=1",
        "LLMB|v5|diplo|k=peace|tag=JAP|other=CHI|on=1"])
    p = P.Perception(None, "GER")
    p.feed(_stamped(lines, "1940.10.27"))
    shown = p.world_text("1940-10-28")
    for text in ("CRO joined your faction", "you and SOV signed a non-aggression pact",
                 "ENG guaranteed ROM's independence",
                 "peace conference over CHI: winner JAP (under way)"):
        assert text in shown, (text, shown)
        assert initiative.important(text), text
