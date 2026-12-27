"""#973 on real saves: the industry the production ledger takes from the watch is the one its
own read of the file gave, and so is the month it keeps.

test_973_ledger_takes_watch.py holds the two to each other on a small synthetic save, on every
machine. This file does it on whole real saves (65 to 79 MB each), which CI does not have. It
is skipped unless a folder of them is named:

    HOI4_REAL_SAVES   a folder with copies of at least six real saves (*.hoi4, as text)

and then run as ``python -m pytest tests/test_973_real_saves.py -q``. About half a minute a
save.
"""

from __future__ import annotations

import dataclasses
import json
import os
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import hooks, industry_save, prod_ledger
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex
from hoi4_harness.prod_ledger import Ledger
from test_570_production_ledger import _line, _sent

try:
    import numpy as np
except Exception:  # noqa: BLE001 - numpy is optional; the watch's text then has no index
    np = None

SAVES = os.environ.get("HOI4_REAL_SAVES", "")
TAGS = ("GER", "SOV", "ENG")


def real_saves() -> list[Path]:
    return sorted(Path(SAVES).glob("*.hoi4")) if SAVES and Path(SAVES).is_dir() else []


pytestmark = pytest.mark.skipif(len(real_saves()) < 6 or np is None,
                                reason="needs HOI4_REAL_SAVES (see the module's docstring) and numpy")


@pytest.fixture(autouse=True)
def own_save(monkeypatch):
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(sg, "_CUT", None, raising=False)
    monkeypatch.setattr(sg, "_TEXT_MEMO", None)
    monkeypatch.setattr(industry_save, "_SEEN", {"designs": {}, "buildings": {}})
    saveindex.forget()
    yield
    saveindex.forget()


def watch_of(save: Path, tag: str):
    """What the ledger sees of a watch that has read ``save`` for ``tag``: the text the watch
    decodes for the plugin views (CRLF kept, a few megabytes at a time) with the index of its
    braces, under the key of the file version."""
    data = save.read_bytes()
    text = "".join(piece.decode("utf-8") for piece in saveindex.pieces(data))
    saveindex.adopt(text, data, crlf=False, multibyte=True)
    stat = save.stat()
    mark = (str(save), stat.st_mtime, stat.st_size)
    ctx = hooks.ViewContext(tag=tag, save_path=save, save_key=mark)
    ctx._text = text
    return SimpleNamespace(polling=True, me=tag, save_key=mark, save_dir=save.parent, context=lambda: ctx)


def same_industry(a, b) -> bool:
    return (dataclasses.asdict(a) == dataclasses.asdict(b) and list(a.designs) == list(b.designs)
            and list(a.states) == list(b.states)
            and list(a.province_buildings) == list(b.province_buildings)
            and a.licences_given == b.licences_given)


def looked(led) -> list:
    """One look for a new save, the read it starts waited for: the alerts of that read."""
    led._save_at = float("-inf")
    led.poll()
    if led._save_thread is not None:
        led._save_thread.join(600)
        assert not led._save_thread.is_alive()
    return led.poll()


def ordered(led, save: Path) -> None:
    """An order of 500 factories of rifles acked two months before the save's month, the
    model's own limit of 45 days for an order to take effect, and the log at the save's day:
    the save shows the order not in effect, which is an alert."""
    with save.open("rb") as handle:
        dated = re.search(rb'date="?(\d+)\.(\d+)\.(\d+)', handle.read(4096))
    year, month, day = (int(n) for n in dated.groups())
    months = year * 12 + month - 1 - 2
    _sent(led.run_dir, 100.0, "a1", "infantry_equipment", 500, 30)
    led.feed([_line(f"{months // 12:04d}-{months % 12 + 1:02d}-01",
                    f"mb|ack|tag={led.tag}|seq=1|op=21|a0=30|a1=500|a2=0|a3=0|ok=1")])
    led.read_orders()
    assert led.tool({"order_days": 45})[0]
    led.feed([_line(f"{year:04d}-{month:02d}-{day:02d}", f"state|tag={led.tag}")])


@pytest.mark.parametrize("save", real_saves(), ids=lambda p: p.stem)
def test_973_the_watchs_industry_is_the_one_the_ledgers_own_read_gave(save, tmp_path):
    for tag in TAGS:
        # the ledger's own read, as observe_file makes it
        text = save.read_text(encoding="utf-8", errors="replace")
        own = industry_save.read(text, tag)
        del text
        key, read = prod_ledger.watched(SimpleNamespace(watch=watch_of(save, tag)), tag)
        taken = read()
        assert key is not None and taken is not None, (save.name, tag)
        assert same_industry(own, taken), (save.name, tag)
        assert own.production is not None and prod_ledger.lines_from(own)["families"], (save.name, tag)
        assert prod_ledger.lines_from(own) == prod_ledger.lines_from(taken), (save.name, tag)
        industry_save._CACHE.clear()
        saveindex.forget()


@pytest.mark.parametrize("save", real_saves()[:6], ids=lambda p: p.stem)
def test_973_the_month_the_ledger_keeps_is_the_same(save, tmp_path, monkeypatch):
    reads = []
    observe_file = Ledger.observe_file

    def counted(led, path):
        reads.append(led.tag)
        return observe_file(led, path)

    monkeypatch.setattr(Ledger, "observe_file", counted)
    for tag in TAGS:
        runs = [tmp_path / f"{tag}-own", tmp_path / f"{tag}-taken"]
        for run in runs:
            run.mkdir()
        own = Ledger(tag, runs[0], save_fn=lambda: save)
        watch = watch_of(save, tag)
        sight = SimpleNamespace(watch=watch)
        taken = Ledger(tag, runs[1], save_fn=lambda: save,
                       held_fn=lambda sight=sight, tag=tag: prod_ledger.watched(sight, tag))
        ordered(own, save)
        ordered(taken, save)
        before = len(reads)
        alerts = looked(own)
        assert len(reads) == before + 1
        again = looked(taken)
        assert len(reads) == before + 1, "the ledger read the save itself beside a watch that holds it"
        assert own.months and own.months == taken.months, (save.name, tag)
        assert alerts == again and len(alerts) == 1 and "is not in effect" in alerts[0].text, (save.name, tag)
        assert own.judge() == taken.judge(), (save.name, tag)
        # the files the two ledgers wrote, but for the wall clock times of the log's dates
        files = [json.loads((run / prod_ledger.LEDGER_FILE).read_text(encoding="utf-8")) for run in runs]
        for kept in files:
            assert kept.pop("stamps", None) is not None
        assert files[0] == files[1] and files[0]["months"], (save.name, tag)
        industry_save._CACHE.clear()
        saveindex.forget()
