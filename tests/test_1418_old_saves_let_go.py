"""#1418: a responder lets go of a save once nothing reads it any more.

One 1942 save costs a responder about 490 MB (its bytes, its two decoded texts, the index of
its braces), and the process held up to four of them: after four saves an offline replay of one
responder's reads stood 1.3 GB above where it stood after one. Nothing leaked. Every one of
those saves was still held, by caches that keep the last things they were asked about:

* ``front_model._CACHE`` kept the page context of the last four tree builds, each with its
  save's text and worlds. The tree asks with two of them (this build's and the one before).
  The cache holds its contexts weakly now.
* Readers that keep something under a save's text itself (``armies_view._SCAN_CACHE``,
  ``air_navy._PICTURE``, ``domain_glue._LAST_KEY``, ``savegame._TEXT_MEMO``) kept the save
  before: the tree's detectors compare the two saves and read the old one last.
* ``saveindex`` kept the bytes and the index of the save before until the next save came.

The watch says when a save is done with: at the end of its pass, after the listeners (the tree
has compared the two saves by then), it calls ``hooks.settle`` again, ``saveindex.settle`` and
``hooks.settle_texts``.

What these tests hold it to. After each of five saves read by a real watch, own reader and
world tree, no text and no bytes of an earlier save are alive: the objects of the process are
walked for them. Nothing is computed more often for it: the front model once a build, the
armies scan once a save, the index of a save's bytes once (not at all with the save worker).
And a sight that lets go answers, page for page and look for look, as one whose watch keeps
every save as it did before.

The saves are test_world_full's with 1.2 MB of filler behind them that carries the save's own
mark: each is long enough to be indexed, and its text can be told from the others'. The map is
the grid game's.
"""

from __future__ import annotations

import gc
import os
import time
import weakref
from types import SimpleNamespace

import pytest

from front_fakes import GridLayer, MarkFog, fs, live, sid
from hoi4_harness import (
    air_navy,
    armies_view,
    baked,
    domain_glue,
    fog,
    hooks,
    save_worker,
    savescan,
    world_public,
)
from hoi4_harness import front_model as FM
from hoi4_harness import world as W
from hoi4_harness import world_file_view as V
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex
from hoi4_harness.types import GameState
from hoi4_harness.world_public import WorldWatch
from orders_helpers import load_layer, write_grid_game
from test_world_file import log_lines, with_ledger
from test_world_full import full_save

try:
    import numpy as np
except Exception:  # noqa: BLE001 - numpy is optional; the index tests skip without it
    np = None

FILLER_LINES = 40000
#: A text or bytes object this long is a save's (the filler alone is 1.2 MB).
BIG = 1 << 19
SAVES = 5


def mark(k: int) -> str:
    return f"SAVE{k:03d}MARK"


def big_save(k: int) -> bytes:
    """The autosave of month ``k``: the synthetic save, dated that month, with 1.2 MB of
    filler in a block of its own at the end whose every line carries the save's mark."""
    filler = "".join(f'\tk{n:06d}={{ a={n} b="{mark(k)}" }}\n' for n in range(FILLER_LINES))
    text = with_ledger(full_save(date=f"1936.{2 + k}.1.12")) + "filler_block={\n" + filler + "}\n"
    return text.replace("\n", "\r\n").encode("utf-8")


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    """What a read leaves behind is process-wide (the bytes, the text, the index, the ledger,
    the names, what the readers keep): a test's own. And the worker ends with its test."""
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(sg, "_CUT", None, raising=False)
    monkeypatch.setattr(sg, "_TEXT_MEMO", None)
    monkeypatch.setattr(domain_glue, "_LAST_KEY", None)
    monkeypatch.delenv(save_worker.ENV, raising=False)
    builders = dict(V._BUILDERS)

    def clear() -> None:
        saveindex.forget()
        FM._CACHE.clear()
        armies_view._SCAN_CACHE.clear()
        air_navy._PICTURE.clear()
        for cache, _of in hooks._PER_SAVE:
            cache.clear()

    clear()
    yield
    save_worker.enable(False)
    save_worker.close()
    with V._GUARD:
        for key in [key for key in V._BUILDERS if key not in builders]:
            V._BUILDERS.pop(key, None)
    clear()


