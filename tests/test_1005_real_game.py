"""#1005 on the real game's own files: each reader gives what its old loop gives with the
generated-files cache off, empty and filled, and a filled cache opens no game file.

Opt-in: it reads the game's install (never writes there) and takes about a minute.

    HOI4_REAL_FILES=1
    HOI4_GAME_DIR      the game's install folder
    HOI4_REAL_MODS     optional: mod folders in load order, separated as PATH is
    HOI4_REAL_COUNTRY  optional: the country whose focus tree is read (default GER)
    HOI4_BASE_SRC      optional: the ``src`` folder of a checkout from before #1005 (main
                       76644129); each reader's result is then also held to what that code gives,
                       run in a process of its own

The cache used is the test run's own folder.
"""

from __future__ import annotations

import builtins
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import test_1005_static_parses as T
from hoi4_harness import gencache
from hoi4_harness.identifiers import IdentifierIndex, Playset

GAME = os.environ.get("HOI4_GAME_DIR", "")
MODS = [m for m in os.environ.get("HOI4_REAL_MODS", "").split(os.pathsep) if m]
TAG = os.environ.get("HOI4_REAL_COUNTRY", "GER").upper()
BASE_SRC = os.environ.get("HOI4_BASE_SRC", "")
READERS = T.readers(TAG)

pytestmark = pytest.mark.skipif(
    not (os.environ.get("HOI4_REAL_FILES") and GAME and Path(GAME, "common").is_dir()),
    reason="needs HOI4_REAL_FILES=1 and HOI4_GAME_DIR (see the module's docstring)")


def mark(value) -> str:
    return hashlib.sha256(json.dumps(T.shape(value), sort_keys=True).encode("utf-8")).hexdigest()[:16]


class Opened:
    """The files under the game's and the mods' folders that are opened while it is on."""

    def __init__(self, roots):
        self.roots = [os.path.realpath(r) + os.sep for r in roots]
        self.seen: list[str] = []
        self.on = False
        self._open, self._path_open = builtins.open, Path.open

    def note(self, target) -> None:
        if not self.on or isinstance(target, int):
            return
        try:
            path = os.path.realpath(os.fspath(target))
        except (TypeError, ValueError, OSError):
            return
        if any(path.startswith(root) for root in self.roots):
            self.seen.append(path)

    def __enter__(self):
        watch = self

        def spy_open(file, *args, **kwargs):
            watch.note(file)
            return watch._open(file, *args, **kwargs)

        def spy_path_open(self, *args, **kwargs):
            watch.note(self)
            return watch._path_open(self, *args, **kwargs)

        builtins.open, Path.open = spy_open, spy_path_open
        return self

    def __exit__(self, *exc):
        builtins.open, Path.open = self._open, self._path_open

    def during(self, call):
        del self.seen[:]
        self.on = True
        try:
            return call(), list(self.seen)
        finally:
            self.on = False


@pytest.fixture(scope="module")
def three_ways(tmp_path_factory):
    """Every reader run on the real files by its old loop, then as it is with the cache off,
    with an empty cache and, after a restart, with the filled one."""
    cache = tmp_path_factory.mktemp("gencache-1005")
    was_off, was_dir = os.environ.get(gencache.ENV_OFF), os.environ.get(gencache.ENV_DIR)
    os.environ.pop(gencache.ENV_OFF, None)
    os.environ[gencache.ENV_DIR] = str(cache)
    out: dict[str, dict] = {name: {} for name in READERS}
    try:
        index = T.primed(IdentifierIndex.build(Playset.from_paths(Path(GAME), [Path(m) for m in MODS])), TAG)
        for name, (_now, was) in READERS.items():
            T.forget(index)
            value = was(index)
            out[name]["was"], out[name]["size"] = mark(value), len(value)
        os.environ[gencache.ENV_OFF] = "0"
        for name, (now, _was) in READERS.items():
            T.forget(index)
            out[name]["off"] = mark(now(index))
        os.environ.pop(gencache.ENV_OFF, None)
        with Opened([GAME, *MODS]) as opened:
            for leg in ("cold", "warm"):
                T.restart(index)
                for name, (now, _was) in READERS.items():
                    T.forget(index)
                    value, reads = opened.during(lambda now=now: now(index))
                    out[name][leg], out[name][leg + "_reads"] = mark(value), len(reads)
        out["_stats"] = gencache.stats()
        T.restart(index)
    finally:
        for key, value in ((gencache.ENV_OFF, was_off), (gencache.ENV_DIR, was_dir)):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        T.forget()
    lines = [f"{name}: n={row['size']} {row['was']} reads cold {row['cold_reads']} warm {row['warm_reads']}"
             for name, row in out.items() if not name.startswith("_")]
    print("\n#1005 real game, " + TAG + ":\n  " + "\n  ".join(lines))
    return out


@pytest.mark.parametrize("name", list(READERS))
def test_1005_real_a_reader_gives_what_its_old_loop_gives_off_cold_and_warm(name, three_ways):
    row = three_ways[name]
    assert row["size"] > 0, "the reader finds nothing in the game"
    assert row["off"] == row["was"], "the cache off"
    assert row["cold"] == row["was"], "an empty cache"
    assert row["warm"] == row["was"], "a filled cache, after a restart"


@pytest.mark.parametrize("name", list(READERS))
def test_1005_real_a_filled_cache_opens_no_game_file(name, three_ways):
    row = three_ways[name]
    assert row["warm_reads"] == 0
    # an empty cache reads them, once: the focus files' parse is the index's own, kept when the
    # index was built, and the text files were read for the tree, the reader before these two
    read_by_another = ("pathchoice._focus_blocks", "pathchoice._all_localisation", "savescan._all_loc")
    assert (row["cold_reads"] > 0) == (name not in read_by_another)


BASE = r'''
import hashlib, json, os, sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import test_1005_static_parses as T
from hoi4_harness.identifiers import IdentifierIndex, Playset

game, tag, mods = Path(sys.argv[2]), sys.argv[3], [Path(m) for m in sys.argv[4:]]
index = IdentifierIndex.build(Playset.from_paths(game, mods))
out = {}
for name, (now, _was) in T.readers(tag).items():
    T.forget(index)
    text = json.dumps(T.shape(now(index)), sort_keys=True)
    out[name] = hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
print(json.dumps(out))
'''


@pytest.mark.skipif(not BASE_SRC, reason="needs HOI4_BASE_SRC: the src folder of a checkout before #1005")
def test_1005_real_every_reader_gives_what_the_code_before_gave(three_ways, tmp_path):
    script = tmp_path / "base_1005.py"
    script.write_text(BASE, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC")}
    env["PYTHONPATH"] = BASE_SRC
    env[gencache.ENV_OFF] = "0"
    tests = str(Path(__file__).resolve().parent)
    done = subprocess.run([sys.executable, str(script), tests, GAME, TAG, *MODS],
                          capture_output=True, text=True, env=env, timeout=1800)
    assert done.returncode == 0, done.stderr[-3000:]
    base = json.loads(done.stdout.strip().splitlines()[-1])
    assert base == {name: three_ways[name]["warm"] for name in READERS}
