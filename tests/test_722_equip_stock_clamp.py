"""#722 item 4: an emptied stockpile's float residue does not reach the model as a negative stock.

The mod's ``equip`` lines printed ``infantry_equipment stock=-1.352`` for days (live 12-26), and
the economy view rounded it to ``stock: -1``."""

from __future__ import annotations

from hoi4_harness.adapters import observe_lines
from hoi4_harness.types import ModObserved


def test_722_negative_stock_residue_reads_as_zero():
    observed = ModObserved()
    observe_lines.apply(observed, "equip", {"a": "infantry_equipment", "stock": "-1.352",
                                            "army": "3000", "need": "3200"}, "1940.1.1")
    line = observed.equipment["infantry_equipment"]
    assert line == {"stock": 0.0, "army": 3000.0, "need": 3200.0}


def test_722_positive_stock_is_unchanged():
    observed = ModObserved()
    observe_lines.apply(observed, "equip", {"a": "support_equipment", "stock": "12.5"}, None)
    assert observed.equipment["support_equipment"] == {"stock": 12.5}
