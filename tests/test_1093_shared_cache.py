"""#1093: with a process per country, several processes read and rewrite one cache bundle within
the same second. The cache was written for one writer at a time: a write that met a reader was
dropped with its temporary file left behind, a file that could not be opened for a moment was
taken for a damaged one and deleted, and two processes that wrote in the same moment each wrote
the file without the other's entries.

Also here: the country names of a playset whose mods reuse the base game's tags, read in one
pass over the names instead of one pass per tag (ten seconds of every process on KaiserreduX).
"""

from __future__ import annotations

import os
import pickle
import random
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import gencache, playset_files
from hoi4_harness import world_public as wp
from hoi4_harness.identifiers import Playset

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"


@pytest.fixture
def own_cache(tmp_path, monkeypatch):
    folder = tmp_path / "gencache"
    monkeypatch.setenv(gencache.ENV_DIR, str(folder))
    monkeypatch.delenv(gencache.ENV_OFF, raising=False)
    monkeypatch.setitem(gencache._BUSY_LEFT, "n", 3)
    return folder


def _errors() -> int:
    return gencache.stats().get("errors", 0)


def _held_for(monkeypatch, times: int | None):
    """``os.replace`` refuses as Windows does while a reader holds the target: ``times`` times,
    or for good (None). Returns the list of refusals."""
    refused: list[str] = []
    real = os.replace

    def replace(src, dst):
        if times is None or len(refused) < times:
            refused.append(str(dst))
            raise PermissionError(13, "The process cannot access the file because it is being used "
                                      "by another process", str(dst))
        return real(src, dst)

    monkeypatch.setattr(gencache.os, "replace", replace)
    return refused


# --- a write that meets a reader -----------------------------------------------------------------


def test_1093_a_write_waits_for_the_reader_that_holds_the_file(tmp_path, own_cache, monkeypatch):
    monkeypatch.setattr(gencache, "_BUSY_PASSES", True)
    path = tmp_path / "entry.pkl"
    path.write_bytes(pickle.dumps("the old value"))
    refused = _held_for(monkeypatch, 3)
    before = _errors()
    assert gencache._store(path, "the new value") is True
    assert len(refused) == 3
    assert pickle.loads(path.read_bytes()) == "the new value"
    assert sorted(p.name for p in tmp_path.glob("*.tmp")) == []
    assert _errors() == before


def test_1093_a_write_that_cannot_get_through_leaves_nothing_behind(tmp_path, own_cache, monkeypatch):
    monkeypatch.setattr(gencache, "_BUSY_PASSES", True)
    monkeypatch.setattr(gencache, "BUSY_WAIT_S", 0.1)
    path = tmp_path / "entry.pkl"
    path.write_bytes(pickle.dumps("the old value"))
    _held_for(monkeypatch, None)
    before = _errors()
    started = time.monotonic()
    assert gencache._store(path, "the new value") is False
    assert 0.1 <= time.monotonic() - started < 5
    assert pickle.loads(path.read_bytes()) == "the old value"
    # the 71 MB temporary files of 12-27 (one per dropped write) are not left
    assert sorted(p.name for p in tmp_path.glob("*.tmp")) == []
    assert _errors() == before + 1


def test_1093_off_windows_a_refused_write_is_not_waited_for(tmp_path, own_cache, monkeypatch):
    monkeypatch.setattr(gencache, "_BUSY_PASSES", False)
    _held_for(monkeypatch, None)
    started = time.monotonic()
    assert gencache._store(tmp_path / "entry.pkl", 1) is False
    assert time.monotonic() - started < 1


def test_1093_a_folder_that_never_lets_go_is_waited_for_three_times_at_most(tmp_path, own_cache, monkeypatch):
    monkeypatch.setattr(gencache, "_BUSY_PASSES", True)
    monkeypatch.setattr(gencache, "BUSY_WAIT_S", 0.05)
    refused = _held_for(monkeypatch, None)
    for n in range(3):
        assert gencache._store(tmp_path / f"e{n}.pkl", n) is False
    waited = len(refused)
    assert gencache._store(tmp_path / "e3.pkl", 3) is False
    assert len(refused) == waited + 1          # one try, no wait


