"""#1596: the standard setup: who is in it, where it is written, what a person's helpers start with,
their models and time, and the Play window's two choices."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import cli, control_profile, play_model
from hoi4_harness import role_models as RM
from hoi4_harness.team import seat, wire
from hoi4_harness.team.roster import HEAD, PERSON, PRESET_FILE, deputy, from_data, parse
from team_world import TeamWorld

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def make(tmp_path, monkeypatch):
    made = []

    def go(scripts=None, **kw):
        made.append(TeamWorld(tmp_path, monkeypatch, scripts, **kw))
        return made[-1]

    yield go
    for t in made:
        t.r.close()


@pytest.fixture
def proven(monkeypatch):
    """Areas whose commands work in this game."""
    def go(*areas):
        monkeypatch.setattr(seat, "posts", lambda domain, unproven: domain in areas)
        monkeypatch.setattr(control_profile, "UNPROVEN", ())
        return control_profile.resolve(None, None, None, None, environ={})

    return go


def _data():
    return json.loads(PRESET_FILE.read_text(encoding="utf-8"))


# --- who runs what -------------------------------------------------------------------------------

def test_1596_standard_is_a_head_and_three_members():
    roster = parse("standard")
    of = {who: {a for a, x in roster.owners().items() if x == who} for who in [HEAD, *roster.names()]}
    assert of == {
        HEAD: {"strategy", "timing"},
        "war": {"fronts", "micro", "templates", "doctrines", "air", "raids", "navy", "intelligence"},
        "diplomat": {"diplomacy", "politics", "events", "focus"},
        "economy": {"production", "construction", "research", "trade", "projects"}}
    assert deputy(roster, ["economy", "war"]) == "war"       # the head's urgent news, when it is down


def test_1596_it_is_named_once_and_stands_alone():
    assert wire.teams(["GER=standard"], ["GER", "SOV"]) == {"GER": "standard"}
    with pytest.raises(ValueError, match="stands alone"):
        parse("standard,air")
    with pytest.raises(ValueError, match="stands alone"):
        parse("standard=air")


@pytest.mark.parametrize(("change", "words"), [
    (lambda d: d["members"][1]["areas"].append("air"), "air is given to both war and diplomat"),
    (lambda d: d["members"][0]["areas"].remove("navy"), "nobody is given navy"),
    (lambda d: d["head"].remove("timing"), "nobody is given timing"),
    (lambda d: d["members"][0]["areas"].append("timing"), "timing stays with the head"),
    (lambda d: d["members"][0]["areas"].append("weather"), "'weather' is not an area"),
    (lambda d: d["members"][2].update(name="war"), "war is named twice"),
    (lambda d: d["members"][2].update(model="gpt"), "model is plan or chat"),
])
def test_1596_a_setup_with_two_owners_of_an_area_or_none_is_refused(change, words):
    data = copy.deepcopy(_data()["team"])
    from_data(data)
    change(data)
    with pytest.raises(ValueError, match=words):
        from_data(data)


# --- models and time -----------------------------------------------------------------------------

def test_1596_who_decides_runs_on_the_planning_model_and_it_can_be_chosen():
    roster = parse("standard")
    got = wire.member_models(roster, "sonnet", "haiku", {})
    assert {n: RM.resolve(f"team_{n}", "sonnet", "haiku", got) for n in roster.names()} == dict.fromkeys(
        ["war", "diplomat", "economy"], "sonnet")
    assert RM.resolve("chat", "sonnet", "haiku", got) == "haiku"
    one = wire.member_models(roster, "sonnet", "haiku", {"team_economy": "haiku"})
    assert (one["team_economy"], one["team_war"]) == ("haiku", "sonnet")
    every = wire.member_models(roster, "sonnet", "haiku", {"team": "haiku"})
    assert RM.resolve("team_war", "sonnet", "haiku", every) == "haiku"
    # any other roster, or none, keeps what it had
    assert wire.member_models(parse("full"), "sonnet", "haiku", {"chat": "opus"}) == {"chat": "opus"}
    assert wire.member_models(None, "sonnet", "haiku", None) == {}


def test_1596_its_members_have_more_time_for_a_turn_and_others_what_they_had(make):
    from hoi4_harness.team.lane import DEADLINE_S

    t = make(spec="standard")
    assert {lane.deadline_s for lane in t.crew.lanes.values()} == {240}
    assert t.crew.title("war") == "the chief of the armed forces"
    t.r.close()
    assert {lane.deadline_s for lane in make(spec="full").crew.lanes.values()} == {DEADLINE_S}


def test_1596_the_diplomat_knows_who_writes_the_chat(make):
    from hoi4_harness.team.prompts import member_text

    t = make(spec="standard")
    assert "You do not write the country's chat" in member_text(t.crew, "diplomat")
    assert "You do not write the country's chat" not in member_text(t.crew, "war")


def test_1596_news_goes_to_the_member_that_runs_its_area(make):
    from team_world import BOMBED

    t = make(spec="standard")
    t.tick()
    t.asked.clear()
    t.r.queue_plan("something happened in the game: bombs", alerts=[BOMBED])
    t.tick(days=40)
    assert "war" in t.asked and HEAD not in t.asked


# --- a person's helpers --------------------------------------------------------------------------

def test_1596_standard_helpers_when_everything_can_run(proven):
    profile = proven(*control_profile.DOMAINS)
    assert wire.delegates("standard", profile, True) == "standard"
    roster = parse("standard", PERSON)
    seat.fit(roster, (), profile, True)
    owners = roster.owners()
    assert roster.names() == ["air", "navy", "intelligence", "economy"]
    assert {a for a, who in owners.items() if who == PERSON} == {
        "strategy", "timing", "fronts", "micro", "templates", "doctrines", "raids", "diplomacy", "politics",
        "events", "focus"}


def test_1596_a_helper_that_cannot_run_yet_is_left_out_and_said(proven):
    profile, said = proven("intelligence"), []
    assert wire.delegates("standard", profile, True, said.append) == "standard"
    assert any("Navy: not available yet" in x for x in said) and any("Air force" in x for x in said)
    args = cli.build_parser().parse_args(["baked", "--tag", "ENG", "--game-dir", ".",
                                          "--delegate", "standard"])
    args._profile = seat.profile_for(profile)
    roster, _options = wire.setup(args, "ENG", said.append, dll=True)
    assert {m.name: m.areas for m in roster.members.values()} == {
        "intelligence": ("intelligence",), "economy": ("construction",)}
    assert roster.members["economy"].model == "plan"
    assert "standard" not in roster.text()          # the notes on disk say which areas, not the name
    with pytest.raises(ValueError, match="Navy"):   # a part named by itself is still refused
        wire.delegates("navy", profile, True)


def test_1596_the_person_takes_a_helpers_area_back(make):
    t = make(spec="standard", seat=PERSON, person="GER")
    assert t.crew.state.owner("navy") == "navy"
    assert t.crew.take_back(["navy"])["areas"] == ["navy"]
    assert t.crew.state.owner("navy") == PERSON and t.crew.lanes["navy"].closed
    assert t.crew.state.owner("production") == "economy"


# --- the Play window -----------------------------------------------------------------------------

def test_1596_the_windows_two_choices(monkeypatch):
    rows = [seat.Area(a, a, a in ("construction", "intelligence", "politics"), "")
            for a in control_profile.DOMAINS if a != "micro"]
    monkeypatch.setattr(play_model, "delegable", lambda direct=True: rows)
    assert [w for _v, w in play_model.TEAM] == ["One model", "Standard team"]
    helpers = play_model.standard_helpers(rows)
    assert sorted(helpers) == ["construction", "intelligence"]
    words = [play_model.own_words(x, rows) for x in ([], helpers, ["politics"])]
    assert words == list(play_model.OWN)

    def line(**kw):
        return play_model.argv(play_model.Choices(me="POL", ais=["GER"], **kw))

    assert line() == ["play-ai", "--me", "POL", "--ai", "GER"]
    assert line(team=True)[5:] == ["--team", "standard"]
    assert line(delegate=helpers)[5:] == ["--delegate", "standard"]
    assert line(delegate=["politics", *helpers])[-1].startswith("intelligence,politics=politics")


# --- the replay behind the figures in docs/team-play.md --------------------------------------------

def test_1596_the_replay_counts_turns_of_a_finished_session(capsys):
    spec = importlib.util.spec_from_file_location("team_replay", ROOT / "scripts" / "team_replay.py")
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    session = ROOT / "tests" / "fixtures" / "v1_van_b_outage" / "session" / "play-none-vs-ger-sov-eng-fra"
    assert replay.main([str(session)]) == 0
    out = capsys.readouterr().out
    assert "4 standard, 0 on one model" in out
    # one slot, two turns at the same moment: the second waits for the first
    one = SimpleNamespace(seconds=[10.0], turns=lambda spec, most: [(0.0, HEAD, False), (0.0, "war", False),
                                                             (0.0, "economy", True)])
    got = replay.on_slots({"GER": one}, {"GER": "standard"}, 1, 20.0)
    assert got == {"use": 1.0, "waited": 0.5, "p90": 10.0}
