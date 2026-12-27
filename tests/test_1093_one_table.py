"""#1093: one English table and one ``.gui`` container index, read once.

A country's first plan compile on KaiserreduX spent more than half its time in one function:
``surface.english`` opened every English localisation file of the playset at each call (688
files, 74 MB), and the surface catalog called it window by window; ``gui_containers`` did the
same with the 502 ``.gui`` files. Here the answers are held to the readers as they were
(tests/before_1093.py), key for key and in the same order, with the generated-files cache off,
empty and filled; the files are opened once however many callers, contexts and threads ask;
a filled cache opens none; a changed file or a changed reader is never served from an entry of
before; and the table is a file in the cache, not 170 MB kept by every process.
"""

from __future__ import annotations

import os
import random
import re
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import before_1093 as before
from hoi4_harness import gencache
from hoi4_harness.identifiers import Playset
from hoi4_harness.modcontext import catalog as C
from hoi4_harness.modcontext import surface as SF
from hoi4_harness.modcontext.catalog import SurfaceCatalog
from hoi4_harness.modcontext.surface import ModContext

SRC = Path(__file__).resolve().parent.parent / "src"

GAME_A = (
    "\ufeffl_english:\n"
    ' KEY_A:0 "Value A"\n'
    ' KEY_A:0 "Value A again (the first one stands)"\n'
    ' key.with.dots:1 "dots"\n'
    ' key-with-hyphen: "hyphen"\n'
    '\tTABBED:0 "after a tab"\n'
    " NO_QUOTES:0 value without quotes\n"
    ' # COMMENTED:0 "a comment line"\n'
    ' COLOURED:0 "\u00a7Yyellow\u00a7! and $KEY_A$ and [Root.GetName] \u00a3pol_power  spaced"\n'
    ' EMPTY:0 ""\n'
    ' QUOTES:0 "he said "hi" twice"\n'
    ' TRAILING:0 "text" # a comment "with quotes"\n'
    ' ACCENT_\u00e9:0 "\u00e9t\u00e9"\n'
    ' NEWLINES:0 "one\\ntwo\\tthree"\n'
    " not a key at all\n"
    ' SPACED KEY:0 "a space in the key"\n'
    ' : "no key"\n'
)
GAME_B = (
    "l_english:\r\n"
    ' KEY_A:0 "from the second file (the first file stands)"\r\n'
    ' KEY_B:0 "B with CRLF"\r\n'
    ' SHARED:0 "the game\'s"\r\n'
    ' ONLY_GAME:9 "only the game has this"\r\n'
)
GAME_REPLACE = (
    "l_english:\n"
    ' KEY_B:0 "B replaced by the game\'s replace folder"\n'
    ' REPLACED_ONLY:0 "named in a replace folder alone"\n'
)
GAME_FRENCH = 'l_french:\n KEY_A:0 "en francais"\n FRENCH_ONLY:0 "non"\n'
MOD_ONE = (
    "l_english:\n"
    ' KEY_A:0 "the first mod\'s (the game\'s stands: its file is read first)"\n'
    ' SHARED:0 "the first mod\'s"\n'
    ' MOD_ONE_KEY:0 "one"\n'
    ' KEY_C:0 "C from the first mod"\n'
)
MOD_ONE_REPLACE = (
    "l_english:\n"
    ' SHARED:0 "the first mod\'s replace wins"\n'
    ' KEY_C:0 "C replaced once"\n'
)
MOD_TWO_SAME_FILE = (       # same relative path as the game's second file: it stands in its place
    "l_english:\n"
    ' KEY_B:0 "B from the second mod\'s copy of the file"\n'
    ' MOD_TWO_KEY:0 "two"\n'
)
MOD_TWO_REPLACE = (
    "l_english:\n"
    ' KEY_C:0 "C replaced twice (the later replace file wins)"\n'
)