# --- the front model's cache ------------------------------------------------------------------------


class Context:
    """A page context's shape, of a type that can be referred to weakly (as PageContext can)."""

    def __init__(self, **fields):
        self.__dict__.update(fields)


def context(kind=Context, own: int = 3):
    return kind(tag="SOV", player="GER", world=None, layer=GridLayer(), fog=MarkFog, intel={},
                live=live(front=[fs(sid(1, 1), "SOV", own=own)]), name_of=lambda s: f"S{s}")


def counted(monkeypatch, owner, name) -> list:
    """One entry for each call of ``owner.name`` from here on. Not the arguments: a list of
    them would keep a save alive (the inputs of a front model, the text of a scan)."""
    calls: list = []
    real = getattr(owner, name)

    def counting(*args, **kwargs):
        calls.append(None)
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, counting)
    return calls


def test_1418_the_front_model_cache_does_not_keep_a_context_alive():
    ctx = context()
    model = FM.from_context(ctx)
    assert FM.from_context(ctx) is model
    gone = weakref.ref(ctx)
    del ctx
    gc.collect()
    assert gone() is None                       # it carried its save: the text, the worlds


def test_1418_a_context_asked_again_gets_the_model_it_got_and_no_second_build(monkeypatch):
    builds = counted(monkeypatch, FM, "build")
    ctx = context()
    model = FM.from_context(ctx)
    assert all(FM.from_context(ctx) is model for _ in range(5))
    assert len(builds) == 1


def test_1418_the_tree_finds_the_models_of_this_build_and_the_one_before_as_it_did(monkeypatch):
    """What a tree build asks: its two pages with this build's context, and each detector with
    this build's and the one before. The tree holds those two contexts and no other."""
    builds = counted(monkeypatch, FM, "build")
    before, found = None, []
    for number in range(8):
        ctx = context(own=number)
        found.append([FM.from_context(ctx) for _ in range(2)])                   # the pages
        for _detector in range(5):
            found[-1].append(FM.from_context(ctx))
            if before is not None:
                assert FM.from_context(before) is found[-2][0]                   # found, not built
        before = ctx
    assert len(builds) == 8                     # one model a build, as before
    assert all(model is models[0] for models in found for model in models)
    assert len(FM._CACHE) <= FM.KEPT


def test_1418_no_more_than_four_models_are_kept_while_their_contexts_live(monkeypatch):
    builds = counted(monkeypatch, FM, "build")
    held = [context(own=number) for number in range(6)]
    models = [FM.from_context(ctx) for ctx in held]
    assert len(FM._CACHE) == FM.KEPT == 4
    again = [FM.from_context(ctx) for ctx in held[2:]]
    assert all(got is model for got, model in zip(again, models[2:], strict=True))
    assert len(builds) == 6
    FM.from_context(held[0])                    # the oldest went to make room: built again
    assert len(builds) == 7


def test_1418_a_stand_in_that_cannot_be_referred_to_weakly_is_cached_as_before(monkeypatch):
    builds = counted(monkeypatch, FM, "build")
    ctx = context(SimpleNamespace)
    with pytest.raises(TypeError):
        weakref.ref(ctx)
    assert FM.from_context(ctx) is FM.from_context(ctx) and len(builds) == 1


def test_1418_the_model_of_a_context_that_is_gone_answers_for_no_other(monkeypatch):
    """A context's id can be given to a later one. The entry of the one that is gone must not
    answer for it."""
    builds = counted(monkeypatch, FM, "build")
    first = context(own=1)
    FM.from_context(first)
    (key, (held, model)), = FM._CACHE.items()
    second = context(own=2)
    # as if ``second`` had taken the id, and so the key, of a context that is gone
    dead = weakref.ref(Context())
    assert dead() is None
    FM._CACHE.clear()
    FM._CACHE[key] = (dead, model)
    monkeypatch.setattr(FM, "id", lambda thing: id(first) if thing is second else id(thing), raising=False)
    got = FM.from_context(second)
    assert got is not model and len(builds) == 2
    assert FM.from_context(second) is got and len(builds) == 2


