"""#973: the production ledger takes a save's industry from the sight's watch.

Every responder's ledger read each new save itself: the file decoded a second time, and three
of its blocks parsed whole on a text with no index of its braces, 3.8 s of the responder's CPU
for a 1941 save. The watch of the same responder has read that save by then, and its pass has
read the country's industry from it for the government header. With a watch reading the save
folder for the ledger's country the ledger now takes that industry and reads no file; which
save it wants is still its own ``save_fn``'s to say, and one the watch does not read is read
by the ledger as before, WATCH_WAIT_S later.

Synthetic save and map (test_world_file's): Sweden runs one line of rifles on 3 factories.
"""

from __future__ import annotations

import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import fog, hooks, industry_save, prod_ledger, prodcmd, world_public
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.adapters import saveindex
from hoi4_harness.prod_ledger import Ledger
from hoi4_harness.world_public import WorldWatch
from test_570_production_ledger import R9_SAVE, _line, _sent
from test_world_file import game as world_game
from test_world_file import new_save
from test_world_full import full_save

game = world_game  # the fixture, under its own name

MARCH, APRIL, MAY = "1936-03", "1936-04", "1936-05"


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    """What a save read leaves behind is process-wide: a test's own."""
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    monkeypatch.setattr(sg, "_SAVE_BYTES", None)
    monkeypatch.setattr(sg, "_SAVE_TEXT", None)
    monkeypatch.setattr(sg, "_TEXT_MEMO", None)
    if hasattr(industry_save, "_SEEN"):
        monkeypatch.setattr(industry_save, "_SEEN", {"designs": {}, "buildings": {}})
    saveindex.forget()
    yield
    saveindex.forget()


class Counts:
    """How often the ledger read a save itself (observe_file), how often a save file was read
    as text, how often a save's industry was read from a text, and what the ledger observed."""

    def __init__(self, monkeypatch):
        self.own, self.files, self.reads, self.seen = 0, 0, 0, []
        observe_file, read_text = Ledger.observe_file, Path.read_text
        read, observe = industry_save.read, Ledger.observe
        opened_text = sg.opened_text
        counts = self

        def counted_file(led, path):
            counts.own += 1
            return observe_file(led, path)

        def counted_text(path, *args, **kwargs):
            counts.files += path.suffix == ".hoi4"
            return read_text(path, *args, **kwargs)

        def counted_opened(path):
            # #1553: the ledger's own read of a save file is the process's shared text of it
            counts.files += Path(path).suffix == ".hoi4"
            return opened_text(path)

        def counted_read(*args, **kwargs):
            counts.reads += 1
            return read(*args, **kwargs)

        def counted_observe(led, industry):
            counts.seen.append(getattr(industry, "date", None))
            return observe(led, industry)

        monkeypatch.setattr(Ledger, "observe_file", counted_file)
        monkeypatch.setattr(Path, "read_text", counted_text)
        monkeypatch.setattr(sg, "opened_text", counted_opened)
        monkeypatch.setattr(industry_save, "read", counted_read)
        monkeypatch.setattr(Ledger, "observe", counted_observe)

    def now(self) -> tuple:
        return self.own, self.files, self.reads, len(self.seen)


def started(game, me="SWE", other="GER"):
    """A watch that has read the folder's autosave and is reading the folder, as after start()."""
    watch = WorldWatch(game["saves"], game["root"], other, me=me)
    assert watch.check(0)
    watch.polling = True
    return watch


def ledger(tmp_path, watch=None, tag="SWE", folder=None, **kwargs) -> Ledger:
    """A ledger wired as the responder wires its own: the newest save of the sight's folder,
    and the save the sight's watch holds."""
    run = tmp_path / f"run-{tag}-{len(list(tmp_path.glob('run-*')))}"
    run.mkdir()
    sight = SimpleNamespace(watch=watch if watch is not None else SimpleNamespace(save_dir=folder))
    if hasattr(prod_ledger, "watched"):          # not before #973: the ledger read every save itself
        kwargs["held_fn"] = lambda: prod_ledger.watched(sight, tag)
    return Ledger(tag, run, save_fn=lambda: prod_ledger.newest_save(sight, None), **kwargs)


