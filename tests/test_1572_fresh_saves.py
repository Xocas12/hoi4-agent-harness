"""#1572: with nobody playing, one steady save feeds every country's sections, and the reads
that can take a save a few game days old do.

The war run of 01-02 (four LLM countries, nobody playing, 60 minutes at 636 game days an hour)
asked the game for 59.6 saves per 30 minutes, and its sections were built from a save 17 game
days old at the median. A save was only ever asked for by an order's read, each country read
about one save in four, and a read of the production lines, of a request's terms, of the
agency or of the diplomacy screen asked for a save of its own whatever was in the folder.

What these tests hold the save guard and the routes to, by the issue's clauses:

(a) a read of production, requests, intelligence or diplomacy takes the newest save when that
    one was asked for after this process's last post that could change what the read shows, at
    most ``HOI4_SAVE_RECENT_DAYS`` game days ago and at most ``HOI4_SAVE_RECENT_S`` seconds ago
    (15 s when the game's hour is not known), and asks for a save of its own in every other
    case; a wing or fleet order is not such a post, an order through the mod is; a read-back
    and the second try of a line order are by a save of now;
(b) a save is asked for ``HOI4_SAVE_EVERY_S`` seconds after the last one's writing by
    whichever responder finds it due, the others ask for none, and when the responder that
    asked last has stopped or died another asks within one interval; with a person playing no
    such save is ever asked for and a read still asks for its own;
(c) while 7 harness saves were asked for in the last 5 minutes or 42 in the last 30, a save
    that can wait is asked for 90 s after the last one (120 s before #1588), not the gap; a
    save that cannot wait is never held.

The game is the made-up one of tests/test_1455_save_sharing.py with the autosave's stamps on
the test's own clock (tests/test_1557_save_gap.py): a save is the picture of the moment it was
asked for, written 3 s later, and no test sleeps. The passes, the looks and the watch are in
tests/test_1572_looks_and_passes.py.
"""

from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

import test_1294_requests as T
from hoi4_harness import cli, cmdchannel, deskcmd, linecmd, prodcmd, spycmd
from hoi4_harness import clock as game_clock
from hoi4_harness import save_guard as G
from hoi4_harness.prodcmd import NotNow
from test_1455_save_sharing import NIGHT, Rig, _made_up, acting, ask, asked_of, route
from test_1557_save_gap import Stamped

SEATS = ("GER", "SOV", "ENG", "FRA")
WHY = "the steady save for every country's sections (asked for by {})"
STEADY_LINE = (r"save asked for: the steady save for every country's sections \(asked for by "
               r"(GER|SOV|ENG|FRA)\) \(it could wait, and did for \d+ s; "
               r"(the first in this folder|the last one was written \d+ s ago)\)")


@pytest.fixture
def made(tmp_path, monkeypatch):
    """The made-up game, nobody playing, as a session configures the guard: the autosave, and
    the game's hour, which the test moves (``made.hour``; None: the log does not say)."""
    game = _made_up(monkeypatch, Stamped(tmp_path))
    monkeypatch.setitem(G._CONFIG, "autosave", game.auto)
    for env in (G.RECENT_ENV, G.RECENT_DAYS_ENV, G.BEAT_ENV):
        monkeypatch.delenv(env, raising=False)
    game.hour = 1000.0
    monkeypatch.setitem(G._CONFIG, "hour", lambda: game.hour)
    return game


@pytest.fixture
def rig(tmp_path, monkeypatch):
    game = _made_up(monkeypatch, Rig(tmp_path))
    monkeypatch.setitem(G._CONFIG, "autosave", game.auto)
    return game


def theirs(game, **kw):
    """Another country's responder asks for a save and waits for it."""
    with acting(G._Process()):
        return ask(game, **kw)


def old(game, seconds: float) -> None:
    """Time passes until the last save asked for is ``seconds`` old."""
    game.sleep(seconds - (game.t - game.asked[-1]))


def shared(saved) -> bool:
    return isinstance(saved.ack, G.Shared)


# --- (a) which save a read takes -----------------------------------------------------------------

KINDS = ("production", "requests", "diplomacy", "intelligence")


@pytest.mark.parametrize("kind", KINDS)
def test_1572_a_read_takes_a_save_another_country_asked_for_a_game_day_ago(made, kind):
    assert G.SHARING == KINDS
    theirs(made, why="SOV's read before a wing order")
    old(made, 10.0)
    made.hour += 24.0
    saved = ask(made, need=G.recent(kind), why=f"GER's read of a save for {kind}")
    assert shared(saved) and saved.path == made.auto and len(made.asked) == 1
    assert asked_of(saved) == pytest.approx(made.asked[0])


