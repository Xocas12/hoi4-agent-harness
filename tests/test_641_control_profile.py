"""#641: the control profile, one level per domain, and the old flags folded into it."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from hoi4_harness import cli, decisions, tools  # noqa: E402
from hoi4_harness import control_profile as CP  # noqa: E402

# --- (a) levels, presets, overrides ------------------------------------------------------------


def test_641a_every_preset_gives_every_domain_a_level_it_can_honour():
    assert set(CP.PRESETS) >= {"advisor", "general", "standard", "commander"}
    for name, levels in CP.PRESETS.items():
        assert set(levels) == set(CP.DOMAINS), name
        for domain, level in levels.items():
            assert level in CP.DOMAINS[domain].levels, (name, domain, level)
    advisor = CP.parse("advisor")
    assert [d for d in CP.DOMAINS if advisor.owns(d)] == ["strategy"]
    general = CP.parse("general")
    assert [d for d in CP.DOMAINS if general.owns(d)] == ["strategy", "fronts"]
    commander = CP.parse("commander")
    assert commander.level("micro") == "command" and commander.level("timing") == "command"
    assert all(commander.level(d) == CP.DOMAINS[d].levels[-1] for d in CP.DOMAINS)


def test_641a_a_level_a_domain_cannot_honour_is_refused_with_the_ones_it_has():
    with pytest.raises(CP.ControlError, match="strategy can be ai, steer, not command"):
        CP.parse("strategy=command")
    with pytest.raises(CP.ControlError, match="unit micro can be ai, command"):
        CP.parse("micro=steer")
    with pytest.raises(CP.ControlError, match="micro=command needs fronts=steer"):
        CP.parse("advisor,micro=command")
    with pytest.raises(CP.ControlError, match="unknown preset"):
        CP.parse("marshal")
    with pytest.raises(CP.ControlError, match="unknown domain"):
        CP.parse("weather=steer")


def test_641a_overrides_from_the_cli_and_from_a_json_file(tmp_path):
    p = CP.parse("general,micro=command,production=steer")
    assert p.preset == "general"
    assert (p.level("micro"), p.level("production"), p.level("focus")) == ("command", "steer", "ai")
    path = tmp_path / "c.json"
    path.write_text(json.dumps({"preset": "advisor", "levels": {"focus": "decide"},
                                "doctrines": "decide", "unproven": ["events"]}), encoding="utf-8")
    f = CP.resolve(control_file=path, environ={})
    assert (f.preset, f.level("focus"), f.level("doctrines"), f.level("events")) == \
        ("advisor", "decide", "decide", "ai")
    # --control over the file: pairs change one domain each, the file's other levels stand
    both = CP.resolve("events=command", control_file=path, environ={})
    assert both.level("events") == "command" and both.level("focus") == "decide"
    assert both.route_words() == ["events-unproven"]
    # the canonical text reads back to the same profile
    assert CP.parse(both.text()).levels == both.levels
    # the environment is the default when no flag is given
    assert CP.resolve(environ={CP.ENV: "commander"}).preset == "commander"
    assert CP.resolve(environ={}).preset == CP.DEFAULT_PRESET


def test_641a_the_cli_takes_control_and_control_file():
    parser = cli.build_parser()
    for sub in (["play-ai"], ["baked", "--tag", "GER", "--game-dir", "x"]):
        args = parser.parse_args([*sub, "--control", "general,micro=command",
                                  "--control-file", "p.json"])
        assert args.control == "general,micro=command" and args.control_file == "p.json"


# --- (b) the old flags are aliases ---------------------------------------------------------------

DECIDE_SPECS = [None, "", "events=game_ai,production=game_ai", "all=game_ai,focus=llm",
                "all=game_ai", "all=llm", "prototypes=game_ai"]
ROUTE_SPECS = [None, "production", "events,diplomacy", "production,fronts,events-unproven",
               "fronts-unpaired", "diplomacy-unproven"]


@pytest.mark.parametrize("spec", DECIDE_SPECS)
def test_641b_decide_gives_the_desk_settings_it_gave_before(spec):
    profile = CP.resolve(decide=spec, environ={})
    assert profile.decide() == decisions.parse(spec)
    # what play-ai passes each responder reads back to the same profile
    again = CP.resolve(profile.text(), None, decisions.text(profile.decide()),
                       ",".join(profile.route_words()), environ={})
    assert again.levels == profile.levels


def test_641b_decide_from_the_environment_as_before():
    env = {decisions.ENV: "events=game_ai"}
    assert CP.resolve(environ=env).decide() == decisions.parse("events=game_ai")
    with pytest.raises(CP.ControlError, match="--decide"):
        CP.resolve(decide="focus=maybe", environ={})


@pytest.mark.parametrize("route", ROUTE_SPECS)
def test_641b_command_route_gives_the_words_it_gave_before(route):
    # no route at all is the old play-ai only under ``standard``; the default is commander (#814)
    profile = CP.resolve("standard" if route is None else None, command_route=route, environ={})
    asked = sorted(w.strip() for w in (route or "").split(",") if w.strip())
    assert sorted(profile.route_words()) == asked
    # and the session's route words come from the profile
    args = type("A", (), {"command_route": route, "_profile": profile})()
    assert sorted(cli._asked_routes(args)) == asked


def test_641b_a_route_word_with_no_route_is_kept_for_the_log():
    profile = CP.resolve(command_route="politics,production", environ={})
    assert profile.route_words() == ["production"] and profile.unknown_routes == ("politics",)
    assert any("politics has no command route" in line for line in CP.describe(profile))


def test_641b_standard_is_what_play_ai_did_before():
    p = CP.resolve("standard", environ={})
    assert p.decide() == decisions.default()
    assert p.route_words() == []
    # command-only kinds need their domain at command, which standard is not: the raid commands
    # (#1023, raids=command) the project orders (#1020, #1292, projects=command),
    # answer_request (#1028, diplomacy=command), set_research (#1089, research=command), the
    # intelligence commands (#1075, intelligence=command) and the air and navy orders (#1084)
    # and set_template (#1233, templates=command) and trade_resource (#1244, trade=command)
    command_only = {"plan_raid", "launch_raid", "cancel_raid", "set_raid_risk",
                    "set_raid_auto_launch", *CP.DOMAINS["projects"].kinds["command"],
                    "answer_request", "set_research", *CP.DOMAINS["intelligence"].kinds["command"],
                    "wing_order", "fleet_order", "set_template", "trade_resource",
                    *CP.DOMAINS["production"].kinds["command"],
                    *CP.DOMAINS["micro"].kinds["command"]}      # #1383: army_plan
    assert p.offered_kinds() == (set(tools.kinds()) - command_only) | {"front_intent", "game_clock"}


# --- (c) every order and tool has a domain; ai gets none ----------------------------------------


def test_641c_every_order_kind_and_tool_belongs_to_a_domain():
    for kind in [*tools.kinds(), "front_intent", "game_clock"]:
        assert CP.Profile.kind_domains(kind), kind
    listed = {k for d in CP.DOMAINS.values() for ks in d.kinds.values() for k in ks}
    assert listed <= set(tools.kinds()) | set(CP.TOOLS), listed - set(tools.kinds())


def test_641c_a_domain_at_ai_gets_no_tool():
    profile = CP.parse("general")
    names = {s.name for s in tools.order_specs("GER", live=True, clock=True, profile=profile)}
    assert {"set_ai_directive", "set_front_order", "front_intent"} <= names
    assert not names & {"set_focus_path", "production_target", "answer_events", "set_doctrine",
                        "change_law", "game_clock", "steer_research"}
    rule = next(s for s in tools.order_specs("GER", live=True, profile=profile)
                if s.name == "add_rule")
    enum = set(rule.parameters["properties"]["do"]["items"]["properties"]["name"]["enum"])
    assert "set_ai_directive" in enum and "production_target" not in enum
    chat = {s.name for s in tools.chat_specs("GER", clock=True, profile=profile)}
    assert "game_clock" not in chat
    # without a profile nothing changes
    assert "production_target" in {s.name for s in tools.order_specs("GER", live=True)}


def test_641c_an_order_in_a_domain_at_ai_is_refused_by_the_tool_host():
    host = tools.ToolHost("GER", lambda tag, order: {"accepted": True, "lines": ["x = 1"]})
    host.profile = CP.parse("advisor")
    ok, text, _ = host.compile_order({"name": "production_target",
                                      "arguments": {"equipment": "infantry_equipment",
                                                    "factories": 5}})
    assert not ok and "production=ai" in text
    out = host.call("add_rule", {"id": "r1", "do": [{"name": "change_law",
                                                      "arguments": {"law": "war_economy"}}]})
    assert out.is_error and "politics=ai" in out.text and not host.staged
    assert host.call("front_intent", {"action": "list"}).is_error
    host.clock_fn = lambda args: (True, "ok")
    assert "timing=ai" in host.call("game_clock", {"action": "status"}).text
    # set_region_order belongs to the navy or the air force by its order
    host.profile = CP.parse("advisor,air=steer")
    assert CP.parse("advisor,air=steer").refusal("set_region_order", {"order": "dominate"})
    assert CP.parse("advisor,air=steer").refusal("set_region_order",
                                                 {"order": "air_superiority"}) is None
    ok, _t, _d = host.compile_order({"name": "set_ai_directive",
                                     "arguments": {"directive": "invade", "target": "POL"}})
    # the profile lets strategy orders through to the compiler (its own checks follow)
    assert "strategy=ai" not in _t


def test_641c_a_level_below_an_exact_order_names_the_level_it_needs():
    why = CP.parse("production=steer").refusal("add_production_line")
    assert why and "needs production=decide" in why


# --- (d) the prompt ---------------------------------------------------------------------------------


def test_641d_the_planner_prompt_says_what_the_llm_owns_and_what_the_ai_owns(tmp_path, monkeypatch):
    from test_baked_chat import World, quiet

    w = World(tmp_path, monkeypatch, person="HAI", llm=())
    r = w.responder("GER", quiet, profile=CP.parse("general"), base_ai="Expert AI 5.0")
    text = r.system_text("plan")
    assert "Who runs what (the general control profile)" in text
    assert "grand strategy (strategy=steer)" in text
    assert "battle plans and front allocation (fronts=steer)" in text
    assert "Expert AI 5.0 alone runs: national focus" in text
    assert "an order there is refused" in text
    assert r.plan_host.profile is r.chat_host.profile is not None
    plain = w.responder("SOV", quiet)
    assert "Who runs what" not in plain.system_text("plan")
