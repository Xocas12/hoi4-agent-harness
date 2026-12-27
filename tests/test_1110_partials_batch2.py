"""#1110, partial rows batch 2 (#1051): focus progress and days left (G10), something new to take
wakes the planner (A20, A53), planes delivered (B16)."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import alerts as A
from hoi4_harness import hooks, mod_docs, picks, wing_watch
from hoi4_harness.adapters.logtail import LogTailAdapter
from hoi4_harness.observation.render import render_full
from hoi4_harness.responder import Responder
from test_851_picks import STAMP, _fresh, index, pick  # noqa: F401 - fixtures

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"


# --- G10: focus progress and days left --------------------------------------------------------------

def _focus_state(tmp_path, percent="35", focus="GER_oil"):
    day = "[10:00:00][1937.3.4.12]: "
    lines = [day + "LLMB|v5|state|date= 12:00, 4 March, 1937|tag=GER|pp=50|stab=60|ws=20|civ=30|mil=20"
                   "|doc=5|mp=100000|techs=40",
             day + f"LLMB|v5|focus|tag=GER|id={focus}",
             day + f"LLMB|v5|fprog|tag=GER|id={focus}|p={percent}"]
    path = tmp_path / "game.log"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return LogTailAdapter(path, country="GER").read_state()


def test_1110_g10_the_focus_line_says_how_far_the_running_focus_is(tmp_path):
    state = _focus_state(tmp_path)
    assert state.raw["focus_progress"]["percent"] == 35
    assert "Focus: GER_oil (about 35% done)" in render_full(state)
    state.focus_days_remaining = 46
    assert "Focus: GER_oil (about 35% done, 46d left)" in render_full(state)
    unexpanded = _focus_state(tmp_path, percent="[?llmb_fp]")
    assert "focus_progress" not in unexpanded.raw
    assert "Focus: GER_oil" in render_full(unexpanded) and "% done" not in render_full(unexpanded)


def test_1110_g10_days_left_come_from_todays_progress_and_the_tree(tmp_path, monkeypatch):
    from hoi4_harness import pathchoice
    from hoi4_harness.env import HOI4Env

    state = _focus_state(tmp_path)
    monkeypatch.setattr(pathchoice, "_tree", lambda idx, tag: ({"GER_oil": {"cost": 10}}, {}))
    owner = SimpleNamespace(index=object(), world=None, _focus_estimated=False)
    HOI4Env._focus_left(owner, state)
    assert state.focus_days_remaining == 46                   # 70 days x 65% left
    assert "Focus: GER_oil (about 35% done, 46d left)" in render_full(state)
    other = _focus_state(tmp_path, focus="GER_rhine")
    other.raw["focus_progress"]["id"] = "GER_oil"             # a line of another focus: not used
    HOI4Env._focus_left(SimpleNamespace(index=object(), world=None, _focus_estimated=False), other)
    assert other.focus_days_remaining is None


# --- A20, A53: something new to take wakes ----------------------------------------------------------

def _owner(tag="SWE"):
    return SimpleNamespace(tag=tag, interest=lambda: {tag}, _date=lambda: "1936-02-01",
                           _push=lambda *a, **k: None, _log=lambda *a: None)


def _end(n, pp=120.0, army=10.0):
    return STAMP + f"LLMB|v5|pickend|tag=SWE|n={n}|pp={pp}|army={army}|navy=0.000|air=5.000"


def _notes(lines):
    return [n for line in lines for n in hooks.notes(line, "SWE")]


def test_1110_a20_a53_a_new_pick_wakes_once_a_week_with_what_is_takeable(index):  # noqa: F811
    hooks.load()
    picks._INDEX[0] = index
    owner = _owner()
    _notes([pick("l", "war_economy", 0), pick("a", "SWE_per_edvin_skold", 1), _end(2, pp=80.0)])
    assert picks.detect(owner, [], "1936-02-01") == []              # the first run: nothing new
    _notes([pick("l", "war_economy", 1), pick("a", "SWE_per_edvin_skold", 1), _end(2, pp=160.0)])
    (wake,) = picks.detect(owner, [], "1936-02-02")
    assert wake.severity == A.WAKE and wake.kind == "pick_new_idea"
    assert wake.text == ("Alert strip: you can take something new: advisor SWE_per_edvin_skold, "
                         "law war_economy (look view=picks)")
    # within the week: one more becomes takeable, it waits; after the week it wakes alone
    _notes([pick("l", "war_economy", 1), pick("a", "SWE_per_edvin_skold", 1),
            pick("s", "bold_attack_spirit", 1), _end(3, pp=160.0, army=30.0)])
    assert picks.detect(owner, [], "1936-02-05") == []
    (later,) = picks.detect(owner, [], "1936-02-09")
    assert later.text == ("Alert strip: you can take something new (officer corps included): "
                          "spirit bold_attack_spirit (look view=picks)")


def test_1110_a20_what_is_no_longer_takeable_by_the_wake_is_dropped(index):  # noqa: F811
    hooks.load()
    picks._INDEX[0] = index
    owner = _owner()
    _notes([pick("l", "war_economy", 0), _end(1, pp=200.0)])
    _notes([pick("l", "war_economy", 1), _end(1, pp=200.0)])
    picks._WAKE["SWE"]["last"] = "1936-02-01"                         # a wake this week already
    _notes([pick("l", "war_economy", 0), _end(1, pp=200.0)])          # gone again before the week ends
    assert picks.detect(owner, [], "1936-02-10") == []


def test_1110_a20_the_responder_calls_the_picks_wake(index):  # noqa: F811
    hooks.load()
    picks._INDEX[0] = index
    _notes([pick("l", "war_economy", 0), _end(1, pp=200.0)])
    _notes([pick("l", "war_economy", 1), _end(1, pp=200.0)])
    owner = _owner()
    owner.news = SimpleNamespace(date="1936-02-02")
    got = [a for a in Responder.line_alerts(owner, []) if a.kind == "pick_new_idea"]
    assert [a.text for a in got] == ["Alert strip: you can take something new: law war_economy "
                                     "(look view=picks)"]


# --- B16: planes delivered ----------------------------------------------------------------------

def test_1110_b16_the_wings_line_is_written_and_passes_the_static_check():
    hooks.load()
    assert "wing_watch" in hooks.PLUGINS
    files = wing_watch.files(None, "GER", None, [])
    (rel, text), = files.items()
    assert rel == "common/on_actions/llmb_GER_wings_delivered.txt"
    assert "num_deployed_planes" in text and "tag = GER llm_bridge_is_harness = yes" in text
    assert mod_docs.check(MOD, extra=[(rel, text)]).missing == []
    assert wing_watch.files(None, "not a tag", None, []) == {}


def test_1110_b16_a_rise_is_a_note_naming_the_planes_and_the_total():
    owner = _owner("GER")
    line = "[10:00:00][1939.9.3.12]: LLMB|v5|wd|tag=GER|planes=1250|was=1150"
    (note,) = wing_watch.detect(owner, [line])
    assert note.severity == A.NOTE
    assert note.text == "100 planes delivered to the air force (now 1,250 deployed)"
    assert wing_watch.detect(owner, [line.replace("GER", "ITA")]) == []                # fog
    assert wing_watch.detect(owner, [line.replace("1250", "[?llmb_wd_now]")]) == []
    owner.news = SimpleNamespace(date="1939-09-03")
    got = [a for a in Responder.line_alerts(owner, [line]) if a.kind == "wings_delivered"]
    assert [a.text for a in got] == [note.text]
