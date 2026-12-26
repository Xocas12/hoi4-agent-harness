"""#744: "20 cas lost within the hour" woke a planning turn every game day or two of a long air
war in rehearsal 10. A small hourly loss is now summed, and only the sum wakes."""

from __future__ import annotations

from types import SimpleNamespace

from hoi4_harness import air_navy, air_page
from hoi4_harness.responder import Responder


def line(planes: int, was: int, kind: str = "cas", tag: str = "GER") -> str:
    return f"[12:00:00][1941.7.1.12]: LLMB|v5|an|air|lost|tag={tag}|type={kind}|planes={planes}|was={was}"


def test_744_a_small_hour_is_a_note_and_a_big_hour_wakes():
    (small,) = air_page.alerts_from_line(line(380, 400), "GER", "1941-07-01")
    assert small.severity == 1 and "20 cas lost within the hour" in small.text
    (big,) = air_page.alerts_from_line(line(250, 400), "GER", "1941-07-01")
    assert big.severity == 2
    (many,) = air_page.alerts_from_line(line(3900, 4000), "GER", "1941-07-01")
    assert many.severity == 2                       # 100 planes, though under a quarter


def test_744_small_hours_are_summed_and_wake_at_most_once_a_week():
    tally = air_page.LossTally()
    woke = []
    planes = 400
    for day in range(1, 18):                        # 20 cas a day (from day 18 an hour is a quarter)
        got = air_page.alerts_from_line(line(planes - 20, planes), "GER", f"1941-07-{day:02d}",
                                        tally=tally)
        planes -= 20
        woke += [(day, a) for a in got]
    # 15% of 400 is 60: day 3 crosses it; then the losses carry to a week later
    assert [d for d, _a in woke] == [3, 10, 17]
    first = woke[0][1]
    assert first.severity == 2 and "60 planes lost since 1941-07-01 (60 cas)" in first.text
    assert "140 planes lost since 1941-07-03" in woke[1][1].text


def test_744_a_stretch_older_than_the_window_starts_over():
    tally = air_page.LossTally()
    assert air_page.alerts_from_line(line(3980, 4000), "GER", "1941-07-01", tally=tally) == []
    assert air_page.alerts_from_line(line(3960, 3980), "GER", "1941-07-20", tally=tally) == []
    assert tally.lost == {"cas": 20} and tally.start_date == "1941-07-20"


def test_744_a_big_hour_wakes_at_once_even_with_a_tally():
    tally = air_page.LossTally()
    (big,) = air_page.alerts_from_line(line(250, 400), "GER", "1941-07-01", tally=tally)
    assert big.severity == 2 and tally.lost == {}


def test_744_the_responder_sums_hourly_losses_across_batches():
    fake = SimpleNamespace(tag="GER", llm_tags=[], person=None, _date=lambda: "1941-07-01",
                           _log=lambda m: None, factions=SimpleNamespace(of=lambda t: []),
                           _push=lambda *a, **k: None)
    fake.interest = lambda: {"GER"}
    first = Responder.line_alerts(fake, [line(3980, 4000)])
    assert not [a for a in first if a.kind == "planes_lost"]
    later = []
    for n in range(1, 12):
        later += Responder.line_alerts(fake, [line(3980 - 20 * n, 4000 - 20 * n)])
    wakes = [a for a in later if a.kind == "planes_lost" and a.severity >= 2]
    assert len(wakes) == 1                         # 600 of 4000 is 15%, past 150 planes first


def test_744_the_chat_news_still_names_each_hour():
    assert "20 cas lost within the hour" in air_navy.hourly_news(line(380, 400), "GER")
