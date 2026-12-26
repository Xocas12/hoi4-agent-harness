"""#615 (rehearsal 10): the focus desk still offered focuses the game would not start, because
nothing judged a focus's ``available``. Live, GER_ascension_of_speer, GER_ascension_of_todt and
GER_reorganize_the_luftwaffe were picked, sat "not started" for 3 game days and were picked again.

Speer's condition opens with ``if = { limit = { is_ai = yes } NOT = { has_country_flag =
GER_speer_was_ascended_flag } }``: the 1939 start sets that flag, and a harness country is run by
the game's AI, so the game never starts it for us."""

from types import SimpleNamespace

from hoi4_harness import decisions, focus_bypass, focus_info
from hoi4_harness.identifiers import _focus
from hoi4_harness.world_public import Country, PublicWorld, parse

SPEER, LUFTWAFFE, OTHER = "GER_ascension_of_speer", "GER_reorganize_the_luftwaffe", "GER_dive_bombers"

#: vanilla 1.20 common/national_focus/germany.txt, GER_ascension_of_speer's available
SPEER_AVAILABLE = """
    if = {
        limit = { is_ai = yes }
        hidden_trigger = {
            NOT = { has_country_flag = GER_speer_was_ascended_flag } # Flag to prevent AI from taking it
        }
    }
    has_government = fascism
    NOT = { has_country_leader = { ruling_only = yes character = GER_albert_speer } }
    if = {
        limit = { has_country_flag = GER_inner_circle_event_pending_flag }
        NOT = { has_country_flag = GER_inner_circle_event_pending_flag }
    }
    GER_inner_circle_is_ascension_cd_over = yes
"""

LUFTWAFFE_AVAILABLE = """
    GER_hermann_goring = { is_air_chief = no }
    NOT = { has_completed_focus = GER_ascension_of_goring }
"""

FILE = f"""focus_tree = {{
    focus = {{ id = {SPEER} cost = 5 available = {{ {SPEER_AVAILABLE} }} }}
    focus = {{ id = {LUFTWAFFE} cost = 5 available = {{ {LUFTWAFFE_AVAILABLE} }} }}
    focus = {{ id = {OTHER} cost = 5 }}
}}
"""

#: vanilla common/scripted_triggers/GER_scripted_triggers.txt
SCRIPTED = """
GER_inner_circle_is_ascension_cd_over = {
    NOT = {
        has_country_flag = {
            flag = GER_inner_circle_cd_flag
            days < 175
        }
    }
}
"""


def index(tmp_path):
    (tmp_path / "germany.txt").write_text(FILE, encoding="utf-8")
    (tmp_path / "GER_scripted_triggers.txt").write_text(SCRIPTED, encoding="utf-8")
    focuses = {f.id: f for f in (_focus({"id": SPEER, "cost": "5"}),
                                 _focus({"id": LUFTWAFFE, "cost": "5"}),
                                 _focus({"id": OTHER, "cost": "5"}))}
    layered = {"common/national_focus": [tmp_path / "germany.txt"],
               "common/scripted_triggers": [tmp_path / "GER_scripted_triggers.txt"]}
    return SimpleNamespace(focuses_for=lambda tag: focuses, focus_name=lambda fid: fid,
                           playset=SimpleNamespace(layered=lambda folder: layered.get(folder, [])))


def world(flags=None, completed=(), party="fascism", date="1941.1.20.12") -> PublicWorld:
    out = PublicWorld(date=date, owners={1: "GER"})
    out.countries = {"GER": Country("GER", ruling_party=party, completed=list(completed),
                                    flags=dict(flags or {}))}
    return out


def facts(tmp_path, ai=True, **kwargs):
    return focus_bypass.from_public(world(**kwargs), "GER", ai=ai, index=index(tmp_path))


def available(tmp_path, fid):
    return focus_info.raw(index(tmp_path))[fid].available


def test_615_speer_fails_for_an_ai_run_country_with_the_ascended_flag(tmp_path):
    flags = {"GER_speer_was_ascended_flag": (1, "1939.8.14.12")}
    assert focus_bypass.fails(available(tmp_path, SPEER), facts(tmp_path, flags=flags))
    assert focus_bypass.unavailable(index(tmp_path), "GER", facts(tmp_path, flags=flags)) == {SPEER}


