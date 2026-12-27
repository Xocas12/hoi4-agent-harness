"""#905: the game writes the next autosave over the file while the watch still holds the last one.

Until the watch has read it (a 5 s settle, the poll, the parse; every game month) the readers
that keep a save's facts were asked with the old save's text and kept the answer under the new
file's stat. That key stayed good until the next autosave, so after the watch had read the new
save 19 of 44 views of a real game went on answering from the old one, ``construction`` and
``production`` under the old date. A world tree pass in the same window took the file's text by
its stat too: 23 of 154 pages were rewritten from the new save's text under the old save's
date, read in the responder's tick (14.2 s of CPU).

The readers keep a save's facts under the key of the read the text came from (hooks.save_stamp),
for the two saves that are in play then (hooks.make_room, hooks.settle), and the tree's pages
keep the text of the save their picture came from. Synthetic save and game folder
(test_world_file's)."""

from __future__ import annotations

import os
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    air_navy,
    baked,
    coast_reserve,
    designs,
    diplomacy_claims,
    domain_glue,
    espionage,
    fog,
    hooks,
    industry_save,
    peace,
    savescan,
    world_public,
)
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.types import GameState
from hoi4_harness.world_public import WorldWatch
from test_world_file import game as world_game

game = world_game  # the fixture, under its own name

MARCH, APRIL = "1936.3.1", "1936.4.1"
PER_SAVE = ((industry_save, "_CACHE"), (peace, "_CACHE"), (espionage, "_CACHE"),
            (diplomacy_claims, "_CACHE"), (designs, "_CACHE"), (designs, "_TEXT"),
            (coast_reserve, "_NAVY"), (air_navy, "_CACHE"), (savescan, "_SCANS"))


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    """What a save read publishes is process-wide (the ledger, the names, the bytes held, the
    readers' facts per save): a test's own, so none reaches the tests after it."""
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(designs, "_SAVES", {})
    monkeypatch.setattr(savescan, "_LAST", None, raising=False)       # its name before #905
    kept = [getattr(module, name, None) for module, name in PER_SAVE]
    for cache in kept:
        if cache is not None:
            cache.clear()
    yield
    for cache in kept:
        if cache is not None:
            cache.clear()


def state(day):
    return GameState(country="SWE", date=day)


def write(path, data: bytes, seconds_later: float = 60.0):
    """The game wrote ``path`` again: these bytes, and a later modification time."""
    before = path.stat().st_mtime if path.exists() else None
    path.write_bytes(data)
    if before is not None:
        os.utime(path, (before + seconds_later, before + seconds_later))
    return path


def next_month(game) -> bytes:
    """The autosave the game writes a month on: a later date, a fleet and an air wing renamed."""
    whole = (game["saves"] / "autosave.hoi4").read_bytes()
    for old in (b'date="1936.3.1.12"', b"Kustflottan", b"Jaktflottilj 1"):
        assert old in whole
    return (whole.replace(b'date="1936.3.1.12"', b'date="1936.4.1.12"')
            .replace(b"Kustflottan", b"Nordflottan").replace(b"Jaktflottilj 1", b"Jaktflottilj 9"))


def day(found) -> str:
    """The date of the save a reader's answer was read from, as ``1936.3.1``."""
    text = getattr(found, "text", None)
    if text is not None and not getattr(found, "date", None):
        date = text.split('date="', 1)[1].split('"', 1)[0]
    else:
        date = found["date"] if isinstance(found, dict) else found.date
    return ".".join(str(date).split(".")[:3])


#: Every reader that keeps a save's facts, by the name its cache has in the issue.
READERS = {
    "industry_save.from_context": industry_save.from_context,
    "peace.save_facts": peace.save_facts,
    "savescan.of": savescan.of,
    "espionage.picture": espionage.picture,
    "diplomacy_claims.read": diplomacy_claims.read,
    "designs.own_save": lambda ctx: designs.own_save("SWE", ctx),
    "air_navy._read": air_navy._read,
}


# --- the key ----------------------------------------------------------------------------------------


def test_905_a_save_stamp_is_the_key_of_the_read_the_text_came_from_else_the_files(tmp_path):
    path = tmp_path / "autosave.hoi4"
    path.write_bytes(b"HOI4txt\n")
    stat = path.stat()
    on_disk = (str(path), stat.st_mtime, stat.st_size)
    assert hooks.save_stamp(hooks.ViewContext(save_path=path)) == on_disk
    held = (str(path), stat.st_mtime - 3600.0, 123)
    ctx = hooks.ViewContext(save_path=path, save_key=held)
    assert hooks.save_stamp(ctx) == held                      # not what is on disk now
    assert hooks.save_stamp(hooks.ViewContext()) is None
    assert hooks.save_stamp(hooks.ViewContext(save_path=tmp_path / "gone.hoi4")) is None