# --- a file that is held is not a damaged file ------------------------------------------------------


def _refusing_open(monkeypatch, path: Path, times: int | None):
    refused: list[int] = []
    real = Path.open

    def opened(self, *args, **kwargs):
        if Path(self) == path and (times is None or len(refused) < times):
            refused.append(1)
            raise PermissionError(13, "Permission denied", str(self))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "open", opened)
    return refused


def test_1093_a_file_another_process_holds_is_read_a_moment_later(tmp_path, own_cache, monkeypatch):
    monkeypatch.setattr(gencache, "_BUSY_PASSES", True)
    path = tmp_path / "bundle.pkl"
    path.write_bytes(pickle.dumps({"k": b"v"}))
    refused = _refusing_open(monkeypatch, path, 2)
    assert gencache._load(path) == {"k": b"v"}
    assert len(refused) == 2


def test_1093_a_file_that_stays_held_is_a_miss_and_is_not_deleted(tmp_path, own_cache, monkeypatch):
    path = tmp_path / "bundle.pkl"
    path.write_bytes(pickle.dumps({"k": b"v"}))
    for passes in (True, False):
        monkeypatch.setattr(gencache, "_BUSY_PASSES", passes)
        monkeypatch.setattr(gencache, "BUSY_WAIT_S", 0.05)
        with monkeypatch.context() as held:
            _refusing_open(held, path, None)
            assert gencache._load(path) is gencache._MISS
        # every country's entries are in it: it was deleted here before, for one refused open
        assert pickle.loads(path.read_bytes()) == {"k": b"v"}


def test_1093_a_damaged_file_still_goes(tmp_path, own_cache):
    path = tmp_path / "bundle.pkl"
    path.write_bytes(b"not a pickle at all")
    assert gencache._load(path) is gencache._MISS
    assert not path.exists()


# --- a bundle's new entries ------------------------------------------------------------------------


def _files(tmp_path: Path, count: int, prefix: str = "f") -> list[Path]:
    out = []
    for n in range(count):
        path = tmp_path / f"{prefix}{n}.txt"
        path.write_text(f"{prefix}{n}", encoding="utf-8")
        out.append(path)
    return out


def _fresh_reader(kind: str):
    """What another process holds of the kind's bundle: read from the file, nothing in memory."""
    return gencache._Bundle(kind)


def _key(path: Path) -> tuple:
    st = os.stat(path)
    return (str(path), st.st_size, st.st_mtime_ns, "")


def _never():
    raise AssertionError("computed again: the entry was not in the bundle file")


def test_1093_entries_a_flush_could_not_write_stay_for_the_next_one(tmp_path, own_cache, monkeypatch):
    monkeypatch.setattr(gencache, "_BUSY_PASSES", True)
    monkeypatch.setattr(gencache, "BUSY_WAIT_S", 0.05)
    files = _files(tmp_path, 3)
    for n, path in enumerate(files):
        assert gencache.of_file("kind1093s", path, lambda n=n: n) == n
    with monkeypatch.context() as held:
        _held_for(held, None)
        assert gencache.flush() is False
    assert not gencache._Bundle("kind1093s").path().exists()
    # they were dropped here before: this process kept them, no other process ever saw them
    assert gencache.flush() is True
    reader = _fresh_reader("kind1093s")
    assert [reader.get(_key(path), _never) for path in files] == [0, 1, 2]


