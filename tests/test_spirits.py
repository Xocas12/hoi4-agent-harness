from types import SimpleNamespace

from hoi4_harness.spirits import Holding, Spirits
from hoi4_harness.world_public import government, holding, parse

IDEAS = """ideas = {
\tcountry = {
\t\tSOV_revolutionary_spirit_idea = {
\t\t\tallowed = { always = no }
\t\t\tmodifier = {
\t\t\t\tweekly_manpower = 1000
\t\t\t\tarmy_attack_factor = 0.15
\t\t\t}
\t\t}
\t}
\teconomy = {
\t\tlaw = yes
\t\tcivilian_economy = { modifier = { consumer_goods_factor = 0.35 } }
\t}
\t# one brace too many, as vanilla common/ideas/SOV.txt has
\textra = {
}
"""

DYNAMIC = """SOV_plan_dynamic_modifier = { #NATIONAL SPIRIT
\tenable = { always = yes }
\ticon = GFX_x
\tproduction_factory_efficiency_gain_factor = SOV_a #-0.15
\tconsumer_goods_factor = SOV_b
\tcustom_modifier_tooltip = SOV_plan_tt
}
"""

SAVE = b"""date="1939.2.1.12"
countries={
\tSOV={
\t\tpolitics={
\t\t\tideas={
\t\t\t\tSOV_revolutionary_spirit_idea civilian_economy
\t\t\t}
\t\t\ttimed_idea={
\t\t\t\tidea="SOV_revolutionary_spirit_idea"
\t\t\t\tdays=25
\t\t\t}
\t\t}
\t\tdynamic_modifier={
\t\t\tmodifier={
\t\t\t\tmodifier="SOV_plan_dynamic_modifier"
\t\t\t\tvalue={
\t\t\t\t\t-0.15 0.1
\t\t\t\t}
\t\t\t\tenabled=yes
\t\t\t}
\t\t}
\t}
}
"""


def _spirits(tmp_path):
    ideas, dynamic = tmp_path / "ideas.txt", tmp_path / "dyn.txt"
    ideas.write_text(IDEAS, encoding="utf-8")
    dynamic.write_text(DYNAMIC, encoding="utf-8")
    files = {"common/ideas": [ideas], "common/dynamic_modifiers": [dynamic]}
    index = SimpleNamespace(playset=SimpleNamespace(layered=lambda folder, *a: files.get(folder, [])))
    spirits = Spirits(index)
    spirits._loc = {"SOV_revolutionary_spirit_idea": "Revolutionary Spirit",
                    "SOV_revolutionary_spirit_idea_desc": "The masses rise.",
                    "civilian_economy": "Civilian Economy", "civilian_economy_desc": "",
                    "SOV_plan_dynamic_modifier": "Five Year Plan", "SOV_plan_dynamic_modifier_desc": ""}
    return spirits


def test_the_save_gives_each_countrys_spirits_timed_days_and_dynamic_values():
    world = parse(SAVE)
    sov = world.countries["SOV"]
    assert sov.ideas == ["SOV_revolutionary_spirit_idea", "civilian_economy"]
    assert sov.timed == {"SOV_revolutionary_spirit_idea": 25}
    assert sov.dynamic == {"SOV_plan_dynamic_modifier": [-0.15, 0.1]}


def test_spirits_read_names_effects_and_current_dynamic_values(tmp_path):
    spirits = _spirits(tmp_path)
    assert "weekly_manpower = 1000" in spirits.ideas["SOV_revolutionary_spirit_idea"].effects
    assert spirits.ideas["civilian_economy"].law
    assert spirits.ideas["SOV_plan_dynamic_modifier"].keys == (
        "production_factory_efficiency_gain_factor", "consumer_goods_factor")
    got = spirits.of(holding(parse(SAVE).countries["SOV"]), full=True)
    rev, plan = got["spirits"]
    assert rev["name"] == "Revolutionary Spirit" and rev["days_left"] == 25
    assert rev["description"] == "The masses rise."
    # #1314: modifier names from the playset (none here) and the stored numbers
    assert plan["effects"] == ("now: production_factory_efficiency_gain_factor -0.15, "
                               "consumer_goods_factor +0.1")
    assert [law["name"] for law in got["laws"]] == ["Civilian Economy"]


def test_the_government_header_and_the_view_show_them(tmp_path):
    spirits = _spirits(tmp_path)
    world = parse(SAVE)
    text = government(world, {}, "SOV", None, spirits)
    assert ("Revolutionary Spirit (SOV_revolutionary_spirit_idea, 25 days left): "
            "weekly_manpower +1000, army_attack_factor +0.15") in text        # #1314: in words
    assert "- laws: Civilian Economy (civilian_economy)" in text
    holdings = {"SOV": holding(world.countries["SOV"])}
    assert spirits.view("SOV", holdings, "GER")["country"] == "SOV"
    assert spirits.view(None, holdings, "SOV")["country"] == "SOV"
    assert "weekly_manpower" in spirits.view("SOV_revolutionary_spirit_idea", holdings, "SOV")["effects"]
    assert "error" in spirits.view("XYZ", holdings, "SOV")
    assert isinstance(Holding([], {}, {}), Holding)