GUI_GAME = """guiTypes = {
\tcontainerWindowType = {
\t\tname = "main_window"
\t\tposition = { x = 0 y = 0 }
\t\ticonType = { name = "main_icon" spriteType = "GFX_x" }
\t\tbuttonType = { name = "main_button" buttonText = "MAIN_BUTTON_TEXT" pdx_tooltip = "MAIN_TT" }
\t\tcontainerWindowType = {
\t\t\tname = "inner_window"
\t\t\tinstantTextBoxType = { name = "inner_text" text = "INNER_TEXT" }
\t\t}
\t}
\tcontainerWindowType = {
\t\tname = unquoted_window
\t\tbuttonType = { name = "b1" text = "B1" }
\t}
\tcontainerWindowType = {
\t\tposition = { x = 1 y = 1 }
\t\tbuttonType = { name = "in_a_window_without_a_name" }
\t}
}
"""
GUI_GAME_TWO = """guiTypes = {
\tcontainerWindowType = {
\t\tname = "second_file_window"
\t\tbuttonType = { name = "mentions_main_window" text = "main_window" }
\t}
\tcontainerWindowType = {
\t\tname = "twice_in_one_file"
\t\ticonType = { name = "first_block" }
\t}
\tcontainerWindowType = {
\t\tname = "twice_in_one_file"
\t\ticonType = { name = "second_block" }
\t}
}
"""
GUI_MOD = """guiTypes = {
\tcontainerWindowType = {
\t\tname = "main_window"
\t\tbuttonType = { name = "mod_button" buttonText = "MOD_BUTTON_TEXT" }
\t}
\tcontainerWindowType = {
\t\tname = "mod_window"
\t\tcontainerWindowType = {
\t\t\tname = "inner_window"
\t\t\ticonType = { name = "the_mod_s_inner_icon" }
\t\t}
\t}
}
"""


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def make_playset(root: Path) -> Playset:
    game, one, two = root / "game", root / "mod_one", root / "mod_two"
    (game / "common").mkdir(parents=True)
    _write(game / "localisation" / "english" / "a_l_english.yml", GAME_A)
    _write(game / "localisation" / "english" / "b_l_english.yml", GAME_B)
    _write(game / "localisation" / "replace" / "english" / "r_l_english.yml", GAME_REPLACE)
    _write(game / "localisation" / "french" / "a_l_french.yml", GAME_FRENCH)
    _write(game / "interface" / "main.gui", GUI_GAME)
    _write(game / "interface" / "second.gui", GUI_GAME_TWO)
    _write(game / "interface" / "not_a_gui.gfx", "spriteTypes = { }\n")
    _write(one / "descriptor.mod", 'name="Mod One"\n')
    _write(one / "localisation" / "english" / "one_l_english.yml", MOD_ONE)
    _write(one / "localisation" / "replace" / "english" / "one_replace_l_english.yml", MOD_ONE_REPLACE)
    _write(one / "interface" / "zz_mod.gui", GUI_MOD)
    _write(two / "descriptor.mod", 'name="Mod Two"\n')
    _write(two / "localisation" / "english" / "b_l_english.yml", MOD_TWO_SAME_FILE)
    _write(two / "localisation" / "replace" / "english" / "two_replace_l_english.yml", MOD_TWO_REPLACE)
    return Playset.from_paths(game, [one, two])


KEYS = ["KEY_A", "KEY_B", "KEY_C", "key.with.dots", "key-with-hyphen", "TABBED", "NO_QUOTES",
        "COMMENTED", "COLOURED", "EMPTY", "QUOTES", "TRAILING", "ACCENT_\u00e9", "NEWLINES",
        "SHARED", "ONLY_GAME", "REPLACED_ONLY", "FRENCH_ONLY", "MOD_ONE_KEY", "MOD_TWO_KEY",
        "l_english", "SPACED KEY", "", "no_such_key", "KEY", "KEY_"]
WINDOWS = ["main_window", "inner_window", "unquoted_window", "second_file_window",
           "twice_in_one_file", "mod_window", "no_such_window", "main", "in_a_window_without_a_name",
           "mod_button", ""]