def test_1572_a_save_three_game_days_old_is_too_old_and_the_days_can_be_set(made, monkeypatch):
    assert (G.RECENT_DAYS, G.RECENT_S, G.RECENT_BLIND_S) == (2.5, 45.0, 15.0)
    theirs(made)
    old(made, 10.0)
    made.hour += 59.0                           # 2.5 game days are 60 hours
    assert shared(ask(made, need=G.recent("production"))) and len(made.asked) == 1
    made.hour += 13.0                           # three days since that save was asked for
    monkeypatch.setenv(G.RECENT_DAYS_ENV, "4")
    assert shared(ask(made, need=G.recent("production"))) and len(made.asked) == 1
    monkeypatch.delenv(G.RECENT_DAYS_ENV)
    saved = ask(made, need=G.recent("production"))
    assert not shared(saved) and saved.path == made.auto and len(made.asked) == 2


def test_1572_a_save_50_s_old_is_too_old_while_the_game_stands_still(made, monkeypatch):
    theirs(made)
    old(made, 44.0)                             # the game's hour has not moved: a hold, a menu
    assert shared(ask(made, need=G.recent("intelligence"))) and len(made.asked) == 1
    old(made, 50.0)
    monkeypatch.setenv(G.RECENT_ENV, "90")
    assert shared(ask(made, need=G.recent("intelligence"))) and len(made.asked) == 1
    monkeypatch.delenv(G.RECENT_ENV)
    assert not shared(ask(made, need=G.recent("intelligence"))) and len(made.asked) == 2


def test_1572_with_no_game_hour_to_go_by_a_save_is_shared_for_15_s(made):
    made.hour = None
    assert G.game_hour() is None
    theirs(made)
    old(made, 10.0)
    assert shared(ask(made, need=G.recent("diplomacy"))) and len(made.asked) == 1
    old(made, 20.0)
    assert not shared(ask(made, need=G.recent("diplomacy"))) and len(made.asked) == 2


def test_1572_a_save_whose_game_hour_nobody_wrote_down_is_shared_for_15_s(made):
    made.hour = None
    theirs(made)                                # asked for by a responder that had no hour
    record = json.loads((made.folder / G.ASKED_NAME).read_text(encoding="utf-8"))
    assert record["hour"] is None
    made.hour = 1000.0                          # this one reads the game's hour
    old(made, 10.0)
    assert shared(ask(made, need=G.recent("requests"))) and len(made.asked) == 1
    old(made, 20.0)
    assert not shared(ask(made, need=G.recent("requests"))) and len(made.asked) == 2
    assert json.loads((made.folder / G.ASKED_NAME).read_text(encoding="utf-8"))["hour"] == 1000.0


def test_1572_an_hour_that_cannot_be_read_counts_as_no_hour(made, monkeypatch):
    def broken():
        raise OSError("game.log is being rotated")

    monkeypatch.setitem(G._CONFIG, "hour", broken)
    assert G.game_hour() is None
    theirs(made)
    old(made, 10.0)
    assert shared(ask(made, need=G.recent("production"))) and len(made.asked) == 1


@pytest.mark.parametrize("poster, reader, takes", [
    ("airnavy", "production", True), ("airnavy", "requests", True),
    ("airnavy", "diplomacy", True), ("airnavy", "intelligence", True),
    ("production", "production", False), ("production", "requests", True),
    ("production", "intelligence", True),
    ("requests", "requests", False), ("requests", "diplomacy", False),
    ("diplomacy", "requests", False), ("diplomacy", "production", True),
    ("intelligence", "intelligence", False), ("intelligence", "diplomacy", True),
    # a post of no group (a focus, an event's answer, an order through the mod): every read
    ("focus", "production", False), ("events", "requests", False), ("raids", "intelligence", False),
    (None, "production", False), (None, "diplomacy", False)])
def test_1572_only_a_post_that_could_change_what_the_read_shows_makes_the_save_too_old(
        made, poster, reader, takes):
    theirs(made)
    made.sleep(1.0)
    if poster is None:
        G.posted()                              # as baked.Delivery.deliver_mod does
    else:
        with G.posting(poster):
            G.posted()                          # as cmdchannel.CommandChannel.post does
    saved = ask(made, need=G.recent(reader))
    assert shared(saved) is takes and len(made.asked) == (1 if takes else 2)
    if takes:
        # the read before a wing or fleet order takes no save from before any post, as before
        assert not shared(ask(made, need=G.since_post())) and len(made.asked) == 2


