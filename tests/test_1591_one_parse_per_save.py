"""#1591: the watch's pass parses a country's own half of a save once, and not in this process.

Two ways a pass did more than that, both seen in the GIL samples of a four-country bench: the
save worker's answer was dropped when another reader had taken the next save meanwhile, and the
parts of one brief each looked for a newer save."""

from __future__ import annotations

import pytest

from hoi4_harness import save_worker, world_public
from hoi4_harness import world as W
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.types import GameState
from test_930_save_worker import big_save, diff, fresh, game, own_globals, read_here, worker  # noqa: F401


def overtaken(monkeypatch, save, kind):
    """While the child answers ``kind``, the game writes the next save and another reader of
    this process takes it, as an order's read does a second or two after each save."""
    real = save_worker._Child._exchange
    done = []

    def exchange(self, asked, meta, blobs=(), wait=None):
        answer = real(self, asked, meta, blobs, wait)
        if asked == kind and not done:
            done.append(True)
            save.write_bytes(big_save("1936.4.1.12"))
            sg.opened_text(save)
        return answer

    monkeypatch.setattr(save_worker._Child, "_exchange", exchange)
    return done


@pytest.mark.parametrize("kind", ["own", "public"])
def test_1591_an_answer_stands_when_another_reader_took_the_next_save_meanwhile(
        game, worker, monkeypatch, kind):  # noqa: F811
    public_here, data_here, own_here = read_here(game)
    fresh()
    sg.save_bytes(game["save"])                     # held here: the child sends no bytes
    done = overtaken(monkeypatch, game["save"], kind)
    parses = []
    monkeypatch.setattr(W, "read_world", lambda *a, **k: parses.append(a))
    monkeypatch.setattr(world_public, "parse", lambda *a, **k: parses.append(a))

    if kind == "own":
        got = worker.own(game["save"], "SWE", layer=game["layer"], also=("GER",),
                         division_names=None)
        here = own_here
    else:
        got, here = worker.public(game["save"]), public_here

    assert done and sg.held_bytes()[1] != data_here  # the next save is what is held now
    assert got is not None, worker.stats()
    if kind == "public":
        assert got.__dict__.pop("_bytes") == data_here
    assert diff(got, here, kind) == []
    assert worker.stats()["fallback"] == 0 and parses == []


def test_1591_one_brief_is_of_one_save_and_parses_once(game, monkeypatch):  # noqa: F811
    reads = []
    real = W.read_world

    def read(path, *args, **kwargs):
        world = real(path, *args, **kwargs)
        reads.append(world.date)
        if len(reads) < 4:                          # a save lands during every parse
            game["save"].write_bytes(big_save(f"1936.{3 + len(reads)}.1.12"))
        return world

    monkeypatch.setattr(W, "read_world", read)
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"], others=("GER",))
    state = GameState(country="SWE", unknown_fields=["date"])

    observer.brief_lines(state)
    assert len(reads) == 1 and observer.world.date == reads[0]

    observer.brief_lines(state)                     # the next brief takes the newer one
    assert len(reads) == 2 and observer.world.date == reads[1] != reads[0]
