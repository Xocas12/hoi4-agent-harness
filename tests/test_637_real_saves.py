"""#637: on real saves, the readers that use the save index give what the code before them gave.

test_637_save_index.py compares the indexed readers with the scans on the fixture saves and on
generated texts, on every machine. This file does it on whole real saves (65 to 79 MB each)
against a checkout of the code before the change, and CI has neither. It is skipped unless all
three are named:

    HOI4_REAL_SAVES   a folder with copies of at least six real saves (*.hoi4, as text)
    HOI4_GAME_DIR     the game's install folder (read, never written)
    HOI4_BASE_SRC     the src folder of a checkout of the code before the change, for example
                      ``git worktree add ../before 609f7d9c`` and then ``../before/src``

and then run as ``python -m pytest tests/test_637_real_saves.py -q``. Expect a few minutes of
CPU per save for the readers and several more for its trees. ``HOI4_REAL_TREES=0`` leaves the
trees out and ``HOI4_REAL_COUNTRY=ENG`` builds them for another country than the first of GER,
SOV, ENG the save has.

Two comparisons per save:

* the readers, in this process, with the old code loaded beside the new one under another
  name: the decoded text, the public world, the own-side world of up to three countries, and
  each reader that looks things up by the index. The last ones run twice, on the text
  ``read_text`` gives (LF) and on the text as the game wrote it (CRLF kept), which is what a
  live session's watch hands the pages;
* the world tree, built by each code in a process of its own and compared file for file: once
  from the save file, once with the public world and the as-written text handed in the way the
  watch does, each with a second build of the same save so a repeat build is compared too.

``PYTHONHASHSEED`` is pinned for the tree builds: the peace page orders tied war scores by set
order, in the old code as in the new, so two runs of one code differ without it.
"""

from __future__ import annotations

import dataclasses
import importlib
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

SAVES = os.environ.get("HOI4_REAL_SAVES", "")
GAME = os.environ.get("HOI4_GAME_DIR", "")
BASE = os.environ.get("HOI4_BASE_SRC", "")
NEW = str(Path(__file__).resolve().parent.parent / "src")
BEFORE = "hoi4_harness_before"
MAJORS = ("GER", "SOV", "ENG")
ROOTS = ("countries", "states", "provinces", "division_templates", "equipments", "combat",
         "character_manager", "faction", "strategic_air", "nothing_of_this_name")


def _saves() -> list[Path]:
    return sorted(Path(SAVES).glob("*.hoi4")) if SAVES and Path(SAVES).is_dir() else []


pytestmark = pytest.mark.skipif(
    not (_saves() and GAME and Path(GAME).is_dir() and BASE and (Path(BASE) / "hoi4_harness").is_dir()),
    reason="needs HOI4_REAL_SAVES, HOI4_GAME_DIR and HOI4_BASE_SRC (see the module's docstring)")

each_save = pytest.mark.parametrize("save", _saves(), ids=lambda p: p.stem)


def test_637_at_least_six_real_saves_are_compared_and_the_old_code_is_another_code():
    assert len(_saves()) >= 6, "name a folder with six real saves or more"
    assert Path(BASE).resolve() != Path(NEW).resolve(), "HOI4_BASE_SRC is this checkout's own src"
    assert not (Path(BASE) / "hoi4_harness" / "adapters" / "saveindex.py").exists(), \
        "HOI4_BASE_SRC already has the save index: it is not the code before the change"


# --- the readers, both codes in one process -----------------------------------------------


