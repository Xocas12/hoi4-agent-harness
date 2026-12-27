"""#700: the sight and front telemetry copies are temp variables. The log lines they print are the
same, and a save written after a look carries no llmb_ sight variable on a foreign state or
country (the fake game's save: fakememgame.ScriptVM.save_text)."""

from __future__ import annotations

import re
from pathlib import Path

from hoi4_harness.fakememgame import Country, FakeDivision, FakeMemory, FakeState, ScriptVM
from hoi4_harness.modcontext.script import parse
from test_496_live_sight import make_game, sight_for

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge" / "common" / "scripted_effects"
SIGHT = (MOD / "llm_bridge_sight.txt").read_text(encoding="utf-8")
DIVISIONS = (MOD / "llm_bridge_divisions.txt").read_text(encoding="utf-8")
TELEMETRY = (MOD / "llm_bridge_telemetry.txt").read_text(encoding="utf-8")
#: The copies #700 is about: the sight state and country effects, the front picture's per-state
#: counts and the war line's per-enemy counts.
COPIES = ("llmb_s_", "llmb_sc_", "llmb_f_", "llmb_war_")


def _lines(log: list[str], kind: str) -> list[str]:
    return [line.split("]: ", 1)[1] for line in log if f"LLMB|v5|{kind}|" in line]


def _save_blocks(save: str, section: str) -> dict[str, list[str]]:
    """``{scope id: [variable names]}`` of one section of the fake's save."""
    body = save.split(f"{section}={{\n", 1)[1].split("\n}\n", 1)[0] + "\n"
    out: dict[str, list[str]] = {}
    for scope, block in re.findall(r"^\t(\w+)=\{\n\t\tvariables=\{\n(.*?)\t\t\}\n\t\}", body, re.M | re.S):
        out[scope] = re.findall(r"^\t\t\t(\w+)=", block, re.M)
    return out


def _body(text: str, name: str) -> str:
    start = text.index(f"\n{name} = {{")
    return text[start:text.index("\n}\n", start)]


def test_700_the_copies_use_set_temp_variable():
    bodies = [_body(SIGHT, "llm_bridge_sight_state"), _body(SIGHT, "llm_bridge_sight_country"),
              _body(DIVISIONS, "llm_bridge_emit_front"), _body(TELEMETRY, "llm_bridge_emit_wars")]
    for body in bodies:
        assert parse(body)
        persistent = re.findall(r"\b(?:set|add_to|subtract_from|multiply|divide)_variable = \{ (\w+)", body)
        assert [v for v in persistent if v.startswith(COPIES)] == [], persistent
        assert re.search(r"set_temp_variable = \{ llmb_(?:s|sc|f|war)_", body)


EXPECTED_STATE = ("LLMB|v5|sights|tag=GER|state=206|ctl=SOV|owner=SOV|core=0|cont=1|vis=1|own=2"
                  "|own_weak=1|own_org=1|ally=1|foe=3|foe_weak=1|other=0|infra=3|civ=0|mil=0|dock=0"
                  "|fort=2|cfort=0|air=0|aa=0|radar=0|hub=0|rail=0|port=0|pop_k=1102|res=40|comp=5"
                  "|civ_d=0|mil_d=0|dock_d=0|infra_d=0|air_d=0|aa_d=0|radar_d=0|r_oil=0|r_steel=0|r_alu=0|r_rub=0|r_tung=0|r_chrom=0|bfoe=2|bsum=2|bcap=0")
EXPECTED_DEEP = ("LLMB|v5|sights|tag=GER|state=300|ctl=SOV|owner=SOV|core=0|cont=0|vis=0|own=0"
                 "|own_weak=0|own_org=0|ally=0|foe=-1|foe_weak=-1|other=-1|infra=0|civ=9|mil=12|dock=0"
                 "|fort=0|cfort=0|air=0|aa=0|radar=0|hub=0|rail=0|port=0|pop_k=0|res=0|comp=0"
                 "|civ_d=0|mil_d=0|dock_d=0|infra_d=0|air_d=0|aa_d=0|radar_d=0|r_oil=0|r_steel=0|r_alu=0|r_rub=0|r_tung=0|r_chrom=0|bfoe=-1|bsum=-1|bcap=0")
EXPECTED_OURS = ("LLMB|v5|sights|tag=GER|state=207|ctl=GER|owner=SOV|core=0|cont=0|vis=1|own=1"
                 "|own_weak=0|own_org=0|ally=0|foe=0|foe_weak=0|other=0|infra=2|civ=0|mil=0|dock=0"
                 "|fort=0|cfort=0|air=0|aa=0|radar=0|hub=0|rail=0|port=0|pop_k=0|res=22.5|comp=12"
                 "|civ_d=0|mil_d=0|dock_d=0|infra_d=0|air_d=0|aa_d=0|radar_d=0|r_oil=0|r_steel=0|r_alu=0|r_rub=0|r_tung=0|r_chrom=0|bfoe=-1|bsum=-1|bcap=0")
