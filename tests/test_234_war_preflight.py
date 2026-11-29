"""Before a war directive: who the war brings in. Live 11-29 the model raised declare_war POL while
holding avoid_war FRA and avoid_war ENG; Poland's guarantees were in the save, shown nowhere, and
the war brought in 17 countries within the hour."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness.adapters.mock import MockAdapter
from hoi4_harness.config import HarnessConfig
from hoi4_harness.env import HOI4Env
from hoi4_harness.types import ActionCall
from hoi4_harness.world import WorldObserver


def env_with(defenders):
    config = HarnessConfig(operational_control="ai", dry_run=False, require_confirmation=False)
    env = HOI4Env(MockAdapter(country="GER"), config)
    env.reset()
    env.world = SimpleNamespace(defenders=lambda state, tag: defenders.get(tag))
    return env


def directive(env, kind, tag):
    return env.act(ActionCall("set_ai_directive", {"directive": kind, "target": tag}))


def test_a_war_directive_says_who_the_war_brings_in_and_which_avoid_war_it_breaks():
    env = env_with({"POL": {"guarantors": ["ENG", "FRA"], "faction": [], "faction_name": None},
                    "ENG": {"guarantors": [], "faction": [], "faction_name": None},
                    "FRA": {"guarantors": [], "faction": [], "faction_name": None}})
    assert directive(env, "avoid_war", "FRA").ok and directive(env, "avoid_war", "ENG").ok
    result = directive(env, "declare_war", "POL")
    assert result.ok
    assert "Before it starts: POL is guaranteed by ENG, FRA: a war on it brings them in." in result.message
    assert "You hold avoid_war ENG, FRA: that keeps the AI from declaring on them, not them " \
           "from joining" in result.message


def test_a_faction_is_named_and_a_lone_target_is_said_to_be_alone():
    env = env_with({"YUG": {"guarantors": ["ROM"], "faction": ["MEX"], "faction_name": "pan_american"},
                    "LUX": {"guarantors": [], "faction": [], "faction_name": None}})
    said = directive(env, "prepare_war", "YUG").message
    assert "YUG is guaranteed by ROM; in the faction pan_american with MEX" in said
    assert "LUX has no guarantor and no faction" in directive(env, "invade", "LUX").message


def test_other_directives_and_unknown_saves_get_no_note():
    env = env_with({"POL": {"guarantors": ["ENG"], "faction": [], "faction_name": None}})
    assert "Before it starts" not in directive(env, "befriend", "POL").message
    assert "Before it starts" not in directive(env, "declare_war", "SOV").message   # no save info


def test_the_observer_reads_guarantees_from_the_guarantors_blocks(tmp_path):
    save = tmp_path / "GER_1939_06_23_01.hoi4"
    save.write_text(
        'HOI4txt\nplayer="GER"\ndate="1939.6.23.1"\ncountries={\n'
        '\tENG={\n\t\tdiplomacy={\n\t\t\tactive_relations={\n\t\t\t\tPOL={\n'
        '\t\t\t\t\tguarantee={\n\t\t\t\t\t\tfirst="ENG"\n\t\t\t\t\t\tsecond="POL"\n'
        '\t\t\t\t\t}\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n'
        '\tPOL={\n\t\tcapital=10\n\t}\n}\n', encoding="utf-8")
    observer = WorldObserver("GER", tmp_path)
    world = SimpleNamespace(path=save, full=None)
    observer.refresh = lambda state: world
    observer._key = ("k",)
    assert observer.defenders(None, "pol") == {"guarantors": ["ENG"], "faction": [],
                                               "faction_name": None, "truce_until": None}
