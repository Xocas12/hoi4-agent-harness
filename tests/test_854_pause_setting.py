"""#854: pausing is one setting. ``pause=auto|off|urgent|own|all|slow`` (control profile, --pause,
HOI4_CONTROL, the control file) says what the harness holds the clock for, and with the
``timing`` domain what the LLM's game_clock may do. With a person in the game and no setting,
nobody pauses it."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from hoi4_harness import alerts, cli, clock, pace, pausing, play_session
from hoi4_harness import control_profile as CP
from hoi4_harness import perception as P
from hoi4_harness.clock import Clock, ClockHold, ClockTool
from hoi4_harness.pace import PacedHold
from test_481_clock_hold import FakeGame, Timer, _baked_args, _host, channel
from test_818_nuke_visibility import DROP


def _setup(tmp_path, person, **kw):
    owner = kw.pop("clock", None)
    args = _baked_args(tmp_path, **kw)
    args.clock = owner
    return cli._clock_setup(args, "GER", person, tmp_path, tmp_path, lambda s: None)


# --- the setting, wherever it is said --------------------------------------------------------------

def test_854_pause_is_a_profile_option_in_control_env_and_file(tmp_path):
    assert CP.parse("commander").pause == "auto"
    p = CP.parse("commander,pause=own")
    assert p.pause == "own" and "pause=own" in p.text()
    assert CP.parse(p.text()) == p                                        # reads back
    assert "pause=" not in CP.parse("commander").text()                   # auto is not written
    assert CP.resolve(environ={CP.ENV: "pause=urgent"}).pause == "urgent"  # HOI4_CONTROL
    assert CP.parse("standard,pause=pause").pause == "all"                # the old word
    path = tmp_path / "control.json"
    path.write_text(json.dumps({"preset": "general", "pause": "off"}), encoding="utf-8")
    assert CP.load_file(path).pause == "off"
    # --control over a file keeps the file's pause unless it says its own
    assert CP.resolve("micro=ai", path, environ={}).pause == "off"
    assert CP.resolve("micro=ai,pause=all", path, environ={}).pause == "all"
    CP.save(tmp_path / "run", CP.parse("commander,pause=own"))
    assert CP.load_file(tmp_path / "run" / CP.FILE_NAME).pause == "own"
    with pytest.raises(CP.ControlError, match="pause"):
        CP.parse("commander,pause=sometimes")


def test_854_timing_steer_offers_the_clock_for_speed_only():
    p = CP.parse("commander,timing=steer")
    assert p.level("timing") == "steer" and p.tool_offered("game_clock")
    assert not CP.parse("commander,timing=ai").tool_offered("game_clock")
    assert pausing.tool("urgent", False, "steer") == pausing.TOOL_SPEED
    assert pausing.tool("urgent", False, "command") == pausing.TOOL_FULL
    assert pausing.tool("urgent", False, "ai") == pausing.TOOL_NONE


def test_854_the_truth_table_of_the_setting():
    # auto: off with a person in the game (and no clock tool), urgent without
    assert (pausing.hold_mode("auto", True), pausing.tool("auto", True, "command")) == ("off", "none")
    assert (pausing.hold_mode("auto", False), pausing.tool("auto", False, "command")) == ("urgent", "full")
    # off: nobody pauses, the speed may still be set
    assert (pausing.hold_mode("off", False), pausing.tool("off", False, "command")) == ("off", "speed")
    assert pausing.hold_mode("own", True) == "own" and pausing.hold_mode("all", True) == "pause"
    assert pausing.hold_mode("slow", False) == "slow"
    # said explicitly, it holds with a person in the game too
    assert pausing.hold_mode("urgent", True) == "urgent" and pausing.tool("urgent", True) == "full"


def test_854_flags_parse_and_the_cli_flag_beats_the_profile():
    parser = cli.build_parser()
    for sub in (["play-ai", "--me", "HAI", "--ai", "GER"], ["baked", "--tag", "GER", "--game-dir", "x"]):
        args = parser.parse_args(sub + ["--pause", "own"])
        assert args.pause == "own" and pausing.setting(args) == "own"
        args = parser.parse_args(sub + ["--clock-hold", "pause"])
        assert pausing.setting(args) == "all"                               # the older name
        args = parser.parse_args(sub)
        assert pausing.setting(args, CP.parse("commander,pause=off")) == "off"
        assert pausing.setting(args) == "auto"
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--pause", "urgent"])
    assert pausing.setting(args, CP.parse("commander,pause=off")) == "urgent"
    with pytest.raises(SystemExit):
        parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--pause", "sometimes"])


def test_854_control_prints_the_setting(capsys, monkeypatch):
    monkeypatch.delenv(CP.ENV, raising=False)
    parser = cli.build_parser()
    args = parser.parse_args(["control", "--control", "commander", "--user-dir", "."])
    assert cli.cmd_control(args) == 0
    out = capsys.readouterr().out
    assert "pause=auto (the default)" in out
    assert "no person in the game: the harness holds the clock only for an urgent alert" in out
    assert "a person playing: the harness never holds the clock; the LLM has no game_clock tool" in out
    args = parser.parse_args(["control", "--control", "commander,timing=steer", "--pause", "own",
                              "--json"])
    assert cli.cmd_control(args) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["pause"] == "own"
    assert data["pausing"]["person"] == {"harness_hold": "own", "llm_clock": "speed"}


# --- the clock holds obey it -----------------------------------------------------------------------

def test_854_a_person_playing_and_the_default_means_no_pause_even_with_the_harness_clock(tmp_path):
    held = _setup(tmp_path, "HAI", clock="harness")                 # the owner's game of 12-27
    assert held.plan is None and getattr(held, "urgent", None) is None
    assert held.tool is None and held.desk() is None
    # the control: nobody in the game, the same default holds for urgent wakes
    alone = _setup(tmp_path, None)
    assert isinstance(alone.plan, PacedHold) and alone.plan.scope == "urgent"
    assert isinstance(alone.tool, ClockTool) and alone.tool.allow == "full"


def test_854_a_person_can_still_ask_for_holds(tmp_path):
    held = _setup(tmp_path, "HAI", clock="harness", pause="urgent")
    assert isinstance(held.plan, PacedHold) and isinstance(held.urgent, PacedHold)
    own = _setup(tmp_path, "HAI", clock="harness", pause="own")
    assert own.plan.scope == own.urgent.scope == "own"
    every = _setup(tmp_path, "HAI", clock="harness", clock_hold="pause")
    assert isinstance(every.plan, ClockHold) and not isinstance(every.plan, PacedHold)
    off = _setup(tmp_path, None, pause="off")
    assert off.plan is None and off.tool.allow == "speed"


def test_854_the_profile_pause_reaches_the_responders_clock(tmp_path):
    args = _baked_args(tmp_path)
    args._profile = CP.parse("commander,pause=own,timing=steer")
    held = cli._clock_setup(args, "GER", None, tmp_path, tmp_path, lambda s: None)
    assert held.plan.scope == "own" and held.tool.allow == "speed"


def _ally_nuke() -> alerts.Alert:
    """What GER is told when USA bombs Japan, GER's ally. (Before #937 the person's bomb on anyone
    was urgent; now a bomb is urgent on us or an ally.)"""
    p = P.Perception(None, "GER")
    p.set_interest(lambda: {"USA"})
    p.ledger.allies["JAP"] = "1941-12-07"
    p.feed([DROP])
    got = [a for a in p.take() if a.kind == "nuke"]
    assert got and got[0].severity == alerts.URGENT
    return got[0]


def _own_nuke() -> alerts.Alert:
    p = P.Perception(None, "JAP")
    p.feed([DROP])
    return p.take()[0]


def test_854_alerts_say_whether_they_are_about_the_country_itself():
    assert _ally_nuke().own is False
    assert _own_nuke().own is True and _own_nuke().severity == alerts.URGENT


def _paced(tmp_path, game, scope, name="ger-urgent"):
    return PacedHold(Clock(channel(game), clock.HARNESS), name, tmp_path / "clock",
                     scope=scope, timer=Timer)


def test_854_urgent_holds_for_any_urgent_alert_and_own_only_for_its_own(tmp_path):
    ally, own = _ally_nuke(), _own_nuke()
    game = FakeGame()
    urgent = _paced(tmp_path / "a", game, "urgent")
    assert pace.urgent_for(urgent, [ally]) and pace.urgent_for(urgent, [own])
    assert pace.begin(urgent, "ally nuke", urgent=pace.urgent_for(urgent, [ally]))
    assert game.paused
    urgent.end()
    assert not game.paused

    game = FakeGame()
    mine = _paced(tmp_path / "b", game, "own")
    assert not pace.urgent_for(mine, [ally]) and pace.urgent_for(mine, [own, ally])
    assert not pace.begin(mine, "ally nuke", urgent=pace.urgent_for(mine, [ally]))
    assert not game.paused                                          # the person's game runs on
    assert pace.begin(mine, "our nuke", urgent=pace.urgent_for(mine, [own]))
    assert game.paused
    mine.end()


def test_854_the_responder_and_the_urgent_lane_ask_the_hold_with_the_alerts(tmp_path):
    from hoi4_harness import urgent_lane
    from hoi4_harness.responder import Responder

    ally = _ally_nuke()
    game = FakeGame()
    hold = _paced(tmp_path, game, "own")
    r = Responder.__new__(Responder)
    r.urgent, r.urgent_hold, r.clock_hold = object(), hold, None
    assert r._holds_for([ally]) is False and r._holds_for([_own_nuke()]) is True
    # the lane makes the ally's urgent turn with the game running, and says so in its prompt
    lane = urgent_lane.Lane(SimpleNamespace(mark=lambda *a, **k: None, tag="GER",
                                            plan={"summary": ""}, _date=lambda: "1945-08-06"),
                            None, None, hold)
    lane._turn = lambda job: "made"
    assert lane.turn(urgent_lane.UrgentJob(["nuke"], [ally])) == "made"
    assert not game.paused
    text = lane.prompt(urgent_lane.UrgentJob(["nuke"], [ally]), "1945-08-06", "", "")
    assert "The game is running" in text


# --- the LLM's clock tool obeys it -----------------------------------------------------------------

def test_854_the_llm_clock_tool_is_refused_a_pause_it_is_not_allowed(tmp_path):
    game = FakeGame(speed=2)
    tool = ClockTool(Clock(channel(game), clock.HARNESS), "GER", tmp_path / "clock", allow="speed",
                     why_not_pause="pausing is not yours in this game (pause=off)",
                     hold_cls=lambda *a, **kw: ClockHold(*a, timer=Timer, **kw))
    host = _host(tool.call)
    out = host.call("game_clock", {"action": "pause", "seconds": 30})
    assert out.is_error and "pause=off" in out.text and not game.paused
    assert host.call("game_clock", {"action": "resume"}).is_error
    assert not host.call("game_clock", {"action": "set_speed", "speed": 5}).is_error and game.speed == 4
    assert not host.call("game_clock", {"action": "status"}).is_error
    # the control: allowed, the same call pauses
    full = ClockTool(Clock(channel(game), clock.HARNESS), "GER", tmp_path / "clock2",
                     hold_cls=lambda *a, **kw: ClockHold(*a, timer=Timer, **kw))
    assert full.call({"action": "pause", "seconds": 30})[0] and game.paused


def test_854_play_ai_hands_the_setting_to_every_responder(tmp_path):
    from test_688_flag_handoff import _responder_argvs, _value

    for argv in _responder_argvs(tmp_path, clock_owner="harness", clock_hold="off",
                                 pause="auto").values():
        assert _value(argv, "--clock-hold") == "auto"     # the responder resolves it with its person


def test_854_play_session_records_the_setting(tmp_path):
    import inspect

    assert '"pause": self.pause' in inspect.getsource(play_session.Session)