def look(led) -> list:
    """One look for a new save, as the responder's loop makes one when the wait between looks
    is over, with the read it starts (if any) waited for: the alerts of that read. A look is
    at a later reading of the clock than the one before it, as two of the loop's are (the
    ledger orders the saves it waits for by that reading, and Windows' clock moves in steps of
    15.6 ms: two looks of this test 14 ms apart had the same one in one run of ten)."""
    tick = time.monotonic()
    while time.monotonic() == tick:
        time.sleep(0.001)
    led._save_at = float("-inf")
    led.poll()
    if led._save_thread is not None:
        led._save_thread.join(60)
        assert not led._save_thread.is_alive()
    return led.poll()


def rifles(led, month) -> dict:
    return led.months[month]["save"]["families"]["infantry_equipment"]


# --- the taking ---------------------------------------------------------------------------------

def test_973_the_ledger_takes_the_watchs_industry_and_reads_no_save(game, tmp_path, monkeypatch):
    watch = started(game)
    counts = Counts(monkeypatch)
    disk = sg.DISK_READS
    led = ledger(tmp_path, watch)
    look(led)
    assert rifles(led, MARCH)["active"] == 3 and led.months[MARCH]["save"]["date"] == "1936-03-01"
    # not the ledger's own read, no save file read as text or from disk, and no industry read
    # from a text: the one the watch's pass read for the government header is the one taken
    assert counts.now() == (0, 0, 0, 1)
    assert sg.DISK_READS == disk
    held = industry_save.from_context(watch.context())
    assert held is not None and prod_ledger.lines_from(held) == {
        k: led.months[MARCH]["save"][k] for k in ("families", "totals")}


def test_973_the_industry_is_read_from_the_watchs_text_when_its_pass_read_none(game, tmp_path, monkeypatch):
    watch = started(game)
    industry_save._CACHE.clear()                 # as with no plugin that reads the industry
    counts = Counts(monkeypatch)
    disk = sg.DISK_READS
    led = ledger(tmp_path, watch)
    look(led)
    assert rifles(led, MARCH)["active"] == 3
    assert counts.now() == (0, 0, 1, 1)          # one read, of the text the watch holds
    assert sg.DISK_READS == disk


def test_973_the_responder_gives_its_ledger_the_sights_watch(tmp_path, monkeypatch):
    from test_baked_chat import News, World

    w = World(tmp_path, monkeypatch, person="HAI", llm=())
    r = w.responder("GER", lambda *a, **k: {"messages": []}, news=News())
    assert r.production.held_fn is not None
    ctx = hooks.ViewContext(tag="GER", save_path=tmp_path / "autosave.hoi4", save_key=("a", 1.0, 2))
    watch = SimpleNamespace(polling=True, me="GER", save_key=("a", 1.0, 2), context=lambda: ctx)
    monkeypatch.setattr(r, "sight", SimpleNamespace(watch=watch))
    key, read = r.production.held_fn()
    assert key == ("a", 1.0, 2) and callable(read)
    watch.polling = False
    assert r.production.held_fn() is None


def test_973_the_watch_gives_out_a_context_of_the_save_it_holds(game):
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    assert watch.context().save_key is None      # nothing read yet
    assert watch.check(0)
    ctx = watch.context()
    stat = (game["saves"] / "autosave.hoi4").stat()
    assert tuple(ctx.save_key) == tuple(watch.save_key) == (
        str(game["saves"] / "autosave.hoi4"), stat.st_mtime, stat.st_size)
    assert ctx.tag == "SWE" and ctx.text().startswith("HOI4txt")
    # the text and the key stay that save's whatever the watch reads next
    text = ctx.text()
    new_save(game, full_save(), "1936.4.1.12")
    assert watch.check(0)
    assert ctx.text() is text and tuple(ctx.save_key) != tuple(watch.save_key)


# --- the same month and the same alerts -----------------------------------------------------------

def ordered(led, tmp_path, ack="1936-01-05", day="1936-03-01", factories=20):
    """An order of rifle factories acked on ``ack``, the model's own limit of 45 days for an
    order to take effect, and the log at ``day``."""
    _sent(led.run_dir, 100.0, "a1", "infantry_equipment", factories, 30)
    led.feed([_line(ack, f"mb|ack|tag={led.tag}|seq=1|op=21|a0=30|a1={factories}|a2=0|a3=0|ok=1")])
    led.read_orders()
    assert led.tool({"order_days": 45})[0]
    led.feed([_line(day, f"state|tag={led.tag}")])


