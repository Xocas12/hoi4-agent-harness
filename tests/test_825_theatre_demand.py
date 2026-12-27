"""#825: a reinforce state raises the unit demand of the AI theatre that holds it
(theatre_distribution_demand_increase, one generated block per state), so a move intent's
destination asks the AI's own distributor for the divisions the controller moved there."""

from __future__ import annotations

import inspect
import re
from pathlib import Path

from hoi4_harness import front_orders, modgen

MOD = Path(__file__).resolve().parents[1] / "mod" / "llm_bridge"
DOCS = Path("C:/Program Files (x86)/Steam/steamapps/common/Hearts of Iron IV/common/ai_strategy")


def test_825_a_one_block_per_state_on_the_own_reinforce_flag():
    text = front_orders.demand(["12", "3", "3"])
    assert text.count("type = theatre_distribution_demand_increase") == 2
    assert text.index("llmb_demand_3 =") < text.index("llmb_demand_12 =")
    assert ("\tenable = { llm_bridge_is_harness = yes 12 = { has_state_flag = llmb_front_reinforce "
            "is_controlled_by = ROOT } }") in text
    assert ("\tabort = { OR = { llm_bridge_is_harness = no NOT = { 12 = { has_state_flag = "
            "llmb_front_reinforce is_controlled_by = ROOT } } } }") in text
    assert (f"ai_strategy = {{ type = theatre_distribution_demand_increase id = 12 "
            f"value = {front_orders.DEMAND_VALUE} }}") in text
    assert front_orders.DEMAND_VALUE == 10
    assert text.count("{") == text.count("}")
    # the flag is the one a move intent's reinforce sets at its destination
    assert front_orders.effect(7, "reinforce").endswith("set_state_flag = llmb_front_reinforce } }")


def test_825_b_the_committed_file_covers_every_state_with_a_reserve_block():
    reserves = (MOD / front_orders.RESERVES_FILE).read_text(encoding="utf-8")
    demand = (MOD / front_orders.DEMAND_FILE).read_text(encoding="utf-8")
    want = set(re.findall(r"^llmb_reserve_(\d+) = \{", reserves, re.M))
    have = set(re.findall(r"^llmb_demand_(\d+) = \{", demand, re.M))
    assert len(want) > 900 and have == want
    assert demand == front_orders.demand(sorted(want))     # exactly what the generator writes


def test_825_c_write_probe_writes_it_for_a_playset():
    class Index:
        states = ["5", "2", "x"]
    got = modgen.generate_demand(Index())
    assert got.path == front_orders.DEMAND_FILE
    assert re.findall(r"^llmb_demand_(\d+) = \{", got.text, re.M) == ["2", "5"]
    # write_probe writes it beside the reserves for the playset mod-probe reads
    assert "generate_demand(index)" in inspect.getsource(modgen.write_probe)


def test_825_d_the_strategy_is_a_documented_1_20_type():
    doc = DOCS / "_documentation.md"
    if doc.is_file():                                      # the install is on the rig, not in CI
        assert "### `theatre_distribution_demand_increase`" in doc.read_text(encoding="utf-8")
    text = front_orders.demand(["1"])
    assert re.findall(r"type = (\w+)", text) == ["theatre_distribution_demand_increase"]