# --- the index of a save's bytes --------------------------------------------------------------------


needs_numpy = pytest.mark.skipif(np is None, reason="the save index needs numpy")


def texts_of(data: bytes) -> tuple[str, str]:
    """The two texts a responder decodes from a save's bytes, adopted as it adopts them."""
    unix = data.replace(b"\r\n", b"\n").decode("utf-8")
    kept = data.decode("utf-8")
    saveindex.adopt(unix, data, crlf=True, multibyte=True)
    saveindex.adopt(kept, data, crlf=False, multibyte=True)
    return unix, kept


@needs_numpy
def test_1418_settle_lets_go_of_the_bytes_and_the_texts_stored_before():
    old, new = big_save(1), big_save(2)
    old_index, new_index = saveindex.of_bytes(old), saveindex.of_bytes(new)
    assert old_index is not None and new_index is not None
    old_unix, old_kept = texts_of(old)
    assert [entry[0] for entry in saveindex._BYTES] == [old, new]      # the save before stayed
    saveindex.settle(new)
    assert len(saveindex._BYTES) == 1 and saveindex._BYTES[0][0] is new
    assert [held.data is old for held in saveindex._HELD] == [True, True]   # no text of ``new`` yet
    new_unix, new_kept = texts_of(new)
    saveindex.settle(new)
    assert [held.text for held in saveindex._HELD] == [new_unix, new_kept]
    assert saveindex.of(old_unix) is None and saveindex.of(old_kept) is None


@needs_numpy
def test_1418_settle_keeps_what_came_after_and_everything_when_the_bytes_are_not_held():
    first, second, third = big_save(1), big_save(2), big_save(3)
    for data in (first, second):
        assert saveindex.of_bytes(data) is not None
    saveindex.settle(third)                     # bytes nobody indexed: nothing is let go
    assert [entry[0] for entry in saveindex._BYTES] == [first, second]
    saveindex.settle(first)                     # a reader is ahead of the watch with ``second``
    assert [entry[0] for entry in saveindex._BYTES] == [first, second]
    saveindex.settle(second)
    assert [entry[0] for entry in saveindex._BYTES] == [second]
    saveindex.settle(None)
    assert [entry[0] for entry in saveindex._BYTES] == [second]


@needs_numpy
def test_1418_the_index_of_the_save_that_stays_is_not_built_again():
    old, new = big_save(1), big_save(2)
    saveindex.of_bytes(old)
    index = saveindex.of_bytes(new)
    unix, kept = texts_of(new)
    built = saveindex.BUILDS
    saveindex.settle(new)
    assert saveindex.of_bytes(new) is index
    assert saveindex.of(unix) is index and saveindex.of(kept) is index.twin(False)
    assert saveindex.BUILDS == built


# --- what is kept under a save's text itself --------------------------------------------------------


def test_1418_readers_let_go_of_what_they_keep_under_any_text_but_the_ones_named(monkeypatch):
    old, new = big_save(1).decode("utf-8"), big_save(2).decode("utf-8")
    made: list = []

    def ask(text: str) -> None:
        armies_view._scan_of_text(text)
        air_navy.picture(text)
        domain_glue._key(text)
        sg.text_memo(text, "test_1418", lambda: made.append(text) or len(made))

    ask(new)
    ask(old)                                    # the detectors read the save before last
    scans = counted(monkeypatch, savescan.SaveScan, "__init__")
    reads = counted(monkeypatch, air_navy, "read_air")
    assert sg._TEXT_MEMO[0] is old and domain_glue._LAST_KEY[0] is old
    assert [text is old for text, _scan in armies_view._SCAN_CACHE.values()] == [False, True]
    assert len(air_navy._PICTURE) == 2

    hooks.settle_texts(None, new)

    assert sg._TEXT_MEMO is None and domain_glue._LAST_KEY is None
    assert [text is new for text, _scan in armies_view._SCAN_CACHE.values()] == [True]
    assert [got["contacts"].save_text is new for got in air_navy._PICTURE.values()] == [True]
    ask(new)                                    # what is kept for the text named is still there
    assert scans == [] and reads == []
    assert sg._TEXT_MEMO[0] is new and len(made) == 3       # one memo table: made again for it

    hooks.settle_texts()                        # no text is read any more: nothing is kept
    assert sg._TEXT_MEMO is None and not armies_view._SCAN_CACHE and not air_navy._PICTURE


