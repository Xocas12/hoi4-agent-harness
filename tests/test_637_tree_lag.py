"""#637: the world tree's save pages lagged about two game months at speed 5.

A newer autosave was read only once the watch's long pass ended, or once the picture was already
45 game days old, and a pass kept building from a save a newer one had replaced. Synthetic save
and log (test_world_file's, through test_612's)."""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

from hoi4_harness import world_file as WF
from hoi4_harness import world_public as WP
from hoi4_harness.adapters import savegame as sg
from hoi4_harness.world_public import WorldWatch
from test_612_stale_save_pages import (  # noqa: F401 - the autouse fixture
    advance,
    join,
    own_globals,
    state,
    wired,
)
from test_612_stale_save_pages import reads as own_reads
from test_world_file import game as world_game
from test_world_file import new_save, read
from test_world_full import full_save

APRIL = "as of 1936-04-01"
game = world_game  # the fixtures, under their own names
reads = own_reads


def autosave(game, day="1936.4.1.12", age=30.0):
    """The next autosave, finished ``age`` seconds ago and newer than the one before it."""
    path = game["saves"] / "autosave.hoi4"
    before = path.stat().st_mtime
    new_save(game, full_save(), day=day)
    when = max(time.time() - age, before + 1)
    os.utime(path, (when, when))
    return path


def mark(path):
    stat = path.stat()
    return (str(path), stat.st_mtime, stat.st_size)


def old_game(game):
    """The March save written well before now, so a later one is told apart and settled."""
    then = time.time() - 600
    os.utime(game["saves"] / "autosave.hoi4", (then, then))
    return game


def busy_on_the_old_save(game):
    sight, observer, own = wired(old_game(game))
    sight.watch = SimpleNamespace(reading=mark(game["saves"] / "autosave.hoi4"))
    return sight, observer, own


def pass_over(sight, game, own, day):
    own.day = day.replace(".", "-")
    sight.on_log_lines(advance(game, day))
    join(sight)


def test_637_a_newer_save_is_read_at_once_while_the_watch_is_busy(game, reads):
    sight, observer, own = busy_on_the_old_save(game)
    autosave(game)                                          # 33 days on: under STALE_DAYS
    pass_over(sight, game, own, "1936.04.03")
    assert reads == ["1936-03-01", "1936-04-01"]
    pass_over(sight, game, own, "1936.04.04")
    assert APRIL in read(game, "you/politics.md")
    assert reads == ["1936-03-01", "1936-04-01"]


def test_637_the_save_the_watch_is_parsing_is_not_read_twice(game, reads):
    sight, observer, own = busy_on_the_old_save(game)
    sight.watch.reading = mark(autosave(game))
    pass_over(sight, game, own, "1936.04.03")
    assert reads == ["1936-03-01"]


def test_637_a_save_still_being_written_is_not_read(game, reads):
    sight, observer, own = busy_on_the_old_save(game)
    autosave(game, age=0.0)
    pass_over(sight, game, own, "1936.04.03")
    assert reads == ["1936-03-01"]


def test_637_the_tree_does_not_parse_the_public_half_the_watch_is_parsing(game):
    sight, observer, own = busy_on_the_old_save(game)
    path = autosave(game)
    observer.refresh(state("1936-04-03"))
    tree = sight.tree
    tree._public_src = SimpleNamespace(reading=mark(path), world=None)
    before = tree.save_reads
    assert tree._public_world(path) is WF.STILL_READING
    assert tree.save_reads == before


def watched(game, monkeypatch, newer_during):
    """A watch whose public parse number n is overtaken by a new autosave when n is listed."""
    old_game(game)
    parsed: list[str] = []
    real = WP.read
    days = iter(["1936.4.1.12", "1936.5.1.12", "1936.6.1.12"])

    def slow(path):
        world = real(path)
        parsed.append(world.date)
        if len(parsed) in newer_during:
            autosave(game, day=next(days))
        return world

    monkeypatch.setattr(WP, "read", slow)
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    built: list[str] = []
    watch.listeners.append(lambda path: built.append(watch.world.date))
    return watch, parsed, built


def test_637_a_pass_drops_a_save_a_newer_one_replaced(game, monkeypatch):
    watch, parsed, built = watched(game, monkeypatch, {1})
    assert watch.check(settle_seconds=5)
    assert [d.split(".")[1] for d in parsed] == ["3", "4"]
    assert [d.split(".")[1] for d in built] == ["4"]
    assert watch.reading is None


def test_637_saves_that_keep_coming_do_not_starve_the_pass(game, monkeypatch):
    watch, parsed, built = watched(game, monkeypatch, {1, 2, 3})
    assert watch.check(settle_seconds=5)
    assert len(parsed) == 2 and [d.split(".")[1] for d in built] == ["4"]


def test_637_the_watch_names_the_save_it_is_busy_with(game, monkeypatch):
    old_game(game)
    watch = WorldWatch(game["saves"], game["root"], "GER", me="SWE")
    path = game["saves"] / "autosave.hoi4"
    seen: list = []
    watch.listeners.append(lambda _: seen.append(watch.reading))
    assert watch.check(settle_seconds=0)
    monkeypatch.setattr(watch, "query", lambda view, ident: seen.append(watch.reading))
    watch.prewarm((("economy", "x"),))
    assert seen == [mark(path), mark(path)]
    assert watch.reading is None


SPANS = '''HOI4txt
date="1936.1.1.12"
ids={ 1 2 3 }
"quoted key"={
\tname="a } { # not a comment"
\t# } a comment with a brace
\tinner={ deeper={ x=1 } list={ } }
}
ids=4
tail={
\tvalue=2
}
'''


def names(spans):
    return {key: [SPANS[a:b].split("=")[0] for a, b in found] for key, found in spans.items()}


def test_637_spans_skip_nested_text_and_keep_every_entry():
    spans = sg.top_level_spans(SPANS)
    assert list(spans) == ["date", "ids", "quoted key", "tail"]
    assert len(spans["ids"]) == 2
    start, end = spans["quoted key"][0]
    assert SPANS[start:end].rstrip().endswith("}\n}") and "tail" not in SPANS[start:end]
    assert list(sg._children(SPANS, spans["quoted key"][0])) == ["name", "inner"]
    assert names(spans)["tail"] == ["tail"]


def test_637_spans_of_a_block_that_never_closes_are_withheld():
    assert list(sg.top_level_spans('a=1\nb={\n\tc={ 1 }\n')) == ["a"]
