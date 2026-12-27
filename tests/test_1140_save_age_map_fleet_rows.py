"""#1140: the map, fleet and officer rows read from the save state the save's date in what the
model reads: every look through the live path (baked.GameSight over a WorldWatch) carries
``save_date``, and A59's save-read wake carries it in its line. Synthetic save and game folder
(test_world_file's)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import alerts, baked, fog, hooks, world_public
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.world_public import WorldWatch
from test_949_held_looks import MARCH, watched
from test_world_file import game as world_game

game = world_game  # the fixture, under its own name

#: view, id -> the rows that read it.
VIEWS = {
    ("state", "64"): "D4 D7 E5 E8",
    ("construction", None): "D5",
    ("claims", None): "D6",
    ("occupation", None): "D8",
    ("allied_plans", None): "D24",
    ("nukes", None): "E4",
    ("railway_guns", None): "F12",
    ("air", None): "F16",
    ("division_honours", None): "F29",
    ("naval_headquarters", None): "F31",
    ("ship_repairs", None): "F32",
    ("task_force_orders", None): "F33 F37",
    ("pride_of_the_fleet", None): "F34",
    ("officers", None): "G19",
    ("public", None): "G31",
}


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)


def test_1140_every_look_these_rows_use_names_the_save_it_is_from(game):
    hooks.load()
    own, _observer = watched(game)
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE", own_query=own.query)
    assert watch.check(settle_seconds=0)
    sight = baked.GameSight(watch, None, own)
    sight.ready.set()
    for (view, ident), rows in VIEWS.items():
        out = sight.lookup(view, ident)
        assert "error" not in out, (view, rows, out)
        assert out["save_date"] == MARCH, (view, rows)


def test_1140_the_a59_wake_carries_the_saves_date_in_its_line():
    from test_a59_hq_admiral_alert import AFTER, BEFORE

    hooks.load()
    ctx = lambda text: SimpleNamespace(tag="GER", save_text=text, index=None)  # noqa: E731
    (alert,) = [a for a in alerts.run(ctx(BEFORE), ctx(AFTER)) if a.kind == "headquarter_admiral"]
    assert alert.line().endswith("(1941-07-01)")