def test_1418_a_reader_whose_cache_fails_does_not_cost_the_others(monkeypatch):
    text = big_save(1).decode("utf-8")
    armies_view._scan_of_text(text)

    def broken(texts):
        raise RuntimeError("a reader's own trouble")

    monkeypatch.setattr(hooks, "_BY_TEXT", [broken, *hooks._BY_TEXT])
    hooks.settle_texts()
    assert not armies_view._SCAN_CACHE


def test_1418_the_two_caches_keep_their_order_and_stand_being_emptied_under_a_reader(monkeypatch):
    """A release can come from the watch's thread while a build from the log reads. The read
    paths take and put back in steps that stand it, and keep what they kept: the pictures of
    the two texts used last, the scans of the two texts stored last."""
    a, b, c = (big_save(k).decode("utf-8") for k in (1, 2, 3))
    reads = counted(monkeypatch, air_navy, "read_air")
    first = air_navy.picture(a)
    air_navy.picture(b)
    assert air_navy.picture(a) is first and len(reads) == 2     # found, and now the newest
    air_navy.picture(c)                                         # so ``b`` goes, not ``a``
    assert ([got["date"] for got in air_navy._PICTURE.values()]
            == [air_navy.save_date(a), air_navy.save_date(c)] == ["1936.3.1.12", "1936.5.1.12"])
    assert air_navy.picture(a) is first and len(reads) == 3

    scans = counted(monkeypatch, savescan.SaveScan, "__init__")
    one = armies_view._scan_of_text(a)
    armies_view._scan_of_text(b)
    assert armies_view._scan_of_text(a) is one and len(scans) == 2
    armies_view._scan_of_text(c)                                # the one stored first goes
    assert [text for text, _scan in armies_view._SCAN_CACHE.values()] == [b, c]

    # the cache emptied between a reader's look and its removal: nothing to remove, no error
    emptied: dict = {}
    hooks.drop_oldest(emptied)
    assert emptied == {}
    cache = {"first": 1, "second": 2}
    hooks.drop_oldest(cache)
    assert cache == {"second": 2}

    def released_meanwhile(text):
        air_navy._PICTURE.clear()               # the watch's release, in the middle of a read
        return real(text)

    real = air_navy.read_air
    monkeypatch.setattr(air_navy, "read_air", released_meanwhile)
    got = air_navy.picture(b)
    assert air_navy.picture(b) is got and list(air_navy._PICTURE.values()) == [got]


# --- a responder's readers over five saves ----------------------------------------------------------


