"""#1648: the text a build reads is of the save its picture came from.

A catch-up read gives the tree the picture of a save the watch has not come to. When the game
then wrote the next save over the file before the tree had asked for the text, the tree took the
file's: one save's country beside another save's text.
"""

from __future__ import annotations

import pytest

from hoi4_harness import (
    air_idle_alert,
    air_navy,
    armies_view,
    dlc_page,
    outdated_alert,
    readings,
    save_worker,
)
from hoi4_harness import alerts as A
from hoi4_harness import espionage as E
from hoi4_harness import world_file as WF
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.responder import Responder
from test_905_overwrite_window import (  # noqa: F401
    APRIL,
    TEXT_PAGES,
    dated,
    game,
    next_month,
    pages,
    session,
    state,
    write,
)
from test_905_overwrite_window import own_globals as _globals_905  # noqa: F401
from test_930_save_worker import big_save, worker  # noqa: F401
from test_930_save_worker import game as _game  # noqa: F401
from test_1591_catch_up_text import _context, _tree, _wait_for
from test_1591_shared_parse import mark_of, own_watch
from test_1591_shared_parse import session as shared  # noqa: F401


def save_day(text: str) -> str:
    return text.split('date="', 1)[1].split('"', 1)[0]


def test_1648_written_over_after_the_catch_up_read_the_picture_and_text_are_one_save(
        shared, monkeypatch):  # noqa: F811
    watch, observer, known = own_watch(shared)
    watch.save_text()
    _wait_for(lambda: save_worker.SHARED["readings"] == 1)
    shared["save"].write_bytes(big_save("1936.4.1.12"))
    assert observer.refresh(known).date == "1936-04-01"         # the catch-up read
    april = mark_of(shared["save"])
    _wait_for(lambda: save_worker.SHARED["readings"] == 2)
    write(shared["save"], big_save("1936.5.1.12"))              # the game's next save over it
    sg.opened_text(shared["save"])                              # and an order's read takes that
    tree = _tree(watch, observer)
    ctx = _context(tree, observer)
    assert save_day(ctx.save_text) == "1936.4.1.12" and ctx.save_key == april
    assert "\r\n" in ctx.save_text and tree.save_reads == 0

    def no(*_args, **_kw):
        raise AssertionError("the responder read the save")

    for module, name in ((air_navy, "read_picture"), (E, "picture_of"), (dlc_page, "facts"),
                         (armies_view, "empty_plans_of"), (air_idle_alert, "reserve_planes"),
                         (air_idle_alert, "idle_wings"), (outdated_alert, "outdated_lines")):
        monkeypatch.setattr(module, name, no)
    reads = readings.COUNTS["read"]
    for found in (air_idle_alert.detect, outdated_alert.detect, armies_view.detect_empty_plans):
        found(ctx, ctx)
    air_navy.picture(ctx.save_text)
    assert readings.sent(ctx.save_text, "dlc_page.facts", "SWE") is not None
    assert readings.COUNTS["read"] == reads
    again = _context(tree, observer)                            # the next build: the tree holds it
    assert again.save_text is ctx.save_text and "_save_bytes" not in observer.world.__dict__


@pytest.fixture
def months(game, monkeypatch):  # noqa: F811
    """A tree built from March; (own reader, tree, the pairs its detectors saw, April, May)."""
    watch, own, tree = session(game)
    april = next_month(game)
    pairs = []

    def look(prev, ctx):
        pairs.append(tuple(save_day(side.save_text) for side in (prev, ctx)))
        return [A.Alert("t", A.WAKE, "SWE", f"detector says {pairs[-1]}", "", "k")]

    monkeypatch.setattr(A, "_detectors", [("look", look)])
    return own, tree, pairs, april, april.replace(b'date="1936.4.1.12"', b'date="1936.5.1.12"')


