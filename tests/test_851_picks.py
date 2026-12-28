"""#851: what the country can take on the politics and officer-corps screens, live. The install writes
a per-country probe that runs every law's, advisor role's and officer-corps spirit's own allowed,
visible and available blocks and logs held / available / greyed; the ``picks`` view lists them with
cost, effects or traits and what a greyed one needs; the chat hears what has become possible to
take (the alert strip's pick_new_idea). The playset here is small and synthetic, in the 1.20 layout
(common/idea_tags/00_idea.txt, common/ideas/_economic.txt and army_spirits.txt, common/characters)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hoi4_harness import hooks, mod_docs, picks
from hoi4_harness.identifiers import IdentifierIndex, Playset

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"

FILES = {
    "common/idea_tags/00_idea.txt": """idea_categories = {
\tgovernment = {
\t\tslot = economy
\t\tcharacter_slot = political_advisor
\t\tcost = 150
\t\tremoval_cost = 0
\t}
\tacademy_spirit = {
\t\ttype = army_spirit
\t\tcost = 20
\t\tslot = academy_spirit
\t}
}
""",
    "common/ideas/_economic.txt": """ideas = {
\teconomy = {
\t\tlaw = yes
\t\tisolation = {
\t\t\tallowed = { always = no }
\t\t\tmodifier = { consumer_goods_factor = 0.4 }
\t\t}
\t\tcivilian_economy = {
\t\t\tmodifier = { consumer_goods_factor = 0.35 }
\t\t}
\t\twar_economy = {
\t\t\tcost = 150
\t\t\tavailable = { has_war_support > 0.5 }
\t\t\tmodifier = { consumer_goods_factor = 0.2 }
\t\t}
\t\tswe_only_economy = {
\t\t\tallowed = { original_tag = GER }
\t\t}
\t}
}
""",
    "common/ideas/army_spirits.txt": """ideas = {
\tacademy_spirit = {
\t\tbold_attack_spirit = {
\t\t\tledger = army
\t\t\tavailable = { swe_has_academy = yes }
\t\t\tmodifier = { army_attack_factor = 0.05 }
\t\t}
\t}
}
""",
    "common/scripted_triggers/swe_triggers.txt": """swe_has_academy = {
\thas_war_support > 0.2
}
""",
    "common/characters/SWE.txt": """characters = {
\tSWE_per_edvin_skold = {
\t\tname = SWE_per_edvin_skold
\t\tadvisor = {
\t\t\tslot = political_advisor
\t\t\tidea_token = SWE_per_edvin_skold
\t\t\tallowed = { original_tag = SWE }
\t\t\tcost = 100
\t\t\ttraits = { captain_of_industry }
\t\t}
\t}
\tSWE_odd_one = {
\t\tname = SWE_odd_one
\t\tadvisor = {
\t\t\tslot = political_advisor
\t\t\tidea_token = SWE_odd_one
\t\t\tallowed = { original_tag = SWE }
\t\t\tvisible = { has_character_flag = odd }
\t\t\tcost = 100
\t\t}
\t}
\tGER_someone = {
\t\tname = GER_someone
\t\tadvisor = {
\t\t\tslot = political_advisor
\t\t\tidea_token = GER_someone
\t\t\tallowed = { original_tag = GER }
\t\t\tcost = 150
\t\t}
\t}
}
""",
    "common/country_leader/00_traits.txt": """leader_traits = {
\tcaptain_of_industry = {
\t\tproduction_speed_buildings_factor = 0.1
\t}
}
""",
    "localisation/english/test_l_english.yml": """l_english:
 war_economy:0 "War Economy"
 civilian_economy:0 "Civilian Economy"
 bold_attack_spirit:0 "Bold Attack"
 SWE_per_edvin_skold:0 "Per Edvin Sköld"
 captain_of_industry:0 "Captain of Industry"