class Session:
    """One responder's readers over a game folder, wired as baked.GameSight wires them: the
    watch, the own reader and the world tree."""

    def __init__(self, tmp_path):
        tmp_path.mkdir(parents=True, exist_ok=True)
        self.root = tmp_path / "game"
        self.layer = load_layer(write_grid_game(self.root))
        self.saves = tmp_path / "save games"
        self.saves.mkdir()
        self.path = self.saves / "autosave.hoi4"
        self.log = tmp_path / "game.log"
        self.day = "1936-03-03"
        self.stamp = time.time() - 3600.0       # each save was finished long ago
        self.observer = W.WorldObserver("SWE", self.saves, layer=self.layer, others=("GER",))
        # The grid game has no region files. One strategic region over the whole map, so the
        # front model names its sectors by region, as in a game, and is built.
        self.observer._regions = {1: SimpleNamespace(sea=False, name="Grid",
                                                     provinces=list(self.layer.provinces))}
        self.watch = WorldWatch(self.saves, self.root, "GER", me="SWE", state=self.state,
                                own=lambda path: (self.observer.refresh(self.state()), "")[1],
                                observer=lambda: self.observer)
        self.sight = baked.GameSight(self.watch, own=SimpleNamespace(observer=self.observer))
        self.sight.wire_tree(tmp_path / "tree", game_dir=self.root, log_path=self.log,
                             save_dir=self.saves, run_dir=tmp_path)
        self.out = tmp_path / "tree"

    def state(self) -> GameState:
        return GameState(country="SWE", date=self.day)

    def save(self, k: int) -> bool:
        """The game writes the autosave of month ``k`` over the last one, and the watch reads
        it: its pass, the own read, the tree's build from it."""
        self.path.write_bytes(big_save(k))
        self.stamp += 60.0
        os.utime(self.path, (self.stamp, self.stamp))
        self.day = f"1936-{2 + k:02d}-03"
        self.log.write_text(log_lines(day=f"1936.{2 + k:02d}.03"), encoding="utf-8")
        read = self.watch.check(settle_seconds=0)
        # #1642: the detectors compare the two saves beside the pass; then the older one goes
        assert self.sight.tree is None or self.sight.tree.alerts_done(60)
        return read

    def pages(self) -> dict[str, str]:
        return {str(p.relative_to(self.out)).replace("\\", "/"): p.read_text(encoding="utf-8")
                for p in sorted(self.out.rglob("*.md"))}


#: Types that refer to nothing.
PLAIN = (int, float, bool, complex, type(None), type(...), type(NotImplemented))


def alive(upto: int) -> dict[int, int]:
    """Save number -> how many texts and bytes of that save the process holds. Every object the
    collector can reach is walked, through the ones it does not track as well (a tuple of
    plain values, a function's defaults), a layer of referents at a time, and the long strings
    and bytes are searched for each save's mark."""
    gc.collect()
    found = {k: 0 for k in range(1, upto + 1)}
    as_text = {k: mark(k) for k in found}
    as_bytes = {k: mark(k).encode() for k in found}
    seen: set[int] = set()
    layer = gc.get_objects()
    while layer:
        holders = []
        for thing in layer:
            key = id(thing)
            if key in seen:
                continue
            seen.add(key)
            kind = type(thing)
            if kind is str or kind is bytes or kind is bytearray:
                if len(thing) >= BIG:
                    for k, wanted in (as_text if kind is str else as_bytes).items():
                        if wanted in thing:
                            found[k] += 1
            elif kind not in PLAIN:
                holders.append(thing)
                if kind.__name__ == "ndarray" and getattr(thing, "base", None) is not None:
                    holders.append(thing.base)       # the bytes an index array is a view of
        layer = gc.get_referents(*holders) if holders else []
    return found


@pytest.mark.parametrize("worker", [False, True], ids=["read here", "read by the save worker"])
def test_1418_after_each_save_no_text_and_no_bytes_of_an_earlier_one_are_alive(
        tmp_path, monkeypatch, worker):
    if worker:
        monkeypatch.setattr(save_worker, "MIN_BYTES", 0)
        save_worker.enable()
    session = Session(tmp_path)
    models = counted(monkeypatch, FM, "build")
    indexes = saveindex.BUILDS
    for k in range(1, SAVES + 1):
        assert session.save(k) is True, session.watch.error
        assert session.sight.tree_error is None and session.watch.listener_error is None
        held = alive(k)
        assert held[k] >= 2                     # the newest: its bytes, its text
        assert {n: count for n, count in held.items() if n != k and count} == {}, (
            f"after save {k} the process holds texts or bytes of earlier saves: {held}")
    # nothing was computed more often for it
    assert len(models) == SAVES                 # the front model: once a build
    assert session.sight.tree.last.generation == SAVES
    made = saveindex.BUILDS - indexes
    if worker:
        assert save_worker.stats()["fallback"] == 0 and save_worker.stats()["public"] == SAVES
    if np is not None:
        assert made == (0 if worker else SAVES)  # the index: once a save, or the worker's