def test_615_speer_is_not_judged_failing_without_the_flag_or_for_a_country_not_known_ai(tmp_path):
    assert not focus_bypass.fails(available(tmp_path, SPEER), facts(tmp_path))
    flags = {"GER_speer_was_ascended_flag": (1, "1939.8.14.12")}
    # is_ai not known: the if's limit is judged both ways, and they disagree
    assert not focus_bypass.fails(available(tmp_path, SPEER), facts(tmp_path, ai=False, flags=flags))


def test_615_a_timed_flag_and_a_scripted_trigger_are_judged_by_the_flags_age(tmp_path):
    text = available(tmp_path, SPEER)
    recent = {"GER_inner_circle_cd_flag": (1, "1940.12.1.12")}       # 50 days before the save
    assert focus_bypass.fails(text, facts(tmp_path, flags=recent))
    old = {"GER_inner_circle_cd_flag": (1, "1940.1.1.12")}           # over 175 days
    assert not focus_bypass.fails(text, facts(tmp_path, flags=old))


def test_615_government_and_completed_focus_are_judged(tmp_path):
    assert focus_bypass.fails(available(tmp_path, SPEER), facts(tmp_path, party="democratic"))
    done = facts(tmp_path, completed=["GER_ascension_of_goring"])
    assert focus_bypass.fails(available(tmp_path, LUFTWAFFE), done)
    assert not focus_bypass.fails(available(tmp_path, LUFTWAFFE), facts(tmp_path))


def test_615_an_unjudged_condition_never_hides_a_focus(tmp_path):
    f = facts(tmp_path)
    assert not focus_bypass.fails("has_war_with_major = yes", f)
    assert not focus_bypass.fails("", f)
    assert not focus_bypass.fails("has_government = fascism has_stability > 0.5", f)
    assert focus_bypass.fails("has_government = communism has_stability > 0.5", f)
    assert not focus_bypass.fails("OR = { has_government = communism has_stability > 0.5 }", f)
    assert not focus_bypass.fails("has_government = communism ...", f)       # cut short
    # an if whose limit is unknown: both branches fail, so it fails either way
    assert focus_bypass.fails("if = { limit = { has_stability > 0.5 } has_government = communism }"
                              " else = { has_government = communism }", f)
    assert not focus_bypass.fails("if = { limit = { has_stability > 0.5 } has_government = communism }"
                                  " else = { has_government = fascism }", f)


def test_615_the_save_reader_keeps_country_flags_with_their_dates():
    text = ('HOI4txt\ndate="1941.9.14.20"\ncountries={\n\tGER={\n\t\tflags={\n'
            '\t\t\tGER_speer_was_ascended_flag={\n\t\t\t\tvalue=1\n\t\t\t\tdate="1939.8.14.12"\n'
            '\t\t\t\tdays=333\n\t\t\t}\n\t\t}\n\t}\n}\n')
    got = parse(text.encode())
    assert got.countries["GER"].flags == {"GER_speer_was_ascended_flag": (1, "1939.8.14.12")}


def desk_for(tmp_path, answers, shut):
    asked, delivered = [], []

    def ask(prompt):
        asked.append(prompt)
        return answers.pop(0) if answers else None

    def deliver(order):
        delivered.append(order)
        return SimpleNamespace(channel="live", ok=True, text="ok")

    desk = decisions.Desk("GER", decisions.parse("all=game_ai,focus=llm"), ask=ask, deliver=deliver,
                          index=index(tmp_path), run_dir=tmp_path, unavailable=shut)
    return desk, asked, delivered


def picks(delivered):
    return [o["arguments"]["focus"] for o in delivered if o["arguments"].get("focus")]


def test_615_the_desk_leaves_out_a_focus_whose_condition_fails_and_refuses_it(tmp_path):
    flags = {"GER_speer_was_ascended_flag": (1, "1939.8.14.12")}
    shut = lambda: focus_bypass.unavailable(index(tmp_path), "GER",  # noqa: E731
                                            facts(tmp_path, flags=flags))
    desk, asked, delivered = desk_for(tmp_path, [{"focus": SPEER}, {"focus": OTHER}], shut)
    desk.begin()
    desk.step()
    assert f"- {SPEER}" not in asked[0] and f"- {OTHER}" in asked[0]
    assert "condition (available) fails" in asked[0] and SPEER in asked[0]
    assert picks(delivered) == []                     # the model named it anyway: not posted
    desk.step()
    assert "cannot start now" in asked[1] and picks(delivered) == [OTHER]