def test_1572_the_group_a_post_counts_for_is_the_thread_s_and_ends_with_the_post(made):
    assert G.GROUPS == {"airnavy": "air", "production": "production", "requests": "diplomacy",
                        "diplomacy": "diplomacy", "intelligence": "intelligence"}
    with G.posting("airnavy"):
        seen: list = []
        other = threading.Thread(target=lambda: (G.posted(), seen.append(dict(G._ME.by))))
        other.start()
        other.join(10)
        assert list(seen[0]) == [""]            # another thread's post is of no group
        with G.posting("production"):
            G.posted()
        G.posted()
    G.posted()
    assert sorted(G._ME.by) == ["", "air", "production"]
    assert G._ME.by[""].tick > G._ME.by["air"].tick > G._ME.by["production"].tick
    assert G._ME.posted is G._ME.by[""]


def test_1572_a_read_can_name_a_moment_the_save_must_have_been_asked_for_after(made):
    theirs(made)
    assert shared(ask(made, need=G.recent("requests"))) and len(made.asked) == 1
    heard = G.now()                             # a request is heard of: no older save shows it
    saved = ask(made, need=G.recent("requests", heard))
    assert not shared(saved) and len(made.asked) == 2
    theirs(made)
    assert shared(ask(made, need=G.recent("requests", heard))) and len(made.asked) == 3
    # the moment is one more bound: a post of the read's group after it still counts
    with G.posting("diplomacy"):
        G.posted()
    assert not shared(ask(made, need=G.recent("requests", heard))) and len(made.asked) == 4


def test_1572_a_wing_order_of_the_real_route_is_a_post_of_the_air_group(rig):
    r = route(rig)
    theirs(rig)
    assert r(NIGHT).ok and [command for _at, command in rig.commands] == ["CStratAirDayNightCommand"]
    assert list(G._ME.by) == ["air"] and G._ME.posted is G._ME.by["air"]
    for kind in G.SHARING:                      # none of them reads what that order changed
        assert shared(ask(rig, need=G.recent(kind)))
    assert not shared(ask(rig, need=G.since_post()))


def _bare(kind: str, autosave: Path):
    """A route of ``kind`` with the event route's read of a save and nothing else."""
    made_of = type("Bare", (deskcmd._Route,), {"kind": kind, "_save": deskcmd.EventRoute._save})
    return made_of("GER", lambda order, rule=None: None, lambda: None, lambda: {"GER": 5})


@pytest.fixture
def asks(monkeypatch):
    """What the routes pass to the guard: ``(needs, moments)``. No save is written here: the
    guard answers that none was due, as it does to a read that can wait."""
    needs: list = []
    moments: list = []

    def guarded(post, **kw):
        needs.append(kw.get("need", "a save of now (the guard's own)"))
        return G.Saved(None, None, "no save in this test", waiting=True)

    def recent(kind, after=None):
        moments.append((kind, after))
        return f"recent {kind}"

    monkeypatch.setattr(G, "guarded", guarded)
    monkeypatch.setattr(G, "recent", recent)
    return needs, moments


def test_1572_the_routes_that_share_pass_the_guard_a_recent_save_and_the_others_do_not(tmp_path, asks):
    needs, moments = asks
    for kind in G.SHARING:
        r = _bare(kind, tmp_path / "autosave.hoi4")
        r.autosave, r.save_wait_s = tmp_path / "autosave.hoi4", 5.0
        with pytest.raises(NotNow):
            r._save(None)
        assert needs[-1] == f"recent {kind}" and moments[-1] == (kind, None)
        moment = G.now()
        with pytest.raises(NotNow):
            deskcmd.save_for(r, None, after=moment)
        assert needs[-1] == f"recent {kind}" and moments[-1] == (kind, moment)
        with pytest.raises(NotNow):
            deskcmd.save_for(r, None, fresh=True)       # a read-back: a save of now
        assert isinstance(needs[-1], G.Need) and needs[-1].tick > moment.tick
        assert needs[-1].fresh == float("-inf") and len(moments) == 2 * (G.SHARING.index(kind) + 1)
        assert r.__dict__["_wishes"] == {}              # the wish ends with the read
    for kind in ("events", "focus", "doctrines", "raids"):
        r = _bare(kind, tmp_path / "autosave.hoi4")
        r.autosave, r.save_wait_s = tmp_path / "autosave.hoi4", 5.0
        before = len(moments)
        with pytest.raises(NotNow):
            r._save(None)
        assert needs[-1] == "a save of now (the guard's own)" and len(moments) == before


