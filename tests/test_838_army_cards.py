"""#838: the army cards, live. The mod logs one line per army leader with the game's unit-leader
variables (planning bonus, entrenchment, combat progress, acclimatisation, divisions in combat)
and the command power; the ``army_cards`` view joins them with the save's armies, commanders,
traits and the organisation, strength and supply of each army's divisions; the war block of every
prompt names the armies in combat.

The save is test_448's SWE 1937 fixture (theatres with "1st Army" under Archibald Douglas and
"Army Group North" under Olof Thornell, divisions 604 and 605 in the 1st Army)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import army_cards, hooks, mod_docs, responder, war_ledger
from test_448_own_screens import ctx, index  # noqa: F401 - the fixtures

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
EFFECT = "common/scripted_effects/llm_bridge_armies_live.txt"
ON_ACTIONS = "common/on_actions/llm_bridge_armies_live_on_actions.txt"

STAMP = "[20:17:30][1937.05.02.12][effect.cpp:1]: "
DOUGLAS = (STAMP + "LLMB|v5|al|tag=SWE|kind=1|name=Archibald Douglas|skill=3|units=2|fight=1|off=1|def=0|"
           "river=0|plan=0.62|ent=0.31|cmb=0.55|offs=0.55|defs=0.000|ready=0.9|plans=1|cold=0.25|"
           "coldn=2|hot=0|hotn=0|atk=3|dfn=2|pln=4|log=3")
THORNELL = (STAMP + "LLMB|v5|al|tag=SWE|kind=2|name=Olof Thörnell|skill=4|units=3|fight=0|off=0|def=0|"
            "river=0|plan=0.1|ent=0.8|cmb=0|offs=0|defs=0|ready=1|plans=1|cold=0|coldn=0|hot=0|hotn=0|"
            "atk=4|dfn=4|pln=3|log=2")
END = STAMP + "LLMB|v5|alend|tag=SWE|n=2|cp=63.2|cpd=1.4|date=12:00, 2 May, 1937"


@pytest.fixture(autouse=True)
def _fresh():
    army_cards.reset()
    yield
    army_cards.reset()


def feed(*lines: str) -> None:
    for line in lines:
        hooks.notes(line, "SWE")


def test_838_the_mod_logs_every_army_leaders_card_once_a_day_and_passes_the_static_check():
    text = (MOD / EFFECT).read_text(encoding="utf-8")
    for var in ("avg_unit_planning_ratio", "avg_unit_entrenchment_ratio", "avg_combat_status",
                "avg_units_acclimation@cold_climate", "num_units_in_combat", "unit_ratio_ready_for_plan",
                "skill_level", "command_power", "command_power_daily"):
        assert var in text, var
    assert "every_army_leader" in text and "is_leading_army_group = yes" in text
    on_actions = (MOD / ON_ACTIONS).read_text(encoding="utf-8")
    assert "on_daily" in on_actions and "llm_bridge_emit_armies = yes" in on_actions
    assert "llm_bridge_is_harness = yes" in on_actions
    checker = mod_docs.check(MOD)
    mine = [m for m in checker.missing if "armies_live" in str(m[0])]
    assert mine == [], mine
    # nothing a player would see: log lines and temp variables only
    for word in ("country_event", "add_", "set_variable", "custom_effect_tooltip"):
        body = text.split("llm_bridge_emit_armies = {", 1)[1]
        assert word not in body.replace("add_to_temp_variable", ""), word


def test_838_a_run_is_kept_only_when_the_end_line_counts_every_army_line():
    feed(DOUGLAS, END)                               # one of two lines: a run read in half
    assert army_cards.cards_for("SWE").runs == 0
    feed(DOUGLAS, THORNELL, END)
    cards = army_cards.cards_for("SWE")
    assert cards.runs == 1 and cards.date == "1937-05-02" and cards.command_power == 63.2
    feed(DOUGLAS.replace("Archibald Douglas", "[THIS.GetName]"), THORNELL, END)
    assert army_cards.cards_for("SWE").runs == 1     # an unexpanded token drops the line, so the run
    other = army_cards.cards_for("GER")
    assert other.runs == 0                           # another country's lines are not ours


def test_838_the_reading_is_what_the_card_shows():
    row = army_cards.parse_line(DOUGLAS)
    card = army_cards.reading(row)
    assert card["planning_bonus_pct"] == 62 and card["entrenchment_pct"] == 31
    assert card["combat_progress_pct"] == 55 and card["attack_progress_pct"] == 55
    assert "defence_progress_pct" not in card        # no division defending
    assert card["in_combat"] == 1 and card["divisions"] == 2
    assert card["cold_acclimatisation_pct"] == 25 and "hot_acclimatisation_pct" not in card
    assert card["leader_levels"] == {"skill": 3, "attack": 3, "defence": 2, "planning": 4, "logistics": 3}
    quiet = army_cards.reading(army_cards.parse_line(THORNELL))
    assert quiet["leads"] == "army group" and "combat_progress_pct" not in quiet


def test_838_the_view_joins_the_live_cards_with_the_saves_armies(ctx):  # noqa: F811
    feed(DOUGLAS, THORNELL, END)
    hooks.load()
    out = hooks.VIEWS["army_cards"].fn(ctx, None)
    json.dumps(out)
    by_name = {a["name"]: a for a in out["armies"]}
    first = by_name["1st Army"]
    assert first["commander"] == "Archibald Douglas" and first["divisions"] == 2
    assert first["live"]["planning_bonus_pct"] == 62 and first["live"]["in_combat"] == 1
    assert first["commander_skill"] == 3 and isinstance(first["commander_traits"], list)
    save = first["from_save"]
    assert set(save) >= {"organisation_pct", "strength_pct", "supply_pct", "out_of_supply"}
    assert 0 <= save["organisation_pct"] <= 100 and save["supply_pct"] == 100
    group = by_name["Army Group North"]
    assert group["kind"] == "army group" and group["live"]["entrenchment_pct"] == 80
    assert out["live_as_of"] == "1937-05-02" and out["command_power"] == 63.2
    assert out["save_date"] == "1937-04-23"
    one = hooks.VIEWS["army_cards"].fn(ctx, "1st Army")
    assert [a["name"] for a in one["armies"]] == ["1st Army"]
    assert "error" in hooks.VIEWS["army_cards"].fn(ctx, "GER")


def test_838_before_any_live_line_the_view_says_so_and_shows_the_save(ctx):  # noqa: F811
    hooks.load()
    out = hooks.VIEWS["army_cards"].fn(ctx, None)
    assert "no live army line has arrived yet" in out["note"]
    assert all("live" not in a for a in out["armies"])
    assert any("from_save" in a for a in out["armies"])


def test_838_the_war_block_of_every_prompt_names_the_armies_in_combat():
    assert army_cards.ledger_lines("SWE") == []
    feed(DOUGLAS, THORNELL, END)
    lines = army_cards.ledger_lines("SWE")
    assert lines[0].startswith("Armies in combat (live, 1937-05-02")
    assert lines[1] == ("  - Archibald Douglas (army): 1/2 divisions fighting, battles 55%, "
                        "planning 62%, dug in 31%")
    assert len(lines) == 2                           # the army group is not fighting
    war = "## State of the war\nat war with GER\n---"
    stub = SimpleNamespace(
        tag="SWE", sight=None, _tier_sid={}, run_dir=Path("."), _facts=None,
        tree_dir=Path("."), _world_text=lambda: "", _front_lines=lambda: [],
        _session_id=lambda role: "s",
        perception=SimpleNamespace(situation_text=lambda role: "", war_text=lambda: war,
                                   tier=SimpleNamespace(push=lambda role, text, sid: text)),
        _fronts=None)
    text = responder.Responder._tree_text(stub, "chat")
    assert "Archibald Douglas (army): 1/2 divisions fighting" in text
    assert text.index("Archibald Douglas") < text.index("---")    # inside the war block
    assert war_ledger.with_fronts(war, []) == war
