"""#891: a text save cut short was read as a whole one.

The first 39 MB of a 65 MB save (what a crash or a full disk in the middle of a save leaves)
passed for the newest picture: WorldWatch.check returned True with no error, the own-country
reader took it too, and the looks answered from a world with fewer countries, air wings and
factions with no note (17 of 64 views differed on the real file, ``air`` 7,133 -> 97 characters).

A whole save closes every block it opens and the game ends it with its checksum line
(savegame.cut_short). The read every reader shares refuses a cut one (savegame.save_bytes), so
the watch, the own reader and the world tree keep the last whole save and say which file was
cut. Synthetic save and game folder (test_world_file's)."""

from __future__ import annotations

import os
import threading
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, fog, hooks, world_public
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.types import GameState
from hoi4_harness.world_public import WorldWatch
from test_world_file import build, read
from test_world_file import game as world_game

game = world_game  # the fixture, under its own name

WHOLE = (b'HOI4txt\ndate="1936.1.1.12"\nplayer="SWE"\ncountries={\n\tSWE={\n\t\tname="Sverige"\n'
         b'\t\tflags={\n\t\t}\n\t}\n\tGER={\n\t\tname="Reich"\n\t}\n}\n')
FOOTER = b'statistics_collection_enabled=no\r\nchecksum="9fb4d1bd00189a27b6b6666acb34a1ac"'


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    """What a save read publishes is process-wide (the ledger, the names, the bytes held): a
    test's own, so none reaches the tests after it."""
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(sg, "_CUT", None, raising=False)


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
    """The bytes of the autosave the game writes a month on."""
    whole = (game["saves"] / "autosave.hoi4").read_bytes()
    assert b'date="1936.3.1.12"' in whole
    return whole.replace(b'date="1936.3.1.12"', b'date="1936.4.1.12"')


def first_part(data: bytes) -> bytes:
    """The first 60% of a save, as a crash mid-write leaves it: it stops inside a block."""
    part = data[: len(data) * 6 // 10]
    assert part.count(b"{") > part.count(b"}"), "the cut must fall inside a block"
    return part


# --- what is a whole save -------------------------------------------------------------------------


def test_891_a_save_whose_blocks_all_close_is_whole_and_one_that_stops_inside_a_block_is_not():
    assert sg.cut_short(WHOLE) is None
    inside_one = WHOLE[: WHOLE.index(b"\tGER={")]              # countries={ is still open
    assert sg.cut_short(inside_one).startswith("it stops inside 1 open block,")
    inside_three = WHOLE[: WHOLE.index(b"\t\t}\n\t}\n\tGER")]   # countries, SWE and flags are
    assert sg.cut_short(inside_three).startswith("it stops inside 3 open blocks,")
    assert sg.cut_short(WHOLE[: WHOLE.index(b"countries")]) is None    # between two entries
    assert sg.cut_short(b"") is None and sg.cut_short(b"HOI4txt\n") is None


def test_891_a_brace_inside_a_string_is_not_a_block():
    assert sg.cut_short(b'a={ name="{{{" }\n') is None                  # three opened in a name
    assert sg.cut_short(b'a={ name="}}}" b={ c=1\n').startswith("it stops inside 2 open blocks")
    assert sg.cut_short(b'a={ name="a \\" { b" }\n') is None           # an escaped quote in it


def test_891_a_save_that_ends_with_the_games_checksum_line_is_whole():
    assert sg.cut_short(WHOLE + FOOTER) is None
    assert sg.cut_short(WHOLE + FOOTER + b"\r\n") is None
    # the line is written after every block has closed: with it the save is whole, whatever
    # a name in it holds
    assert sg.cut_short(b'a={ name="{" }\n' + FOOTER) is None
    # cut inside the checksum itself: every block is closed, nothing of the world is missing
    assert sg.cut_short(WHOLE + FOOTER[:-12]) is None
    # a checksum key further up is not the last line
    assert sg.cut_short(b'checksum="ab12"\na={ b={\n').startswith("it stops inside 2 open blocks")


def test_891_a_zipped_or_binary_save_is_not_judged_by_its_braces():
    assert sg.cut_short(b"PK\x03\x04{{{{") is None
    assert sg.cut_short(b"HOI4bin{{{{") is None


# --- the read every reader shares -----------------------------------------------------------------


def test_891_the_shared_read_refuses_a_cut_save_and_reads_a_whole_one_as_before(tmp_path):
    path = write(tmp_path / "autosave.hoi4", WHOLE)
    assert sg.save_bytes(path) == WHOLE
    assert sg.read_text(path) == WHOLE.decode()
    assert hooks.save_text(path) == WHOLE.decode()
    assert world_public.read(path).date == "1936.1.1.12"
    write(path, first_part(WHOLE))
    with pytest.raises(sg.SaveCutShort) as caught:
        sg.save_bytes(path)
    assert str(caught.value).startswith("autosave.hoi4 is cut short: it stops inside 2 open blocks")
    # the readers that wait for a file the game is still writing, and the ones that refuse a
    # save they cannot use, both catch it
    assert isinstance(caught.value, OSError) and isinstance(caught.value, ValueError)
    for reader in (sg.read_text, hooks.save_text, sg.read_save):
        with pytest.raises(sg.SaveCutShort):
            reader(path)
    with pytest.raises(world_public.SaveUnreadable, match="the file is cut short: it stops inside 2"):
        world_public.read(path)
    with pytest.raises(sg.SaveCutShort):
        W.read_world(path, "SWE")


def test_891_a_cut_save_is_read_from_disk_once_however_often_it_is_asked_for(tmp_path):
    path = write(tmp_path / "autosave.hoi4", first_part(WHOLE))
    reads = sg.DISK_READS
    for _ in range(4):
        with pytest.raises(sg.SaveCutShort):
            sg.read_text(path)
    assert sg.DISK_READS == reads + 1


# --- the watch and the looks ----------------------------------------------------------------------


def test_891_the_watch_keeps_the_last_whole_save_names_the_cut_file_and_the_looks_say_so(game):
    path = game["saves"] / "autosave.hoi4"
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0) and watch.error is None
    key, text = watch.save_key, watch.text
    sight = baked.GameSight(watch)
    sight.ready.set()
    before = sight.lookup("public", None)
    assert "save_note" not in before and before["save_date"] == "1936-03-01"

    newer = next_month(game)
    write(path, first_part(newer))
    assert not watch.check(settle_seconds=0)                 # not taken as the newest picture
    assert watch.error.startswith("autosave.hoi4: the file is cut short: it stops inside ")
    assert watch.save_key == key and watch.world.date == "1936.3.1.12"
    assert watch.text.startswith("(The newest save could not be read: autosave.hoi4: the file is "
                                 "cut short")
    assert watch.text.endswith(text)                         # above the last whole save's text
    after = sight.lookup("public", None)
    assert "autosave.hoi4" in after["save_note"] and "cut short" in after["save_note"]
    assert {k: v for k, v in after.items() if k != "save_note"} == before

    write(path, newer)                                       # the game writes it to its end
    assert watch.check(settle_seconds=0) and watch.error is None
    assert watch.world.date == "1936.4.1.12"
    whole = sight.lookup("public", None)
    assert "save_note" not in whole and whole["save_date"] == "1936-04-01"


