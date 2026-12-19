"""Peace conferences: the save's wars and holdings, the game's AI bid rules, and peace aims."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, hooks, peace
from hoi4_harness.event_steer import _Doc
from hoi4_harness.identifiers import Playset, StateInfo
from hoi4_harness.spirits import _children

# A text save cut to what the view reads. GER's block has a line that starts a column early, as
# the real 1.20 autosave of 1939 does: a reader stopping at the first `}` there loses the rest.
SAVE = """HOI4txt
date="1940.5.1.12"
peace_conference={
}
countries={
\tGER={
\t\tunit_leader={
}
\t\tcores={ 64 65 }
\t\tclaims={ 10 }
\t\tdiplomacy={
\t\t\tactive_relations={
\t\t\t\tPOL={
\t\t\t\t\twar_relation={
\t\t\t\t\t\tfirst="GER"
\t\t\t\t\t\tsecond="POL"
\t\t\t\t\t\tstart_date="1939.9.1.12"
\t\t\t\t\t\tfirst_casualties=1000
\t\t\t\t\t\tsecond_casualties=9000
\t\t\t\t\t\twar_score_first_vs_second={
\t\t\t\t\t\t\tfirst="GER"
\t\t\t\t\t\t\tsecond="POL"
\t\t\t\t\t\t\tequipment_damage=100.5
\t\t\t\t\t\t\tprovince_capture=200
\t\t\t\t\t\t\tcasualties=3
\t\t\t\t\t\t\tcaptured_provinces={
1 2 3 \t\t\t\t\t\t\t}
\t\t\t\t\t\t}
\t\t\t\t\t\twar_score_second_vs_first={
\t\t\t\t\t\t\tfirst="POL"
\t\t\t\t\t\t\tsecond="GER"
\t\t\t\t\t\t\tequipment_damage=10
\t\t\t\t\t\t\tprovince_capture=0
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t\twargoals={
\t\t\ttake_state_focus={
\t\t\t\tid={ id=1 type=4713 }
\t\t\t\twargoaldata_actor="GER"
\t\t\t\twargoaldata_recipient="POL"
\t\t\t\tstates={ 10 }
\t\t\t\ttype=take_state_focus
\t\t\t}
\t\t}
\t}
\tPOL={
\t\tcores={ 10 11 }
\t}
\tSOV={
\t\tcores={ 12 }
\t\tdiplomacy={
\t\t\tactive_relations={
\t\t\t\tPOL={
\t\t\t\t\twar_relation={
\t\t\t\t\t\tfirst="SOV"
\t\t\t\t\t\tsecond="POL"
\t\t\t\t\t\tstart_date="1939.9.17.1"
\t\t\t\t\t\twar_score_first_vs_second={
\t\t\t\t\t\t\tfirst="SOV"
\t\t\t\t\t\t\tsecond="POL"
\t\t\t\t\t\t\tprovince_capture=100
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
states={
\t10={
\t\towner="POL"
\t\tcontroller="GER"
\t}
\t11={
\t\towner="POL"
\t}
\t12={
\t\towner="POL"
\t\tcontroller="SOV"
\t}
\t64={
\t\towner="GER"
\t\tcontroller="POL"
\t}
}
provinces={
}
"""

DESIRES = """peace_ai_desires = {
    GER_wants_danzig = {
        peace_action_type = { take_states }
        enable = {
            tag = GER
            FROM = { tag = ROOT }
            FROM.FROM.FROM = { state = 10 }
        }
        ai_desire = 200
    }
    take_our_cores = {
        peace_action_type = take_states
        enable = { ROOT.FROM.FROM.FROM = { is_core_of = ROOT.FROM } }
        ai_desire = 100
    }
}
"""

COSTS = """peace_action_modifiers = {
    generic_is_core = {
        category = is_core
        peace_action_type = take_states
        enable = { FROM.FROM.FROM = { is_core_of = ROOT.FROM } }
        cost_multiplier = 0.25
    }
}
"""

DEFINES = """NDefines = {
NDiplomacy = {
\tPEACE_SCORE_SCALE_FACTOR = 1.35,                -- Losers' total value times this factor
\tPEACE_SCORE_DISTRIBUTION = { 0.2, 0.2, 0.2, 0.2, 0.2 }, -- How much per turn
\tPEACE_PLAY_SOUND_ON_NEW_TURN = true,
},
}
"""


@pytest.fixture
def game(tmp_path):
    root = tmp_path / "game"
    for rel, text in {"common/peace_conference/ai_peace/GER.txt": DESIRES,
                      "common/peace_conference/cost_modifiers/00_generic_peace.txt": COSTS,
                      "common/defines/00_defines.lua": DEFINES}.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    states = {s: StateInfo(s, f"STATE_{s}", name, None)
              for s, name in [("10", "Danzig"), ("11", "Warsaw"), ("12", "Lwow"), ("64", "Brandenburg")]}
    index = SimpleNamespace(playset=Playset.from_paths(root), tags={"GER", "POL", "SOV", "LIT"},
                            states=states)
    index.resolve_state = lambda v: next((s for s in states.values() if s.name.lower() == v.lower()), None)
    save = tmp_path / "save.hoi4"
    save.write_text(SAVE, encoding="utf-8")
    return index, save


def ctx(index, save, tag="GER"):
    return hooks.ViewContext(index, tag, "SOV", save)


def test_the_save_facts_are_read_past_an_early_column():
    facts = peace.read_save(SAVE)
    assert facts.date == "1940.5.1.12" and facts.conference == ""
    assert {(w.first, w.second) for w in facts.wars} == {("GER", "POL"), ("SOV", "POL")}
    war = next(w for w in facts.wars if w.first == "GER")
    assert war.total("GER") == 303.5 and war.total("POL") == 10.0
    assert war.captured == {"GER": 3, "POL": 0} and war.casualties == (1000, 9000)
    assert facts.states["10"] == ("POL", "GER") and facts.states["11"] == ("POL", "")
    assert facts.cores["GER"] == {"64", "65"} and facts.claims["GER"] == {"10"}
    assert facts.cores["SOV"] == {"12"}       # after GER's early `}`
    assert [(g.actor, g.recipient, g.kind, g.states) for g in facts.wargoals] == [
        ("GER", "POL", "take_state_focus", ("10",))]
    assert facts.side("GER") == {"GER", "SOV"} and facts.enemies("GER") == {"POL"}


def test_a_conference_under_way_is_shown():
    text = SAVE.replace("peace_conference={\n}", "peace_conference={\n\tturn=2\n\twinner={ GER }\n}")
    assert "turn=2" in peace.read_save(text).conference


def test_the_overview_shows_wars_holdings_goals_and_rules(game):
    index, save = game
    out = peace.peace_view(ctx(index, save), None)
    assert out["conference"] == "none under way in the last save"
    war = out["wars"][0]
    assert war["against"] == "POL" and war["your_score"] == 303.5 and war["provinces_you_took"] == 3
    assert out["your_side"]["war_score_vs_your_enemies"] == {"GER": 303.5, "SOV": 100.0}
    assert out["your_side"]["your_share"] == round(303.5 / 403.5, 3)
    assert out["states_your_side_holds"] == ["Danzig (10) of POL held by GER (your claim)",
                                             "Lwow (12) of POL held by SOV"]
    assert out["your_states_held_by_others"] == ["Brandenburg (64) held by POL"]
    assert out["wargoals"] == ["GER -> POL: take_state_focus (states 10)"]
    assert out["rules_naming_you"][0].startswith("desire GER_wants_danzig [take_states] ai_desire 200")
    assert out["generic_desires"].startswith("1 desires that name no country")
    assert out["defines"]["PEACE_SCORE_SCALE_FACTOR"].startswith("1.35 (Losers'")
    assert out["defines"]["PEACE_SCORE_DISTRIBUTION"].startswith("{ 0.2, 0.2, 0.2, 0.2, 0.2 }")
    assert "PEACE_PLAY_SOUND_ON_NEW_TURN" not in out["defines"]


def test_drill_downs(game):
    index, save = game
    c = ctx(index, save)
    sov = peace.peace_view(c, "SOV")
    assert sov["country"] == "SOV" and "rules_naming_you" not in sov
    assert sov["wars"][0]["against"] == "POL"
    assert peace.peace_view(ctx(index, save, "SOV"), "GER")["wargoals"] == []   # not the viewer's
    assert peace.peace_view(c, "rules")["rules"] == ["GER_wants_danzig [take_states] 200",
                                                    "take_our_cores [take_states] 100"]
    assert peace.peace_view(c, "costs")["costs"] == ["generic_is_core [take_states] 0.25"]
    one = peace.peace_view(c, "generic_is_core")["rules"][0]
    assert one["cost_multiplier"] == "0.25" and one["category"] == "is_core"
    state = peace.peace_view(c, "10")
    assert state["owner"] == "POL" and state["held_by"] == "GER"
    assert state["core_of"] == ["POL"] and state["claimed_by"] == ["GER"]
    assert state["rules_naming_it"] == ["desire GER_wants_danzig [take_states] 200"]


def test_an_unknown_id_is_an_error_not_your_own_overview(game):
    index, save = game
    for ident in ("Danzig", "ZZZ", "not_a_rule"):
        out = peace.peace_view(ctx(index, save), ident)
        assert "error" in out and "country" not in out, ident
    assert peace.peace_view(ctx(index, save), "GER")["country"] == "GER"


def test_the_overview_stays_compact_in_a_big_war(game):
    import json

    index, save = game
    facts = peace.read_save(SAVE)
    for i in range(1000, 1400):
        facts.states[str(i)] = ("POL", "GER") if i % 2 else ("GER", "POL")
        index.states[str(i)] = StateInfo(str(i), f"STATE_{i}", f"Some long state name {i}", None)
    facts.wars += [peace.War("GER", t, "1941.6.22.1", (1, 2), {"GER": {"a": 1.0, "b": 2.0}, t: {"a": 2.0}},
                             {"GER": 3, t: 4}) for t in ("ENG", "FRA", "USA", "CAN", "AST", "NZL", "SAF")]
    facts.conference = "x " * 5000
    out = peace.overview(index, facts, "GER", True, "GER")
    assert len(json.dumps(out)) < 15000
    assert out["states_your_side_holds"][-1].startswith("... 142 more")
    assert out["your_states_held_by_others"][-1].startswith("... 141 more")


def test_no_save_is_an_error(game):
    index, _save = game
    assert "error" in peace.peace_view(hooks.ViewContext(index, "GER", "SOV", None), None)


def test_the_order_sets_one_flag_per_set_of_aims(game):
    index, _save = game
    lines = peace.peace_aims({"take_states": [10, "Warsaw"]}, "GER", index)
    again = peace.peace_aims({"take_states": ["10", "11"]}, "GER", index)
    other = peace.peace_aims({"take_states": [10]}, "GER", index)
    assert lines == again and lines != other
    n = peace.number(peace.aims({"take_states": [10, 11]}, "GER", index))
    assert lines == [f"set_country_flag = {peace.FLAG}_{n}"]


@pytest.mark.parametrize("args, why", [
    ({"reparations": True}, "cannot be steered"),
    ({"take_navy": ["POL"]}, "cannot be steered"),
    ({"annex": ["POL"]}, "cannot be steered"),
    ({"grab": [1]}, "unknown aim"),
    ({"take_states": [999]}, "no state 999"),
    ({"take_states": ["Atlantis"]}, "not a state id"),
    ({"puppet": ["GER"]}, "your own country"),
    ({"puppet": ["XXX"]}, "no country XXX"),
    ({"liberate": "POL"}, "list of country tags"),
    ({"give_states": [10]}, "give_states is"),
    ({"take_states": [10], "leave_states": [10]}, "both wanted and left alone"),
    ({}, "no aim given"),
    ({"only": True}, "no aim given"),
])
def test_the_order_refuses_what_it_cannot_do(game, args, why):
    index, _save = game
    with pytest.raises(hooks.OrderError, match=why):
        peace.peace_aims(args, "GER", index)


def test_the_desires_are_gated_on_the_country_and_the_aims(game):
    index, _save = game
    aim = peace.aims({"take_states": [10], "give_states": {"lit": [11]}, "puppet": ["POL"],
                      "force_government": ["SOV"], "leave_states": [12], "only": True}, "GER", index)
    n = peace.number(aim)
    text = peace.mod_file("GER", [aim, aim])
    doc = _Doc(text)                                  # balanced braces, strictly
    top, end = doc.blocks(0, len(text), "peace_ai_desires")[0]
    entries = [name for name, _a, _b in _children(doc, top, end)]
    assert len(entries) == len(set(entries)) == 9      # the same aims twice are written once
    gate = f"tag = GER has_country_flag = {peace.FLAG}_{n}"
    assert text.count(gate) == 9
    assert (f"FROM = {{ tag = GER }} FROM.FROM.FROM = {{ state = 10 }} }}\n\t\tai_desire = {peace.WANT}"
            in text)
    assert "FROM = { tag = LIT } FROM.FROM.FROM = { state = 11 }" in text
    assert "peace_action_type = puppet\n\t\tenable = { " + gate + " FROM = { tag = POL } }" in text
    # force_government: FROM is the country forced (vanilla's democracy_force_government_on_austria)
    assert "peace_action_type = force_government\n\t\tenable = { " + gate + " FROM = { tag = SOV } }" in text
    assert "FROM.FROM = { tag = SOV }" not in text
    assert "NOT = { FROM = { tag = SOV } }" in text
    assert "peace_action_type = { take_states puppet liberate force_government }" in text
    assert f"FROM.FROM.FROM = {{ state = 12 }} }}\n\t\tai_desire = {peace.AVOID}" in text
    assert ("NOT = { OR = { AND = { FROM = { tag = GER } FROM.FROM.FROM = { state = 10 } } "
            "AND = { FROM = { tag = LIT } FROM.FROM.FROM = { state = 11 } } } }") in text
    assert f"llmb_GER_{n}_only_liberate" in text and "always = yes" in text
    for key in ("peace_action_type =", "enable =", "ai_desire ="):
        assert text.count(key) == 9


@pytest.fixture
def plugged(monkeypatch):
    monkeypatch.setattr(hooks, "_loaded", True)
    monkeypatch.setattr(hooks, "ORDERS", {peace.ORDER: hooks.PlanOrder(peace.ORDER, "", {},
                                                                       peace.peace_aims)})
    monkeypatch.setattr(hooks, "MOD_FILES", [peace.peace_files])
    return hooks


def test_a_plan_compiles_installs_and_drops_its_peace_file(plugged, tmp_path):
    index = SimpleNamespace(tags={"GER", "POL", "SOV"}, states={})
    channel = SimpleNamespace(index=index, config=SimpleNamespace(effect_command="eval_effect"))
    plan = {"rules": [
        {"id": "aims", "do": [{"name": "peace_aims", "arguments": {"take_states": [10]}}]},
        {"id": "bad", "do": [{"name": "peace_aims", "arguments": {"reparations": True}}]}]}
    compiled = baked.compile_plan(plan, "GER", channel)
    rel = "common/peace_conference/ai_peace/llmb_GER_peace.txt"
    assert rel in compiled.files and "state = 10" in compiled.files[rel]
    assert any("reparations" in r for r in compiled.refused)
    n = peace.number(peace.aims({"take_states": [10]}, "GER", index))
    assert f"set_country_flag = {peace.FLAG}_{n}" in compiled.files[baked.effects_file("GER")]
    assert f"clr_country_flag = {peace.FLAG}_{n}" in \
        compiled.files["common/scripted_effects/llmb_GER_peace_clear.txt"]
    mod = tmp_path / "mod"
    baked.install(compiled, mod)
    assert (mod / rel).exists()
    baked.install(baked.compile_plan({"rules": [{"id": "x", "do": [
        {"name": "peace_aims", "arguments": {"puppet": ["POL"]}}]}]}, "GER", channel), mod)
    assert "tag = POL" in (mod / rel).read_text(encoding="utf-8")
    baked.install(baked.compile_plan({"rules": []}, "GER", channel), mod)
    assert not (mod / rel).exists()


def test_a_malformed_order_does_not_cost_the_other_aims(plugged):
    index = SimpleNamespace(tags={"GER", "POL"}, states={})
    plan = {"rules": [{"id": "bad", "do": [{"name": "peace_aims", "arguments": ["POL"]}]},
                      {"id": "ok", "do": [{"name": "peace_aims", "arguments": {"puppet": ["POL"]}}]}]}
    refused: list = []
    files = peace.peace_files(index, "GER", plan, refused)
    assert "tag = POL" in files["common/peace_conference/ai_peace/llmb_GER_peace.txt"]


def test_a_plan_without_aims_writes_no_peace_file():
    assert peace.peace_files(None, "GER", {"rules": [{"id": "a", "do": []}]}, []) == {}


def test_news_of_a_conference_and_not_as_a_war():
    start = "[12:00][1940.05.01.12] LLMB|v5|evt|tag=GER|other=POL|kind=34|detail=started"
    end = "[12:00][1940.05.01.12] LLMB|v5|evt|tag=SOV|other=GER|kind=35|detail=ended"
    assert peace.peace_news(start, "GER") == "peace conference began: GER (a winner) and POL (a loser)"
    assert peace.peace_news(end, "GER") == "peace conference ended: SOV (a winner) and GER (a loser)"
    assert peace.peace_news(start, "ITA") is None
    # Not read as a war: kinds 34/35 are not war kinds, so the line reaches the plugins.
    assert all(baked._WAR.search(x)["k"] not in baked._WAR_KINDS for x in (start, end))
    assert baked._WAR.search("LLMB|v5|evt|tag=GER|other=POL|kind=13|detail=x")


def test_the_header_line_only_at_war():
    at_war = SimpleNamespace(relations={("war_relation", "GER", "POL"): "1939.9.1"})
    assert peace.peace_line(hooks.ViewContext(None, "GER", "SOV", None, at_war))
    assert peace.peace_line(hooks.ViewContext(None, "ITA", "SOV", None, at_war)) == []


def test_the_plugin_is_listed():
    assert "peace" in hooks.PLUGINS
    assert Path(peace.__file__).name == "peace.py"
