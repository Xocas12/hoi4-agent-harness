"""#615: the focus desk re-offered a focus the game will not start. Live, GER_around_maginot was
picked 23 times: Germany was at war with the Benelux countries, which is its ``bypass``, so the
pick started nothing and the next question listed it again."""

from types import SimpleNamespace

from hoi4_harness import decisions, focus_bypass, focus_info, pathchoice
from hoi4_harness import world as W
from hoi4_harness.identifiers import _focus
from hoi4_harness.world_public import Country, PublicWorld, WorldWatch

MAGINOT, OTHER = "GER_around_maginot", "GER_ascension_of_todt"

#: the bypass of vanilla common/national_focus/germany.txt
BYPASS = """
    HOL = { OR = { exists = no is_in_faction_with = GER has_war_with = ROOT } } # Netherlands
    INS = { OR = { exists = no NOT = { has_cosmetic_tag = INS_UNION } } }
    BEL = { OR = { exists = no is_in_faction_with = GER has_war_with = ROOT } }
    LUX = { OR = { exists = no is_in_faction_with = GER has_war_with = ROOT } }
"""

FILE = f"""focus_tree = {{
    focus = {{ id = {MAGINOT} cost = 4 bypass = {{ {BYPASS} }} }}
    focus = {{ id = {OTHER} cost = 5 }}
}}
"""


def index(tmp_path):
    path = tmp_path / "germany.txt"
    path.write_text(FILE, encoding="utf-8")
    focuses = {f.id: f for f in (
        _focus({"id": MAGINOT, "cost": "4",
                "search_filters": "FOCUS_FILTER_ANNEXATION"}),
        _focus({"id": OTHER, "cost": "5"}))}
    return SimpleNamespace(focuses_for=lambda tag: focuses, focus_name=lambda fid: fid,
                           playset=SimpleNamespace(layered=lambda folder: [path]))


def at_war_world() -> PublicWorld:
    """Netherlands and Belgium at war with Germany, Luxembourg gone, the East Indies alive."""
    world = PublicWorld(date="1940.6.1.12", owners={1: "GER", 2: "HOL", 3: "BEL", 4: "INS"})
    world.relations = {("war_relation", "GER", "HOL"): "", ("war_relation", "BEL", "GER"): ""}
    world.countries = {"INS": Country("INS")}
    return world


def line(date: str) -> str:
    y, m, d = date.split("-")
    return f"[10:00:00][{int(y)}.{int(m)}.{int(d)}.24]: LLMB|v5|state|tag=GER"


def desk_for(tmp_path, answers, **kwargs):
    asked, delivered = [], []

    def ask(prompt):
        asked.append(prompt)
        return answers.pop(0) if answers else None

    def deliver(order):
        delivered.append(order)
        return SimpleNamespace(channel="live", ok=True, text="ok")

    desk = decisions.Desk("GER", decisions.parse("all=game_ai,focus=llm"), ask=ask, deliver=deliver,
                          index=index(tmp_path), run_dir=tmp_path, **kwargs)
    return desk, asked, delivered


def picks(delivered):
    return [o["arguments"]["focus"] for o in delivered if o["arguments"].get("focus")]


def refused_once(tmp_path, answers):
    desk, asked, delivered = desk_for(tmp_path, [{"focus": MAGINOT}, *answers])
    desk.begin()
    desk.feed([line("1940-06-01")])
    desk.step()
    assert picks(delivered) == [MAGINOT]
    desk.feed([line("1940-06-09")])          # nothing started
    return desk, asked, delivered


def test_615_the_question_after_a_refused_pick_does_not_offer_it_and_names_it(tmp_path):
    desk, asked, _ = refused_once(tmp_path, [{"focus": OTHER}])
    desk.step()
    assert f"- {MAGINOT}" not in asked[1] and f"- {OTHER}" in asked[1]
    assert f"Refused by the game: {MAGINOT}" in asked[1] and "pick another" in asked[1]


def test_615_a_model_naming_the_refused_focus_again_is_refused_not_posted(tmp_path):
    desk, asked, delivered = refused_once(tmp_path, [{"focus": MAGINOT}, {"focus": OTHER}])
    desk.step()
    assert picks(delivered) == [MAGINOT]                       # not posted a second time
    desk.step()
    assert "did not start it" in asked[2] and picks(delivered) == [MAGINOT, OTHER]


