"""#1622 (U1599A line 1): SOV's hold on 185, 1896 and 2591 was posted while paused, and the first
AI filter list naming them went out 3 s after the game ran again. A wing or fleet order's units
now go on the list before the order's command is posted."""

import struct
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import deskcmd
from test_1084_airnavy_route import save

ACK = "LLMB|v5|dll|ack|seq=1|posted=1|guard=0|filter=2|staged=0|classes=28|armed=1|held=3|" \
      "blocked=0|mixed=0|split=0|direct=0|sites=4|check=wrapper|lax=1|us=0|paused=1|speed=1"
TF = struct.pack("<ii", 61, 7156)


class _Chan:
    def __init__(self, refuse=False):
        self.recipes, self.refuse = [], refuse

    def class_tests_on(self):
        return True

    def post_wait(self, recipe, s):
        self.recipes.append(recipe)
        order = not recipe.flags & 0x8000 and recipe.ctor_rva
        return SimpleNamespace(posted=not (order and self.refuse), refused=None, paused=True,
                               line=ACK)


def _route(filtered, refuse=False, clock=None):
    ch = _Chan(refuse)
    r = deskcmd.AirNavyRoute("GER", lambda order, rule=None: SimpleNamespace(ok=True),
                             lambda: ch, Path("x"), lambda: {"GER": 5}, None,
                             unproven=("air", "navy"), filtered=filtered)
    r._save = lambda channel: save(tf_mission=8)   # noqa: SLF001 - the save the game would write
    if clock is not None:
        r._clock = lambda: clock[0]                # noqa: SLF001
    return r, ch


def _hold(r):
    return r({"name": "fleet_order", "arguments": {"action": "mission", "task_forces": [7156],
                                                    "mission": "hold"}})


def _lists(ch):
    return [n for n, x in enumerate(ch.recipes) if x.flags & 0x8000 and TF in x.blob]


def _order(ch):
    return [n for n, x in enumerate(ch.recipes) if not x.flags & 0x8000 and x.ctor_rva]


def test_1622_the_list_naming_the_task_force_goes_before_its_order():
    r, ch = _route(("air", "navy"))
    assert _hold(r).ok
    lists, orders = _lists(ch), _order(ch)
    assert lists and orders, (lists, orders)
    assert lists[0] < orders[-1], (lists, orders)


def test_1622_a_refused_order_leaves_its_units_listed_no_longer_than_first_s():
    clock = [1000.0]
    r, ch = _route(("air", "navy"), refuse=True, clock=clock)
    assert not _hold(r).ok
    assert ("task_force", 7156) in r.held_units()
    clock[0] += r.FIRST_S + 1
    assert ("task_force", 7156) not in r.held_units()


def test_1622_an_unfiltered_navy_sends_no_list_for_it():
    r, ch = _route(("air",))
    assert _hold(r).ok
    assert _lists(ch) == []
