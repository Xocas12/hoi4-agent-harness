"""#1209 The save leaves a zero intel level out of the ledger row, and the live bands for that
country were dropped all game.

Real data from V1-B (vanilla): GER's rows on USA and BRM in the autosave of 1941.5.16 (USA has
no airforce key, BRM no army key) and GER's intelb lines of 1941.05.19 from game.log, which
log air band 0 for USA and army band 0 for BRM."""

from __future__ import annotations

from hoi4_harness import espionage, fog
from hoi4_harness import world_file as WF
from hoi4_harness.world import Intel

SAVE = """countries={
\tGER={
\t\tintel={
\t\t\tintel={
\t\t\t\t{ }
\t\t\t\t{ }
\t\t\t\t{ civilian=64.5 army=6.25 navy=43 }
\t\t\t\t{ civilian=43.00902 navy=32.25 airforce=5.375 }
\t\t\t\t{ }
\t\t\t}
\t\t}
\t}
}
"""
#: Entry 0 is not a country; entry i is ORDER[i - 1] (GER's own row is empty).
ORDER = ["GER", "USA", "BRM", "D01"]
HEAD = "[01:44:34][1941.05.19.01]: LLMB|v5|intelb|tag=GER|"
USA = HEAD + "of=USA|civ=5|army=1|navy=4|air=0"
BRM = HEAD + "of=BRM|civ=4|army=0|navy=3|air=1"


def _ledger(tmp_path):
    path = tmp_path / "save.hoi4"
    path.write_text("HOI4txt\ndate=\"1941.5.16.19\"\n" + SAVE, encoding="utf-8")
    return WF.read_ledger(path, "GER", ORDER)


def test_1209_a_level_the_save_leaves_out_is_zero(tmp_path):
    ledger = _ledger(tmp_path)
    assert ledger["USA"].air == 0.0 and ledger["USA"].civilian == 0.645
    assert ledger["BRM"].army == 0.0 and ledger["BRM"].navy == 0.3225


def test_1209_the_same_days_bands_agree_and_are_kept(tmp_path):
    base = _ledger(tmp_path)
    merged, problems = fog.reconcile(base, [USA, BRM], "GER", asof="1941.5.16.19")
    assert not problems, problems
    assert merged["USA"].civilian == 0.645 and merged["BRM"].air == 0.05375


def test_1209_a_band_with_no_ledger_row_is_not_dropped():
    merged, problems = fog.reconcile({}, [USA], "GER")
    assert not problems, problems
    assert merged["USA"] == Intel(civilian=0.5, army=0.05, navy=0.4, air=0.0)


def test_1209_a_band_far_from_the_ledger_is_still_dropped():
    base = {"USA": Intel(civilian=0.95, army=0.0625, navy=0.43, air=0.0)}
    merged, problems = fog.reconcile(base, [USA], "GER")
    assert merged["USA"] is base["USA"] and "civilian band 5 vs ledger" in problems[0]


def test_1209_the_espionage_ledger_shows_the_zero():
    block = {"intel": {"intel": [{}, {}, {"civilian": "64.5", "army": "6.25", "navy": "43"}]}}
    assert espionage.read_ledger(block, ["GER", "USA"], "ZZZ")["USA"] == {
        "civilian": 64.5, "army": 6.2, "navy": 43.0, "airforce": 0.0}