def test_1093_a_flush_is_tried_again_while_the_bundle_is_held(tmp_path, own_cache, monkeypatch):
    monkeypatch.setattr(gencache, "_BUSY_PASSES", True)
    monkeypatch.setattr(gencache, "BUSY_WAIT_S", 0.02)
    path = _files(tmp_path, 1)[0]
    gencache.of_file("kind1093t", path, lambda: "x")
    _held_for(monkeypatch, 4)                   # more refusals than one try's wait covers
    assert gencache.flush(tries=50) is True
    assert _fresh_reader("kind1093t").get(_key(path), _never) == "x"


def test_1093_two_writers_of_one_bundle_lose_nothing(tmp_path, own_cache, monkeypatch):
    monkeypatch.setattr(gencache, "BUSY_WAIT_S", 0.05)
    mine, theirs = _files(tmp_path, 2)
    first, second = gencache._Bundle("kind1093w"), gencache._Bundle("kind1093w")
    assert first.get(_key(mine), lambda: "first's") == "first's"
    assert second.get(_key(theirs), lambda: "second's") == "second's"
    real = gencache._store
    inner: list[bool] = []

    def store(path, value):
        if not inner:
            # the second writer flushes between the first one's read of the file and its write
            inner.append(second.flush())
        return real(path, value)

    monkeypatch.setattr(gencache, "_store", store)
    assert first.flush() is True
    assert inner == [False]                     # not its turn: it keeps its entry
    assert second.flush() is True
    reader = _fresh_reader("kind1093w")
    # before, the second writer's entry was written and then written over by the first's file
    assert reader.get(_key(mine), _never) == "first's"
    assert reader.get(_key(theirs), _never) == "second's"
    assert sorted(p.name for p in first.path().parent.glob("*.lease")) == []


def test_1093_a_bundle_that_cannot_be_read_now_is_not_written_over(tmp_path, own_cache, monkeypatch):
    monkeypatch.setattr(gencache, "BUSY_WAIT_S", 0.05)
    old, new = _files(tmp_path, 2)
    earlier = gencache._Bundle("kind1093r")
    earlier.get(_key(old), lambda: "an earlier process's")
    assert earlier.flush() is True
    writer = gencache._Bundle("kind1093r")
    writer.data = {}                            # it started before the file was there
    writer.get(_key(new), lambda: "the writer's")
    real = gencache._load
    with monkeypatch.context() as held:
        held.setattr(gencache, "_load", lambda path: gencache._MISS)     # held: no read now
        assert writer.flush() is False
    assert real(writer.path()) == {_key(old): pickle.dumps("an earlier process's",
                                                            protocol=pickle.HIGHEST_PROTOCOL)}
    assert writer.flush() is True
    reader = _fresh_reader("kind1093r")
    assert reader.get(_key(old), _never) == "an earlier process's"
    assert reader.get(_key(new), _never) == "the writer's"


def test_1093_a_failed_flush_is_not_tried_again_at_every_miss(tmp_path, own_cache, monkeypatch):
    monkeypatch.setattr(gencache, "_BUSY_PASSES", True)
    monkeypatch.setattr(gencache, "BUSY_WAIT_S", 0.0)
    files = _files(tmp_path, 420)
    refused = _held_for(monkeypatch, None)
    monkeypatch.setitem(gencache._BUSY_LEFT, "n", 10 ** 6)
    for n, path in enumerate(files):
        gencache.of_file("kind1093m", path, lambda n=n: n)
    # the 400th new entry asks for a flush, which fails; the next twenty do not each ask again
    assert len(refused) == 1


WRITER = r'''
import sys, time
from pathlib import Path
from hoi4_harness import gencache
folder, prefix, start_at = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3])
while time.time() < start_at:
    time.sleep(0.005)
for n in range(120):
    path = folder / f"{prefix}{n}.txt"
    gencache.of_file("kind1093p", path, lambda: "x" * 20000 + path.name)
    if n % 6 == 5:
        gencache.flush(20)
print(gencache.flush(20), gencache.stats().get("errors", 0))
'''