def test_1572_the_production_routes_read_is_a_recent_save_and_its_read_back_one_of_now(tmp_path, asks):
    needs, moments = asks
    r = prodcmd.ProductionRoute("GER", lambda order: None, lambda: None, tmp_path / "autosave.hoi4",
                                None, lambda: {"GER": 5})
    with pytest.raises(NotNow):
        r._read(None)
    assert needs == ["recent production"] and moments == [("production", None)]
    with pytest.raises(NotNow):
        r._read(None, force=True)
    assert isinstance(needs[-1], G.Need) and needs[-1].fresh == float("-inf") and len(moments) == 1


def test_1572_the_agencys_read_back_is_a_save_of_now(tmp_path):
    r = spycmd.SpyRoute.__new__(spycmd.SpyRoute)
    r._last, r._clock = None, time.monotonic
    wishes: list = []

    def save(_channel):
        wishes.append(r.__dict__["_wishes"][threading.get_ident()])
        raise NotNow("no save in this test", later=True)

    r._save = save
    for fresh in (False, True):
        with pytest.raises(NotNow):
            r._world(None, fresh=fresh)
    assert wishes == [(False, None), (True, None)]


def _lines(monkeypatch, *, shared_save: bool, refusals: int):
    """A line route whose save is another read's (``shared_save``) and whose order the first
    ``refusals`` saves do not allow: ``(route, the wish of each read, the posts)``."""
    r = linecmd.LineRoute("GER", lambda: "the channel", Path("autosave.hoi4"), lambda: {"GER": 5},
                          unproven=True)
    wishes: list = []
    posts: list = []
    left = [refusals]

    def save(_channel):
        fresh, _after = wish = r.__dict__["_wishes"][threading.get_ident()]
        wishes.append(wish)
        r._saved = G.Saved(G.Shared(1.0) if shared_save and not fresh else True, Path("autosave.hoi4"))
        return "the save's text"

    def plan(name, args, industry, tag, index):
        if left[0] > 0:
            left[0] -= 1
            raise linecmd.Refused("line 7 is not in the save")
        return {"line_id": 7}, "line 7 set to 5 factories", {}

    r._ready = lambda: "the channel"
    r._save = save
    r._post = lambda channel, name, **values: posts.append(name) or SimpleNamespace(posted=True,
                                                                                   refused=None)
    monkeypatch.setattr(linecmd.save, "read",
                        lambda text, tag: SimpleNamespace(production=object(), date="1941.6.1.12"))
    monkeypatch.setattr(linecmd, "plan", plan)
    return r, wishes, posts


ORDER = {"name": "set_line_factories", "arguments": {"line": 7, "factories": 5}}


def test_1572_a_line_order_a_shared_save_does_not_allow_is_placed_once_more_by_a_save_of_now(
        monkeypatch):
    r, wishes, posts = _lines(monkeypatch, shared_save=True, refusals=1)
    got = r(ORDER)
    assert got.ok and wishes == [(False, None), (True, None)] and posts == [linecmd.FACTORIES]


def test_1572_a_line_order_its_own_save_does_not_allow_is_refused_without_a_second_save(monkeypatch):
    r, wishes, posts = _lines(monkeypatch, shared_save=False, refusals=1)
    got = r(ORDER)
    assert not got.ok and "line 7 is not in the save" in got.text
    assert wishes == [(False, None)] and posts == []


def test_1572_a_line_order_neither_save_allows_is_refused_after_the_second(monkeypatch):
    r, wishes, posts = _lines(monkeypatch, shared_save=True, refusals=2)
    got = r(ORDER)
    assert not got.ok and "line 7 is not in the save" in got.text
    assert wishes == [(False, None), (True, None)] and posts == []


def test_1572_a_line_order_the_first_save_allows_reads_one_save(monkeypatch):
    r, wishes, posts = _lines(monkeypatch, shared_save=True, refusals=0)
    assert r(ORDER).ok and wishes == [(False, None)] and posts == [linecmd.FACTORIES]