EXPECTED_COUNTRY = ("LLMB|v5|sightc|tag=GER|of=SOV|stab=70|ws=90|mp_k=3200|divs=412|civ=60|mil=140"
                    "|dock=5|owned=90|ctl=75|surr=31|war=1|foe=1|ally=0|capit=0")


def test_700_a_look_logs_the_same_lines(tmp_path):
    """Worked out by hand from the fake world of test_496 (Minsk: two of ours, one weak and low on
    organisation, one Romanian ally, three Soviet of which one weak; Moscow: fogged; Vitebsk: ours)."""
    g, s = make_game(tmp_path)
    sight = sight_for(g, s)
    sight.look("Minsk")
    sight.look("300, 207")
    sight.look("SOV")
    assert _lines(g.vm.log, "sights") == [EXPECTED_STATE, EXPECTED_DEEP, EXPECTED_OURS]
    assert _lines(g.vm.log, "sightc") == [EXPECTED_COUNTRY]
    assert _lines(g.vm.log, "sightw") == ["LLMB|v5|sightw|tag=GER|of=SOV|enemy=GER"]
    assert g.vm.unknown == [], g.vm.unknown[:5]


def test_700_a_save_after_a_look_has_no_sight_variables_on_foreign_states(tmp_path):
    g, s = make_game(tmp_path)
    sight = sight_for(g, s)
    sight.look("Minsk, 300, 207")
    sight.look("SOV")
    assert len(_lines(g.vm.log, "sights")) == 3 and len(_lines(g.vm.log, "sightc")) == 1
    save = g.vm.save_text()
    states = _save_blocks(save, "states")
    assert set(states) == {"206", "207", "300"}
    assert {sid: [v for v in names if v.startswith("llmb_")] for sid, names in states.items()} == \
        {"206": [], "207": [], "300": []}
    countries = _save_blocks(save, "countries")
    assert [v for v in countries["SOV"] if v.startswith("llmb_")] == []
    # the asking country keeps its mailbox (persistent by design), and no sight copy
    assert "llmb_mb_beacon" in countries["GER"]
    assert [v for v in countries["GER"] if v.startswith(COPIES)] == []


def _front_vm() -> ScriptVM:
    # #1150: the border count needs provinces the fake has not got; test_496's stub stands in
    from test_496_live_sight import STUBS

    border = STUBS.split("llm_bridge_emit_front = {", 1)[0]
    vm = ScriptVM(FakeMemory(seed=3), [DIVISIONS, TELEMETRY, border])
    vm.countries["GER"] = Country("GER", wars={"SOV"}, stats={"num_divisions": 150})
    vm.countries["SOV"] = Country("SOV", wars={"GER"},
                                  stats={"num_divisions": 412, "surrender_progress": 0.31})
    vm.states[206] = FakeState(206, "SOV", "SOV", cores={"SOV"}, neighbors={207, 300}, contested=True,
                               divisions=[FakeDivision("GER", 0.4), FakeDivision("SOV", 0.3),
                                          FakeDivision("SOV")])
    vm.states[207] = FakeState(207, "SOV", "GER", cores={"SOV"}, neighbors={206},
                               divisions=[FakeDivision("GER")])
    vm.states[300] = FakeState(300, "SOV", "SOV", cores={"SOV"}, neighbors={206},
                               divisions=[FakeDivision("SOV")])
    return vm


def test_700_front_and_war_lines_are_the_same_and_leave_nothing_on_foreign_scopes():
    vm = _front_vm()
    vm.run("GER", "llm_bridge_emit_front")
    vm.run("GER", "llm_bridge_emit_wars")
    assert vm.unknown == [], vm.unknown[:5]
    assert _lines(vm.log, "div") == [
        "LLMB|v5|div|tag=GER|state=206|ctl=SOV|own=1|own_weak=1|foe=2|foe_weak=1|owner=SOV|core=0|cont=1"
        "|bfoe=2|bsum=2|bcap=0",
        "LLMB|v5|div|tag=GER|state=207|ctl=GER|own=1|own_weak=0|foe=0|foe_weak=0|owner=SOV|core=0|cont=0"
        "|bfoe=-1|bsum=-1|bcap=0",
    ]
    assert _lines(vm.log, "divend") == ["LLMB|v5|divend|tag=GER|n=2"]
    assert _lines(vm.log, "war") == ["LLMB|v5|war|tag=GER|enemy=SOV|divs=412|border=1|surr=31"]
    save = vm.save_text()
    states = _save_blocks(save, "states")
    assert {sid: [v for v in names if v.startswith("llmb_")] for sid, names in states.items()} == \
        {"206": [], "207": [], "300": []}
    assert [v for v in _save_blocks(save, "countries")["SOV"] if v.startswith("llmb_")] == []
