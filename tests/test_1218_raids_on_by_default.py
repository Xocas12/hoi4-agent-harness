"""#1218: raids and nuclear strikes on by default once launch and the raid AI hold passed live.
The evidence check fails until the rig pass's lines are filled in, so this cannot merge before
the pass."""

from __future__ import annotations

from pathlib import Path

from hoi4_harness import cmdchannel
from hoi4_harness import control_profile as CP

ROOT = Path(__file__).resolve().parents[1]
LAY = cmdchannel.load_layouts()


def test_1218_launch_and_the_raid_ai_hold_are_confirmed_with_the_rig_pass():
    launch, hold = LAY["commands"]["CExecuteRaidCommand"], LAY["call_holds"]["raids"]
    for what in (launch, hold):
        assert what["status"] == "confirmed"
        assert "Confirmed in the rig on" in what["evidence"]
        assert "TO FILL" not in what["evidence"], "fill in the rig pass's evidence first"


def test_1218_the_default_profile_posts_raids_with_no_unproven_word():
    assert "raids" not in CP.UNPROVEN and "raids" in CP.PROVEN
    commander = CP.resolve(environ={})
    assert commander.level("raids") == CP.COMMAND
    assert commander.route_gap("raids", dll=True) == ""
    assert CP.DOMAINS["raids"].does[CP.COMMAND] in commander.prompt_text(dll=True)
    r = cmdchannel.recipe_for("CExecuteRaidCommand", raid_type=84, raid_id=442)
    assert r.ctor_rva == 0x1bcccd0
    h = cmdchannel.call_hold("raids", 5, 180)
    assert h.flags == cmdchannel.FLAG_CALL_HOLD


def test_1218_an_older_spec_naming_unproven_raids_is_still_taken():
    assert "raids" in CP.parse("commander,unproven=raids").unproven


def test_1218_the_raid_ai_hold_is_registered_for_every_country_raiding_by_command():
    text = (ROOT / "src/hoi4_harness/cli.py").read_text(encoding="utf-8")
    at = text.find("deskcmd.RAID_HOLDS[tag.upper()] = route.keep_hold")
    assert at > 0
    assert 'if unproven["raids"]:' not in text[at - 400:at]


def test_1218_a_default_game_offers_and_posts_plan_launch_and_cancel(tmp_path, monkeypatch):
    """The first launch of raid 549 (NB, USA) failed here: a default game (commander, micro=ai,
    no unproven= word) refused cancel_raid because the route wanted raids-unproven. Built the way
    play-ai builds it, the route must offer plan, launch and cancel and post each one."""
    from types import SimpleNamespace

    import test_1023_raid_orders as T
    from hoi4_harness import (
        airnavy_cmd,
        cli,
        deskcmd,
        espionage,
        live_routes,
        person_requests,
        projects_raids,
        spycmd,
    )
    Delivery = T.Delivery

    monkeypatch.setattr(projects_raids, "ROUTED", set())
    # cli marks each country it routes by command; the spy, air/navy and request marks go too
    monkeypatch.setattr(espionage, "ROUTED", set())
    monkeypatch.setattr(airnavy_cmd, "ROUTED", set())
    monkeypatch.setattr(person_requests, "ROUTED", set())
    monkeypatch.setattr(live_routes, "_COMMAND", set())
    # the routes cli builds take kinds out of the offer; none of that may outlive this test
    monkeypatch.setattr(live_routes, "_REPLACED", {})
    monkeypatch.setattr(live_routes, "_VALUES", {})
    # spies are on by default too (#1227): their hold thread is not started here
    monkeypatch.setattr(spycmd.Holder, "start", lambda self: None)
    game_root = tmp_path / "g"
    game_root.mkdir()
    for rel, text in T.FILES.items():
        path = game_root / "game" / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    T.write_raid_map(game_root / "game")
    index = T.IdentifierIndex.build(T.Playset.from_paths(game_root / "game"))
    game = T.Game(tmp_path)
    profile = CP.parse("commander,micro=ai")
    assert profile.unproven == frozenset() and profile.level("raids") == CP.COMMAND
    link = SimpleNamespace(channel=lambda: game, dll=Path("x.dll"))
    monkeypatch.setattr(cli, "_command_link", lambda args, run_dir, user, say: link)
    delivery = Delivery("GER", None, enabled=False, queue=False)
    args = SimpleNamespace(game_dir=str(tmp_path), _profile=profile, command_route=None)
    said: list[str] = []
    cli._command_routes(args, "GER", delivery, index, tmp_path, tmp_path, said.append)
    route = delivery.command_routes["plan_raid"]
    assert isinstance(route, deskcmd.RaidRoute) and route.unproven is False
    kinds = ("plan_raid", "launch_raid", "cancel_raid")
    assert all(delivery.command_routes[k] is route for k in kinds)
    # offered: none of the three is taken out as not postable, and each is live
    assert not set(kinds) & set(live_routes.offer_only_postable(delivery.command_routes))
    assert all(route.offers(k) and live_routes.is_live(k) for k in kinds)
    # posted, against the shipped layouts, with the test game standing in for the DLL
    route.autosave, route.indexes = game.autosave, lambda: dict(T.INDEXES)
    route._clock, route._sleep = game.clock, (lambda s: None)
    got = route(T.order("plan_raid", type="nuclear_strike", target_province=21, air_wing=30))
    assert got.ok, got.text
    got = route(T.order("launch_raid", raid=500))
    assert got.ok, got.text
    got = route(T.order("cancel_raid", raid=501))
    assert got.ok, got.text
    assert [name for name, _r in game.posted] == [T.CREATE, T.LAUNCH, T.CANCEL]
