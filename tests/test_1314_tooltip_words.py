"""#1314: what an idea, law, focus, decision or event option does, in its tooltip's words.

A small playset written here (game files plus a mod) stands in for the install: the effects come
out with the playset's localisation names, no hidden_effect body or ai_chance weight reaches any
text, a percent sign appears only where common/modifier_definitions says so, and the event look
shows only events a person in that seat can meet."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hoi4_harness import event_steer as E
from hoi4_harness import focus_info
from hoi4_harness.spirits import Spirits

LOC = """l_english:
 MODIFIER_STABILITY_FACTOR: "Stability"
 MODIFIER_WAR_SUPPORT_FACTOR: "War Support"
 MODIFIER_POLITICAL_POWER_GAIN: "Daily Political Power Gain"
 MODIFIER_POLITICAL_POWER_FACTOR: "Political Power Gain"
 MODIFIER_CONSCRIPTION_FACTOR: "Recruitable Population"
 MODIFIER_CONSUMER_GOODS_EXPECTED_VALUE: "Expected number of factories put on Consumer Goods"
 MODIFIER_RESEARCH_SPEED_FACTOR: "Research Speed"
 MODIFIER_PRODUCTION_SPEED_BUILDINGS_FACTOR: "Construction Speed"
 MODIFIER_MAX_PLANNING: "Max planning"
 MODIFIER_ARMY_ORG_FACTOR: "Division Organization"
 MODIFIER_INDUSTRIAL_CAPACITY_FACTOR: "Factory Output"
 MODIFIER_FUEL_GAIN_FACTOR: "Fuel gain per oil"
 MODIFIER_CIVILIAN_INTEL_TO_OTHERS: "Civilian intelligence to others"
 MODIFIER_EXPERIENCE_GAIN_ARMY: "Army Experience Gain"
 MODIFIER_ARMY_ATTACK_FACTOR: "Division Attack"
 MODIFIER_ARMY_DEFENCE_FACTOR: "Division Defense"
 MODIFIER_TRAINING_TIME_FACTOR: "Training time"
 MODIFIER_COMMAND_POWER_GAIN: "Daily Command Power Gain"
 MODIFIER_MIN_EXPORT: "Resources to Market"
 MODIFIER_MONTHLY_POPULATION: "Monthly Population"
 mod_percent: "Mod Percent"
 mod_hundred: "Mod Hundred"
 mod_number: "Mod Number"
 test_law: "Test Law"
 test_spirit: "Test Spirit"
 test_secret: "Secret Spirit"
 test_tt: "The army will remember this."
 soviet.1.t: "Japanese Build-Up"
 soviet.1.a: "Push back"
 soviet.1.b: "Yield"
 soviet.2.t: "Purge"
 italy.9.t: "Albania"
 news.9.t: "Hidden News"
 japan.3.t: "Japan Answers"
