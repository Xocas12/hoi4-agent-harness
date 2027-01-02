"""#1562 (b): on real saves, the seven detectors give the alerts they gave with nothing kept.

``readings.kept`` keeps what a detector read from a save until the save after it has been
compared. On whole real saves, which CI does not have, each detector is run over every pair of
saves that follow one another, then across a skipped save and back to an earlier one, for each of
GER, SOV and ENG: once with nothing kept and once with the readings kept from the pairs before.
The alerts must be the same, every field, and with readings kept the old save of a pair must not
be read again.

Skipped unless a folder of saves is named:

    HOI4_REAL_SAVES     a folder with at least three real saves of one game (*.hoi4 as text, or
                        *.hoi4.gz), in the order of their names
    HOI4_REAL_COUNTRY   (optional) one country instead of the three

and then run as ``python -m pytest tests/test_1562_real_saves.py -q``: about half a minute a
pair and country. The whole tree over the same saves (the responder's own sight, with the game's
index and the world of each build) is compared by the driver named in the pull request.
"""

from __future__ import annotations

import dataclasses
import gzip
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    air_idle_alert,
    armies_view,
    dlc_page,
    navy_page,
    outdated_alert,
    projects_raids,
    readings,
    spy_page,
)

SAVES = os.environ.get("HOI4_REAL_SAVES", "")
MAJORS = ("GER", "SOV", "ENG")
DETECTORS = {
    "air_idle": air_idle_alert.detect,
    "outdated": outdated_alert.detect,
    "spy": spy_page.detect_save,
    "navy": navy_page.detect,
    "dlc": dlc_page.detect_save,
    "empty plans": armies_view.detect_empty_plans,
    "bombs": projects_raids.detect_bombs,
}


def _saves() -> list[Path]:
    if not SAVES:
        return []
    folder = Path(SAVES)
    return sorted([*folder.glob("*.hoi4"), *folder.glob("*.hoi4.gz")], key=lambda p: p.name)


def _text(path: Path) -> str:
    data = gzip.decompress(path.read_bytes()) if path.suffix == ".gz" else path.read_bytes()
    return data.decode("utf-8", errors="replace")


def _order(count: int) -> list[tuple[int, int]]:
    """Every pair that follows one another, then a skipped save, then back to an earlier one and
    on from there."""
    pairs = [(i, i + 1) for i in range(count - 1)]
    return [*pairs, (0, 2), (2, 1), (1, 2)]


def _alerts(detect, old: str, new: str, tag: str) -> list[tuple]:
    def ctx(text: str):
        return SimpleNamespace(save_text=text, tag=tag, index=None, save_path=None)

    try:
        return [dataclasses.astuple(alert) for alert in detect(ctx(old), ctx(new))]
    except Exception as exc:  # noqa: BLE001 - a detector that fails must fail the same way
        return [("raised", type(exc).__name__, str(exc))]


def _counted(monkeypatch, read: list) -> None:
    """Every reader behind the seven detectors writes down the text it has read (not one it
    could not place: that one is not kept, and is tried again by design)."""
    def wrap(module, name, text_of):
        real = getattr(module, name)

        def counted(*args, **kwargs):
            out = real(*args, **kwargs)
            read.append((f"{module.__name__.rsplit('.', 1)[-1]}.{name}", text_of(args[0])))
            return out

        monkeypatch.setattr(module, name, counted)

    for module, name in ((air_idle_alert, "reserve_planes"), (air_idle_alert, "idle_wings"),
                         (outdated_alert, "outdated_lines"), (navy_page, "snapshot"),
                         (projects_raids, "bomb_stock")):
        wrap(module, name, lambda text: text)
    for module in (spy_page, dlc_page):
        wrap(module, "snapshot", lambda ctx: ctx.save_text)
    wrap(armies_view, "armies", lambda scan: getattr(scan, "text", scan))


@pytest.mark.skipif(len(_saves()) < 3, reason="HOI4_REAL_SAVES names no folder with three real saves")
def test_1562_on_real_saves_every_alert_is_the_one_nothing_kept_gives(monkeypatch):
    paths = _saves()
    tags = [os.environ["HOI4_REAL_COUNTRY"].upper()] if os.environ.get("HOI4_REAL_COUNTRY") else list(MAJORS)
    readings.forget()
    read: list[tuple[str, str]] = []
    _counted(monkeypatch, read)
    texts: dict[int, str] = {}
    found, spared, last_new = 0, 0, None
    for old_at, new_at in _order(len(paths)):
        for at in list(texts):
            if at not in (old_at, new_at):
                del texts[at]                       # two texts in memory, as a responder has
        for at in (old_at, new_at):
            if at not in texts:
                texts[at] = _text(paths[at])
        old, new = texts[old_at], texts[new_at]
        pair = f"{paths[old_at].name} -> {paths[new_at].name}"
        for tag in tags:
            for name, detect in DETECTORS.items():
                monkeypatch.setenv("HOI4_DETECTOR_READINGS", "0")
                read.clear()
                plain = _alerts(detect, old, new, tag)
                old_reads = sum(1 for _what, text in read if text is old)
                monkeypatch.setenv("HOI4_DETECTOR_READINGS", "1")
                read.clear()
                kept = _alerts(detect, old, new, tag)
                assert kept == plain, f"{name} for {tag}: {pair}"
                found += len(kept)
                if old_at == last_new:
                    # the old save was the new one of the pair before: it is not read again
                    again = [what for what, text in read if text is old]
                    assert not again, f"{name} for {tag} read the save before again ({again}): {pair}"
                    spared += old_reads
        last_new = new_at
        assert readings.texts_kept() <= readings.TEXTS_KEPT
    print(f"{found} alerts compared; {spared} readings of a save before not read again")
    assert spared, "no detector read the save before with nothing kept: nothing was compared"
