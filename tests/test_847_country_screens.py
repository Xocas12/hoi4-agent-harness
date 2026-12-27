"""#847: the modifier totals of the country tooltips, the days left on each research slot, the
officer corps and the attaches. The live half comes from the mod's ``cmod``/``xp``/``att``/``scrend``
lines once a game day; the research slots, the experience gain, the doctrines and the officer-corps
spirits from the save. The save and playset here are small and synthetic, in the layout a 1.20 save
writes (checked on R10_S4e 1942 and the dll autosaves of 1944-11/12, 12-27)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from hoi4_harness import country_screens as C
from hoi4_harness import hooks, mod_docs
from hoi4_harness.identifiers import IdentifierIndex, Playset

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
INSTALL = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV")

SAVE = """HOI4txt
date="1942.6.1.12"
countries={
\tSWE={
\t\ttechnology={
\t\t\ttechnologies={
\t\t\t\tinfantry_weapons1={
\t\t\t\t\tlevel=1
\t\t\t\t\tresearch_points=110
\t\t\t\t\tdate="1936.1.1.12"
\t\t\t\t}
\t\t\t\tinfantry_weapons2={
\t\t\t\t\tresearch_points=33
\t\t\t\t\tdate="1.1.1.1"
\t\t\t\t}
\t\t\t}
\t\t\tslots={
\t\t\t\tinfantry_weapons2={
\t\t\t\t\tpoints_factor=1.5
\t\t\t\t}
\t\t\t\tempty={
\t\t\t\t\tpoints=30
\t\t\t\t}
\t\t\t}
\t\t}
\t\tpolitics={
\t\t\tideas={
\t\t\t\twar_economy bold_attack_spirit
\t\t\t}
\t\t\tpolitical_power=1
\t\t}
\t\texperience_status={
\t\t\tarmy_experience=78.35858
\t\t\tnavy_experience=33.06521
\t\t\tair_experience=500.00000
\t\t\tarmy_experience_daily=0.31185
\t\t\tnavy_experience_daily=0.00732
\t\t\tair_experience_daily=0.93750
\t\t}
\t}
}
faction={
}
doctrine={
\tcountries={
\t\t{
\t\t\tfolder={
\t\t\t\t{
\t\t\t\t\tfolder="land"
\t\t\t\t}
\t\t\t}
\t\t}
\t\t{
\t\t\tfolder={
\t\t\t\t{
\t\t\t\t\tgrand_doctrine="new_mobile_warfare"
\t\t\t\t\tfolder="land"
\t\t\t\t\ttracks={
\t\t\t\t\t\t{
\t\t\t\t\t\t\tsub_doctrine="mobile_infantry"
\t\t\t\t\t\t\trewards=2
\t\t\t\t\t\t\tmastery=120.6
\t\t\t\t\t\t}
\t\t\t\t\t}
\t\t\t\t}
\t\t\t}
\t\t}
\t}
}
"""

FILES = {
    "common/technologies/infantry.txt": """technologies = {
\tinfantry_weapons1 = {
\t\tstart_year = 1936
\t\tresearch_cost = 1
\t\tfolder = { name = infantry_folder position = { x = 0 y = 0 } }
\t\tcategories = { infantry_weapons }
\t}
\tinfantry_weapons2 = {
\t\tstart_year = 1939
\t\tresearch_cost = 1.5
\t\tfolder = { name = infantry_folder position = { x = 0 y = 2 } }
\t\tcategories = { infantry_weapons }
\t}
}
""",
    "common/idea_tags/00_idea.txt": """idea_categories = {
\tacademy_spirit = {
\t\ttype = army_spirit
\t\tcost = 20
\t\tslot = academy_spirit
\t}
\teconomy = {
\t\tlaw = yes
\t\tcost = 150
\t}
}
""",
    "common/ideas/army_spirits.txt": """ideas = {
\tacademy_spirit = {
\t\tbold_attack_spirit = {
\t\t\tledger = army
\t\t\tmodifier = {
\t\t\t\tarmy_attack_factor = 0.05
\t\t\t}
\t\t}
\t}
}
""",
    "common/ideas/_economic.txt": """ideas = {
\teconomy = {
\t\tlaw = yes
\t\twar_economy = {
\t\t\tmodifier = { consumer_goods_factor = 0.2 }
\t\t}
\t}
}
""",
    "localisation/english/test_l_english.yml": """l_english:
 infantry_weapons2:0 "Improved Infantry Weapons"
 bold_attack_spirit:0 "Bold Attack"
 new_mobile_warfare:0 "Mobile Warfare"
 mobile_infantry:0 "Mobile Infantry"