def key_sets() -> list:
    rng = random.Random(1093)
    sets: list = [None, set(), set(KEYS), {"KEY_A"}, {"no_such_key"}, frozenset({"KEY_B", "KEY_C"})]
    for size in (1, 2, 3, 5, 8, 13):
        sets += [set(rng.sample(KEYS, size)) for _ in range(6)]
    return sets


def window_sets() -> list:
    rng = random.Random(1093)
    sets: list = [set(), set(WINDOWS) - {""}, {"main_window"}, {"no_such_window"},
                  {"inner_window", "mod_window"}, {"twice_in_one_file"}]
    for size in (1, 2, 3, 5):
        sets += [set(rng.sample(WINDOWS[:-1], size)) for _ in range(6)]
    return sets


def boxes(found: dict) -> list:
    """A ``gui_containers`` answer with its order: every field of every box."""
    return [(name, box.name, box.file, list(box.elements.items()), list(box.texts))
            for name, box in found.items()]


def fresh_table() -> None:
    """What a new process holds: no table. (The readers before #1093 kept none, so there is
    nothing to drop there and the tests that count reads fail on them by their counts.)"""
    table = getattr(SF, "_ENGLISH", None)
    if table is not None:
        table.drop()


@pytest.fixture
def playset(tmp_path_factory):
    # not tmp_path: its name holds the test's, and a test named after English would make
    # every file of the playset an English one (the readers look for "english" in the path)
    return make_playset(tmp_path_factory.mktemp("playset") / "files")


@pytest.fixture
def own_cache(tmp_path, monkeypatch):
    """A cache folder of this test's own, empty, and no table left from another test."""
    folder = tmp_path / "gencache"
    monkeypatch.setenv("HOI4_GENCACHE_DIR", str(folder))
    monkeypatch.delenv("HOI4_GENCACHE", raising=False)
    fresh_table()
    yield folder
    fresh_table()


@pytest.fixture
def reads(monkeypatch):
    """Every ``Path.read_text`` of a localisation or ``.gui`` file, by suffix."""
    seen: dict[str, list] = {".yml": [], ".gui": []}
    real = Path.read_text

    def counting(self, *args, **kwargs):
        if self.suffix in seen:
            seen[self.suffix].append(str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counting)
    return seen


def context(playset) -> ModContext:
    return ModContext(SimpleNamespace(playset=playset))


def english_paths(playset) -> list:
    """The playset's English files, found here by the old reader's rule (not by the new code)."""
    return sorted(str(p) for p in playset.layered("localisation", "*.yml")
                  if "english" in p.as_posix().lower())


# --- the same answers ------------------------------------------------------------------------------


@pytest.mark.parametrize("cache", ["off", "empty", "filled"])
def test_1093_english_gives_what_the_old_reader_gave_key_for_key_and_in_its_order(
        playset, own_cache, monkeypatch, cache):
    if cache == "off":
        monkeypatch.setenv("HOI4_GENCACHE", "0")
    if cache == "filled":
        SF.english(playset, None)
        fresh_table()
    cleaners = [("default", None), ("identity", lambda value: value), ("upper", str.upper)]
    seen = 0
    for wanted in key_sets():
        for _label, clean in cleaners:
            old = before.english(playset, wanted) if clean is None else before.english(
                playset, wanted, clean=clean)
            new = SF.english(playset, wanted) if clean is None else SF.english(playset, wanted, clean=clean)
            assert list(new.items()) == list(old.items()), (wanted, _label)
            seen += len(new)
    assert seen > 200
    # the fixture holds what the rules are about: first wins, replace wins, the later replace wins
    table = SF.english(playset, None, clean=lambda value: value)
    assert table["KEY_A"] == "Value A"
    assert table["KEY_B"] == "B replaced by the game's replace folder"
    assert table["SHARED"] == "the first mod's replace wins"
    assert table["KEY_C"] == "C replaced twice (the later replace file wins)"
    assert table["TRAILING"] == 'text" # a comment "with quotes'
    assert "FRENCH_ONLY" not in table and "NO_QUOTES" not in table and "COMMENTED" not in table
    assert "ONLY_GAME" not in table          # the second mod's copy of the file stands in its place
    assert SF.english(playset, {"COLOURED"}) == {"COLOURED": SF._clean(table["COLOURED"])}
    assert "\u00a7" not in SF.english(playset, {"COLOURED"})["COLOURED"]


