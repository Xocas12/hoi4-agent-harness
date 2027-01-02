"""#1591: a save that a catch-up read brought in before the watch came to it is the same text for
the tree's detectors as the watch's, so what the save worker read of it is theirs."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import (
    air_idle_alert,
    air_navy,
    armies_view,
    dlc_page,
    outdated_alert,
    readings,
    save_worker,
    shared_parse,
)
from hoi4_harness import espionage as E
from hoi4_harness import world_file as WF
from hoi4_harness.adapters import savegame as sg
from test_930_save_worker import big_save, worker  # noqa: F401
from test_930_save_worker import game as _game  # noqa: F401
from test_1591_shared_parse import mark_of, own_watch, session  # noqa: F401


def _tree(watch, observer):
    return SimpleNamespace(_lock=threading.RLock(), _save_text=None, save_reads=0,
                           _observer=observer, _public_src=watch)


def _context(tree, observer):
    src = SimpleNamespace(me="SWE", player="GER", world=observer.world, pic=None, public=None,
                          state=None, ledger={}, date="", save_date="", log_date="",
                          log_date_any="", problems=[])
    return WF.PageContext(src, text_source=WF.WorldFile._save_text_keyed.__get__(tree))


def _wait_for(ready) -> None:
    until = time.monotonic() + 30
    while not ready():
        assert time.monotonic() < until
        time.sleep(0.02)


@pytest.fixture
def caught(session):  # noqa: F811
    """The own reader is at a new save; the watch still holds the one before."""
    watch, observer, state = own_watch(session)
    watch.save_text()
    _wait_for(lambda: save_worker.SHARED["readings"] == 1)
    session["save"].write_bytes(big_save("1936.4.1.12"))
    assert observer.refresh(state).date == "1936-04-01"
    return watch, observer, mark_of(session["save"])


@pytest.mark.parametrize("text_first", [True, False])
def test_1591_the_detectors_take_the_workers_readings_of_a_save_the_catch_up_read_first(
        caught, monkeypatch, text_first):
    watch, observer, mark = caught
    tree = _tree(watch, observer)
    ctx = _context(tree, observer)
    if text_first:
        assert ctx.save_text
    _wait_for(lambda: save_worker.SHARED["readings"] == 2)
    assert watch._data[0] != mark == ctx.save_key and "\r\n" in ctx.save_text

    def no(*_args, **_kw):
        raise AssertionError("the responder read the save")

    for module, name in ((air_navy, "read_picture"), (E, "picture_of"), (dlc_page, "facts"),
                         (armies_view, "empty_plans_of"), (air_idle_alert, "reserve_planes"),
                         (air_idle_alert, "idle_wings"), (outdated_alert, "outdated_lines")):
        monkeypatch.setattr(module, name, no)
    reads = readings.COUNTS["read"]

    def detect() -> None:
        for name in ("air_idle_alert.reserve_planes", "air_idle_alert.idle_wings",
                     "outdated_alert.outdated_lines", "projects_raids.bomb_stock", "dlc_page.facts",
                     "espionage.picture", "armies_view.empty_plans"):
            assert readings.sent(ctx.save_text, name, "SWE") is not None, name
        for found in (air_idle_alert.detect, outdated_alert.detect, armies_view.detect_empty_plans):
            found(ctx, ctx)
        air_navy.picture(ctx.save_text)

    detect()
    assert watch.check(settle_seconds=0)                    # the watch comes to that save too
    assert watch._data[0] == mark and watch.save_text() is ctx.save_text
    detect()                                                # and its pass took nothing of it away
    assert readings.COUNTS["read"] == reads and tree.save_reads == 1


def test_1591_the_watch_ending_the_save_before_keeps_what_was_read_of_the_one_ahead(caught):
    watch, observer, _mark = caught
    ctx = _context(_tree(watch, observer), observer)
    _wait_for(lambda: save_worker.SHARED["readings"] == 2)
    assert readings.sent(ctx.save_text, "dlc_page.facts", "SWE") is not None
    with watch._lock:
        key, data = watch._data
    watch._let_go(key, data)
    assert readings.sent(ctx.save_text, "dlc_page.facts", "SWE") is not None


def test_1591_two_saves_alike_but_for_a_day_never_share_a_reading():
    readings.forget()
    texts = [big_save(f"1936.4.{day}.12").decode() for day in (1, 2)]
    assert len(texts[0]) == len(texts[1])
    readings.text_is(("save", 1), texts[0])
    readings.text_is(("save", 2), texts[1])
    readings.take(("save", 1), {("x", ()): "of the first"})
    assert readings.sent(texts[0], "x") == "of the first" and readings.sent(texts[1], "x") is None
    readings.forget()


def test_1591_a_save_that_is_not_utf8_is_read_as_before(tmp_path):
    save = tmp_path / "autosave.hoi4"
    save.write_bytes(big_save("1936.4.1.12") + "name=\"Divisi\xf3n\"\r\n".encode("cp1252"))
    (_when, size), text = sg.written_text(save)
    assert size == save.stat().st_size and text is sg.read_text(save) and "Divisi\xf3n" in text


def test_1591_a_save_replaced_before_the_worker_opened_it_is_said_once(monkeypatch, session):  # noqa: F811
    watch, observer, _state = own_watch(session)
    said, real, took = [], save_worker._Child.ask_own, shared_parse.take
    save_worker.share(session["folder"], said.append)
    written = threading.Event()

    def late(child, *args):
        assert written.wait(30)
        return real(child, *args)

    def take(*args, **kw):
        found = took(*args, **kw)
        session["save"].write_bytes(big_save("1936.5.1.12"))
        written.set()
        return found

    monkeypatch.setattr(save_worker._Child, "ask_own", late)
    monkeypatch.setattr(shared_parse, "take", take)
    session["save"].write_bytes(big_save("1936.4.1.12"))
    assert watch.check(settle_seconds=0)
    assert len(said) == 1 and "written the next save over the file" in said[0]
    assert observer.world.date == "1936-05-01"