def test_1648_the_tree_builds_the_written_over_save_whole(game, months):  # noqa: F811
    own, tree, pairs, april, may = months
    save = game["saves"] / "autosave.hoi4"
    write(save, april)
    assert own.refresh(state("1936-04-02")).date == "1936-04-01"
    write(save, may)
    sg.opened_text(save)
    tree.refresh()
    assert pairs == [("1936.3.1.12", "1936.4.1.12")]
    assert dated(pages(game), APRIL) == sorted(TEXT_PAGES)
    assert not tree.texts_gone
    assert "_save_bytes" not in own.world.__dict__              # let go once the text was made


@pytest.mark.parametrize("mode", ["now", "after"])
def test_1648_a_save_whose_bytes_are_gone_is_left_to_the_next_build(game, months, monkeypatch, mode):  # noqa: F811
    own, tree, pairs, april, may = months
    save, queued = game["saves"] / "autosave.hoi4", []
    tree.pages = mode
    monkeypatch.setattr(tree, "_queue_pages", lambda ctx, base: queued.append(ctx))
    texts = {page: text for page, text in pages(game).items() if page in TEXT_PAGES}
    write(save, april)
    assert own.refresh(state("1936-04-02")).date == "1936-04-01"
    own.world.__dict__.pop("_save_bytes")
    write(save, may)
    sg.opened_text(save)
    compared, stood = tree._prev_ctx, list(tree.alerts)
    tree.refresh()
    assert pairs == [] and queued == [] and tree._prev_ctx is compared
    assert tree.alerts == stood                                 # the last run's stand meanwhile
    found = pages(game)
    assert {page: found[page] for page in texts} == texts       # no page of May under April's date
    assert [when for _, when in tree.texts_gone] == ["1936-04-01"]
    assert own.refresh(state("1936-05-02")).date == "1936-05-01"
    tree.refresh()
    assert pairs == [("1936.3.1.12", "1936.5.1.12")]            # nothing that changed is missed
    assert [a.text for a in tree.alerts] == ["detector says ('1936.3.1.12', '1936.5.1.12')"]
    assert len(tree.texts_gone) == 1


def test_1648_a_context_keeps_its_own_save_when_the_reader_moves_on(game, months):  # noqa: F811
    own, tree, _pairs, april, may = months
    save = game["saves"] / "autosave.hoi4"
    write(save, april)
    own.refresh(state("1936-04-02"))
    older = tree._context(tree.read())
    write(save, may)
    own.refresh(state("1936-05-02"))
    newer = tree._context(tree.read())
    assert save_day(newer.save_text) == "1936.5.1.12"
    assert save_day(older.save_text) == "1936.4.1.12"           # asked after the newer one was
    assert save_day(tree._save_text[1]) == "1936.5.1.12"        # which the tree goes on with


def test_1648_only_the_readers_own_picture_holds_a_saves_bytes(game, months):  # noqa: F811
    own, tree, _pairs, april, may = months
    save = game["saves"] / "autosave.hoi4"
    write(save, april)
    first = own.refresh(state("1936-04-02"))
    assert "_save_bytes" in first.__dict__
    write(save, may)
    second = own.refresh(state("1936-05-02"))                   # no build came in between
    assert "_save_bytes" not in first.__dict__ and "_save_bytes" in second.__dict__
    tree.refresh()
    assert "_save_bytes" not in second.__dict__
    compared = tree._prev_ctx                                   # kept until the next comparison
    assert compared.world is second and compared._text_source is None
    assert save_day(compared.save_text) == "1936.5.1.12" and compared.save_key[1] == save.stat().st_mtime


def test_1648_the_log_says_which_build_was_left_out():
    import collections
    from types import SimpleNamespace

    said: list[str] = []
    tree = SimpleNamespace(last=None, last_pages=None, today="",
                           texts_gone=collections.deque([(7, "1942-03-28")]))
    me = SimpleNamespace(tag="GER", sight=SimpleNamespace(tree=tree), _log=said.append,
                         _now_date=lambda: "1942-03-31")
    Responder._tree_health(me)
    Responder._tree_health(me)
    assert said == ["responder GER: world tree: build 7 ran no alert detectors and no pages: the save "
                    "of 1942-03-28 was written over before its text was read; the next build compares "
                    "with the last one that ran them"]
    assert WF.SAVE_GONE == ""