""",
}

STAMP = "[20:17:30][1939.9.3.12][effect.cpp:1]: "


def pick(k: str, ident: str, s: int) -> str:
    return STAMP + f"LLMB|v5|pick|tag=SWE|k={k}|id={ident}|s={s}"


def end(n: int, pp: float = 120.0) -> str:
    return STAMP + f"LLMB|v5|pickend|tag=SWE|n={n}|pp={pp}|army=10.000|navy=0.000|air=5.000"


@pytest.fixture(autouse=True)
def _fresh():
    picks.reset()
    picks._INDEX[0] = None
    yield
    picks.reset()
    picks._INDEX[0] = None


@pytest.fixture
def index(tmp_path):
    for rel, body in FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    return IdentifierIndex(playset=Playset.from_paths(tmp_path / "game"))


def ask(index, ident=None) -> dict:
    hooks.load()
    out = hooks.VIEWS["picks"].fn(hooks.ViewContext(index, "SWE", "SWE", None, None), ident)
    json.dumps(out)
    return out


def test_851_the_install_writes_the_countrys_probe_and_it_passes_the_static_check(index):
    hooks.load()
    files = picks.files(index, "SWE", {}, [])
    effect = files[picks.effect_file("SWE")]
    assert "llmb_SWE_emit_picks = {" in effect
    # every law the country may have, its own advisors, the spirits; not another country's
    for ident in ("civilian_economy", "war_economy", "bold_attack_spirit", "SWE_per_edvin_skold"):
        assert f"id={ident}|s=1" in effect, ident
    for ident in ("isolation", "swe_only_economy", "GER_someone"):
        assert f"id={ident}|" not in effect, ident
    # a role whose conditions test the character itself has no probe, and says why
    assert "id=SWE_odd_one|" not in effect and "# SWE_odd_one: its conditions test the character" in effect
    # the item's own blocks are the limits the game runs
    assert "else_if = { limit = { has_war_support > 0.5 } set_temp_variable = { llmb_pk_t = 2 }" in effect
    assert "else_if = { limit = { swe_has_academy = yes } set_temp_variable = { llmb_pk_t = 2 }" in effect
    on_actions = files[picks.on_actions_file("SWE")]
    assert "limit = { tag = SWE llm_bridge_is_harness = yes }" in on_actions
    assert "llmb_SWE_emit_picks = yes" in on_actions
    # the playset's scripted triggers (swe_has_academy) and characters (a scope, #1238)
    defined = mod_docs.playset_defined(index.playset.game_dir)
    assert {"swe_has_academy", "SWE_per_edvin_skold"} <= defined
    checker = mod_docs.check(MOD, extra=list(files.items()), also_defined=defined)
    mine = [m for m in checker.missing if "picks" in str(m[0])]
    assert mine == [], mine
    body = effect.split("llmb_SWE_emit_picks = {", 1)[1]
    for word in ("activate_advisor", "add_ideas", "add_political_power", "country_event"):
        assert word not in body, word
    # #1211: the only state the probe keeps is its own (what each row last printed)
    import re
    kept = re.findall(r"\b(?:set|add_to|subtract_from|clear)_variable = \{ (\w+)", body)
    assert kept and all(v.startswith("llmb_pk_") for v in kept), kept
    assert all(f.startswith("llmb_pk_") for f in re.findall(r"_country_flag = (\w+)", body))
    assert picks.files(index, "not a tag", {}, []) == {}


def test_851_a_run_is_kept_only_when_complete(index):
    feed = [pick("l", "civilian_economy", 2), pick("l", "war_economy", 0)]
    for line in feed + [end(3)]:
        hooks.notes(line, "SWE")
    assert picks.probe_for("SWE").runs == 0
    for line in feed + [end(2)]:
        hooks.notes(line, "SWE")
    assert picks.probe_for("SWE").runs == 1 and picks.probe_for("SWE").funds["pp"] == 120.0


def test_851_the_view_lists_each_category_and_slot_with_cost_effects_and_state(index):
    assert "no live pick line" in ask(index)["note"]
    for line in (pick("l", "civilian_economy", 2), pick("l", "war_economy", 0),
                 pick("a", "SWE_per_edvin_skold", 1), pick("s", "bold_attack_spirit", 1), end(4, pp=80.0)):
        hooks.notes(line, "SWE")
    out = ask(index)
    economy = {r["id"]: r for r in out["laws"]["economy"]}
    assert economy["civilian_economy"]["state"] == "held"
    war = economy["war_economy"]
    assert war["state"] == "greyed out" and war["cost"] == 150 and war["cost_in"] == "political power"
    assert "has_war_support" in war["needs"] and "consumer_goods_factor" in war["effects"]
    assert war["name"] == "War Economy"
    adviser = out["advisors"]["political_advisor"][0]
    assert adviser["id"] == "SWE_per_edvin_skold" and adviser["cost"] == 100
    assert adviser["state"] == "available, not enough to pay"           # 80 PP of 100
    assert adviser["traits"][0]["trait"] == "Captain of Industry"
    spirit = out["spirits"]["academy_spirit"][0]
    assert spirit["cost"] == 20 and spirit["cost_in"] == "army experience"
    assert spirit["state"] == "available, not enough to pay"              # 10 army XP of 20
    assert out["live_as_of"] == "1939-09-03" and out["funds"]["pp"] == 80.0
    assert list(ask(index, "laws")) .count("laws") == 1 and "advisors" not in ask(index, "laws")
    assert list(ask(index, "economy")["laws"]) == ["economy"]
    assert "error" in ask(index, "GER")


def test_851_the_chat_hears_what_has_become_possible_to_take(index):
    hooks.load()
    picks._INDEX[0] = index
    first = [pick("l", "war_economy", 0), pick("a", "SWE_per_edvin_skold", 1), end(2, pp=80.0)]
    assert [n for line in first for n in hooks.notes(line, "SWE")] == []    # the first run: no news
    second = [pick("l", "war_economy", 1), pick("a", "SWE_per_edvin_skold", 1), end(2, pp=160.0)]
    notes = [n for line in second for n in hooks.notes(line, "SWE")]
    assert notes == ["you can now take: advisor SWE_per_edvin_skold, law war_economy (look view=picks)"]
    again = [n for line in second for n in hooks.notes(line, "SWE")]
    assert again == []                                                     # nothing new