"""

MODIFIER_DEFS = """mod_percent = { value_type = percentage color_type = good }
mod_hundred = { value_type = percentage_in_hundred }
mod_number = { value_type = number }
"""

# Twenty modifiers a person reads on spirits and laws. ``want`` is what the text must hold and
# ``never`` what a wrong percent guess would write (conscription 0.015 is not 1.5% on our word).
TOOLTIPS = [
    ("conscription", "0.015", "conscription +0.015", ["1.5%", "0.015%"]),
    ("stability_factor", "0.1", "Stability +0.1", ["10%"]),
    ("war_support_factor", "-0.05", "War Support -0.05", ["-5%"]),
    ("political_power_gain", "0.5", "Daily Political Power Gain +0.5", ["50%"]),
    ("political_power_factor", "0.15", "Political Power Gain +0.15", ["15%"]),
    ("consumer_goods_expected_value", "0.25", "Consumer Goods +0.25", ["25%"]),
    ("research_speed_factor", "0.1", "Research Speed +0.1", ["10%"]),
    ("production_speed_buildings_factor", "0.15", "Construction Speed +0.15", ["15%"]),
    ("max_planning", "0.1", "Max planning +0.1", ["10%"]),
    ("army_org_factor", "-0.1", "Division Organization -0.1", ["-10%"]),
    ("industrial_capacity_factory", "0.15", "industrial_capacity_factory +0.15", ["15%"]),
    ("fuel_gain_factor", "-0.4", "Fuel gain per oil -0.4", ["-40%"]),
    ("civilian_intel_to_others", "40", "Civilian intelligence to others +40", ["4000"]),
    ("experience_gain_army", "0.1", "Army Experience Gain +0.1", ["10%"]),
    ("army_attack_factor", "0.05", "Division Attack +0.05", ["5%"]),
    ("army_defence_factor", "0.05", "Division Defense +0.05", ["5%"]),
    ("training_time_factor", "-0.1", "Training time -0.1", ["-10%"]),
    ("command_power_gain", "0.3", "Daily Command Power Gain +0.3", ["30%"]),
    ("min_export", "0.8", "Resources to Market +0.8", ["80%"]),
    ("monthly_population", "0.2", "Monthly Population +0.2", ["20%"]),
    ("mod_percent", "0.05", "Mod Percent +5%", []),
    ("mod_hundred", "15", "Mod Hundred +15%", ["1500"]),
    ("mod_number", "3", "Mod Number +3", ["%"]),
]

IDEAS = """ideas = {
\teconomy = {
\t\tlaw = yes
\t\ttest_law = {
\t\t\tcost = 150
\t\t\tmodifier = {
""" + "".join(f"\t\t\t\t{k} = {v}\n" for k, v, _w, _n in TOOLTIPS) + """\t\t\t}
\t\t}
\t}
\tcountry = {
\t\ttest_spirit = {
\t\t\tmodifier = { stability_factor = 0.05 custom_modifier_tooltip = test_tt }
\t\t}
\t}
}
"""

EVENTS = """add_namespace = soviet
country_event = {
\tid = soviet.1
\ttitle = soviet.1.t
\tdesc = soviet.1.d
\tis_triggered_only = yes
\toption = {
\t\tname = soviet.1.a
\t\tai_chance = { base = 75 modifier = { factor = 0 has_war = yes } }
\t\tadd_political_power = -25
\t\tcustom_effect_tooltip = test_tt
\t\thidden_effect = { add_ideas = test_secret set_country_flag = secret_flag }
\t\tJAP = { country_event = { days = 1 id = japan.3 } }
\t}
\toption = {
\t\tname = soviet.1.b
\t\ttrigger = { has_government = communism }
\t\tadd_stability = 0.05
\t\tadd_ideas = test_spirit
\t}
}
country_event = {
\tid = soviet.2
\ttitle = soviet.2.t
\ttrigger = { tag = SOV has_war = yes }
\toption = { name = soviet.2.a add_war_support = 0.1 }
\toption = { name = soviet.2.b add_stability = 0.1 }
}
country_event = {
\tid = italy.9
\ttitle = italy.9.t
\ttrigger = { original_tag = ITA }
\toption = { name = italy.9.a add_political_power = 50 }
\toption = { name = italy.9.b add_political_power = 10 }
}
news_event = {
\tid = news.9
\ttitle = news.9.t
\thidden = yes
\toption = { name = news.9.a }
}
country_event = {
\tid = japan.3
\ttitle = japan.3.t
\tis_triggered_only = yes
\toption = { name = japan.3.a add_political_power = 5 }
\toption = { name = japan.3.b add_political_power = 6 }
}
"""

SCRIPTED = """test_reform = {
\tadd_political_power = 30
\thidden_effect = { set_country_flag = reformed }
}
"""


@pytest.fixture
def index(tmp_path):
    from hoi4_harness.identifiers import Playset

    game = tmp_path / "game"
    for folder, name, text in (
            ("localisation/english", "test_l_english.yml", "\ufeff" + LOC),
            ("common/ideas", "test.txt", IDEAS),
            ("events", "Test.txt", EVENTS),
            ("common/scripted_effects", "test.txt", SCRIPTED)):
        (game / folder).mkdir(parents=True, exist_ok=True)
        (game / folder / name).write_text(text, encoding="utf-8")
    mod = tmp_path / "mod"
    (mod / "common" / "modifier_definitions").mkdir(parents=True)
    (mod / "descriptor.mod").write_text('name="Test Mod"\n', encoding="utf-8")
    (mod / "common" / "modifier_definitions" / "test.txt").write_text(MODIFIER_DEFS, encoding="utf-8")
    E._WINDOWS.pop("SOV", None)
    return SimpleNamespace(playset=Playset.from_paths(game, [mod]),
                           tags={"SOV", "GER", "ITA", "JAP"})


def _law_effects(index) -> str:
    return Spirits(index)._one("test_law", full=True)["effects"]


@pytest.mark.parametrize("key,value,want,never", TOOLTIPS, ids=[t[0] for t in TOOLTIPS])
def test_1314_a_modifier_is_named_by_the_playset_and_percent_only_where_the_files_say(
        index, key, value, want, never):
    effects = _law_effects(index)
    part = next((p for p in effects.split(", ") if p.endswith(want)), None)
    assert part is not None, effects
    for wrong in never:
        assert wrong not in part, part


def test_1314_twenty_tooltips_or_more_are_checked():
    assert len(TOOLTIPS) >= 20


def test_1314_spirit_custom_modifier_tooltip_is_its_text(index):
    effects = Spirits(index)._one("test_spirit", full=True)["effects"]
    assert "The army will remember this." in effects and "test_tt" not in effects
    assert "Stability +0.05" in effects


def test_1314_the_spirits_look_says_how_numbers_read(index):
    out = Spirits(index).view("test_law", {}, "SOV")
    assert "as the game stores them" in out["numbers"]


def _all_text(obj) -> str:
    return json.dumps(obj, default=str)


def test_1314_event_option_has_no_hidden_effect_nor_ai_chance(index):
    out = E.Events(index, "SOV").view("soviet.1")
    text = _all_text(out)
    assert "Secret Spirit" not in text and "test_secret" not in text
    assert "secret_flag" not in text and "ai_chance" not in text and "75" not in text
    first, second = out["options"]
    assert "political power -25" in first["effects"]
    assert "The army will remember this." in first["effects"]
    assert "Japan Answers (japan.3) follows in 1 days" in first["effects"]
    assert "adds spirit Test Spirit" in second["effects"]
    assert second["only_if"] == "has_government communism"
    assert "script" not in first


def test_1314_hidden_events_and_other_countries_events_are_not_on_the_look(index):
    events = E.Events(index, "SOV")
    assert "error" in events.view("news.9")                 # hidden: no window
    assert "error" in events.view("italy.9")                # tag = ITA: only Italy gets it
    assert "error" in events.view("ITA")                    # another country's list
    listed = _all_text(events.view("soviet"))
    assert "soviet.1" in listed and "soviet.2" in listed
    everything = _all_text(events.view("."))
    assert "news.9" not in everything and "italy.9" not in everything
    assert "japan.3" in everything                          # sent by a script: may come to anyone


def test_1314_an_event_not_yet_met_shows_what_its_tooltip_shows_and_a_met_one_its_text(index):
    events = E.Events(index, "SOV")
    unmet = events.view("soviet.2")
    assert "text" not in unmet and unmet["title"] == "Purge" and len(unmet["options"]) == 2
    met = events.view("soviet.2", known="met")
    assert "text" in met
    E.windows("SOV").open["soviet.2"] = "1936-01-02"
    assert "text" in E.Events(index, "SOV").view("soviet.2")


def test_1314_an_answered_ahead_event_the_desk_names_still_opens(index):
    events = E.Events(index, "GER")
    # japan.3 is fired by script, GER's desk asks about it as announced; soviet.2 is SOV's
    assert events.view("japan.3", known="announced")["options"]
    assert "error" not in events.view("soviet.1", known="announced")
    assert "error" in events.view("news.9", known="met")    # hidden stays hidden


def test_1314_focus_reward_reads_as_its_tooltip(index):
    raw = focus_info.Raw(70, "add_political_power = 120 custom_effect_tooltip = test_tt "
                             "hidden_effect = { add_ideas = test_secret } test_reform = yes "
                             "SOV = { country_event = { id = soviet.2 days = 3 } }", "", "")
    focus = SimpleNamespace(id="SOV_f", reward=None, cost=10, prerequisites=[], exclusive=[])
    text = focus_info._reward(index, focus, raw, full=True)
    assert "political power +120" in text and "The army will remember this." in text
    assert "political power +30" in text                    # the scripted effect, expanded
    assert "Secret" not in text and "test_secret" not in text and "reformed" not in text
    assert "Purge (soviet.2) follows in 3 days" in text


def test_1314_decision_shows_what_it_does(index):
    from hoi4_harness.effect_words import words_for
    from hoi4_harness.modcontext import script as P
    from hoi4_harness.modcontext.surface import Decision

    d = Decision(id="d1", category="c", source="x",
                 complete_effect=P.parse("add_political_power = -50 hidden_effect = { "
                                         "add_ideas = test_secret } add_ideas = test_spirit"),
                 modifier=P.parse("stability_factor = 0.02 mod_percent = 0.1"),
                 remove_effect=P.parse("add_war_support = 0.05"))
    out = d.describe({}, "SOV", words_for(index))
    assert out["effects"] == "political power -50; adds spirit Test Spirit"
    assert out["while_active"] == "Stability +0.02, Mod Percent +10%"
    assert out["when_it_ends"] == "war support +0.05"
    assert "effects" not in d.describe({}, "SOV")           # the long list stays as it was


def test_1314_mod_context_option_describe_drops_hidden_and_weights():
    from hoi4_harness.modcontext import script as P
    from hoi4_harness.modcontext.events import EventOption

    option = EventOption(1, "x.a", effects=P.parse("add_stability = 0.1 hidden_effect = { "
                                                    "add_ideas = secret_idea }"),
                         ai_chance="base 75")
    out = option.describe()
    assert "secret_idea" not in _all_text(out) and "ai_chance" not in out
    assert "add_stability" in out["effects"]
