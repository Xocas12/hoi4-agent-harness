"""#957 on real saves: the text decoded a piece at a time is the text decoded in one call, and
the index whose marks were made a piece at a time is the index made in one pass.

test_957_short_holds.py holds the pieces to the one call on small texts with every kind of
line end and sequence, on every machine. This file does it on whole real saves (65 to 79 MB
each), which CI does not have. It is skipped unless a folder of them is named:

    HOI4_REAL_SAVES   a folder with copies of at least six real saves (*.hoi4, as text)

and then run as ``python -m pytest tests/test_957_real_saves.py -q``. About ten seconds a save.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex
from hoi4_harness.world_public import WorldWatch

try:
    import numpy as np
except Exception:  # noqa: BLE001 - numpy is optional; the index is then not compared
    np = None

SAVES = os.environ.get("HOI4_REAL_SAVES", "")


def real_saves() -> list[Path]:
    return sorted(Path(SAVES).glob("*.hoi4")) if SAVES and Path(SAVES).is_dir() else []


pytestmark = pytest.mark.skipif(len(real_saves()) < 6,
                                reason="needs HOI4_REAL_SAVES (see the module's docstring)")


@pytest.fixture(autouse=True)
def own_save(monkeypatch):
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(sg, "_CUT", None, raising=False)
    monkeypatch.setattr(sg, "_TEXT_MEMO", None)
    saveindex.forget()
    yield
    saveindex.forget()


def test_957_at_least_six_real_saves_are_compared():
    assert len(real_saves()) >= 6


@pytest.mark.parametrize("save", real_saves(), ids=lambda path: path.stem)
def test_957_a_real_save_reads_as_the_same_text_and_the_same_index(save, monkeypatch):
    data = save.read_bytes()
    assert len(data) > 3 * saveindex.PIECE                   # several pieces, not one
    unix = data.replace(b"\r\n", b"\n")
    try:
        want, multibyte = unix.decode("utf-8"), True
    except UnicodeDecodeError:
        want, multibyte = unix.decode("cp1252", errors="replace"), False
    del unix
    assert sg.read_text(save) == want                        # the readers' text
    del want
    watch = WorldWatch.__new__(WorldWatch)
    watch._lock = threading.Lock()
    watch._data, watch._decoded, watch._path = ((str(save), 1.0, len(data)), data), None, None
    try:
        kept = data.decode("utf-8")
    except UnicodeDecodeError:
        kept = data.decode("utf-8", errors="replace")
    assert watch.save_text() == kept                         # the plugin views' text
    del kept, watch
    saveindex.forget()
    if np is None:
        return
    table = saveindex._TABLES[multibyte]
    assert np.array_equal(saveindex._marks(data, table), np.frombuffer(data.translate(table), dtype=np.bool_))
    made = saveindex.build(data, crlf=True, multibyte=multibyte)
    monkeypatch.setattr(saveindex, "PIECE", len(data) + 1)   # one piece: the pass as it was
    whole = saveindex.build(data, crlf=True, multibyte=multibyte)
    assert (made is None) == (whole is None)
    if made is not None:
        parts = saveindex.export(whole)
        for name, part in saveindex.export(made).items():
            other = parts[name]
            assert np.array_equal(part, other) if hasattr(part, "shape") else part == other, name