def test_973_the_month_and_the_alerts_are_those_of_the_ledgers_own_read(game, tmp_path, monkeypatch):
    watch = started(game)
    counts = Counts(monkeypatch)
    own = ledger(tmp_path, None, folder=game["saves"])
    taken = ledger(tmp_path, watch)
    ordered(own, tmp_path)
    ordered(taken, tmp_path)
    alerts = look(own)
    assert counts.now() == (1, 1, 1, 1)          # the ledger's own read: the file, read whole
    again = look(taken)
    assert counts.now() == (1, 1, 1, 2)          # and the watch's: nothing read
    assert own.months == taken.months and own.months[MARCH]["save"]["totals"]["military"]["active"] == 3
    assert alerts == again and [a.kind for a in alerts] == ["production"]
    assert len(alerts) == 1 and "not in effect 55 days later" in alerts[0].text
    assert own.judge() == taken.judge()


def test_973_the_same_month_on_the_fixture_save_of_rehearsal_9(tmp_path, monkeypatch):
    # fixtures/r9_autosave: rehearsal 9's 1941-11-01 save, cut to GER's production and designs
    save = tmp_path / "autosave.hoi4"
    save.write_bytes(R9_SAVE.read_bytes())
    data = save.read_bytes()
    text = data.decode("utf-8")                  # as the watch decodes it: CRLF kept
    saveindex.adopt(text, data, crlf=False, multibyte=True)
    stat = save.stat()
    mark = (str(save), stat.st_mtime, stat.st_size)
    ctx = hooks.ViewContext(tag="GER", save_path=save, save_key=mark)
    ctx._text = text
    watch = SimpleNamespace(polling=True, me="GER", save_key=mark, save_dir=tmp_path, context=lambda: ctx)
    counts = Counts(monkeypatch)
    own = ledger(tmp_path, None, tag="GER", folder=tmp_path)
    own.save_fn = lambda: save
    taken = ledger(tmp_path, watch, tag="GER")
    taken.save_fn = lambda: save
    for led in (own, taken):
        ordered(led, tmp_path, ack="1941-09-03", day="1941-11-01", factories=500)
    alerts, again = look(own), look(taken)
    assert counts.own == 1 and len(counts.seen) == 2
    assert own.months == taken.months and own.months["1941-11"]["save"]["families"]
    assert alerts == again and len(alerts) == 1 and "not in effect 59 days later" in alerts[0].text
    assert own.judge() == taken.judge()


def test_973_a_save_the_ledgers_own_read_leaves_is_left(game, tmp_path, monkeypatch):
    # more braces opened than closed inside a name: the watch reads the save (its own check
    # counts outside strings once the save ends with its checksum), prodcmd.whole does not
    # take it, and so neither path of the ledger does
    text = full_save().replace('date="1936.3.1.12"', 'date="1936.3.1.12"\nnote="{"', 1)
    (game["saves"] / "autosave.hoi4").write_text(text, encoding="utf-8")
    assert not prodcmd.whole(text)
    watch = started(game)
    counts = Counts(monkeypatch)
    own = ledger(tmp_path, None, folder=game["saves"])
    taken = ledger(tmp_path, watch)
    assert look(own) == [] and look(taken) == []
    assert own.months == taken.months == {} and counts.seen == []


# --- once ------------------------------------------------------------------------------------------

def test_973_a_save_is_observed_once_however_many_looks_see_it(game, tmp_path, monkeypatch):
    watch = started(game)
    counts = Counts(monkeypatch)
    led = ledger(tmp_path, watch)
    for _ in range(4):
        look(led)
    assert counts.seen == ["1936.3.1.12"] and not led._waiting
    new_save(game, full_save(), "1936.4.1.12")
    assert watch.check(0)
    for _ in range(3):
        look(led)
    assert counts.seen == ["1936.3.1.12", "1936.4.1.12"] and counts.own == 0
    assert list(led.months) == [MARCH, APRIL]


def test_973_a_reload_has_the_watchs_save_observed_again(game, tmp_path, monkeypatch):
    watch = started(game)
    counts = Counts(monkeypatch)
    led = ledger(tmp_path, watch)
    look(led)
    led._rewind("1936-03-01")                    # what a log date before the last one does
    assert led._save_key is None and not led._waiting
    look(led)
    assert counts.seen == ["1936.3.1.12"] * 2 and counts.own == 0


# --- each fallback ---------------------------------------------------------------------------------