def test_1093_the_answer_is_the_caller_s_own_dict(playset, own_cache):
    first = SF.english(playset, None, clean=lambda value: value)
    first["KEY_A"] = "changed by a caller"
    first["ADDED"] = "by a caller"
    again = SF.english(playset, {"KEY_A", "ADDED"}, clean=lambda value: value)
    assert again == {"KEY_A": "Value A"}


@pytest.mark.parametrize("cache", ["off", "empty", "filled"])
def test_1093_names_and_raw_strings_are_what_the_old_lookups_gave(playset, own_cache, monkeypatch, cache):
    if cache == "off":
        monkeypatch.setenv("HOI4_GENCACHE", "0")
    if cache == "filled":
        SF.english(playset, None)
        fresh_table()
    ctx = context(playset)
    cat = SurfaceCatalog(ctx)
    old_names: dict = {}
    old_raw: dict = {}
    for wanted in key_sets():
        if wanted is None:
            continue
        wanted = set(wanted)
        assert dict(ctx.names(wanted)) == dict(before.names(old_names, playset, wanted))
        new, old = cat._raw_loc(wanted), before.raw_loc(old_raw, playset, wanted)
        assert list(new.items()) == list(old.items())
    assert ctx.names({"COLOURED"})["COLOURED"] == SF._clean(cat._raw_loc({"COLOURED"})["COLOURED"])
    assert cat._raw_loc({"COLOURED"})["COLOURED"].startswith("\u00a7Yyellow")
    assert ctx._cache["loc_missed"] == old_names["loc_missed"] >= {"no_such_key", "NO_QUOTES"}
    assert ctx._cache["catalog:raw_loc_missed"] == old_raw["catalog:raw_loc_missed"]


def test_1093_all_english_is_the_whole_raw_table_kept_by_the_context_that_asked(playset, own_cache, reads):
    ctx = context(playset)
    whole = before.english(playset, None, clean=lambda value: value)
    assert list(ctx.all_english().items()) == list(whole.items())
    assert ctx.all_english() is ctx.all_english()      # the atlas reads its pages from it
    reads[".yml"].clear()
    fresh_table()
    assert dict(ctx.names(set(KEYS))) == before.english(playset, set(KEYS))
    assert ctx.raw_english({"KEY_A", "no_such_key"}) == {"KEY_A": "Value A"}
    assert SF._ENGLISH._source is None                 # answered from the context's own table


@pytest.mark.parametrize("cache", ["off", "empty", "filled"])
def test_1093_gui_containers_are_what_the_old_reader_gave(playset, own_cache, monkeypatch, cache):
    if cache == "off":
        monkeypatch.setenv("HOI4_GENCACHE", "0")
    if cache == "filled":
        C.gui_containers(playset, {"main_window"})
        gencache.flush()
    ctx = context(playset)
    cat = SurfaceCatalog(ctx)
    old_cache: dict = {}
    seen = 0
    for wanted in window_sets():
        old = before.gui_containers(playset, set(wanted))
        new = C.gui_containers(playset, set(wanted))
        assert boxes(new) == boxes(old), wanted
        # the catalog's answer follows the asker's set, so the two are held together by name
        kept_old = before.containers(old_cache, playset, set(wanted))
        kept_new = cat.containers(set(wanted))
        assert sorted(boxes(kept_new)) == sorted(boxes(kept_old)), wanted
        seen += len(new)
    assert seen > 20
    found = C.gui_containers(playset, set(WINDOWS) - {""})
    assert found["main_window"].file == "zz_mod.gui"            # the later file's block wins
    assert list(found["main_window"].elements) == ["mod_button"]
    assert list(found["inner_window"].elements) == ["the_mod_s_inner_icon"]
    assert list(found["twice_in_one_file"].elements) == ["second_block"]
    assert list(found) == ["main_window", "inner_window", "unquoted_window", "second_file_window",
                           "twice_in_one_file", "mod_window"]    # where each name was first met


