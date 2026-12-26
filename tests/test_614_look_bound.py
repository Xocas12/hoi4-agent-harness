"""A look never waits minutes (#614): the save screen behind a look that is not live, the channel
held by another post, a closed peek, and all of a chat turn's looks together are bounded.

No test sleeps: ``sight.wait`` and the monotonic clock are fakes. The stuck fallback's own
``release.wait(STUCK_S)`` only runs out when the code under test waits for it."""

from __future__ import annotations

import threading
from types import SimpleNamespace

import pytest

from hoi4_harness import prelook, world_sight
from hoi4_harness.memchannel import NotReady, Timeout

STUCK_S = 2.0
NO_ACK = "no ack; retracted (it will not run)"


class Fake:
    """A LiveSight on a channel that never acks, with a fake clock and fake waits."""

    def __init__(self, post=None):
        self.now = 0.0
        self.posts = self.waited = 0
        self.release, self.done_screens = threading.Event(), []

        def never_acked(name, args, timeout_s):
            self.posts += 1
            self.now += timeout_s
            return Timeout(1, 1, timeout_s, NO_ACK, retracted=True)

        self.sight = world_sight.LiveSight("GER", post or never_acked, lambda seq: None,
                                           monotonic=lambda: self.now, sleep=self.advance)
        self.sight.wait = self.wait

    def advance(self, seconds):
        self.now += seconds

    def wait(self, event, seconds):
        self.waited += seconds
        self.advance(seconds)
        return event.is_set()

    def stuck(self, view, ident):
        self.release.wait(STUCK_S)
        self.done_screens.append(ident)
        return {"view": view, "state": 55, "held_by": "GER", "save_date": "1940-04-01"}

    def finish(self):
        self.release.set()
        for thread in threading.enumerate():
            if thread.name in ("look-save-screen", "turn-looks"):
                thread.join(5)


@pytest.fixture
def fake():
    made = Fake()
    yield made
    made.finish()


def test_614_no_ack_and_a_slow_save_returns_within_the_bound(fake):
    out = fake.sight.look("NOR", fallback=fake.stuck)
    assert not fake.done_screens, "the look waited for the save"
    assert out["live"] is False and NO_ACK in out["why"]
    assert "not ready within 3 s" in out["why"]
    assert fake.waited == 3.0 and fake.posts == 1


def test_614_all_the_screens_of_one_look_share_one_bound(fake):
    out = fake.sight.look("55, 206, 10", fallback=fake.stuck)
    assert len(out["screens"]) == 3 and not fake.done_screens
    assert fake.waited == 3.0


def test_614_the_screen_rendered_late_answers_the_next_look(fake):
    fake.sight.look("55", fallback=fake.stuck)
    fake.finish()
    fake.release.clear()                                  # the next render is slow again
    out = fake.sight.look("55", fallback=fake.stuck)
    assert len(fake.done_screens) == 1
    assert out["screen"]["held_by"] == "GER" and out["as_of"] == "the save of 1940-04-01 (not live)"


def test_614_a_channel_held_by_another_post_is_not_waited_out():
    class Lock:
        asked = []

        def acquire(self, timeout=None):
            self.asked.append(timeout)
            return False

    class Session:
        lock = Lock()

        def post(self, *a, **kw):
            raise AssertionError("posted without the channel")

    class Delivery:
        session = Session()

        def why_not_live(self):
            return None

    sight = world_sight.for_responder("GER", Delivery())
    got = sight.post("sight.country", {"of": "NOR"}, 3.0)
    assert isinstance(got, NotReady) and "busy with another post for 4 s" in got.reason
    assert Session.lock.asked == [4.0]


def test_614_a_shut_peek_falls_back_at_once(fake):
    class Shut:
        refused = ""

        def is_open(self):
            return False

        def keep(self):
            pass

    fake.sight.peek = Shut()
    answer = fake.sight._ask("country", {"of": "NOR"}, wait_s=60.0, keep=fake.sight.peek.keep)
    assert answer.why == NO_ACK and fake.posts == 1
    fake.sight.why_not = lambda: "the live channel is not ready: game paused"
    before = fake.now
    assert fake.sight._ask("country", {"of": "NOR"}, wait_s=60.0, keep=fake.sight.peek.keep).block is None
    assert fake.now == before


def test_614_a_turns_looks_are_capped_as_a_batch(fake):
    stuck = threading.Event()
    asked = []

    def look(ident, fallback=None, peek=False):
        asked.append(ident)
        if ident == "NOR":
            stuck.set()
            fake.release.wait(STUCK_S)
        return {"country": {"tag": ident}, "as_of": "game hour 1940.06.03.8"}

    def cap(event, seconds):
        assert seconds == 10.0
        stuck.wait(5)                                     # the batch is now stuck on NOR
        return event.is_set()

    fake.sight.look, fake.sight.wait, fake.sight.peek = look, cap, None
    looks = prelook.TurnLooks(fake.sight, "GER")
    getattr(looks, "_before_capped", looks._before)([], ["CHI", "NOR", "DEN"])
    assert looks.countries["CHI"] == {"tag": "CHI"}, "what was answered is kept"
    assert "NOR" not in looks.countries, "the turn waited for the stuck look"
    missed = "; ".join(looks.misses)
    assert "NOR: the turn's looks are capped at 10 s" in missed and "DEN:" in missed
    assert "could not be looked at" in looks.prompt()
    fake.finish()
    assert asked == ["CHI", "NOR"], "no further look after the cap"
    assert "NOR" not in looks.countries, "a late answer does not change the turn"


def test_614_before_runs_under_the_cap(fake, monkeypatch):
    capped = []
    monkeypatch.setattr(prelook.TurnLooks, "_before_capped",
                        lambda self, states, tags: capped.append((states, tags)), raising=False)
    fake.sight.look = lambda ident, fallback=None, peek=False: {}
    prelook.TurnLooks(fake.sight, "GER").before(["who holds state 55?"])
    assert capped == [([55], [])]


def test_614_the_cut_look_gets_only_what_the_earlier_ones_left(fake, monkeypatch):
    monkeypatch.setattr(prelook, "time", SimpleNamespace(monotonic=lambda: fake.now))
    stuck, waits = threading.Event(), []
    spends = {"FRA": 4.39, "ENG": 4.08}

    def look(ident, fallback=None, peek=False):
        if ident not in spends:
            stuck.set()
            fake.release.wait(STUCK_S)
        fake.advance(spends.get(ident, 0.0))
        return {"country": {"tag": ident}, "as_of": "game hour 1941.01.12.8"}

    def cap(event, seconds):
        waits.append(seconds)
        stuck.wait(5)
        fake.advance(seconds - fake.now)                  # the batch's time runs out
        return event.is_set()

    fake.sight.look, fake.sight.wait, fake.sight.peek = look, cap, None
    looks = prelook.TurnLooks(fake.sight, "GER")
    looks._before_capped([], ["FRA", "ENG", "ITA", "JAP"])
    assert waits == [10.0], "one wait for the whole batch"
    cut = {look.what: look.seconds for look in looks.looks}
    assert cut["ITA"] == pytest.approx(10.0 - 4.39 - 4.08) and cut["JAP"] == 0.0
    assert looks.seconds == 10.0
    assert looks.log_line().startswith("looks (10.00 s):")