@pytest.fixture(scope="module")
def codes():
    """``new(name)`` and ``old(name)``: a module of this checkout and the same module of the code
    before the change, which is loaded as a package of another name (its imports are relative)."""
    if BEFORE not in sys.modules:
        root = Path(BASE) / "hoi4_harness"
        spec = importlib.util.spec_from_file_location(BEFORE, root / "__init__.py",
                                                      submodule_search_locations=[str(root)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[BEFORE] = module
        spec.loader.exec_module(module)
    return (lambda name: importlib.import_module("hoi4_harness." + name),
            lambda name: importlib.import_module(BEFORE + "." + name))


def _plain(x):
    """Dataclasses and containers as plain data, so that objects of the two codes compare. Timings
    are left out; so is a held copy of the save's text."""
    if dataclasses.is_dataclass(x) and not isinstance(x, type):
        return {f.name: _plain(getattr(x, f.name)) for f in dataclasses.fields(x) if f.name != "seconds"}
    if isinstance(x, dict):
        return {_plain(k): _plain(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return type(x)(_plain(v) for v in x)
    if isinstance(x, (set, frozenset)):
        return sorted((_plain(v) for v in x), key=repr)
    if isinstance(x, (str, int, float, bool, bytes, type(None), Path)):
        return x
    if hasattr(x, "__dict__"):
        return {"<class>": type(x).__name__,
                **{k: _plain(v) for k, v in vars(x).items() if k not in ("text", "seconds")}}
    return x


def _first_difference(a, b, path="") -> str:
    if type(a) is not type(b):
        return f"{path}: a {type(a).__name__} against a {type(b).__name__}"
    if isinstance(a, dict):
        if list(a) != list(b):
            return (f"{path}: keys differ (only new {[k for k in a if k not in b][:5]}, only old "
                    f"{[k for k in b if k not in a][:5]}, order {list(a)[:6]} against {list(b)[:6]})")
        for key in a:
            found = _first_difference(a[key], b[key], f"{path}/{key}")
            if found:
                return found
        return ""
    if isinstance(a, (list, tuple)):
        if len(a) != len(b):
            return f"{path}: {len(a)} entries against {len(b)}"
        for i, (x, y) in enumerate(zip(a, b, strict=True)):
            found = _first_difference(x, y, f"{path}[{i}]")
            if found:
                return found
        return ""
    return "" if a == b else f"{path}: {a!r:.120} against {b!r:.120}"


def _outcome(call):
    """What a reader gave as plain data, or what it raised."""
    try:
        return ("gave", _plain(call()))
    except Exception as exc:                                    # noqa: BLE001 - compared, not hidden
        return ("raised", type(exc).__name__, str(exc)[:200])


def _same(label, new, old) -> list[str]:
    a, b = _outcome(new), _outcome(old)
    if a == b and repr(a) == repr(b):
        return []
    return [f"{label}: {_first_difference(a, b) or 'equal, but written differently'}"]


def _characters(found):
    return (found._start, found._end, found._at, found._ids, found._offsets)


def _scan(scan, tag):
    return (scan.order(), scan.has_country(tag), scan.country_value(tag, "stability"),
            [scan.country(tag, key) for key in ("politics", "nukes", "no_such_block")],
            scan.tops("faction"), scan.top("game_rules"), _characters(scan.characters()))


def _readers(tag):
    """(label, reader) pairs: each reader takes a code's module loader and a save's text."""
    def sg(code):
        return code("adapters.savegame")

    return [
        ("top level spans", lambda code, text: sg(code).top_level_spans(text)),
        ("root blocks", lambda code, text: [sg(code)._root_blocks(text, key) for key in ROOTS]),
        ("country order", lambda code, text: code("world_full").country_order(text)),
        ("country blocks", lambda code, text: [sg(code).country_block(text, t)
                                               for t in code("world_full").country_order(text)]),
        ("country heads", lambda code, text: code("world")._country_heads(text)),
        ("cosmetic tags", lambda code, text: code("world").read_cosmetic(text)),
        ("dynamic tags", lambda code, text: code("world").dynamic_tags(text)),
        ("leader skills", lambda code, text: code("world").leader_skills(text)),
        ("states", lambda code, text: code("world").read_states(text)),
        ("opinions and trade", lambda code, text: (code("world").opinions_of(text, tag),
                                                   code("world").read_trade_deals(text, tag))),
        ("characters", lambda code, text: _characters(code("world_full").Characters(text))),
        ("peace facts", lambda code, text: code("peace").read_save(text)),
        ("saved peace aims", lambda code, text: code("peace").saved_aims(text, tag)),
        ("industry", lambda code, text: code("industry_save").read(text, tag)),
        ("claims", lambda code, text: code("diplomacy_claims").parse(text)),
        ("save scan", lambda code, text: _scan(code("savescan").SaveScan(text), tag)),
    ]


@each_save
def test_637_every_reader_gives_on_a_real_save_what_the_old_code_gives(save, codes):
    new, old = codes
    index = new("adapters.saveindex")
    index.forget()
    data = new("adapters.savegame").save_bytes(save)
    text = new("adapters.savegame").read_text(save)                      # LF; the index is its
    before = old("adapters.savegame").read_text(save)
    assert text == before
    assert index.of(text) is not None, "this save has no index: nothing new is being compared"
    differences = []
    differences += _same("public world", lambda: dataclasses.asdict(new("world_public").parse(data)),
                         lambda: dataclasses.asdict(old("world_public").parse(data)))
    differences += _same("public world, as written", lambda: repr(new("world_public").parse(data)),
                         lambda: repr(old("world_public").parse(data)))
    order = new("world_full").country_order(text)
    tags = [tag for tag in MAJORS if tag in order] or order[:1]
    for label, reader in _readers(tags[0]):
        differences += _same(label, lambda r=reader: r(new, text), lambda r=reader: r(old, before))
    for tag in tags:
        differences += _same(f"own world of {tag}", lambda t=tag: new("world").read_world(save, t),
                             lambda t=tag: old("world").read_world(save, t))
    # The text as the game wrote it, adopted the way the live watch adopts it.
    written = data.decode("utf-8")
    index.adopt(written, data, crlf=False, multibyte=True)
    assert index.of(written) is not None
    if written != text:                                                   # a Windows save
        for label, reader in _readers(tags[0]):
            differences += _same(label + ", text as written",
                                 lambda r=reader: r(new, written), lambda r=reader: r(old, written))
    index.forget()
    assert not differences, "\n".join(differences)


# --- the world tree, each code in its own process -----------------------------------------

_BUILD = '''
import os, shutil, sys
from pathlib import Path
from hoi4_harness import world_file
from hoi4_harness.config import HarnessConfig
from hoi4_harness.world_file import WorldFile

world_file.SAVE_READ_TIMEOUT_S = 3600.0          # the tree must not depend on the machine's load
save, game, out, saves, me, other, watch = sys.argv[1:8]
shutil.copy(save, Path(saves) / "autosave.hoi4")
path = Path(saves) / "autosave.hoi4"


class Watch:
    """What WorldFile reads of the live watch: the public world, the bytes it read, their text."""
    reading = None

    def __init__(self):
        from hoi4_harness import world_public
        stat = path.stat()
        data = path.read_bytes()
        self.world = world_public.parse(data)
        self._data = ((str(path), stat.st_mtime, stat.st_size), data)
        self._decoded = None

    def save_text(self):
        if self._decoded is None:
            self._decoded = self._data[1].decode("utf-8", errors="replace")
            try:                                  # the new watch adopts its text for the index
                from hoi4_harness.adapters import saveindex
                saveindex.adopt(self._decoded, self._data[1], crlf=False, multibyte=True)
            except ImportError:
                pass
        return self._decoded


def stamp(seconds_ago):
    import time
    when = time.time() - seconds_ago
    os.utime(path, (when, when))


stamp(3600)
index = HarnessConfig(game_dir=Path(game), country=me).build_index()
tree = WorldFile(Path(out), me, other, save_dir=Path(saves), log_path=None, game_dir=Path(game),
                 index=index, public=Watch() if watch == "watch" else None)
print(tree.refresh().line())
stamp(60)                                        # the same save again, as a newer file
if watch == "watch":
    tree._public_src = Watch()
print(tree.refresh().line())
'''


def _tree(tmp_path, src, label, save, me, other, watch) -> Path:
    home = tmp_path / label
    for name in ("saves", "home", "cache", "trees", "views"):
        (home / name).mkdir(parents=True)
    script = home / "build.py"
    script.write_text(_BUILD, encoding="utf-8")
    env = dict(os.environ, PYTHONPATH=str(src), PYTHONHASHSEED="0",
               HOI4_HARNESS_HOME=str(home / "home"), HOI4_CACHE_DIR=str(home / "cache"),
               HOI4_TREE_ROOT=str(home / "trees"), HOI4_WORLD_FILE_DIR=str(home / "views"))
    done = subprocess.run([sys.executable, str(script), str(save), GAME, str(home / "tree"),
                           str(home / "saves"), me, other, watch],
                          env=env, capture_output=True, text=True, cwd=str(home))
    assert done.returncode == 0, f"{label}: {done.stdout[-600:]}\n{done.stderr[-1200:]}"
    return home / "tree"


def _files(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


@each_save
@pytest.mark.parametrize("watch", ["file", "watch"])
@pytest.mark.skipif(os.environ.get("HOI4_REAL_TREES") == "0", reason="HOI4_REAL_TREES=0")
def test_637_the_world_tree_of_a_real_save_is_the_old_codes_tree_file_for_file(save, watch, tmp_path, codes):
    new, _old = codes
    order = new("world_full").country_order(new("adapters.savegame").read_text(save))
    me = os.environ.get("HOI4_REAL_COUNTRY") or next((tag for tag in MAJORS if tag in order), order[0])
    other = next(tag for tag in (*MAJORS, *order) if tag != me and tag in order)
    new("adapters.saveindex").forget()
    was = _files(_tree(tmp_path, BASE, "old", save, me, other, watch))
    now = _files(_tree(tmp_path, NEW, "new", save, me, other, watch))
    assert len(was) > 100, f"the old code wrote {len(was)} files: the save's pages are not among them"
    assert sorted(now) == sorted(was)
    different = [name for name in was if now[name] != was[name]]
    assert not different, f"{len(different)} of {len(was)} files differ: {different[:12]}"