def test_1093_a_box_handed_out_is_the_caller_s_own(playset, own_cache):
    first = C.gui_containers(playset, {"main_window"})["main_window"]
    first.elements["added"] = "by a caller"
    first.texts.append(("x", "y"))
    again = C.gui_containers(playset, {"main_window"})["main_window"]
    assert "added" not in again.elements and ("x", "y") not in again.texts
    cat = SurfaceCatalog(context(playset))
    one = cat.containers({"main_window"})["main_window"]
    assert boxes({"main_window": one}) == boxes(before.gui_containers(playset, {"main_window"}))


# --- read once -------------------------------------------------------------------------------------


def test_1093_every_english_file_is_opened_once_for_all_callers(playset, own_cache, reads):
    contexts = [context(playset), context(playset)]
    catalogs = [SurfaceCatalog(ctx) for ctx in contexts]
    for wanted in key_sets():
        if wanted is None:
            continue
        for ctx, cat in zip(contexts, catalogs, strict=True):
            ctx.names(set(wanted))
            cat._raw_loc(set(wanted))
        SF.english(playset, set(wanted))
    assert sorted(reads[".yml"]) == english_paths(playset)
    assert len(english_paths(playset)) == 6


def test_1093_threads_asking_at_once_share_one_read(playset, own_cache, reads, monkeypatch):
    counting = Path.read_text

    def slow(self, *args, **kwargs):
        if self.suffix == ".yml":
            time.sleep(0.05)        # the other threads arrive while the first one is reading
        return counting(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", slow)
    answers: list = []

    def ask(keys):
        answers.append(dict(context(playset).names(set(keys))))

    threads = [threading.Thread(target=ask, args=(KEYS,)) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(answers) == 4 and all(a == answers[0] for a in answers)
    assert answers[0]["KEY_A"] == "Value A"
    assert sorted(reads[".yml"]) == english_paths(playset)


def test_1093_a_filled_cache_opens_no_english_file(playset, own_cache, reads):
    expected = before.english(playset, set(KEYS))
    SF.english(playset, None)                 # the first start: reads the files, fills the cache
    fresh_table()                        # a new process holds no table
    reads[".yml"].clear()
    assert SF.english(playset, set(KEYS)) == expected
    assert dict(context(playset).names(set(KEYS))) == expected
    assert reads[".yml"] == []


def test_1093_every_gui_file_is_read_once_for_a_context_and_none_from_a_filled_cache(
        playset, own_cache, reads):
    cat = SurfaceCatalog(context(playset))
    for wanted in window_sets():
        cat.containers(set(wanted))
    gui_files = sorted(str(p) for p in playset.layered("interface", "*.gui"))
    assert sorted(reads[".gui"]) == gui_files and len(gui_files) == 3
    expected = sorted(boxes(before.gui_containers(playset, {"main_window", "mod_window"})))
    reads[".gui"].clear()
    other = SurfaceCatalog(context(playset))            # another country of this process
    assert sorted(boxes(other.containers({"main_window", "mod_window"}))) == expected
    assert reads[".gui"] == []
    gencache.flush()
    gencache._BUNDLES.clear()                           # the next process: what is on disk
    again = SurfaceCatalog(context(playset))
    assert sorted(boxes(again.containers({"main_window", "mod_window"}))) == expected
    assert reads[".gui"] == []


# --- never stale -----------------------------------------------------------------------------------


def _touch(path: Path, text: str) -> None:
    """Rewrite ``path`` so that its size or its time differs from before."""
    was = path.stat()
    path.write_bytes(text.encode("utf-8"))
    now = path.stat()
    if (now.st_size, now.st_mtime_ns) == (was.st_size, was.st_mtime_ns):
        os.utime(path, ns=(now.st_atime_ns, now.st_mtime_ns + 2_000_000_000))


def test_1093_a_changed_english_file_is_read_again_and_the_old_table_is_not_served(
        playset, own_cache, reads):
    assert SF.english(playset, {"KEY_A", "MOD_ONE_KEY"}) == {"KEY_A": "Value A", "MOD_ONE_KEY": "one"}
    changed = Path(playset.game_dir) / "localisation" / "english" / "a_l_english.yml"
    _touch(changed, 'l_english:\n KEY_A:0 "a new value"\n NEW_KEY:0 "new"\n')
    reads[".yml"].clear()
    wanted = {"KEY_A", "NEW_KEY", "TABBED", "MOD_ONE_KEY"}
    assert SF.english(playset, wanted) == before.english(playset, wanted) == {
        "KEY_A": "a new value", "NEW_KEY": "new", "MOD_ONE_KEY": "one"}
    assert str(changed) in reads[".yml"]
    assert dict(context(playset).names(wanted)) == before.english(playset, wanted)
    # and with the process's table gone (the next start): still the new file, from the new entry
    fresh_table()
    assert SF.english(playset, wanted) == before.english(playset, wanted)


def test_1093_a_new_or_removed_english_file_is_another_table(playset, own_cache):
    assert "ADDED_KEY" not in SF.english(playset, None)
    added = Path(playset.game_dir) / "localisation" / "english" / "zz_added_l_english.yml"
    _write(added, 'l_english:\n ADDED_KEY:0 "added"\n')
    assert SF.english(playset, {"ADDED_KEY"}) == {"ADDED_KEY": "added"}
    added.unlink()
    assert SF.english(playset, {"ADDED_KEY", "KEY_A"}) == {"KEY_A": "Value A"}


def test_1093_a_changed_gui_file_is_read_again_and_no_other(playset, own_cache, reads):
    C.gui_containers(playset, {"main_window"})
    gencache.flush()
    changed = Path(playset.game_dir) / "interface" / "second.gui"
    _touch(changed, GUI_GAME_TWO.replace("second_block", "third_block"))
    wanted = {"twice_in_one_file", "main_window"}
    expected = boxes(before.gui_containers(playset, wanted))
    reads[".gui"].clear()
    found = C.gui_containers(playset, wanted)
    assert boxes(found) == expected
    assert list(found["twice_in_one_file"].elements) == ["third_block"]
    assert reads[".gui"] == [str(changed)]


def _edited_reader(paths: list) -> dict:
    """``read_english`` with one line of its code changed (the colon test is gone)."""
    names: dict = {}
    line_re = re.compile(r'^\s*([\w.\-]+):\d*\s*"(.*)"')
    for item in paths:
        path = Path(item)
        replacing = "replace" in path.parent.parts
        for line in path.read_text(encoding="utf-8-sig", errors="replace").splitlines():
            match = line_re.match(line)
            if match and (replacing or match.group(1) not in names):
                names[match.group(1)] = match.group(2)
    return names


def test_1093_the_table_s_key_holds_the_reader_s_code_and_not_the_rest_of_the_package(
        playset, own_cache, reads, monkeypatch):
    expected = before.english(playset, set(KEYS))
    SF.english(playset, None)
    fresh_table()
    # an edit to any other file of the package is a new code version: every other kind goes cold
    monkeypatch.setitem(gencache._CODE, "v", "another-version-of-the-package")
    reads[".yml"].clear()
    assert SF.english(playset, set(KEYS)) == expected
    assert reads[".yml"] == []                              # this table stayed warm
    # an edit to the reader itself: the entry of the old reader is not read back
    fresh_table()
    monkeypatch.setattr(SF, "read_english", _edited_reader)
    assert SF.english(playset, set(KEYS)) == expected
    assert sorted(reads[".yml"]) == english_paths(playset)


def test_1093_the_table_is_a_file_in_the_cache_and_no_process_keeps_it_in_memory(
        playset, own_cache, reads):
    assert SF.english(playset, {"KEY_A"}) == {"KEY_A": "Value A"}
    assert isinstance(SF._ENGLISH._source, sqlite3.Connection)
    files = sorted((own_cache / "english_db").glob("*.sqlite"))
    assert len(files) == 1
    held = sqlite3.connect(files[0])
    try:
        rows = list(held.execute("SELECT k, v FROM t ORDER BY rowid"))
    finally:
        held.close()
    assert rows == list(before.english(playset, None, clean=lambda value: value).items())
    assert not list((own_cache / "english_db").glob("*.tmp"))


def test_1093_with_the_cache_off_or_no_sqlite_the_process_keeps_the_table(
        playset, own_cache, monkeypatch, reads):
    expected = before.english(playset, set(KEYS))
    reads[".yml"].clear()
    monkeypatch.setattr(SF, "sqlite3", None)
    assert SF.english(playset, set(KEYS)) == expected
    assert dict(context(playset).names(set(KEYS))) == expected
    assert isinstance(SF._ENGLISH._source, dict)
    assert sorted(reads[".yml"]) == english_paths(playset)           # read once, then kept
    assert not (own_cache / "english_db").exists()
    monkeypatch.setattr(SF, "sqlite3", sqlite3)
    fresh_table()
    monkeypatch.setenv("HOI4_GENCACHE", "0")
    assert SF.english(playset, set(KEYS)) == expected
    assert isinstance(SF._ENGLISH._source, dict) and not (own_cache / "english_db").exists()


def test_1093_a_file_that_went_or_was_damaged_is_written_again(playset, own_cache, reads):
    expected = before.english(playset, set(KEYS))
    assert SF.english(playset, set(KEYS)) == expected
    fresh_table()
    (file,) = (own_cache / "english_db").glob("*.sqlite")
    file.unlink()                                   # pruned: the entry's marker is still there
    reads[".yml"].clear()
    assert SF.english(playset, set(KEYS)) == expected
    assert file.exists() and sorted(reads[".yml"]) == english_paths(playset)
    fresh_table()
    file.write_bytes(b"this is not a database" * 100)
    reads[".yml"].clear()
    assert SF.english(playset, set(KEYS)) == expected            # read from the game's files
    assert sorted(reads[".yml"]) == english_paths(playset)
    fresh_table()
    assert not file.exists()                                        # and gone: not asked again
    assert SF.english(playset, set(KEYS)) == expected
    assert file.exists() and isinstance(SF._ENGLISH._source, sqlite3.Connection)


def test_1093_the_cache_limit_counts_the_table_files(tmp_path, monkeypatch):
    monkeypatch.setenv("HOI4_GENCACHE_DIR", str(tmp_path))
    old, new = tmp_path / "english_db" / "old.sqlite", tmp_path / "english_db" / "new.sqlite"
    old.parent.mkdir()
    old.write_bytes(b"x" * 4000)
    new.write_bytes(b"y" * 4000)
    os.utime(old, (1_000_000_000, 1_000_000_000))
    assert gencache.prune(limit=5000) == 1
    assert not old.exists() and new.exists()


# --- the closed key --------------------------------------------------------------------------------


def _function(source: str, name: str = "f", **names):
    space = {"__name__": "made_for_a_test", "re": re, "Path": Path, **names}
    exec(compile(source, "<test>", "exec"), space)  # noqa: S102 - the test's own source
    return space[name]


ONE = "def f(paths):\n    out = []\n    for p in paths:\n        out.append(len(p) + 1)\n    return out\n"


def test_1093_closed_key_is_the_code_s_alone():
    key = gencache.closed_key(_function(ONE))
    assert key == gencache.closed_key(_function(ONE)) and len(key) == 20
    assert key != gencache.closed_key(_function(ONE.replace("+ 1", "+ 2")))        # a constant
    assert key != gencache.closed_key(_function(ONE.replace("+ 1", "- 1")))        # an operator
    assert key != gencache.closed_key(_function(ONE.replace("len(p)", "max(p)")))  # a name
    moved = "\n\n\n# moved down the file\n" + ONE
    assert key == gencache.closed_key(_function(moved))                            # not where it stands
    two = "def g(x):\n    return x * 2\n\ndef f(paths):\n    return [g(len(p)) for p in paths]\n"
    space_a = {"__name__": "t", "re": re}
    exec(compile(two, "<test>", "exec"), space_a)  # noqa: S102
    space_b = {"__name__": "t", "re": re}
    exec(compile(two.replace("x * 2", "x * 3"), "<test>", "exec"), space_b)  # noqa: S102
    with_helper = gencache.closed_key(space_a["f"], space_a["g"])
    assert with_helper != gencache.closed_key(space_b["f"], space_b["g"])          # a helper's code
    const = "LIMIT = 3\ndef f(paths):\n    return paths[:LIMIT]\n"
    assert gencache.closed_key(_function(const)) != gencache.closed_key(
        _function(const.replace("LIMIT = 3", "LIMIT = 4")))                        # a global it reads
    pattern = "import re\nLINE = re.compile('a+')\ndef f(text):\n    return LINE.findall(text)\n"
    assert gencache.closed_key(_function(pattern)) != gencache.closed_key(
        _function(pattern.replace("a+", "b+")))


@pytest.mark.parametrize("source, why", [
    ("def outer():\n    held = 1\n    def f(x):\n        return x + held\n    return f\nf = outer()\n",
     "free variables"),
    ("def helper(x):\n    return x\ndef f(x):\n    return helper(x)\n", "helper"),
    ("TABLE = {'a': 1}\ndef f(x):\n    return TABLE.get(x)\n", "TABLE"),
    ("import collections\nTABLE = collections.OrderedDict(a=1)\ndef f(x):\n    return TABLE.get(x)\n",
     "TABLE"),
    ("def f(x):\n    import hoi4_harness.gencache as g\n    return g.enabled()\n", "imports"),
    ("def f(x):\n    from . import gencache\n    return x\n", "imports"),
    ("COUNT = 0\ndef f(x):\n    global COUNT\n    COUNT = x\n    return x\n", "writes the global"),
    ("def f(x, seen=[]):\n    return x\n", "default"),
    ("def f(x):\n    return globals()[x]\n", "globals"),
    ("def f(x):\n    return eval(x)\n", "eval"),
    ("import sys\ndef f(x):\n    return sys.modules[x]\n", ".modules"),
    ("def f(x):\n    return undefined_name(x)\n", "not defined"),
])
def test_1093_closed_key_refuses_a_function_that_reaches_past_itself(source, why):
    space = {"__name__": "made_for_a_test", "__package__": "hoi4_harness"}
    exec(compile(source, "<test>", "exec"), space)  # noqa: S102
    with pytest.raises(ValueError, match=re.escape(why)):
        gencache.closed_key(space["f"])


def test_1093_closed_key_refuses_what_is_not_a_plain_function():
    with pytest.raises(ValueError, match="not a plain function"):
        gencache.closed_key(len)
    with pytest.raises(ValueError, match="not a plain function"):
        gencache.closed_key(SurfaceCatalog.containers.__get__(object()))


def test_1093_the_english_reader_is_closed_and_its_key_is_the_same_in_another_process():
    here = gencache.closed_key(SF.read_english, SF.write_english_db)
    code = ("from hoi4_harness import gencache\n"
            "from hoi4_harness.modcontext import surface\n"
            "print(gencache.closed_key(surface.read_english, surface.write_english_db))\n")
    for seed in ("1", "2"):
        env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONHASHSEED": seed}
        got = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env,
                             timeout=120, check=True)
        assert got.stdout.strip() == here
    digest = gencache.closed_digest((SF.read_english,), [["a.yml", 1, 2]])
    assert digest == gencache.closed_digest((SF.read_english,), [["a.yml", 1, 2]])
    assert digest != gencache.closed_digest((SF.read_english,), [["a.yml", 1, 3]])
    assert digest != gencache.closed_digest((SF.read_english,), [["b.yml", 1, 2]])
