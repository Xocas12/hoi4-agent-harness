"""#849: one ship lost within the hour woke a planning turn (livechecks session A: GER, 1 of
138 ships, 1940-07-08). Ship losses wake like #744's planes: a big hour, or a capital ship."""

from __future__ import annotations

from test_t9a_navy_air import ctx, make_save

from hoi4_harness import navy_page

ESCORTS = ("destroyer",) * 9


def _hour(ships, was):
    line = f"[12:00][1940.07.08.01] LLMB|v5|an|navy|lost|tag=SOV|ships={ships}|was={was}"
    (alert,) = navy_page.alerts_from_line(line, "SOV", "1940.7.8.1")
    return alert


def test_849_one_ship_of_a_large_navy_in_an_hour_is_news_not_a_wake():
    alert = _hour(137, 138)
    assert alert.kind == "ship_lost" and alert.severity == 1
    assert "1 ship(s) lost within the hour" in alert.text            # the chat still names it


def test_849_a_big_hour_wakes():
    assert _hour(135, 138).severity == 2                               # 3 ships
    assert _hour(3, 4).severity == 2                                   # a quarter of the navy


def test_849_a_capital_ship_lost_between_saves_wakes_whatever_the_count():
    before = ctx(make_save(sov_ships=("battleship",) + ESCORTS))
    after = ctx(make_save(sov_ships=ESCORTS))
    (lost,) = [a for a in navy_page.detect(before, after) if a.kind == "ship_lost"]
    assert lost.severity == 2 and "1 of them capital ships" in lost.text


def test_849_two_escorts_of_a_large_navy_between_saves_do_not_wake():
    before = ctx(make_save(sov_ships=("battleship",) + ESCORTS))
    after = ctx(make_save(sov_ships=("battleship",) + ESCORTS[:-2]))
    (lost,) = [a for a in navy_page.detect(before, after) if a.kind == "ship_lost"]
    assert lost.severity == 1 and "capital" not in lost.text
