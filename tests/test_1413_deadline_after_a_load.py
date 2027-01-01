"""A request that waited before a load keeps the day it was sent (#1413). Seen live on 2027-01-01:
ITA's request of 1942-07-23 was told as waiting "before 1942-08-27" after a load on 08-02."""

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

    def line():
        with log.open("a", encoding="utf-8") as f:
            f.write(LINE)
    r.keep_filter()
    r.game, r.asked = g, asked
    return r, line, saves


def sent(date="1942.8.2.1", on="1942.7.23.12"):
    return SAVE.format(date=date, sent=on)


def test_1413_after_a_load_the_days_count_from_the_day_it_was_sent(game):
    r, line, saves = game
    saves.append(sent())
    line()
    (told,) = r.watch("1942-08-02")
    assert told.wake and "id 65386" in told.text and "before 1942-08-17" in told.text
    assert "Last call" in r.watch("1942-08-10")[0].text                 # day 18, not day 18 of the load
    assert r.watch("1942-08-16") == [] and HANDLE not in r.let_go
    assert "waited 25 days" in r.watch("1942-08-17")[0].text and HANDLE in r.let_go


def test_1413_loaded_near_the_end_it_still_gets_a_few_days(game):
    r, line, saves = game
    saves.append(sent("1942.8.16.1"))
    line()
    (told,) = r.watch("1942-08-16")                                     # day 24
    assert "before 1942-08-19" in told.text
    assert "within 3 days" in r.watch("1942-08-16")[0].text             # the last call says the same
    assert "the game's AI answers it now" in r.watch("1942-08-19")[0].text


def test_1413_loaded_too_late_it_goes_to_the_ai_and_is_not_asked(game):
    r, line, saves = game
    saves.append(sent("1942.8.20.1"))
    line()
    assert r.watch("1942-08-20") == []                                  # day 28 of the game's 30
    (left,) = r.watch("1942-08-20")
    assert "the game's AI answers it now" in left.text and not left.wake and HANDLE in r.let_go


def test_1413_without_a_save_no_day_is_told_and_it_is_tried_again(game):
    r, line, saves = game
    line()
    (told,) = r.watch("1942-08-02")
    assert "soon" in told.text and "before" not in told.text and len(r.asked) == 1
    saves.append(sent("1942.8.3.1"))
    assert r.watch("1942-08-03") == [] and len(r.asked) == 1            # not at every look
    r.game.now += requestcmd.SAVE_RETRY_S
    assert r.watch("1942-08-03") == [] and len(r.asked) == 2
    assert "Last call" in r.watch("1942-08-10")[0].text


def test_1413_a_save_loaded_while_the_harness_runs(game):
    r, line, saves = game
    for day in ("1942-09-01", "1942-09-04", "1942-08-02"):              # back to an earlier save
        r.watch(day)
    saves.append(sent())
    line()
    assert "before 1942-08-17" in r.watch("1942-08-02")[0].text


def test_1413_one_sent_while_the_harness_watches_costs_no_save(game):
    r, line, _saves = game
    for day in ("1942-07-18", "1942-07-21", "1942-07-23"):
        r.watch(day)
    line()
    assert "before 1942-08-17" in r.watch("1942-07-23")[0].text and r.asked == []
