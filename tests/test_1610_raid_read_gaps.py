"""#1610 (U1599A line 10): the daily read of the raids on a country skipped 2 or 3 game days per
seat in the opening weeks, and nothing in the log said why. A read that follows the last one by
more than a game day now says which days went unread, and where the time went: since the last
read began, what it and the save read after it took, the game's answer, and how late the thread
woke from its wait."""

from test_1502_w1b_sweep_thread import DAYS, _until, spr  # noqa: F401 - the fixture


def test_1610_a_day_jumped_over_is_named_with_where_the_time_went(spr):  # noqa: F811
    spr.r.start_leases()
    spr.game.day = DAYS[0][0]                              # 1945-07-07
    assert _until(lambda: any("read for 1945-07-07" in x for x in spr.logged))
    spr.game.day = DAYS[3][0]                              # 07-10: 07-08 and 07-09 not read
    assert _until(lambda: any("read for 1945-07-10" in x for x in spr.logged))
    assert _until(lambda: any("not read" in x and "game day" in x for x in spr.logged))
    line = [x for x in spr.logged if "game day(s) not read" in x][0]
    assert "2 game day(s) not read (1945-07-08 to 1945-07-09)" in line, line
    assert "the last read began" in line and "this one took" in line, line
    assert "the game's answer" in line and "woke" in line and "late" in line, line


def test_1610_day_after_day_says_nothing_more(spr):  # noqa: F811
    spr.r.start_leases()
    for day, _raids in DAYS[:3]:
        spr.game.day = day
        assert _until(lambda day=day: any(f"read for {day}" in x for x in spr.logged))
    assert not any("not read (" in x for x in spr.logged), spr.logged