READER = r'''
import sys
from pathlib import Path
from hoi4_harness import gencache
folder = Path(sys.argv[1])
missing = []
for path in sorted(folder.glob("*.txt")):
    gencache.of_file("kind1093p", path, lambda: missing.append(path.name))
print(len(missing), gencache.stats().get("hits", 0))
'''


def test_1093_three_processes_writing_one_bundle_at_once_all_arrive(tmp_path, own_cache):
    folder = tmp_path / "files"
    folder.mkdir()
    for prefix in "abc":
        _files(folder, 120, prefix)
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")}
    env.update({"PYTHONPATH": str(SRC), gencache.ENV_DIR: str(own_cache)})
    env.pop(gencache.ENV_OFF, None)
    start_at = time.time() + 2.5                 # the three begin together
    writers = [subprocess.Popen([sys.executable, "-c", WRITER, str(folder), prefix, str(start_at)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env)
               for prefix in "abc"]
    for child in writers:
        out, err = child.communicate(timeout=300)
        assert child.returncode == 0, err[-2000:]
        assert out.split()[0] == "True", out
    done = subprocess.run([sys.executable, "-c", READER, str(folder)], capture_output=True,
                          text=True, env=env, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    missing, hits = (int(x) for x in done.stdout.split())
    assert (missing, hits) == (0, 360)
    bundles = own_cache / "bundles"
    assert sorted(p.name for p in bundles.iterdir() if not p.name.endswith(".pkl")) == []


def test_1093_what_a_dead_writer_left_is_cleared_away(tmp_path, own_cache):
    bundles = own_cache / "bundles"
    bundles.mkdir(parents=True)
    old, fresh, entry = (bundles / "k-1.pkl.11.22.tmp", bundles / "k-1.pkl.33.44.tmp",
                         bundles / "k-1.pkl")
    for path in (old, fresh, entry):
        path.write_bytes(b"x" * 100)
    long_ago = time.time() - gencache.TMP_STALE_S - 60
    os.utime(old, (long_ago, long_ago))
    os.utime(entry, (long_ago, long_ago))
    assert gencache.prune() == 0
    assert not old.exists()
    assert fresh.exists()                       # a writer at work: seconds old
    assert entry.exists()                       # an entry is kept by the size limit, not by age


# --- the country names of a playset that reuses tags ---------------------------------------------------


def _before_1093(names: dict, from_mods: set, redefined) -> None:
    """The loop as it was (world_public._playset_loc at 03e180b0)."""
    for tag in redefined:
        for name_key in [k for k in names if (k == tag or k.startswith(tag + "_"))
                         and k not in from_mods]:
            del names[name_key]


def _some_names(seed: int, tags: int, per_tag: int) -> tuple[dict, set, set]:
    rng = random.Random(seed)
    letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
    every = sorted({"".join(rng.choice(letters) for _ in range(3)) for _ in range(tags)})
    names, from_mods = {}, set()
    forms = ["", "_DEF", "_ADJ", "_fascism", "_fascism_DEF", "_FREE_democratic", "X", "X_DEF",
             "_", "__DEF"]
    for tag in every:
        for n in range(per_tag):
            key = tag + (forms[n] if n < len(forms) else f"_form{n}")
            names[key] = f"name of {key}"
            if rng.random() < 0.4:
                from_mods.add(key)
    redefined = {tag for tag in every if rng.random() < 0.5} | {"ZZZ", "QQ", "LONGER"}
    names.update({"QQ": "two letters", "QQ_DEF": "two letters", "QQX": "kept",
                  "LONGER": "six", "LONGER_ADJ": "six", "LONGERX": "kept"})
    return names, from_mods, redefined


def test_1093_the_one_pass_drops_exactly_the_names_the_loop_per_tag_dropped():
    for seed in range(6):
        names, from_mods, redefined = _some_names(seed, tags=60, per_tag=14)
        old = dict(names)
        _before_1093(old, set(from_mods), set(redefined))
        new = dict(names)
        wp._drop_base_names(new, set(from_mods), set(redefined))
        assert new == old and list(new) == list(old)
        assert 0 < len(old) < len(names)
    # no tag redefined (the base game alone, a mod that adds countries): nothing goes
    names, from_mods, _ = _some_names(1, tags=20, per_tag=5)
    kept = dict(names)
    wp._drop_base_names(kept, from_mods, set())
    assert kept == names


def test_1093_the_names_are_read_in_one_pass_whatever_the_number_of_tags():
    """KaiserreduX: 255 reused tags, 179,827 name keys. One look at each name, not one per tag:
    counted here by the lookups a name takes, which must not grow with the tags."""
    class Counting(str):
        looks = 0

        def startswith(self, *args):
            Counting.looks += 1
            return str.startswith(self, *args)

        def __getitem__(self, item):
            Counting.looks += 1
            return str.__getitem__(self, item)

    names, from_mods, _ = _some_names(3, tags=300, per_tag=10)
    counted = {Counting(k): v for k, v in names.items()}
    per_names = {}
    for tags in (10, 250):
        redefined = set(sorted(k[:3] for k in names)[:tags])
        Counting.looks = 0
        wp._drop_base_names(dict(counted), set(from_mods), redefined)
        per_names[tags] = Counting.looks / len(counted)
    # the loop per tag took one look per name and tag: 10 a name, then 250
    assert per_names[10] <= 3 and per_names[250] <= 3


# --- one walk of the playset for the cache key and the table stamp --------------------------------


def _small_playset(tmp_path: Path) -> tuple[Path, Path]:
    game, mod = tmp_path / "game", tmp_path / "mod-a"
    for folder, name, text in ((game / "common" / "ideas", "base.txt", "ideas = { }\n"),
                               (mod / "common" / "ideas", "added.txt", "ideas = { }\n")):
        folder.mkdir(parents=True)
        (folder / name).write_text(text, encoding="utf-8")
    return game, mod


@pytest.fixture
def walks(monkeypatch):
    playset_files.forget_hashes()
    gencache.forget()
    counted: list[tuple] = []
    real = playset_files._playset_hash

    def counting(game, mod_folders):
        counted.append((str(game), tuple(str(f) for f in mod_folders)))
        return real(game, mod_folders)

    monkeypatch.setattr(playset_files, "_playset_hash", counting)
    yield counted
    playset_files.forget_hashes()
    gencache.forget()


def test_1093_the_playset_is_walked_once_for_the_cache_key_and_the_table_stamp(tmp_path, walks):
    game, mod = _small_playset(tmp_path)
    playset = Playset.from_paths(game, [mod])
    key = gencache.playset_key(SimpleNamespace(playset=playset))
    assert key is not None and len(walks) == 1
    stamp = playset_files.playset_stamp(playset)
    assert len(walks) == 1                        # was 2: the stamp walked the same folders again
    assert key[2].startswith(stamp + "-")
    assert stamp == playset_files._playset_hash(game, [mod])


def test_1093_a_new_index_is_still_walked_afresh_and_a_remembered_stamp_is_never_replaced(tmp_path, walks):
    game, mod = _small_playset(tmp_path)
    first = Playset.from_paths(game, [mod])
    stamp = playset_files.playset_stamp(first)    # remembered for the process, as it always was
    old = gencache.playset_key(SimpleNamespace(playset=first))
    (mod / "common" / "ideas" / "added.txt").write_text("ideas = { changed = { } }\n", encoding="utf-8")
    second = Playset.from_paths(game, [mod])
    new = gencache.playset_key(SimpleNamespace(playset=second))
    assert len(walks) == 3 and new != old         # the cache never keys a changed mod as the old one
    assert playset_files.playset_stamp(second) == stamp       # what the process remembered stays
    playset_files.forget_hashes()
    assert playset_files.playset_stamp(second) != stamp

