"""#623: the game writes slightly negative intel levels (SOV's army intel on GER was -0.2 in a
1939 save). ``fog.bucket_of`` found no bucket for it and raised, so every later world-tree pass
of that country failed, and the log did not say where."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import fog
from hoi4_harness import world_file as WF
from hoi4_harness.baked import GameSight
from hoi4_harness.world import Intel

LINE = "[x][1939.08.29.01]: LLMB|v5|intelb|tag=SOV|of=GER|civ=0|army=0|navy=0|air=0"

#: The save lists GER then SOV: entry 1 of SOV's ledger is GER, entry 2 is SOV itself.
SAVE = ('HOI4txt\ndate="1939.8.15.1"\ncountries={\n\tGER={\n\t}\n\tSOV={\n\t\tintel={\n'
        '\t\t\tintel={\n\t\t\t\t{\n\t\t\t\t}\n\t\t\t\t{\n\t\t\t\t\tcivilian=4.8\n'
        '\t\t\t\t\tarmy=-0.2\n\t\t\t\t}\n\t\t\t}\n\t\t}\n\t}\n}\n')


@pytest.fixture(autouse=True)
def _ledger():
    fog.forget()
    yield
    fog.forget()


def test_623_the_save_ledger_reads_a_negative_level_as_zero():
    got = fog.ledger(SAVE, "SOV")["GER"]
    assert got.army == 0.0 and got.civilian == pytest.approx(0.048)


def test_623_a_value_below_zero_is_bucket_zero_and_reconciles():
    assert fog.bucket_of(-0.002) == 0
    merged, problems = fog.reconcile({"GER": Intel(civilian=0.048, army=-0.002, navy=0.0, air=0.0)},
                                     [LINE], "SOV")
    assert merged["GER"].army == 0.0 and not problems


@pytest.mark.parametrize("ledger", [lambda: fog.ledger(SAVE, "SOV"),
                                    lambda: {"GER": Intel(army=-0.002)}])
def test_623_the_tree_rebuilds_on_an_intelb_line(tmp_path, ledger):
    observer = SimpleNamespace(picture=lambda blank: None, error=None, world=None)
    tree = WF.WorldFile(tmp_path / "tree", "SOV", "HAI", observer=observer)
    tree._ledger = ledger()
    tree.refresh()
    assert tree.on_log_lines([LINE]) is not None


def _raise_empty_max(lines):
    max([])


def test_623_tree_error_names_the_frames_and_stays_the_same_text():
    sight = SimpleNamespace(front=None, tree=SimpleNamespace(on_log_lines=_raise_empty_max),
                            tree_alerts=[], tree_error=None, _catch_up=lambda: None)
    GameSight.on_log_lines(sight, ["a line"])
    first = sight.tree_error
    GameSight.on_log_lines(sight, ["a line"])
    assert sight.tree_error == first and len(first) <= 300
    assert first.startswith("ValueError: max()")
    assert f"test_623_negative_intel.py:{_raise_empty_max.__code__.co_firstlineno + 1} " \
           "_raise_empty_max" in first
