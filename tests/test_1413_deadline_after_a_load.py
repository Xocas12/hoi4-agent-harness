"""A request that waited before a load keeps the day it was sent (#1413). Seen live on 2027-01-01:
ITA's request of 1942-07-23 was told as waiting "before 1942-08-27" after a load on 08-02."""

import threading

import pytest

import test_1294_requests as T
from hoi4_harness import deskcmd, requestcmd
from test_1391_request_lines import LINE, _channel
from test_1395_hold_ends import HANDLE, SAVE


@pytest.fixture
def game(tmp_path, monkeypatch):
    """``(route, say a line, saves)``: a fresh harness; ``saves`` holds the next saves the game
    writes when asked (None: it writes none)."""
    log = tmp_path / "llmb_cmd.log"
    log.write_text("", encoding="utf-8")
    channel, g, saves, asked = _channel(log), T.Game(), [], []
    g.requests = channel.requests
    r = T.route(tmp_path, g, person=None)
    monkeypatch.setattr(r, "indexes", lambda: {**T.INDEXES, "ITA": 16})
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})

    def save(_channel):
        text = saves.pop(0) if saves else None
        asked.append(text)
        if text is None:
            raise requestcmd.NotNow("the game did not write the save", later=True)
        return text
    monkeypatch.setattr(r, "_save", save)

    def line(text=LINE):
        with log.open("a", encoding="utf-8") as f:
            f.write(text)
    r.keep_filter()
    r.game, r.asked = g, asked
    return r, line, saves


def sent(date="1942.8.2.1", on="1942.7.23.12"):
    return SAVE.format(date=date, sent=on)


def look(r, day):
    """One look, and the save it may ask for read to its end."""
    news = r.watch(day)
    if r._reading is not None:
        r._reading.join(10)
    return news


def test_1413_after_a_load_the_days_count_from_the_day_it_was_sent(game):
    r, line, saves = game
    saves.append(sent())
    line()
    (told,) = look(r, "1942-08-02")
    assert told.wake and "id 65386" in told.text
    assert "the day it was sent is being checked" in told.text and "before 19" not in told.text
    (day,) = look(r, "1942-08-02")
    assert not day.wake and "sent on 1942-07-23: it waits for you until 1942-08-17" in day.text
    assert look(r, "1942-08-03") == []
    assert "Last call" in look(r, "1942-08-10")[0].text                 # day 18, not day 18 of the load
    assert look(r, "1942-08-16") == [] and HANDLE not in r.let_go
    assert "waited 25 days" in look(r, "1942-08-17")[0].text and HANDLE in r.let_go


def test_1413_loaded_near_the_end_it_still_gets_a_few_days(game):
    r, line, saves = game
    saves.append(sent("1942.8.16.1"))
    line()
    assert look(r, "1942-08-16")[0].wake                                # day 24
    (last,) = look(r, "1942-08-16")
    assert last.wake and "Last call" in last.text and "within 3 days" in last.text
    assert "the game's AI answers it now" in look(r, "1942-08-19")[0].text


def test_1413_loaded_too_late_it_goes_to_the_ai(game):
    r, line, saves = game
    saves.append(sent("1942.8.20.1"))
    line()
    look(r, "1942-08-20")                                               # day 28 of the game's 30
    (left,) = look(r, "1942-08-20")
    assert "the game's AI answers it now" in left.text and not left.wake and HANDLE in r.let_go


def test_1413_a_save_that_never_comes_holds_nothing_up(game, monkeypatch):
    """The LLM hears of the request at once, can answer it, and hears of the next one meanwhile."""
    r, line, _saves = game
    never, begun = threading.Event(), threading.Event()

    def stuck(_channel):
        begun.set()
        never.wait(30)
        raise requestcmd.NotNow("the game did not write the save", later=True)
    monkeypatch.setattr(r, "_save", stuck)
    line()
    try:
        (told,) = r.watch("1942-08-02")
        assert told.wake and "is being checked" in told.text and begun.wait(5)
        line(LINE.replace("65386", "65400"))
        (second,) = r.watch("1942-08-02")
        assert "id 65400" in second.text and r._reading.is_alive()
        got = r({"name": "answer_request",
                 "arguments": {"country": "ITA", "id": 65386, "answer": "refuse"}})
        assert got.ok and [a[2] for a in r.game.answers] == [65386]
    finally:
        never.set()
        r._reading.join(10)


def test_1413_without_a_save_it_is_tried_again(game):
    r, line, saves = game
    line()
    assert "being checked" in look(r, "1942-08-02")[0].text and len(r.asked) == 1
    saves.append(sent("1942.8.3.1"))
    assert look(r, "1942-08-03") == [] and len(r.asked) == 1            # not at every look
    r.game.now += requestcmd.SAVE_RETRY_S
    assert look(r, "1942-08-03") == [] and len(r.asked) == 2
    assert "until 1942-08-17" in look(r, "1942-08-03")[0].text


def test_1413_a_save_loaded_while_the_harness_runs(game):
    r, line, saves = game
    for day in ("1942-09-01", "1942-09-04", "1942-08-02"):              # back to an earlier save
        look(r, day)
    saves.append(sent())
    line()
    look(r, "1942-08-02")
    assert "until 1942-08-17" in look(r, "1942-08-02")[0].text


def test_1413_one_sent_while_the_harness_watches_costs_no_save(game):
    r, line, _saves = game
    for day in ("1942-07-18", "1942-07-21", "1942-07-23"):
        r.watch(day)
    line()
    assert "before 1942-08-17" in r.watch("1942-07-23")[0].text and r.asked == []