def test_973_without_a_sights_watch_the_ledger_reads_the_save_itself(game, tmp_path, monkeypatch):
    counts = Counts(monkeypatch)
    run = tmp_path / "run"
    run.mkdir()
    led = Ledger("SWE", run, save_fn=lambda: game["saves"] / "autosave.hoi4")   # as before #973
    look(led)
    assert counts.now() == (1, 1, 1, 1) and rifles(led, MARCH)["active"] == 3
    assert prod_ledger.watched(None, "SWE") is None
    assert prod_ledger.watched(SimpleNamespace(watch=None), "SWE") is None
    assert prod_ledger.watched(SimpleNamespace(watch=SimpleNamespace(save_dir=game["saves"])), "SWE") is None


def test_973_a_watch_not_reading_the_folder_leaves_the_read_to_the_ledger(game, tmp_path, monkeypatch):
    watch = started(game)
    watch.polling = False                        # never started, or its thread has ended
    counts = Counts(monkeypatch)
    led = ledger(tmp_path, watch)
    look(led)
    assert counts.now() == (1, 1, 1, 1) and rifles(led, MARCH)["active"] == 3


def test_973_a_watch_of_another_country_leaves_the_read_to_the_ledger(game, tmp_path, monkeypatch):
    watch = started(game, me="GER", other="SWE")
    counts = Counts(monkeypatch)
    led = ledger(tmp_path, watch)                # Sweden's ledger, Germany's watch
    assert prod_ledger.watched(SimpleNamespace(watch=watch), "SWE") is None
    look(led)
    assert counts.own == 1 and rifles(led, MARCH)["active"] == 3


def test_973_a_sight_that_cannot_say_leaves_the_read_to_the_ledger(game, tmp_path, monkeypatch):
    counts = Counts(monkeypatch)
    run = tmp_path / "run"
    run.mkdir()

    def broken():
        raise RuntimeError("no sight")

    led = Ledger("SWE", run, save_fn=lambda: game["saves"] / "autosave.hoi4", held_fn=broken)
    look(led)
    assert counts.own == 1 and rifles(led, MARCH)["active"] == 3


# --- the wait ----------------------------------------------------------------------------------------

def test_973_a_save_the_watch_has_not_read_yet_is_waited_for_and_then_taken(game, tmp_path, monkeypatch):
    watch = started(game)
    counts = Counts(monkeypatch)
    led = ledger(tmp_path, watch)
    look(led)
    new_save(game, full_save(), "1936.4.1.12")   # on disk; the watch still holds March's
    look(led)
    assert counts.seen == ["1936.3.1.12"] and counts.own == 0 and len(led._waiting) == 1
    # looked for again WATCH_POLL_S later, not a minute later
    calls = []
    save_fn = led.save_fn
    led.save_fn = lambda: calls.append(1) or save_fn()
    led._save_at = time.monotonic() - prod_ledger.WATCH_POLL_S + 2
    led.poll()
    assert calls == []
    led._save_at = time.monotonic() - prod_ledger.WATCH_POLL_S - 1
    led.poll()
    assert calls == [1] and counts.seen == ["1936.3.1.12"]
    assert watch.check(0)                        # the watch reads it
    look(led)
    assert counts.seen == ["1936.3.1.12", "1936.4.1.12"] and counts.own == 0 and not led._waiting
    assert rifles(led, APRIL)["active"] == 3
    # with nothing waited for, the looks are a minute apart again
    asked = len(calls)
    led._save_at = time.monotonic() - prod_ledger.WATCH_POLL_S - 1
    led.poll()
    assert len(calls) == asked
    led._save_at = time.monotonic() - prod_ledger.SAVE_POLL_S - 1
    led.poll()
    assert len(calls) == asked + 1 and len(counts.seen) == 2


def test_973_a_watch_in_the_middle_of_a_read_is_waited_for(game, tmp_path, monkeypatch):
    watch = started(game)
    led = ledger(tmp_path, watch)
    look(led)
    new_save(game, full_save(), "1936.4.1.12")
    path = game["saves"] / "autosave.hoi4"
    stat = path.stat()
    mark = (str(path), stat.st_mtime, stat.st_size)
    # as in the pass: the bytes and their key are set for the plugins before the save is published
    with watch._lock:
        watch._data = (mark, path.read_bytes())
    assert tuple(watch.context().save_key) == mark and watch.save_key != mark
    assert prod_ledger.watched(SimpleNamespace(watch=watch), "SWE") == (None, None)
    counts = Counts(monkeypatch)
    look(led)
    assert counts.now() == (0, 0, 0, 0) and list(led._waiting) == [mark]