def test_1572_a_requests_terms_are_read_in_a_save_asked_for_after_it_was_heard_of(tmp_path,
                                                                                 monkeypatch):
    game = T.Game()
    r = T.route(tmp_path, game)
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    wishes: list = []

    def save(_channel):
        game.saves += 1
        wishes.append(r.__dict__["_wishes"][threading.get_ident()])
        return T.ENTRY

    monkeypatch.setattr(r, "_save", save)
    r.keep_filter()
    r.watch("1942-02-19")
    before = G.now()
    game.sends("ask_for_state_control", 9)
    r.watch("1942-02-21")
    r._reading.join(10)
    after = G.now()
    (fresh, heard), = wishes
    assert fresh is False and isinstance(heard, G.Need) and before.tick < heard.tick < after.tick
    assert "terms: state 207" in r.watch("1942-02-21")[0].text and game.saves == 1


# --- (b) the steady save -------------------------------------------------------------------------

def looks(game, seats: dict, seconds: float, alive=None, post=None) -> list[tuple[str, float]]:
    """``seconds`` of a session: every responder of ``seats`` (tag -> its process) that is
    ``alive`` looks once a second whether the steady save is due, a quarter of a second after
    the one before it. Who asked for each save, and when."""
    order, who, end, n = list(seats), [], game.t + seconds, 0
    while game.t < end:
        tag = order[n % len(order)]
        n += 1
        if alive is None or tag in alive:
            before = len(game.asked)
            with acting(seats[tag]):
                G.steady_once(post or game.post, WHY.format(tag), clock=game.mono, sleep=game.sleep)
            if len(game.asked) > before:
                who.append((tag, game.asked[-1]))
        game.sleep(1.0 / len(order))
    return who


def after_the_writing(game, who) -> list[float]:
    """Seconds from each save's writing to the next one's being asked for."""
    asked = [at for _tag, at in who]
    return [asked[n + 1] - (asked[n] + game.write_s) for n in range(len(asked) - 1)]


def test_1572_one_save_41_s_after_the_last_ones_writing_whichever_responder_finds_it_due(made):
    lines: list[str] = []
    G._CONFIG["log"] = lines.append             # (the fixture puts the session's own back)
    seats = {tag: G._Process() for tag in SEATS}
    who = looks(made, seats, 300.0)
    assert [at for _tag, at in who] == made.asked and len(who) == 7
    assert made.asked[0] - 50_000.0 < 1.0       # the first one at once: the folder had none
    gaps = after_the_writing(made, who)
    assert G.EVERY_S == 41.0 and all(G.EVERY_S <= gap < G.EVERY_S + 2.0 for gap in gaps), gaps
    # each one is in the log with who asked for it, and the looks that found none due say nothing
    assert len(lines) == 7 and all(re.fullmatch(STEADY_LINE, line) for line in lines), lines
    assert [line.split("asked for by ")[1][:3] for line in lines] == [tag for tag, _at in who]
    assert not (made.folder / G.LOCK_NAME).exists()


def test_1572_when_the_responder_that_asked_last_stops_another_asks_within_one_interval(made):
    seats = {tag: G._Process() for tag in SEATS}
    who = looks(made, seats, 100.0)
    assert len(who) == 3
    alive = set(SEATS)
    for left in (3, 2, 1):                      # three times over: down to one responder
        stopped, last = who[-1]
        alive.discard(stopped)                  # the one that asked last is gone
        more = looks(made, seats, 60.0, alive)
        assert len(alive) == left and more, f"no save was asked for with {sorted(alive)} left"
        tag, at = more[0]
        assert tag in alive
        # on time: the gap after the last save's writing, as if nobody had stopped
        assert G.EVERY_S <= at - (last + made.write_s) < G.EVERY_S + 2.0
        who += more
    assert all(G.EVERY_S <= gap < G.EVERY_S + 2.0 for gap in after_the_writing(made, who))
    assert [at for _tag, at in who] == made.asked


def test_1572_a_responder_that_died_with_the_saves_lock_in_its_hand_does_not_stop_the_steady_save(
        made, monkeypatch):
    seats = {tag: G._Process() for tag in SEATS[:2]}
    who = looks(made, seats, 30.0)
    assert len(who) == 1
    # it died as it was about to ask: its lock is in the folder, and its process is no more
    (made.folder / G.LOCK_NAME).write_text("999999", encoding="utf-8")
    monkeypatch.setattr(G, "_pid_alive", lambda pid: pid != 999999)
    (dead, last), = who
    more = looks(made, seats, 50.0, set(seats) - {dead})
    assert len(more) == 1 and more[0][0] != dead
    assert G.EVERY_S <= more[0][1] - (last + made.write_s) < G.EVERY_S + 2.0
    assert not (made.folder / G.LOCK_NAME).exists()


