"""#1569: a raid on us that ends after the day's read is told on that day, not the next.

U1459T: SOV's 491 ended 1943-03-19 and 498 ended 11-01; each was told a day later, because the
game was read once per game day and each ended after that day's read."""

from types import SimpleNamespace

import pytest

from hoi4_harness import deskcmd
from hoi4_harness import projects_raids as R

_557 = "557:{}:nuclear_missile_strike:9:3938:41:223:0"


class _Chan:
    """The DLL's answer: what ``answers`` holds now (a list of raid strings)."""

    def __init__(self):
        self.answers, self.asked = [], 0

    def post_wait(self, recipe, s):
        self.asked += 1
        raids = ";".join(self.answers)
        return SimpleNamespace(line=f"LLMB|v5|dll|ack|seq=1|ctor=0x0|posted=0|guard=0|sweep=1|"
                                    f"found={len(self.answers)}|raids={raids}|check=wrapper|"
                                    "lax=1|us=400|paused=0|speed=3", refused=None, posted=False)


@pytest.fixture
def route(tmp_path):
    R.forget_raids()
    chan = _Chan()
    index = SimpleNamespace(states={"41": SimpleNamespace(provinces=["3938"])})
    r = deskcmd.RaidRoute("SPR", lambda o, rule=None: None, lambda: chan,
                          tmp_path / "autosave.hoi4", lambda: {"SPR": 5, "USA": 9}, index,
                          unproven=True)
    yield r, chan
    R.forget_raids()


def test_1569_an_end_after_the_days_first_read_is_told_that_day(route):
    r, chan = route
    chan.answers = [_557.format(4)]                           # under way at the day's first read
    r.sweep("1945-07-13")
    chan.answers = []                                         # it ends later that day
    alerts, _note = r.sweep("1945-07-13")
    ended = [a for a in alerts if a.kind == "raid_ended"]
    assert len(ended) == 1 and ended[0].game_date == "1945-07-13", alerts


def test_1569_with_no_raid_on_us_under_way_the_game_is_read_once_a_day(route):
    r, chan = route
    chan.answers = [_557.format(2)]                           # preparing: not under way
    r.sweep("1945-07-10")
    r.sweep("1945-07-10")
    r.sweep("1945-07-10")
    assert chan.asked == 1
    r.sweep("1945-07-11")
    assert chan.asked == 2


def test_1569_a_read_again_within_the_day_logs_only_news(route):
    r, chan = route
    chan.answers = [_557.format(4)]
    _, first = r.sweep("1945-07-13")
    _, again = r.sweep("1945-07-13")
    assert "incoming raids read for 1945-07-13" in first and again == ""
    assert chan.asked == 2
    chan.answers = []
    _, news = r.sweep("1945-07-13")
    assert "incoming raids read for 1945-07-13" in news
