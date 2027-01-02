"""#1624: the looks a turn makes before it asks the model.

They matter most: in the live run U1599A 53 of the 75 turns that looked were told they could not
see something, 47 of them because their looks were cut at the ten seconds they have.

* They are looks somebody waits for, like the model's own: answered first on the channel, as one
  look from their beginning, and with the heavy jobs of the process standing still meanwhile.
* A country the game says it no longer has is what the game shows now, not a look that failed:
  the turn was told it could not look, and the save's facts stood under the live answer's time.
* A turn is told of the orders its looks went ahead of, so it does not read them as what those
  orders did.
* A slow turn's log line says where the seconds went, in words a run's grade does not count.
"""

from __future__ import annotations

import re
import threading
import time

import pytest

from hoi4_harness import chanturn, heavy, prelook, world_sight
from test_1624_orders_and_looks import STATES, Channel, _until, build, front, sight_on

#: The lines a run's grade counts as looks that missed or were cut.
GRADED = re.compile(r"look.*(missed|unread|cap)|(missed|unread).*look", re.I)
LIVE = "game hour 1944.03.02.5 (live query, 0.4 s ago)"
GONE = {"view": "now", "id": "GER", "country": "GER", "exists": False,
        "note": "GER does not exist in the game now", "as_of": LIVE, "source": "live query",
        "last_word": "save of 1944.02.01 still had it (that save is older than this answer)"}


class Sight:
    """A sight that notes how each look was made: the lane, its beginning, the heavy jobs."""

    peek = None

    def __init__(self, answers=None, orders=None, parts=None):
        self.answers, self.parts, self.seen = answers or {}, parts or {}, []
        if orders is not None:
            self.orders = orders

    def look(self, ident, fallback=None, peek=False):
        kind, since = chanturn.lane()
        self.seen.append((ident, peek, kind, since, threading.get_ident() in heavy.TURNS._looks))
        for part, seconds in self.parts.items():
            world_sight._count(part, seconds)
        return dict(self.answers.get(ident) or {"country": {"tag": ident}, "as_of": LIVE})


def saved(view, ident):
    """The newest save: what it shows anyone about a country."""
    if view == "public":
        return {"view": "public", "tag": ident, "save_date": "1944.02.01",
                "facts": ["at war with SOV", "leader Erwin Test"]}
    return {"error": f"no {view} screen"}


@pytest.fixture(autouse=True)
def turns_on(monkeypatch):
    monkeypatch.delenv(heavy.ENV, raising=False)


def test_1624_a_turns_looks_are_answered_first_like_the_models_own():
    sight = Sight(orders=lambda ago, first=False: [])
    looks = prelook.TurnLooks(sight, "GER")
    looks._before_capped([], ["FRA", "ENG"])
    assert [(ident, peek, kind, urgent) for ident, peek, kind, _since, urgent in sight.seen] == [
        ("FRA", True, "look", True), ("ENG", True, "look", True)]
    began = {since for _i, _p, _k, since, _u in sight.seen}
    assert len(began) == 1 and None not in began, "the looks of one turn are one look on the channel"
    assert threading.get_ident() not in heavy.TURNS._looks and chanturn.lane() == ("order", None)


def test_1624_a_sight_without_a_channel_of_its_own_is_asked_as_before():
    sight = Sight()
    prelook.TurnLooks(sight, "GER")._before_capped([], ["FRA"])
    assert [(ident, peek, kind, urgent) for ident, peek, kind, _since, urgent in sight.seen] == [
        ("FRA", False, "look", True)]


def test_1624_a_country_the_game_no_longer_has_is_what_the_game_shows_and_not_a_miss():
    looks = prelook.TurnLooks(Sight({"GER": GONE}), "SOV", fallback=saved)
    looks._before_capped([], ["GER"])
    assert looks.misses == [], "the turn was told it could not look at a country the game answered for"
    text = looks.prompt()
    assert ("- GER does not exist in the game now (save of 1944.02.01 still had it (that save is "
            f"older than this answer)) [{LIVE}]") in text
    assert "NOT LIVE" not in text and "could not" not in text
    assert "leader Erwin Test" not in text, "the save's facts stood under the live answer's time"
    assert "missed" not in looks.log_line() and "GER (live, " in looks.log_line()


def test_1624_a_country_look_that_failed_is_still_a_miss_with_the_saves_own_date():
    failed = {"view": "now", "id": "GER", "live": False, "why": "the live channel is not ready: game paused",
              "as_of": "the save of 1944.02.01 (not live)", "source": "the newest save"}
    looks = prelook.TurnLooks(Sight({"GER": failed}), "SOV", fallback=saved)
    looks._before_capped([], ["GER"])
    assert looks.misses == ["GER: the live channel is not ready: game paused"]
    text = looks.prompt()
    assert "- NOT LIVE, from the save of 1944.02.01 (not live): GER, as the newest save shows" in text
    assert "leader Erwin Test" in text and "live query" not in text