""",
}

STAMP = "[20:17:30][1942.6.3.12][effect.cpp:1]: "
POLITICS = STAMP + "LLMB|v5|cmod|tag=SWE|cat=politics|political_power_gain=0.250|stability_factor=0.150|" \
                   "war_support_factor=0.000"
ECONOMY = STAMP + "LLMB|v5|cmod|tag=SWE|cat=economy|consumer_goods_factor=0.200|research_speed_factor=0.100"
XP_LINE = STAMP + "LLMB|v5|xp|tag=SWE|army=80.500|navy=33.100|air=501.000"
SENT = STAMP + "LLMB|v5|att|tag=SWE|to=FIN"
GOT = STAMP + "LLMB|v5|att|tag=SWE|from=NOR"


def end(n: int) -> str:
    return STAMP + f"LLMB|v5|scrend|tag=SWE|n={n}|date=12:00, 3 June, 1942"


@pytest.fixture(autouse=True)
def _fresh():
    C.reset()
    yield
    C.reset()


@pytest.fixture
def ctx(tmp_path):
    for rel, body in FILES.items():
        path = tmp_path / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8-sig" if rel.endswith(".yml") else "utf-8")
    index = IdentifierIndex(playset=Playset.from_paths(tmp_path / "game"))
    save = tmp_path / "SWE_1942_06_01.hoi4"
    save.write_text(SAVE, encoding="utf-8")
    return hooks.ViewContext(index, "SWE", "SWE", save, None)


def ask(ctx, name: str, ident: str | None = None) -> dict:
    hooks.load()
    out = hooks.VIEWS[name].fn(ctx, ident)
    json.dumps(out)
    return out


def feed(*lines: str) -> list[str]:
    out = []
    for line in lines:
        out += hooks.notes(line, "SWE")
    return out


def test_847_the_committed_mod_files_are_the_generated_ones_and_pass_the_static_check():
    for rel, text in C.mod_texts().items():
        assert (MOD / rel).read_text(encoding="utf-8") == text, rel
    effect = (MOD / C.EFFECT_FILE).read_text(encoding="utf-8")
    for _cat, tokens in C.MODIFIERS:
        for token in tokens:
            assert f"modifier@{token} }}" in effect, token
    assert "has_attache_from = ROOT" in effect and "ROOT = { has_attache_from = PREV }" in effect
    for pool in ("army", "navy", "air"):
        assert f"= {pool}_experience }}" in effect
    assert "llm_bridge_emit_screens = yes" in (MOD / C.ON_ACTIONS_FILE).read_text(encoding="utf-8")
    checker = mod_docs.check(MOD)
    mine = [m for m in checker.missing if "screens_live" in str(m[0])]
    assert mine == [], mine
    body = effect.split("llm_bridge_emit_screens = {", 1)[1]
    for word in ("country_event", "set_variable", "add_political_power", "custom_effect_tooltip"):
        assert word not in body, word


def test_847_every_modifier_token_is_in_the_games_documentation():
    doc = INSTALL / "documentation" / "modifiers_documentation.md"
    if not doc.exists():
        pytest.skip("needs the HOI4 install (read only)")
    tokens = set(re.findall(r"^\* \[([a-z0-9_]+)\]\(#", doc.read_text(encoding="utf-8"), re.M))
    missing = [t for _c, ts in C.MODIFIERS for t in ts if t not in tokens]
    assert missing == []


def test_847_modifier_totals_by_category_live(ctx):
    assert "no live modifier line" in ask(ctx, "modifiers")["note"]
    feed(POLITICS, ECONOMY, XP_LINE, end(4))          # one line short: the run is dropped
    assert C.screens_for("SWE").runs == 0
    feed(POLITICS, ECONOMY, XP_LINE, SENT, GOT, end(5))
    out = ask(ctx, "modifiers")
    assert out["live_as_of"] == "1942-06-03"
    assert out["totals"]["politics"] == {"political_power_gain": 0.25, "stability_factor": 0.15}
    assert out["totals"]["economy"]["research_speed_factor"] == 0.1
    assert list(ask(ctx, "modifiers", "economy")["totals"]) == ["economy"]
    assert "error" in ask(ctx, "modifiers", "GER")
    assert "error" in ask(ctx, "modifiers", "nonsense")


def test_847_research_slots_with_days_left(ctx):
    out = ask(ctx, "research_slots")
    slot = next(s for s in out["slots"] if s.get("technology") == "infantry_weapons2")
    # 1.5 x 110 = 165 points; 33 done; 132 left at 1.5 a day
    assert slot["days_left"] == 88 and slot["progress_pct"] == 20 and slot["points_per_day"] == 1.5
    assert slot["name"] == "Improved Infantry Weapons"
    assert {"slot": 2, "empty": True, "saved_points": 30.0} in out["slots"]
    assert out["save_date"] == "1942-06-01"


def test_847_officer_corps_experience_doctrines_and_spirits(ctx):
    out = ask(ctx, "officer_corps")
    assert out["experience"]["army"] == {"now": 78.4, "per_day": 0.31}
    feed(POLITICS, ECONOMY, XP_LINE, SENT, GOT, end(5))
    out = ask(ctx, "officer_corps")
    assert out["experience"]["army"] == {"now": 80.5, "per_day": 0.31}
    assert out["experience_live_as_of"] == "1942-06-03"
    assert out["doctrines"][0]["grand_doctrine"] == "Mobile Warfare"
    track = out["doctrines"][0]["tracks"][0]
    assert track == {"sub_doctrine": "Mobile Infantry", "mastery": 121, "rewards": 2}
    spirit = out["spirits"]
    assert [s["id"] for s in spirit] == ["bold_attack_spirit"]   # war_economy is a law, not a spirit
    assert spirit[0]["corps"] == "army" and "army_attack_factor" in spirit[0]["effects"]


def test_847_attaches_sent_and_received_and_a_note_when_they_change(ctx):
    assert "save does not hold attaches" in ask(ctx, "attaches")["note"]
    assert feed(POLITICS, ECONOMY, XP_LINE, SENT, GOT, end(5)) == []    # the first run: no news
    out = ask(ctx, "attaches")
    assert out["sent_to"] == ["FIN"] and out["received_from"] == ["NOR"]
    notes = feed(POLITICS, ECONOMY, XP_LINE, SENT, STAMP + "LLMB|v5|att|tag=SWE|from=DEN", end(5))
    assert notes == ["you received an attache from DEN; the attache of NOR is gone"]


def test_847_the_brief_carries_the_research_slots_and_the_experience(ctx):
    hooks.load()
    lines = C.brief_lines(ctx)
    assert lines[0] == "- research slots: infantry_weapons2 88d, empty (view research_slots)"
    assert lines[1].startswith("- experience: army 78.4 (+0.31/day), navy 33.1")
    assert C.brief_lines in hooks.GOVERNMENT