def test_973_a_save_the_watch_still_has_not_read_is_read_by_the_ledger(game, tmp_path, monkeypatch):
    watch = started(game)
    counts = Counts(monkeypatch)
    led = ledger(tmp_path, watch)
    look(led)
    new_save(game, full_save(), "1936.4.1.12")
    look(led)
    (key,) = led._waiting
    led._waiting[key] -= prod_ledger.WATCH_WAIT_S - 5
    look(led)
    assert counts.own == 0 and counts.seen == ["1936.3.1.12"]         # not yet
    led._waiting[key] -= 10
    look(led)
    assert counts.own == 1 and counts.files == 1 and counts.seen == ["1936.3.1.12", "1936.4.1.12"]
    assert not led._waiting and rifles(led, APRIL)["active"] == 3
    assert watch.check(0)                        # the watch reads it after all: not observed twice
    look(led)
    assert len(counts.seen) == 2


def test_973_a_watch_one_save_behind_at_every_look_gives_each_save_one_look_late(game, tmp_path, monkeypatch):
    watch = started(game)
    counts = Counts(monkeypatch)
    led = ledger(tmp_path, watch)
    look(led)
    new_save(game, full_save(), "1936.4.1.12")
    look(led)                                    # April on disk, the watch at March
    assert watch.check(0)                        # the watch reads April
    new_save(game, full_save(), "1936.5.1.12")   # and the game writes May over it
    look(led)                                    # May on disk, the watch at April
    assert counts.seen == ["1936.3.1.12", "1936.4.1.12"] and len(led._waiting) == 1
    assert watch.check(0)
    look(led)
    assert counts.seen == ["1936.3.1.12", "1936.4.1.12", "1936.5.1.12"] and counts.own == 0
    assert list(led.months) == [MARCH, APRIL, MAY] and not led._waiting


def test_973_the_saves_waited_for_are_few(game, tmp_path, monkeypatch):
    watch = started(game)
    led = ledger(tmp_path, watch)
    look(led)
    for day in range(2, 2 + prod_ledger.WAITING_KEPT + 4):
        new_save(game, full_save(), f"1936.4.{day}.12")
        look(led)
    assert len(led._waiting) == prod_ledger.WAITING_KEPT


# --- prodcmd.whole without a copy of the text ---------------------------------------------------------

def whole_before(text: str) -> bool:
    """prodcmd.whole as it was: the text copied without its trailing white space."""
    if text.count("{") != text.count("}"):
        return False
    end = text.rstrip()
    if end.endswith("}"):
        return True
    return prodcmd._CHECKSUM.search(end, max(end.rfind("\n"), 0)) is not None


SUM = 'checksum="7a51a7061be34b9a48ed4b7a9c8cd1ae"'
TEXTS = [
    "", " ", "\n", "\n\n \t\r\n", "}", "{}", "{}\n", "{}\r\n\r\n", "a={\n\tb=1\n}\n \t\n", "a={\n\tb=1\n",
    "a={\n}\nb=1", "a={\n}\nb=1\n", SUM, SUM + "\n", SUM + "\r\n", "a={\n}\n" + SUM,
    "a={\n}\n" + SUM + "\n\n",
    "a={\n}\r\n" + SUM + "\r\n", "a={\n}\n" + SUM[:-1], "a={\n}\n" + SUM + " x", "a={\n}\nx " + SUM,
    "a={\n}\n" + SUM + "\x0b\x0c\x1c\x1d\x1e\x1f\x85\xa0\u2028\u2029\u3000", "a={\n}\n" + SUM + "\ufeff",
    "a={\n" + SUM, "{}" + SUM, "a={\n}\n\n" + SUM, "}\n{\n" + SUM + "\n", "a={ }x\n", "a={ }\u00a0",
]


@pytest.mark.parametrize("text", TEXTS)
def test_973_whole_says_what_it_said(text):
    assert prodcmd.whole(text) is whole_before(text)


def test_973_whole_makes_no_copy_of_the_text():
    class Text(str):
        def rstrip(self, *args):
            raise AssertionError("the whole text was copied to drop its trailing white space")

    assert prodcmd.whole(Text("a={\n\tb=1\n}\n\n"))
    assert prodcmd.whole(Text("a={\n}\n" + SUM + "\r\n"))
    assert not prodcmd.whole(Text("a={\n}\nb=1\n"))


def test_973_whole_on_the_two_texts_of_a_save():
    text = full_save()
    assert prodcmd.whole(text) and prodcmd.whole(text.replace("\n", "\r\n"))
