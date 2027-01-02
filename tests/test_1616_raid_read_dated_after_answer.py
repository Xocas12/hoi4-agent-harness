"""#1616: the raid read takes the game's date before it posts and the game answers with what it
holds when it answers. When the day turns while the post waits, the answer is the new day's, so
the read is dated by the game's date after the answer, not the one before (test_1502_w1b on
macOS CI: a raid that ended on 07-14 was told as ended on 07-13)."""

from test_1502_w1b_sweep_thread import DAYS, _until, spr  # noqa: F401 - the fixture


def _turn_during_answer(seat, to):
    """The fake game's day turns to ``to`` while the DLL is making its answer."""
    real = seat.chan.post_wait

    def post_wait(recipe, s):
        seat.game.day = to
        return real(recipe, s)
    seat.chan.post_wait = post_wait


def _one_reader(seat):
    """Only the read under test: raid_warn_tick would start the tick's own read on a side
    thread (there is no raidsweep thread here), and the two race for the same alert."""
    seat.r.raid_warn_tick = lambda *a, **k: None


def test_1616_an_end_found_after_the_day_turned_is_dated_the_new_day(spr):  # noqa: F811
    from hoi4_harness import deskcmd
    sweep = deskcmd.RAID_SWEEPS["SPR"]
    for day in ("1945-07-12", "1945-07-13"):                 # 557 under way on both
        spr.game.day = day
        sweep(day)
    _turn_during_answer(spr, "1945-07-14")                   # 557 ended on 07-14
    spr.game.day = "1945-07-13"
    alerts, note = sweep("1945-07-13", now=lambda: spr.game.day)
    ended = [a for a in alerts if a.kind == "raid_ended"]
    assert ended and ended[0].game_date == "1945-07-14", [a.game_date for a in alerts]
    assert "turned from 1945-07-13 to 1945-07-14" in note, note
    assert sweep.__self__._warned_day == "1945-07-14"


def test_1616_the_responder_dates_a_detection_by_the_day_after_the_answer(spr):  # noqa: F811
    _one_reader(spr)
    spr.game.day = DAYS[3][0]                                # 07-10: 557 only
    spr.r.raid_sweep_once()
    _turn_during_answer(spr, DAYS[4][0])                     # 07-11: 558 detected
    spr.game.day = "1945-07-10"
    from hoi4_harness import deskcmd
    deskcmd.RAID_SWEEPS["SPR"].__self__._warned_day = None   # a new read of the day
    woke_before = len(spr.woke)
    spr.r.raid_sweep_once()
    new = spr.woke[woke_before:]
    seen = [a for a in new if a.ident == "SPR:raid_detected:558"]
    assert seen and seen[0].game_date == "1945-07-11", [(a.ident, a.game_date) for a in new]
    assert any("turned from 1945-07-10 to 1945-07-11" in x for x in spr.logged), spr.logged


def test_1616_a_read_whose_day_does_not_turn_keeps_its_date(spr):  # noqa: F811
    _one_reader(spr)
    spr.game.day = DAYS[4][0]
    spr.r.raid_sweep_once()
    seen = [a for a in spr.woke if a.ident == "SPR:raid_detected:558"]
    assert seen and seen[0].game_date == "1945-07-11"
    assert not any("turned from" in x for x in spr.logged)
