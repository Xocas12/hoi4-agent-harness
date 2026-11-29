"""A directive at a country that no longer exists is refused. Live 11-29 the model raised
prepare_war and then declare_war on AUS for 66 days after Anschluss had annexed it."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.adapters.mock import MockAdapter
from hoi4_harness.config import HarnessConfig
from hoi4_harness.env import HOI4Env
from hoi4_harness.types import ActionCall
from hoi4_harness.world import WorldObserver


def env_with(owners):
    config = HarnessConfig(operational_control="ai", dry_run=False, require_confirmation=False)
    env = HOI4Env(MockAdapter(country="GER"), config)
    env.reset()
    observer = WorldObserver("GER", None)
    world = SimpleNamespace(states={i: SimpleNamespace(owner=o) for i, o in enumerate(owners)})
    observer.refresh = lambda state: world
    env.world = observer
    return env


def test_a_directive_at_an_annexed_country_is_refused_and_not_tracked():
    env = env_with(["GER", "GER", "CZE"])
    result = env.act(ActionCall("set_ai_directive", {"directive": "declare_war", "target": "aus"}))
    assert not result.ok and result.error_kind == "invalid_args"
    assert "AUS owns no state in the newest save: it no longer exists" in result.message
    assert env.directives.standing == {}


def test_a_directive_at_a_country_that_exists_goes_through():
    env = env_with(["GER", "CZE"])
    assert env.act(ActionCall("set_ai_directive", {"directive": "prepare_war", "target": "CZE"})).ok


def test_without_a_save_nothing_is_refused_for_it():
    env = env_with([])
    assert env.act(ActionCall("set_ai_directive", {"directive": "prepare_war", "target": "AUS"})).ok


def test_the_refusal_says_how_to_remove_a_standing_directive_at_the_gone_country():
    env = env_with(["GER", "POL"])
    assert env.act(ActionCall("set_ai_directive", {"directive": "invade", "target": "POL"})).ok
    env.world.refresh = lambda state: SimpleNamespace(states={0: SimpleNamespace(owner="GER")})
    result = env.act(ActionCall("set_ai_directive", {"directive": "ignore", "target": "POL"}))
    assert not result.ok
    assert "Your standing invade POL is moot now; clear_ai_directives removes it" in result.message