def test_1572_a_save_that_was_asked_for_and_never_written_costs_one_interval(made):
    seats = {tag: G._Process() for tag in SEATS[:2]}
    who = looks(made, seats, 30.0)
    (first, _at), = who
    written = made.written()
    lost: list[float] = []

    def into_nothing():                         # the game was at a menu: it took the post and wrote nothing
        lost.append(made.t)
        return True

    # the responder that asks next does, and stops before anything is written
    dies = next(tag for tag in seats if tag != first)
    while not lost:
        with acting(seats[dies]):
            G.steady_once(into_nothing, WHY.format(dies), clock=made.mono, sleep=made.sleep)
        made.sleep(1.0)
    assert G.EVERY_S <= lost[0] - written < G.EVERY_S + 2.0
    more = looks(made, seats, 60.0, {first})
    assert [tag for tag, _at in more] == [first]
    # 30 s for the save to begin, and the gap counted from when it was asked for: one interval
    assert G.FLIGHT_S == 30.0 and G.EVERY_S <= more[0][1] - lost[0] < G.EVERY_S + 2.0


def test_1572_an_orders_save_starts_the_gap_again(made):
    seats = {tag: G._Process() for tag in SEATS}
    looks(made, seats, 20.0)
    assert len(made.asked) == 1
    with acting(seats["SOV"]):
        ask(made, why="SOV's read before a wing order")     # at once, 20 s after the steady one
    order = made.asked[-1]
    assert len(made.asked) == 2 and order - made.asked[0] < 25.0
    who = looks(made, seats, 60.0)
    assert len(who) == 1 and G.EVERY_S <= who[0][1] - (order + made.write_s) < G.EVERY_S + 2.0


def test_1572_no_steady_save_while_a_hold_has_the_game_paused(made, monkeypatch):
    seats = {tag: G._Process() for tag in SEATS}
    looks(made, seats, 50.0)
    assert len(made.asked) == 2
    held = [True]
    monkeypatch.setattr(game_clock, "holding_here", lambda: bool(held))
    with acting(seats["GER"]):
        waiting = G.steady_once(made.post, WHY.format("GER"), clock=made.mono, sleep=made.sleep)
    assert waiting.waiting and waiting.ack is None
    assert waiting.why == "no save was asked for yet: a hold has the game paused for a decision"
    assert looks(made, seats, 120.0) == [] and len(made.asked) == 2
    held.clear()                                # the decision is made: the game runs again
    start = made.t
    who = looks(made, seats, 10.0)
    assert len(who) == 1 and who[0][1] - start < 2.0


def test_1572_the_steady_save_can_be_turned_off(made, monkeypatch):
    assert G.steady_on()
    for env, value in ((G.BEAT_ENV, "0"), (G.BEAT_ENV, "off"), (G.EVERY_ENV, "0")):
        monkeypatch.setenv(env, value)
        assert not G.steady_on()
        assert G.steady_once(made.post, WHY.format("GER"), clock=made.mono, sleep=made.sleep) is None
        monkeypatch.delenv(env)
    assert made.asked == [] and G.steady_on()
    monkeypatch.setitem(G._CONFIG, "autosave", None)            # no Documents folder: nowhere to save
    assert not G.steady_on()


def test_1572_with_a_person_playing_no_steady_save_is_ever_asked_for(made, monkeypatch):
    monkeypatch.setitem(G._CONFIG, "person", True)
    assert not G.steady_on()
    assert G.steady_once(made.post, WHY.format("GER"), clock=made.mono, sleep=made.sleep) is None
    assert G.start_steady(made.post, WHY.format("GER")) is None
    assert not any(thread.name == "save-steady" for thread in threading.enumerate())
    responder = SimpleNamespace()
    link = SimpleNamespace(channel=lambda: pytest.fail("the steady save asked for the channel"))
    cli._steady_save(responder, link, "SOV", "GER")
    assert not hasattr(responder, "steady_save") and made.asked == []
    cli._steady_save(responder, None, "SOV", None)              # and never without the command DLL
    assert not hasattr(responder, "steady_save")


