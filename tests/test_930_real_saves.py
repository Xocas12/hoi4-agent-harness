"""#930: on real saves, what the save worker answers is what the read in this process gives.

test_930_save_worker.py holds the worker to the read on a synthetic save, on every machine.
This file does it on whole real saves (65 to 79 MB each) with the game's own map and division
names, and CI has neither. It is skipped unless both are named:

    HOI4_REAL_SAVES   a folder with copies of at least six real saves (*.hoi4, as text)
    HOI4_GAME_DIR     the game's install folder (read, never written)

and then run as ``python -m pytest tests/test_930_real_saves.py -q``. Expect about a minute per
save on a quiet machine.

Per save, for the public world and for the own world of each of GER, SOV and ENG the save has:
the child's answer against the read here, field by field (a set as a set: the order a set of
tags is walked in differs from one process to the next with or without a worker, strings hash
differently in each); neither parse runs in this process; the file is not read here; the index
of the save's braces arrives with the answer and holds what the one built here holds; the own
world's characters point into this process's text. And on one save cut at six tenths of its
length: the child refuses it with the error the read here raises.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from hoi4_harness import save_worker, world_public
from hoi4_harness import world as W
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex
from test_930_save_worker import counted, diff

try:
    import numpy as np
except Exception:  # noqa: BLE001 - numpy is optional; the index is then not compared
    np = None

SAVES = os.environ.get("HOI4_REAL_SAVES", "")
GAME = os.environ.get("HOI4_GAME_DIR", "")
MAJORS = ("GER", "SOV", "ENG")


def _saves() -> list[Path]:
    return sorted(Path(SAVES).glob("*.hoi4")) if SAVES and Path(SAVES).is_dir() else []


pytestmark = pytest.mark.skipif(
    not (_saves() and GAME and Path(GAME).is_dir()),
    reason="needs HOI4_REAL_SAVES and HOI4_GAME_DIR (see the module's docstring)")

each_save = pytest.mark.parametrize("save", _saves(), ids=lambda p: p.stem)

_SETTING: list = []


def setting():
    """The game's map and its division names, loaded once (inside a test, so under the test's
    own user folder: the game's files alone, no playset of the machine)."""
    if not _SETTING:
        from hoi4_harness.config import HarnessConfig
        from hoi4_harness.division_names import DivisionNames
        from hoi4_harness.mapdata import MapLayer

        index = HarnessConfig(game_dir=Path(GAME), country="GER").build_index()
        _SETTING.append((MapLayer.load(index.playset), DivisionNames.from_playset(index.playset)))
    return _SETTING[0]


def fresh() -> None:
    sg.forget()
    saveindex.forget()


def test_930_at_least_six_real_saves_are_compared():
    assert len(_saves()) >= 6, "name a folder with six real saves or more"


@each_save
def test_930_the_child_gives_on_a_real_save_what_the_read_here_gives(save, monkeypatch):
    layer, names = setting()
    fresh()
    assert save.stat().st_size >= save_worker.MIN_BYTES        # the real limit lets it through
    world_public._KEEP_BYTES.on = True
    try:
        public_here = world_public.read(save)
    finally:
        world_public._KEEP_BYTES.on = False
    data_here = public_here.__dict__.pop("_bytes")
    text_here = sg.read_text(save)
    order = [tag for tag in MAJORS if tag in public_here.countries]
    assert order, "none of GER, SOV, ENG is in this save"
    others = {tag: tuple(t for t in order if t != tag) for tag in order}
    own_here = {tag: W.read_world(save, tag, layer=layer, also=others[tag], division_names=names)
                for tag in order}
    index_here = saveindex.of(text_here)
    spans_here = sg.top_level_spans(text_here)
    del text_here
    fresh()

    save_worker.enable()
    parses = counted(monkeypatch, world_public, "parse")
    reads = counted(monkeypatch, W, "read_world")
    disk, built = sg.DISK_READS, saveindex.BUILDS
    differences = []

    public = save_worker.public(save)
    assert public is not None, save_worker.stats()
    data = public.__dict__.pop("_bytes")
    assert data == data_here
    differences += diff(public, public_here, "public")
    for tag in order:
        own = save_worker.own(save, tag, layer=layer, also=others[tag], division_names=names)
        assert own is not None, save_worker.stats()
        differences += diff(own, own_here[tag], f"own world of {tag}")
        assert own.full.chars.text is sg.read_text(save)        # this process's text, one object
    assert not differences, "\n".join(differences)

    stats = save_worker.stats()
    assert (stats["public"], stats["own"], stats["fallback"], stats["starts"]) == (1, len(order), 0, 1)
    assert parses == [] and reads == []                         # neither parse ran here
    assert sg.DISK_READS == disk                                # nor was the file read here
    text = sg.read_text(save)
    index = saveindex.of(text)
    if np is not None and index_here is not None:
        assert index is not None and saveindex.BUILDS == built  # the child's index, no pass here
        for name in saveindex._PARTS:
            assert np.array_equal(getattr(index, name), getattr(index_here, name)), name
        assert (index.crlf, index.multibyte, index.count) == (
            index_here.crlf, index_here.multibyte, index_here.count)
    assert sg.top_level_spans(text) == spans_here
    fresh()


def test_930_a_real_save_cut_short_is_refused_by_the_child_with_the_error_the_read_here_raises(
        tmp_path):
    layer, names = setting()
    whole = _saves()[0].read_bytes()
    cut = tmp_path / "autosave.hoi4"
    cut.write_bytes(whole[: len(whole) * 6 // 10])
    del whole
    fresh()
    said = []
    for read in (lambda: world_public.read(cut),
                 lambda: W.read_world(cut, "GER", layer=layer, division_names=names)):
        with pytest.raises((sg.SaveCutShort, world_public.SaveUnreadable)) as caught:
            read()
        assert "cut short" in str(caught.value)
        said.append(f"{type(caught.value).__name__}: {caught.value}")
        fresh()

    save_worker.enable()
    assert save_worker.public(cut) is None
    assert save_worker.stats()["error"] == said[0]
    assert save_worker.own(cut, "GER", layer=layer, division_names=names) is None
    assert save_worker.stats()["error"] == said[1]
    stats = save_worker.stats()
    assert stats["fallback"] == 2 and stats["public"] == stats["own"] == 0
    assert stats["pid"] is not None                             # it said so, and goes on
    fresh()
