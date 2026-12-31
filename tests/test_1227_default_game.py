"""#1227: a game started with no control flag (commander, micro=ai, nothing unproven) offers the LLM
the spy orders and posts them, with the shipped layouts."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    airnavy_cmd,
    cli,
    control_profile,
    country_index,
    espionage,
    live_routes,
    person_requests,
    projects_raids,
    spycmd,
    tools,
)
from hoi4_harness.baked import Delivery
from test_1075_intelligence_orders import INDEXES, Game, index, order, remember  # noqa: F401


@pytest.fixture
def default_game(tmp_path, index, monkeypatch):  # noqa: F811
    """The session play-ai builds from no flags at all, on a stand-in for the game."""
    monkeypatch.delenv(control_profile.ENV, raising=False)
    for module in (airnavy_cmd, person_requests, projects_raids):
        monkeypatch.setattr(module, "ROUTED", set())
    monkeypatch.setattr(airnavy_cmd, "BOOKS", {})
    monkeypatch.setattr(country_index, "for_session", lambda *a, **k: lambda: dict(INDEXES))
    monkeypatch.setattr(spycmd.Holder, "start", lambda self: None)      # its thread; beaten by hand
    (tmp_path / "save games").mkdir()
    game = Game(tmp_path / "save games")
    link = SimpleNamespace(channel=lambda: game, dll=Path("x.dll"), error="")
    monkeypatch.setattr(cli, "_command_link", lambda *a: link)
    args = SimpleNamespace(game_dir=str(tmp_path))
    profile = cli._control_profile(args)
    assert (profile.preset, profile.level("micro"), profile.unproven) == ("commander", "ai", frozenset())
    delivery, said = Delivery("GER", None, enabled=False, queue=False), []
    cli._command_routes(args, "GER", delivery, index, tmp_path, tmp_path, said.append)
    return game, delivery, said, profile


def test_1227_a_default_game_offers_and_posts_the_spy_orders(default_game):
    game, delivery, said, profile = default_game
    assert set(spycmd.ORDERS) <= set(delivery.command_routes) and "GER" in espionage.ROUTED
    assert not live_routes.hidden(spycmd.ORDERS)
    specs = {spec.name: spec for spec in tools.order_specs("GER", live=True, profile=profile)}
    assert set(spycmd.ORDERS) <= set(specs), said
    actions = specs["run_agency"].parameters["properties"]["action"]["enum"]
    assert {"found", "queue_upgrade", "become_spy_master", "ask_for_spy_master", "take_faction_post",
            "ask_for_faction_post", "operations_priority"} <= set(actions)
    assert {"appoint_post_advisor", "leave_faction_post"} <= set(actions)       # P8ADV, P8ADV2
    route = delivery.command_routes["run_agency"]
    route._clock, route._sleep = game.clock, lambda s: None
    for name, args, command in (
            ("run_agency", dict(action="queue_upgrade", upgrade="upgrade_passive_defense"),
             "CIntelligenceAgencyQueueUpgradeCommand"),
            ("hire_operative", dict(operative=200), "CRecruitOperativeCommand"),
            ("run_decryption", dict(target="SWE", action="start"), "CStartStopDecryptionCommand")):
        got = delivery.command_routes[name](order(name, **args))
        assert got.ok and game.posted[-1][0] == command, got.text
    assert route.holder.beat() and game.holds == [spycmd.HOLD_S]