def test_615_a_refused_focus_is_offered_again_after_the_cooling_period(tmp_path):
    desk, asked, _ = refused_once(tmp_path, [])
    desk.step()
    desk.feed([line("1940-08-20")])
    desk.step()
    assert f"- {MAGINOT}" in asked[-1] and "Refused by the game" not in asked[-1]


def test_615_around_maginot_bypass_holds_when_the_benelux_is_at_war_or_gone(tmp_path):
    facts = focus_bypass.from_public(at_war_world(), "GER")
    text = focus_info.raw(index(tmp_path))[MAGINOT].bypass
    assert focus_bypass.holds(text, facts)
    assert focus_bypass.bypassed(index(tmp_path), "GER", facts) == {MAGINOT}
    peace = at_war_world()
    peace.relations = {}
    assert not focus_bypass.holds(text, focus_bypass.from_public(peace, "GER"))
    peace.factions = [("axis", "fascism", ["GER", "HOL", "BEL"])]
    assert focus_bypass.holds(text, focus_bypass.from_public(peace, "GER"))
    union = at_war_world()
    union.countries["INS"].cosmetic_tag = "INS_UNION"
    assert not focus_bypass.holds(text, focus_bypass.from_public(union, "GER"))


def test_615_a_bypass_the_harness_cannot_judge_leaves_the_focus(tmp_path):
    facts = focus_bypass.from_public(at_war_world(), "GER")
    assert not focus_bypass.holds("has_full_control_of_state = 64", facts)
    assert not focus_bypass.holds("HOL = { exists = yes } has_stability > 0.5", facts)
    assert not focus_bypass.holds("NOT = { 42 = { is_demilitarized_zone = yes } }", facts)
    assert not focus_bypass.holds("", facts)
    assert focus_bypass.holds("OR = { has_stability > 0.5 has_war_with = HOL }", facts)


def test_615_the_desk_leaves_a_bypassed_focus_out_and_refuses_it(tmp_path):
    gone = lambda: focus_bypass.bypassed(  # noqa: E731
        index(tmp_path), "GER", focus_bypass.from_public(at_war_world(), "GER"))
    desk, asked, delivered = desk_for(tmp_path, [{"focus": MAGINOT}, {"focus": OTHER}],
                                      bypassed=gone)
    desk.begin()
    desk.step()
    assert f"- {MAGINOT}" not in asked[0] and f"bypassed (the game will not start them): {MAGINOT}" \
        in asked[0]
    assert picks(delivered) == []
    desk.step()
    assert picks(delivered) == [OTHER]


def test_615_the_briefs_takeable_now_and_the_focus_screen_mark_the_bypassed_focus(tmp_path):
    ind = index(tmp_path)
    states = {1: W.StatePicture(1, "GER"), 4: W.StatePicture(4, "INS")}
    world = SimpleNamespace(states=states, enemies={"HOL", "BEL"}, cosmetic={},
                            full=SimpleNamespace(factions=[]))
    gone = focus_bypass.bypassed(ind, "GER", focus_bypass.from_world(world, "GER"))
    assert gone == {MAGINOT}
    block = {MAGINOT: {"cost": "4", "search_filters": "FOCUS_FILTER_ANNEXATION"}}
    pathchoice_tree = pathchoice._tree
    pathchoice._tree = lambda index, tag: (block, {})
    try:
        out = "\n".join(pathchoice.path_progress(ind, "GER", [], bypassed=gone))
    finally:
        pathchoice._tree = pathchoice_tree
    assert f"[{MAGINOT}]: bypassed now" in out and "takeable now" not in out

    watch = WorldWatch(tmp_path, None, "HAI", me="GER", index=ind,
                       focus_view=lambda ident, done, now: focus_info.view(ind, "GER", ident, done, now))
    watch._world = at_war_world()
    lines = watch.query("focus", None)["can_start"]
    assert [x for x in lines if "bypassed now" in x and x.startswith(MAGINOT)]
    assert not [x for x in lines if "bypassed now" in x and x.startswith(OTHER)]


def test_615_cosmetic_tags_are_read_from_the_countries_block():
    text = ('HOI4txt\ncountries={\n\tGER={\n\t\tcosmetic_tag=""\n\t}\n'
            '\tINS={\n\t\tcosmetic_tag="INS_UNION"\n\t}\n}\n')
    assert W.read_cosmetic(text) == {"INS": "INS_UNION"}