def test_891_the_plugin_views_text_is_the_last_whole_saves(game):
    path = game["saves"] / "autosave.hoi4"
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.check(settle_seconds=0)
    text = watch.save_text()
    assert 'date="1936.3.1.12"' in text
    write(path, first_part(next_month(game)))
    assert not watch.check(settle_seconds=0)
    assert watch.save_text() == text and watch._context().text() == text


# --- the own-country reader -----------------------------------------------------------------------


def test_891_the_own_reader_keeps_its_world_and_says_which_file_was_cut(game):
    path = game["saves"] / "autosave.hoi4"
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"])
    world = observer.refresh(state("1936-03-05"))
    assert world is not None and world.date == "1936-03-01" and observer.error is None
    key = observer._key

    newer = next_month(game)
    write(path, first_part(newer))
    assert observer.refresh(state("1936-04-02")) is world    # the picture it had
    assert observer.error.startswith("autosave.hoi4 is cut short: it stops inside ")
    assert observer._key == key
    reads = sg.DISK_READS
    assert observer.refresh(state("1936-04-02")) is world    # asked again: no second disk read
    assert sg.DISK_READS == reads

    write(path, newer)
    fresh = observer.refresh(state("1936-04-02"))
    assert fresh is not world and fresh.date == "1936-04-01" and observer.error is None


# --- the world tree -------------------------------------------------------------------------------


def pages(game) -> dict[str, str]:
    return {str(p.relative_to(game["out"])).replace("\\", "/"): p.read_text(encoding="utf-8")
            for p in game["out"].rglob("*.md")}


def test_891_the_world_tree_keeps_its_pages_and_its_index_names_the_cut_file(game):
    tree, _report = build(game)
    tree.refresh()                                           # a second build of the same save
    before = pages(game)
    assert "cut short" not in before["INDEX.md"]
    write(game["saves"] / "autosave.hoi4", first_part(next_month(game)))
    tree.refresh()
    after = pages(game)
    assert set(after) == set(before)
    changed = sorted(p for p in before if after[p] != before[p])
    assert changed == ["INDEX.md"], changed
    assert "save: autosave.hoi4 is cut short: it stops inside " in read(game, "INDEX.md")


def test_891_the_pages_keep_the_text_of_the_save_the_picture_came_from(tmp_path):
    save = write(tmp_path / "autosave.hoi4", WHOLE)
    holder = SimpleNamespace(_lock=threading.RLock(), _save_text=None, save_reads=0)
    text_for = WF.WorldFile._save_text_for.__get__(holder)
    assert text_for(save) == WHOLE.decode()
    write(save, first_part(WHOLE))
    assert text_for(save) == WHOLE.decode()                  # not '' and not the first part
    write(save, WHOLE.replace(b"Sverige", b"Sweden"), 120)   # the next whole save
    assert "Sweden" in text_for(save)


def test_891_a_cut_save_with_no_whole_one_before_it_gives_the_pages_no_text(tmp_path):
    save = write(tmp_path / "autosave.hoi4", first_part(WHOLE))
    holder = SimpleNamespace(_lock=threading.RLock(), _save_text=None, save_reads=0)
    assert WF.WorldFile._save_text_for.__get__(holder)(save) == ""
