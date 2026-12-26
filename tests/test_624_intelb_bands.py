"""#624: the mod writes ``intelb`` values as bands 0..8 (llm_bridge_telemetry.txt) and
``fog.reconcile`` read them as percent: band 5 as 0.05, band 1 as full intel.

The lines are GER's from a rehearsal 10 game.log (1939.09.24), the ledger values the same
countries' rows in that campaign's save of 1939.9.27 (percent / 100)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import fog, modlines
from hoi4_harness import world_file as WF
from hoi4_harness.world import Intel

HEAD = "[08:08:28][1939.09.24.01]: LLMB|v5|intelb|tag=GER|"
ENG = HEAD + "of=ENG|civ=5|army=2|navy=5|air=4"
SOV = HEAD + "of=SOV|civ=3|army=2|navy=4|air=2"
FRA = HEAD + "of=FRA|civ=5|army=2|navy=5|air=4"
POL = HEAD + "of=POL|civ=5|army=5|navy=5|air=6"
ITA = HEAD + "of=ITA|civ=3|army=2|navy=2|air=2"


def _ledger() -> dict:
    return {"ENG": Intel(civilian=0.554294, army=0.213401, navy=0.635723, air=0.45),
            "SOV": Intel(civilian=0.35, army=0.225, navy=0.403125, air=0.225),
            "FRA": Intel(civilian=0.567611, army=0.248967, navy=0.652192, air=0.485399),
            "POL": Intel(civilian=0.7, army=0.637868, navy=0.655398, air=0.727859),
            "ITA": Intel(civilian=0.4, army=0.25, navy=0.3, air=0.25)}


def test_624_the_values_are_bands():
    assert fog.parse_intelb(ENG) == ("GER", "ENG",
                                     {"civilian": 5, "army": 2, "navy": 5, "air": 4})


def test_624_matching_bands_are_no_problem_and_keep_the_exact_ledger():
    base = _ledger()
    merged, problems = fog.reconcile(base, [ENG, SOV, FRA, POL, ITA], "GER")
    assert not problems
    for tag, row in base.items():
        assert merged[tag] is row


def test_624_band_one_is_above_five_percent_never_full_intel():
    base = {"ENG": Intel(civilian=0.12, army=0.12, navy=0.12, air=0.12)}
    line = HEAD + "of=ENG|civ=1|army=1|navy=1|air=1"
    merged, problems = fog.reconcile(base, [line], "GER")
    assert not problems
    assert merged["ENG"] == Intel(civilian=0.05, army=0.05, navy=0.05, air=0.05)

    full = {"ENG": Intel(civilian=0.95, army=0.95, navy=0.95, air=0.95)}
    merged, problems = fog.reconcile(full, [line], "GER")
    assert merged["ENG"] is full["ENG"] and "civilian band 1 vs ledger 0.95" in problems[0]


@pytest.mark.parametrize("band", range(len(modlines.INTELB_THRESHOLDS) + 1))
def test_624_every_band_matches_a_level_inside_it(band):
    low, high = modlines.band_bounds(band)
    level = (low + high) / 2
    base = {"ENG": Intel(civilian=level, army=level, navy=level, air=level)}
    line = HEAD + f"of=ENG|civ={band}|army={band}|navy={band}|air={band}"
    merged, problems = fog.reconcile(base, [line], "GER")
    assert not problems and merged["ENG"] is base["ENG"]


def test_624_a_line_older_than_the_ledger_save_is_skipped():
    base = {"ENG": Intel(civilian=0.45, army=0.45, navy=0.45, air=0.45)}
    merged, problems = fog.reconcile(base, [ENG], "GER", asof="1939-09-27")
    assert merged["ENG"] is base["ENG"] and not problems
    merged, _ = fog.reconcile(base, [HEAD + "of=ENG|civ=5|army=5|navy=5|air=5"], "GER",
                              asof="1939.9.24.1")
    assert merged["ENG"].civilian == 0.5


@pytest.mark.parametrize(("saved", "marked"), [("1939.8.15.1", True), ("1939.9.27.8", False)])
def test_624_the_tree_dates_the_lines_against_the_ledger_save(saved, marked):
    base = {"ENG": Intel(civilian=0.45, army=0.45, navy=0.45, air=0.45)}
    tree = SimpleNamespace(me="GER", _ledger=base, _public=SimpleNamespace(date=saved),
                           _intelb={"ENG": HEAD + "of=ENG|civ=5|army=5|navy=5|air=5"})
    src = SimpleNamespace(problems=[], notes=[])
    WF.WorldFile._apply_ledger(tree, src)
    assert src.intelb == ({"ENG"} if marked else set()) and not src.problems