def test_905_a_watch_context_gives_the_text_of_the_save_its_key_names(game):
    path = game["saves"] / "autosave.hoi4"
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0)
    march = watch.save_key
    write(path, next_month(game))
    in_window = watch._context()                              # a look before the watch reads it
    assert in_window.save_key == march
    assert watch.check(settle_seconds=0) and watch.save_key != march
    # that look is still being drawn when the watch takes the new save: its text stays the
    # save its key names
    assert in_window.save_key == march and 'date="1936.3.1.12"' in in_window.text()
    assert hooks.save_stamp(in_window) == march
    after = watch._context()
    assert after.save_key == watch.save_key and 'date="1936.4.1.12"' in after.text()
    assert hooks.save_stamp(after) == watch.save_key


# --- the readers ------------------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(READERS))
def test_905_a_reader_asked_in_the_window_answers_from_the_new_save_once_the_watch_has_read_it(
        game, name):
    reader = READERS[name]
    path = game["saves"] / "autosave.hoi4"
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0)
    assert day(reader(watch._context())) == MARCH
    write(path, next_month(game))                             # the game writes the next autosave
    assert day(reader(watch._context())) == MARCH             # a look in the window: the old save
    assert watch.check(settle_seconds=0) and watch.world.date == "1936.4.1.12"
    assert day(reader(watch._context())) == APRIL


def test_905_the_enemy_navy_of_the_coast_view_is_kept_by_the_save_its_text_is(game, monkeypatch):
    monkeypatch.setattr(air_navy, "region_map", lambda index: ({}, {}, set()))
    path = game["saves"] / "autosave.hoi4"
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0)

    def kept(ctx) -> str:
        coast_reserve.enemy_navy(ctx.text(), "SWE", ctx.world, None, lambda tag: None,
                                 key=hooks.save_stamp(ctx))
        return day(coast_reserve._NAVY[hooks.save_stamp(ctx)])

    assert kept(watch._context()) == MARCH
    write(path, next_month(game))
    assert kept(watch._context()) == MARCH
    assert watch.check(settle_seconds=0)
    assert kept(watch._context()) == APRIL


def test_905_a_look_in_the_window_does_not_stand_for_the_month(game):
    path = game["saves"] / "autosave.hoi4"
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0)
    sight = baked.GameSight(watch)
    sight.ready.set()
    for view in ("production", "construction", "mio", "peace"):
        assert sight.lookup(view, None)["date"] == "1936.3.1.12", view
    write(path, next_month(game))
    watch.cache.clear_except(None)                            # a new game day: drawn again
    for view in ("production", "construction", "mio", "peace"):
        assert sight.lookup(view, None)["date"] == "1936.3.1.12", view     # the watch's save
    assert watch.check(settle_seconds=0)
    for view in ("production", "construction", "mio", "peace"):
        assert sight.lookup(view, None)["date"] == "1936.4.1.12", view


# --- two saves in play ------------------------------------------------------------------------------


def test_905_a_reader_keeps_two_saves_and_lets_the_older_go_when_the_watch_has_read_the_newer():
    cache = hooks.per_save({})
    try:
        march, april, may = ("s", 1.0, 10), ("s", 2.0, 10), ("s", 3.0, 10)
        for save in (march, april):
            hooks.make_room(cache, save)
            cache[save] = save
        hooks.make_room(cache, march)                         # asked again: both stay
        assert list(cache) == [march, april]
        hooks.make_room(cache, may)
        cache[may] = may
        assert list(cache) == [april, may]                    # the one stored longest ago went
        hooks.settle(april)                                   # the watch is behind the tree
        assert list(cache) == [april, may]                    # a save written after it stays
        hooks.settle(may)
        assert list(cache) == [may]
        cache[("text", 7)] = "a key that names no file"
        hooks.settle(may)
        assert list(cache) == [may]
    finally:
        hooks._PER_SAVE[:] = [row for row in hooks._PER_SAVE if row[0] is not cache]


def test_905_a_cache_keyed_by_save_and_tag_keeps_every_tag_of_two_saves():
    cache = hooks.per_save({}, lambda key: key[0])
    try:
        march, april, may = ("s", 1.0, 10), ("s", 2.0, 10), ("s", 3.0, 10)
        for save in (march, april, may):
            for tag in ("SWE", "GER"):
                hooks.make_room(cache, save, lambda key: key[0])
                cache[(save, tag)] = tag
        assert sorted(cache) == sorted((save, tag) for save in (april, may) for tag in ("SWE", "GER"))
        hooks.settle(may)
        assert sorted(cache) == [(may, "GER"), (may, "SWE")]
    finally:
        hooks._PER_SAVE[:] = [row for row in hooks._PER_SAVE if row[0] is not cache]