def test_1624_a_turn_is_told_of_the_orders_its_looks_went_ahead_of():
    names = [f"queue_construction {n}" for n in range(6)]
    few = {"count": 2, "orders": names[:2], "note": "two"}
    many = {"count": 8, "orders": names, "note": "eight"}
    answers = {"FRA": {"country": {"tag": "FRA"}, "as_of": LIVE, "orders_on_their_way": few},
               "ENG": {"country": {"tag": "ENG"}, "as_of": LIVE, "orders_on_their_way": many}}
    looks = prelook.TurnLooks(Sight(answers), "GER")
    looks._before_capped([], ["FRA", "ENG", "ITA"])
    assert looks.on_their_way == many, "the look that found the most"
    text = looks.prompt()
    assert ("- When this was looked at the game had not yet run 8 order(s) of yours given before it "
            f"({', '.join(names)} and 2 more): they wait for the live channel, and nothing above "
            "shows what they do.") in text
    line = looks.log_line()
    assert "; 8 earlier order(s) not yet run by the game" in line
    assert not GRADED.search(line), "the grade would count this line as a look that was cut"


def test_1624_a_turn_whose_looks_passed_no_order_says_nothing_of_orders():
    looks = prelook.TurnLooks(Sight(), "GER")
    looks._before_capped([], ["FRA"])
    assert looks.on_their_way == {}
    assert "order" not in looks.prompt() and "order" not in looks.log_line()


def test_1624_the_note_reaches_a_turn_from_the_real_queue_and_sight():
    """An order that waits behind another in the live queue when the turn looks: the look does
    not wait for it (only front and urgent orders are waited for), and the turn is told."""
    channel = Channel()
    queue = prelook_queue(channel)
    try:
        channel.gate.clear()                       # the first order stays in its game hour
        queue.put_order(build(1))
        queue.put_order(build(2))
        queue.start()
        assert _until(lambda: channel.what() == ["queue_construction 1"])
        looks = prelook.TurnLooks(sight_on(channel, queue), "GER")
        done = threading.Event()
        thread = threading.Thread(target=lambda: (looks._before_capped([206], []), done.set()),
                                  daemon=True)
        thread.start()
        assert _until(lambda: "look" in channel.lock.waiting())
        channel.gate.set()
        assert done.wait(10)
    finally:
        channel.gate.set()
        queue.stop(wait=5.0)
    assert looks.misses == []
    assert looks.on_their_way["count"] >= 1 and "queue_construction" in looks.on_their_way["orders"]
    assert "the game had not yet run" in looks.prompt()
    assert "queue_construction" in looks.prompt()


def prelook_queue(channel):
    from hoi4_harness import live_queue

    return live_queue.LiveQueue("GER", lambda: channel, idle_s=0.005, retry_s=0.01)


def test_1624_a_front_order_given_before_a_turns_looks_is_run_before_them():
    channel = Channel()
    queue = prelook_queue(channel)
    looks = prelook.TurnLooks(sight_on(channel, queue), "GER")
    try:
        queue.put_order(front(1))                  # given; its drainer is not at the channel yet
        turn = threading.Thread(target=lambda: looks._before_capped([206], []), daemon=True)
        turn.start()
        time.sleep(0.1)
        assert channel.what() == [], "the turn looked before its front order was run"
        queue.start()
        turn.join(10)
    finally:
        queue.stop(wait=5.0)
    assert channel.what() == ["set_front_order 1", STATES]
    assert looks.on_their_way == {} and looks.misses == []


def test_1624_a_slow_turn_says_where_the_seconds_went_in_words_the_grade_does_not_count(monkeypatch):
    sight = Sight(parts={"line": 1.5, "post": 0.75, "game": 0.5, "clock": 0.25})
    looks = prelook.TurnLooks(sight, "GER")
    looks._before_capped([], ["FRA", "ENG"])
    assert looks.where == {"line": 3.0, "post": 1.5, "game": 1.0, "clock": 0.5}
    assert "where the seconds went" not in looks.log_line(), "a quick turn says nothing of it"
    monkeypatch.setattr(prelook, "SLOW_LOOKS_S", 0.0)
    line = looks.log_line()
    assert ("; where the seconds went: 3.00 s in line for the channel, 0.50 s to write the questions "
            "and read the answers, 1.00 s for the game to answer, 0.50 s for the clock, 0.00 s for "
            "the save's screens, 0.00 s for earlier front orders to be run") in line
    assert not GRADED.search(line), "the grade would count this line as a look that was cut"


def test_1624_the_seconds_of_looks_that_were_not_back_are_counted_too(monkeypatch):
    held, stuck = threading.Event(), threading.Event()

    class Slow(Sight):
        def look(self, ident, fallback=None, peek=False):
            world_sight._count("line", 2.0)
            stuck.set()
            held.wait(10)
            return super().look(ident, fallback, peek)

    sight = Slow()
    sight.wait = lambda event, seconds: (stuck.wait(5), event.is_set())[1]
    looks = prelook.TurnLooks(sight, "GER")
    try:
        looks._before_capped([], ["FRA"])
    finally:
        held.set()
    assert looks.misses == ["FRA: the turn's looks are capped at 10 s and this one was not back"]
    assert looks.where == {"line": 2.0}