def test_1572_with_a_person_playing_a_read_asks_for_a_save_of_its_own_as_before(made):
    made.auto.write_text("HOI4txt\nthe person's own autosave\n", encoding="utf-8")
    for n in range(4):
        saved = G.guarded(made.post, autosave=made.auto, person=True, clock=made.mono,
                          sleep=made.sleep, wait_s=60.0, need=G.recent("production"), spaced=True,
                          why="GER's read of the production lines")
        assert saved.ack is True and saved.path == made.folder / G.KEEP_NAME
        assert len(made.asked) == n + 1         # one each, whatever is in the folder: today's count
    assert not (made.folder / G.ASKED_NAME).exists()
    assert "the person's own autosave" in made.auto.read_text(encoding="utf-8")


class Link:
    """The command link of a responder whose game takes a save request and writes the file."""

    def __init__(self, autosave: Path):
        self.autosave, self.posts, self.ready = autosave, [], True

    def channel(self):
        return self if self.ready else None

    def post_wait(self, recipe, seconds):
        self.posts.append((recipe.name, seconds))
        self.autosave.write_text(f"HOI4txt\nsave {len(self.posts)}\n", encoding="utf-8")
        return SimpleNamespace(posted=True, refused=None)


def _wait(ready, seconds: float = 30.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if ready():
            return True
        time.sleep(0.02)
    return bool(ready())


def test_1572_the_responders_thread_asks_through_the_command_dll_and_ends_with_the_responder(
        tmp_path, monkeypatch):
    folder = tmp_path / "save games"
    folder.mkdir()
    lines: list[str] = []
    for key, value in (("autosave", folder / "autosave.hoi4"), ("person", False), ("holds", None),
                       ("hour", None), ("log", lines.append)):
        monkeypatch.setitem(G._CONFIG, key, value)
    for env in (G.EVERY_ENV, G.BEAT_ENV):
        monkeypatch.delenv(env, raising=False)
    monkeypatch.setattr(G, "_ME", G._Process())
    monkeypatch.setattr(G, "STEADY_LOOK_S", 0.05)
    link, responder = Link(folder / "autosave.hoi4"), SimpleNamespace()
    cli._steady_save(responder, link, "GER", None)
    try:
        assert isinstance(responder.steady_save, threading.Event)
        assert _wait(lambda: len(link.posts) == 1 and len(lines) == 2)
        assert link.posts == [("CAutosave", 10.0)]
        # (not a post that changes the game: it makes no read ask for a save again)
        assert not cmdchannel.changes(cmdchannel.recipe_for("CAutosave", flag=1))
        # (#1588: the thread says first that the steady save is on, tests/test_1588_*.py)
        assert lines[0].startswith("steady save: on for this responder")
        assert lines[1:] == ["save asked for: the steady save for every country's sections (asked for "
                             "by GER) (it could wait, and did for 0 s; the first in this folder)"]
        time.sleep(0.5)                         # ten looks on: the gap is 41 s, and none is asked for
        assert len(link.posts) == 1
        assert any(thread.name == "save-steady" for thread in threading.enumerate())
    finally:
        responder.steady_save.set()             # what cli._run_responder does when the responder ends
    assert _wait(lambda: not any(t.name == "save-steady" for t in threading.enumerate()))
    assert len(link.posts) == 1


def test_1572_a_channel_that_is_not_ready_costs_the_steady_save_nothing_but_a_pause(tmp_path,
                                                                                   monkeypatch):
    folder = tmp_path / "save games"
    folder.mkdir()
    for key, value in (("autosave", folder / "autosave.hoi4"), ("person", False), ("holds", None),
                       ("hour", None), ("log", None)):
        monkeypatch.setitem(G._CONFIG, key, value)
    monkeypatch.delenv(G.EVERY_ENV, raising=False)
    monkeypatch.delenv(G.BEAT_ENV, raising=False)
    monkeypatch.setattr(G, "_ME", G._Process())
    monkeypatch.setattr(G, "STEADY_LOOK_S", 0.05)
    monkeypatch.setattr(G, "STEADY_BACK_OFF_S", 0.05)
    link, responder = Link(folder / "autosave.hoi4"), SimpleNamespace()
    link.ready = False                          # the DLL is not in the game yet
    cli._steady_save(responder, link, "GER", None)
    try:
        time.sleep(0.3)
        assert link.posts == [] and not (folder / G.ASKED_NAME).exists()
        assert not (folder / G.LOCK_NAME).exists()
        link.ready = True
        assert _wait(lambda: len(link.posts) == 1)
    finally:
        responder.steady_save.set()
    assert _wait(lambda: not any(t.name == "save-steady" for t in threading.enumerate()))


# --- (c) the budget ------------------------------------------------------------------------------

def test_1572_the_budget_says_from_when_one_more_save_fits(made):
    assert G.WINDOWS == ((300.0, 7), (1800.0, 42)) and G.SLOW_S == 90.0
    now = made.t
    assert G._room(None) == (float("-inf"), "") and G._room({"lately": []}) == (float("-inf"), "")
    assert G._room({"lately": [now - 10.0 * n for n in range(6)]}) == (float("-inf"), "")
    when, why = G._room({"lately": [now - 10.0 * n for n in range(7)]})
    assert when == pytest.approx(now - 60.0 + 300.0) and why == "7 were asked for in the last 300 s"
    # the seventh newest has left the five minutes: room again
    when, _why = G._room({"lately": [now - 50.0 * n for n in range(7)]})
    assert when == pytest.approx(now) and when <= made.wall()
    # 42 in half an hour, 41 s apart: the longer window is the one that is full
    when, why = G._room({"lately": [now - 41.0 * n for n in range(42)]})
    assert when == pytest.approx(now - 41.0 * 41 + 1800.0) and why == "42 were asked for in the last 1800 s"
    # a time from the future (a wall clock set back) says nothing
    assert G._room({"lately": [now + 600.0] * 7}) == (float("-inf"), "")


def test_1572_the_record_keeps_when_the_last_42_saves_were_asked_for(made):
    for _ in range(45):
        ask(made)
    record = json.loads((made.folder / G.ASKED_NAME).read_text(encoding="utf-8"))
    assert len(record["lately"]) == 42 and record["lately"] == sorted(record["lately"])
    assert record["lately"] == pytest.approx(made.asked[-42:], abs=0.02)
    assert record["wall"] == record["lately"][-1]


def _burst(game, count: int = 8, every: float = 8.0) -> None:
    """``count`` saves that could not wait, ``every`` seconds apart: the reads before orders."""
    for n in range(count):
        start = game.t
        theirs(game, why=f"SOV's read before wing order {n + 1}")
        game.sleep(every - (game.t - start))


def test_1572_with_the_budget_used_up_the_steady_save_comes_90_s_after_the_last(made):
    seats = {tag: G._Process() for tag in SEATS}
    _burst(made)
    assert len(made.asked) == 8
    last = made.asked[-1] + made.write_s
    with acting(seats["GER"]):
        waiting = G.steady_once(made.post, WHY.format("GER"), clock=made.mono, sleep=made.sleep)
    assert waiting.waiting and waiting.why == (
        "no save was asked for yet: 7 were asked for in the last 300 s, so one that can wait comes "
        "90 s after the last")
    who = looks(made, seats, 600.0)
    gaps = [who[0][1] - last] + after_the_writing(made, who)
    # two at the slow pace (#1588: 90 s), while seven of the last five minutes' saves were the
    # orders'
    assert all(G.SLOW_S <= gap < G.SLOW_S + 2.0 for gap in gaps[:2]), gaps
    # the third as soon as a place is free again, which is before the slow pace is over
    assert G.EVERY_S + 2.0 < gaps[2] < G.SLOW_S, gaps
    # and from then on the gap is the gap
    assert len(gaps) >= 6 and all(G.EVERY_S <= gap < G.EVERY_S + 2.0 for gap in gaps[3:]), gaps


def test_1572_a_place_that_comes_free_before_the_slow_pace_is_taken_then(made):
    seats = {tag: G._Process() for tag in SEATS[:2]}
    _burst(made, count=7, every=36.0)           # seven in 3.6 minutes: the five minutes are full
    first, last = made.asked[0], made.asked[-1] + made.write_s
    who = looks(made, seats, 200.0)
    # not 41 s after the last (the budget), not 90 s either: when the first of the seven is
    # five minutes old, which is sooner
    assert first + 300.0 <= who[0][1] < first + 302.0
    assert G.EVERY_S + 2.0 < who[0][1] - last < G.SLOW_S


def test_1572_a_save_that_cannot_wait_is_never_held_by_the_budget(made):
    _burst(made, count=9, every=5.0)
    start = made.t
    saved = ask(made, why="GER's read before a wing order")
    assert saved.path == made.auto and not shared(saved) and made.asked[-1] - start < 1.0
    # and a read that can wait keeps the slow pace like the steady save
    waiting = ask(made, spaced=True, wait=False, why="GER's standing orders' check")
    assert waiting.waiting and "7 were asked for in the last 300 s" in waiting.why