def test_905_two_saves_taking_turns_are_each_parsed_once(game, monkeypatch):
    """The tree's pages on the new save and the looks on the old one, turn about."""
    path = game["saves"] / "autosave.hoi4"
    old_text = path.read_bytes().decode()
    stat = path.stat()
    old = hooks.ViewContext(tag="SWE", player="GER", save_path=path,
                            save_key=(str(path), stat.st_mtime, stat.st_size))
    old._text = old_text
    write(path, next_month(game))
    stat = path.stat()
    new = hooks.ViewContext(tag="SWE", player="GER", save_path=path,
                            save_key=(str(path), stat.st_mtime, stat.st_size))
    new._text = path.read_bytes().decode()
    parses: list[str] = []
    real = {"industry": industry_save._country, "peace": peace.read_save,
            "claims": diplomacy_claims.parse, "scan": savescan.SaveScan.__init__}
    monkeypatch.setattr(industry_save, "_country",
                        lambda *a, **k: parses.append("industry") or real["industry"](*a, **k))
    monkeypatch.setattr(peace, "read_save", lambda text: parses.append("peace") or real["peace"](text))
    monkeypatch.setattr(diplomacy_claims, "parse",
                        lambda text: parses.append("claims") or real["claims"](text))
    monkeypatch.setattr(savescan.SaveScan, "__init__",
                        lambda self, text: parses.append("scan") or real["scan"](self, text))
    for _ in range(3):
        for ctx, date in ((old, MARCH), (new, APRIL)):
            assert day(industry_save.from_context(ctx)) == date
            assert day(peace.save_facts(ctx)) == date
            assert day(diplomacy_claims.read(ctx)) == date
            assert day(savescan.of(ctx)) == date
    assert sorted(parses) == ["claims", "claims", "industry", "industry", "peace", "peace",
                              "scan", "scan"]


# --- the world tree ---------------------------------------------------------------------------------


def pages(game) -> dict[str, str]:
    return {str(p.relative_to(game["out"])).replace("\\", "/"): p.read_text(encoding="utf-8")
            for p in game["out"].rglob("*.md")}


def session(game):
    """A session's readers as baked.GameSight wires them: the watch, the own reader, and a world
    tree whose observer follows the own reader and never reads a save itself."""
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0)
    own = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    assert own.refresh(state("1936-03-05")) is not None
    tree = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                        game_dir=game["root"], layer=game["layer"],
                        observer=baked.held_observer(own), public=watch)
    tree.refresh()
    tree.refresh()                                            # a second build of the same save
    return watch, own, tree


#: Pages built from the save's text, and how each prints that save's date.
TEXT_PAGES = {"air.md": "save {}.12)", "navy.md": "save {}.12)", "dlc/mio.md": "date: {}.12",
              "dlc/peace.md": "date: {}.12", "dlc/claims.md": "date: {}",
              "espionage.md": "Save date {}.", "fronts/coast_reserve.md": "(save of {}.12)"}


def dated(found: dict[str, str], date: str) -> list[str]:
    """The text pages that say they were built from the save of ``date``."""
    return sorted(page for page, line in TEXT_PAGES.items() if line.format(date) in found[page])


def test_905_a_tree_pass_in_the_window_reads_no_save_and_rewrites_no_page(game):
    watch, own, tree = session(game)
    before = pages(game)
    assert dated(before, MARCH) == sorted(TEXT_PAGES) and "Kustflottan" in before["you/navy-air.md"]
    reads, disk = tree.save_reads, sg.DISK_READS
    write(game["saves"] / "autosave.hoi4", next_month(game))  # the game writes the next autosave
    tree.refresh()                                            # the responder's log pass
    assert pages(game) == before
    assert (tree.save_reads, sg.DISK_READS) == (reads, disk)

    # the session reads the new save: the pages are that save's
    assert own.refresh(state("1936-04-02")).date == "1936-04-01"
    assert watch.check(settle_seconds=0)
    tree.refresh()
    after = pages(game)
    assert dated(after, APRIL) == sorted(TEXT_PAGES) and dated(after, MARCH) == []
    assert "Nordflottan" in after["you/navy-air.md"] and "as of 1936-04-01" in after["air.md"]