def test_1418_the_armies_scan_is_made_once_a_save(tmp_path, monkeypatch):
    session = Session(tmp_path)
    made = counted(monkeypatch, savescan.SaveScan, "__init__")
    asked = counted(monkeypatch, armies_view, "_scan_of_text")
    per_save = []
    for k in range(1, SAVES + 1):
        before = len(made)
        assert session.save(k) is True, session.watch.error
        through = armies_view._SCAN_CACHE
        per_save.append((len(made) - before, len(through)))
    assert len(asked) >= 2 * (SAVES - 1)        # the detectors compare each save with the one before
    # one entry is left after each pass: the newest text's, which the next pass compares with
    assert [kept for _made, kept in per_save] == [0] + [1] * (SAVES - 1)
    # and each save's scans are as many as the first comparison's: none is made a second time
    assert len({count for count, _kept in per_save[2:]}) == 1


def answers(session: Session) -> tuple[dict, dict]:
    """The tree's pages and a chat's looks, as a model would read them."""
    looks = {}
    for view in ("production", "construction", "mio", "peace", "armies", "navy", "air"):
        looks[view] = session.sight.lookup(view, None)
    return session.pages(), looks


def test_1418_a_sight_that_lets_go_answers_as_one_that_keeps_every_save(tmp_path, monkeypatch):
    """The same five saves read twice: by a sight that lets go of each save at the end of its
    pass, and by one whose watch never does, as before. Every page of the tree and every look
    is the same text: the pages of the fronts and the brief among them, which say how the line
    moved over the saves read, and the alerts, which compare each save with the one before.
    And the readers work as often for the one as for the other: what is let go was not going
    to be asked for again."""
    work = {"front models": counted(monkeypatch, FM, "build"),
            "save scans": counted(monkeypatch, savescan.SaveScan, "__init__"),
            "air pictures": counted(monkeypatch, air_navy, "read_air"),
            "memos": []}
    real_memo = sg.text_memo

    def memo(text, key, make):
        def made():
            work["memos"].append(None)
            return make()
        return real_memo(text, key, made)

    monkeypatch.setattr(sg, "text_memo", memo)

    def done() -> dict[str, int]:
        return {name: len(calls) for name, calls in work.items()} | {"indexes": saveindex.BUILDS}

    start = done()
    letting_go = Session(tmp_path / "lets go")
    for k in range(1, SAVES + 1):
        assert letting_go.save(k) is True, letting_go.watch.error
    assert letting_go.sight.tree_error is None and letting_go.watch.listener_error is None
    assert alive(SAVES)[SAVES - 1] == 0
    letting_go.sight.ready.set()
    pages, looks = answers(letting_go)
    between = done()

    # a process that never saw these saves, and a watch that lets go of nothing
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    sg.forget()
    saveindex.forget()
    FM._CACHE.clear()
    armies_view._SCAN_CACHE.clear()
    air_navy._PICTURE.clear()
    for cache, _of in hooks._PER_SAVE:
        cache.clear()
    monkeypatch.setattr(WorldWatch, "_let_go", lambda self, mark, data: None)
    keeping = Session(tmp_path / "keeps")
    for k in range(1, SAVES + 1):
        assert keeping.save(k) is True, keeping.watch.error
    assert alive(SAVES)[SAVES - 1] > 0          # it does keep the save before: a real comparison
    keeping.sight.ready.set()
    kept_pages, kept_looks = answers(keeping)
    end = done()

    spent = {name: between[name] - start[name] for name in start}
    assert spent == {name: end[name] - between[name] for name in start}
    assert spent["front models"] == SAVES and all(spent[name] > 0 for name in work), spent
    assert looks == kept_looks
    assert sorted(pages) == sorted(kept_pages)
    assert sorted(path for path in pages if pages[path] != kept_pages[path]) == []
    assert len(pages) > 40 and "page fronts" not in "".join(sorted(pages))    # the fronts built
    assert "unchanged for" in pages["fronts/summary.md"]       # and compared the five saves