def test_905_the_pages_follow_the_own_reader_when_it_is_ahead_of_the_watch(game):
    """#612: a busy watch is minutes behind a save the own reader has caught up with. The tree
    then builds from that save, picture and text, and the looks go on with the watch's."""
    watch, own, tree = session(game)
    march = watch.save_key
    write(game["saves"] / "autosave.hoi4", next_month(game))
    assert own.refresh(state("1936-04-02")).date == "1936-04-01"     # the watch has not read it
    tree.refresh()
    after = pages(game)
    assert dated(after, APRIL) == sorted(TEXT_PAGES) and "as of 1936-04-01" in after["navy.md"]
    assert "Nordflottan" in after["you/navy-air.md"]
    assert day(savescan.of(watch._context())) == MARCH                # a look: the watch's save
    assert set(savescan._SCANS) >= {march}
    assert watch.check(settle_seconds=0)
    assert march not in savescan._SCANS                               # let go of when read


def test_905_the_pages_text_is_the_save_the_picture_came_from(tmp_path):
    save = tmp_path / "autosave.hoi4"
    write(save, b'HOI4txt\ndate="1936.3.1.12"\n')
    first = save.stat()
    observer = SimpleNamespace(_key=(str(save), first.st_mtime))
    holder = SimpleNamespace(_lock=threading.RLock(), _save_text=None, save_reads=0,
                             _observer=observer)
    keyed = WF.WorldFile._save_text_keyed.__get__(holder)
    march = (str(save), first.st_mtime, first.st_size)
    assert keyed(save) == (march, 'HOI4txt\ndate="1936.3.1.12"\n')
    write(save, b'HOI4txt\ndate="1936.4.1.12"\nmore=yes\n')   # the next autosave, over it
    reads = sg.DISK_READS
    assert keyed(save) == (march, 'HOI4txt\ndate="1936.3.1.12"\n')
    assert (holder.save_reads, sg.DISK_READS) == (1, reads)   # the file was not read
    second = save.stat()
    observer._key = (str(save), second.st_mtime)              # the own reader has read it
    assert keyed(save) == ((str(save), second.st_mtime, second.st_size),
                           'HOI4txt\ndate="1936.4.1.12"\nmore=yes\n')
    assert holder.save_reads == 2


def test_905_the_pages_take_the_pictures_text_from_the_watch_when_the_tree_holds_none(tmp_path):
    save = tmp_path / "autosave.hoi4"
    write(save, b'HOI4txt\ndate="1936.3.1.12"\n')
    first = save.stat()
    march = (str(save), first.st_mtime, first.st_size)
    watch = SimpleNamespace(_data=(march, b'HOI4txt\ndate="1936.3.1.12"\n'),
                            save_text=lambda: 'HOI4txt\ndate="1936.3.1.12"\n')
    write(save, b'HOI4txt\ndate="1936.4.1.12"\nmore=yes\n')
    holder = SimpleNamespace(_lock=threading.RLock(), _save_text=None, save_reads=0,
                             _observer=SimpleNamespace(_key=(str(save), first.st_mtime)),
                             _public_src=watch)
    reads = sg.DISK_READS
    assert WF.WorldFile._save_text_keyed.__get__(holder)(save) == (
        march, 'HOI4txt\ndate="1936.3.1.12"\n')
    assert (holder.save_reads, sg.DISK_READS) == (0, reads)


def test_905_a_page_context_hands_the_readers_the_key_of_its_text(tmp_path):
    save = tmp_path / "autosave.hoi4"
    write(save, b'HOI4txt\ndate="1936.3.1.12"\n')
    first = save.stat()
    march = (str(save), first.st_mtime, first.st_size)
    holder = SimpleNamespace(_lock=threading.RLock(), _save_text=None, save_reads=0,
                             _observer=SimpleNamespace(_key=(str(save), first.st_mtime)))
    src = SimpleNamespace(me="SWE", player="GER", world=SimpleNamespace(path=save), pic=None,
                          public=None, state=None, ledger={}, date="", save_date="", log_date="",
                          log_date_any="", problems=[])

    def context():
        ctx = WF.PageContext(src, text_source=WF.WorldFile._save_text_keyed.__get__(holder))
        ctx.save_path = save
        return ctx

    assert context().save_key == march
    write(save, b'HOI4txt\ndate="1936.4.1.12"\nmore=yes\n')
    ctx = context()                                           # a pass in the window
    view = domain_glue.view_context(ctx)
    assert ctx.save_key == march and view.save_key == march
    assert hooks.save_stamp(view) == march and hooks.save_stamp(ctx) == march
    assert 'date="1936.3.1.12"' in view.text() and Path(view.save_path) == save
    # a context with no keyed source goes by the file, as before
    plain = WF.PageContext(src, text_source=WF.WorldFile._save_text_for.__get__(holder))
    assert plain.save_key is None
