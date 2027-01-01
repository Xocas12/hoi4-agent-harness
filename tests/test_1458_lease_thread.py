"""#1458: the command DLL's leases (the raid AI hold, the filter list with the watch of the
requests it holds, the project hold) are kept by a thread of the responder's own. The tick starts
the renewals at its end, and a tick that applies a batch of wing orders takes minutes where a
lease lasts 180 s: in the full game of 2027-01-01 the raid AI hold was out for 7 to 23% of the
time and the hold on requests for 10 to 29%, 38 minutes in one stretch. Nothing here touches a
game."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

from hoi4_harness import cli, deskcmd, projectcmd, responder
from hoi4_harness.responder_watch import QUIT_FILE

LEASES = ("raid hold", "filter list", "request watch", "project hold")


class Keepers:
    """What the responder keeps for one country, in place of the routes: every call is written
    down when it ends, and how many of a kind ran at once is counted."""

    def __init__(self, monkeypatch, tag="GER", *, slow=0.0):
        self.calls: list[str] = []
        self.flying: list[str] = []
        self.most, self.slow, self._lock = 0, slow, threading.Lock()
        monkeypatch.setitem(deskcmd.RAID_HOLDS, tag, lambda: self._did("raid hold"))
        monkeypatch.setitem(deskcmd.AI_FILTERS, tag, SimpleNamespace(
            keep_filter=lambda: self._did("filter list"),
            release_filter=lambda: self._did("filter release", slow=0.0)))
        monkeypatch.setitem(deskcmd.REQUEST_HOLDS, tag, SimpleNamespace(
            watch=lambda today="": self._did("request watch") or []))
        monkeypatch.setitem(projectcmd.ROUTES, tag, SimpleNamespace(
            changes={1: "a facility"}, held=True,
            keep_hold=lambda today=None: self._did("project hold") or []))

    def _did(self, what, slow=None) -> str:
        with self._lock:
            self.flying.append(what)
            self.most = max(self.most, self.flying.count(what))
        try:
            time.sleep(self.slow if slow is None else slow)
        finally:
            with self._lock:
                self.flying.remove(what)
                self.calls.append(what)
        return ""

    def count(self, what) -> int:
        return self.calls.count(what)


class Stuck(responder.Responder):
    """A responder whose tick does not come round: it is sending the orders of the rules that
    fired (live_rules.tick), as ENG's did on 2027-01-01. Only what the leases need is set up."""

    def __init__(self, tag="GER"):
        self.tag, self.said = tag, []
        self._log = self.said.append
        self._stopping, self.kick = threading.Event(), threading.Event()
        self.entered, self.leave, self.ticks = threading.Event(), threading.Event(), 0
        self.leases_at_tick: list[bool] = []
        self._date = self._now_date = lambda: "1940.5.10"
        self.queue_plan = lambda text: None

    def tick(self):
        self.ticks += 1
        thread = getattr(self, "_lease_thread", None)
        self.leases_at_tick.append(thread is not None and thread.is_alive())
        self.entered.set()
        self.leave.wait(30)                         # the fired rules' orders, two saves each
        self.raid_hold_tick()                       # and only then the tick's end
        self.ai_filter_tick()
        self.request_tick()
        self.project_hold_tick()
        return {}

    def close(self):                                # Responder.close: the part about the leases
        self._stopping.set()
        self._release_ai_filter()


def _until(cond, seconds=5.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.01)
    return bool(cond())


def test_1458_the_leases_are_renewed_while_the_tick_does_not_come_round(tmp_path, monkeypatch):
    monkeypatch.setattr(responder, "LEASE_BEAT_S", 0.02, raising=False)
    keepers, stuck = Keepers(monkeypatch), Stuck()
    result: dict = {}
    loop = threading.Thread(target=lambda: result.update(code=cli._run_responder(
        stuck, tmp_path, lambda line: None, tick_s=0.01)), daemon=True)
    loop.start()
    try:
        assert stuck.entered.wait(5)
        renewed = _until(lambda: all(keepers.count(w) >= 3 for w in LEASES), 3.0)
        assert stuck.ticks == 1 and not stuck.leave.is_set()     # the one tick is still at its orders
        assert renewed, f"nothing kept the leases while the tick was held up: {keepers.calls}"
        assert stuck.leases_at_tick == [True]       # started before the first tick, not by it
    finally:
        stuck.leave.set()
        (tmp_path / QUIT_FILE).write_text("play-ai finish", encoding="utf-8")
        loop.join(5)
    assert not loop.is_alive() and result["code"] == 0
    assert not stuck._lease_thread.is_alive()       # close() ended the thread
    assert "filter release" in keepers.calls


def test_1458_ten_minutes_without_a_tick_and_no_lease_is_older_than_90_s(monkeypatch):
    from test_1120_raid_ai_hold import HELD_LINE
    from test_1120_raid_ai_hold import _Chan as RaidChan
    from test_1120_raid_ai_hold import _route as raid_route
    from test_1275_ai_filter import WING, _Chan, _claim, _h, _route, _units

    t = [0.0]
    lists, holds = _Chan(), RaidChan(HELD_LINE)
    air, _ = _route(lists, clock=t)
    raids, _ = raid_route(holds, clock=t)
    _claim(air, "wing", 28)
    monkeypatch.setitem(deskcmd.AI_FILTERS, "GER", air)
    monkeypatch.setitem(deskcmd.RAID_HOLDS, "GER", raids.keep_hold)
    monkeypatch.delitem(deskcmd.REQUEST_HOLDS, "GER", raising=False)
    monkeypatch.delitem(projectcmd.ROUTES, "GER", raising=False)
    beat = responder.LEASE_BEAT_S
    assert beat + air.FILTER_RENEW_S <= 90 < air.FILTER_LEASE_S
    assert beat + raids.HOLD_RENEW_S <= 90 < raids.HOLD_LEASE_S
    me, sent = Stuck(), {"list": [], "hold": []}
    for n in range(1, int(600 / beat) + 1):
        t[0] = n * beat
        before = len(lists.sent), len(holds.sent)
        me.lease_beat()                             # and no tick in all that time
        me._ai_filter_thread.join(5)
        me._raid_hold_thread.join(5)
        if len(lists.sent) > before[0]:
            sent["list"].append(t[0])
        if len(holds.sent) > before[1]:
            sent["hold"].append(t[0])
        if t[0] == 280.0:
            _claim(air, "wing", 31)                 # an order of the batch claims another wing
        if t[0] == 280.0 + beat:                    # ... and the next beat's list has it, not due yet
            assert sent["list"][-1] == t[0]
            assert _units(lists.sent[-1:]) == [_h(WING, 28), _h(WING, 31)]
    for what, times in sent.items():
        gaps = [b - a for a, b in zip([0.0] + times, times + [600.0], strict=True)]
        assert max(gaps) <= 90, (what, gaps)
    assert not [line for line in me.said if "not sent" in line or "not posted" in line], me.said


def test_1458_ten_minutes_without_a_tick_and_the_request_hold_is_kept(tmp_path, monkeypatch):
    import test_1294_requests as T
    from hoi4_harness import requestcmd

    game = T.Game()
    r = T.route(tmp_path, game, person=None)        # nobody plays: anybody's requests are held
    monkeypatch.setattr(deskcmd, "REQUEST_HOLDS", {"SOV": r})
    monkeypatch.setitem(deskcmd.AI_FILTERS, "SOV", r)
    monkeypatch.delitem(deskcmd.RAID_HOLDS, "SOV", raising=False)
    monkeypatch.delitem(projectcmd.ROUTES, "SOV", raising=False)

    def no_save(_channel):
        raise requestcmd.NotNow("the game did not write the save", later=True)

    monkeypatch.setattr(r, "_save", no_save)
    r.keep_filter()
    assert r.watch("1942-07-20") == [] and r.exact
    me, beat = Stuck("SOV"), responder.LEASE_BEAT_S
    me._now_date = lambda: "1942-07-20"
    assert beat < requestcmd.WATCH_S / 3
    for n in range(1, int(600 / beat) + 1):
        game.now = n * beat
        me.lease_beat()                             # and no tick in all that time
        me._request_thread.join(5)
        me._ai_filter_thread.join(5)
        assert r.exact and r._filter_sent, f"the hold was given up {game.now:.0f} s in"
    game.now += requestcmd.WATCH_S + 60             # what the beat is for: without it the hold ends
    r.keep_filter()
    assert not r.exact and not r._filter_sent


def test_1458_the_tick_and_the_thread_never_start_two_renewals_of_one_lease(monkeypatch):
    keepers, me = Keepers(monkeypatch, slow=0.1), Stuck()
    real = threading.Thread

    class Slow(real):                               # the moment between the look and the start
        def __init__(self, *args, **kw):
            time.sleep(0.02)
            super().__init__(*args, **kw)

    monkeypatch.setattr(responder.threading, "Thread", Slow)
    for what, ask, kept in (("raid hold", me.raid_hold_tick, "_raid_hold_thread"),
                            ("filter list", me.ai_filter_tick, "_ai_filter_thread"),
                            ("request watch", me.request_tick, "_request_thread"),
                            ("project hold", me.project_hold_tick, "_project_hold_thread")):
        gate = threading.Barrier(6)

        def call(ask=ask, gate=gate):
            gate.wait(5)
            ask()

        callers = [real(target=call, daemon=True) for _ in range(6)]
        for c in callers:
            c.start()
        for c in callers:
            c.join(5)
        getattr(me, kept).join(5)
        assert _until(lambda: not keepers.flying, 2.0)
        assert keepers.count(what) == 1, f"{what}: started {keepers.count(what)} times at once"
    assert keepers.most == 1


def test_1458_one_lease_that_fails_does_not_stop_the_others(monkeypatch):
    keepers, me = Keepers(monkeypatch), Stuck()
    me.raid_hold_tick = lambda: 1 / 0
    me.lease_beat()
    for kept in ("_ai_filter_thread", "_request_thread", "_project_hold_thread"):
        getattr(me, kept).join(5)
    assert sorted(keepers.calls) == ["filter list", "project hold", "request watch"]
    assert me.said == ["responder GER: raid AI hold: ZeroDivisionError: division by zero"]
    me._stopping.set()
    me.lease_beat()                                 # a stopped responder starts nothing
    assert len(keepers.calls) == 3


def test_1458_closing_ends_the_thread_and_the_release_is_the_last_the_filter_hears(tmp_path,
                                                                                    monkeypatch):
    from test_baked_chat import World

    monkeypatch.setattr(responder, "LEASE_BEAT_S", 0.02, raising=False)
    keepers = Keepers(monkeypatch, "SOV", slow=0.25)
    r = World(tmp_path, monkeypatch).responder("SOV")            # the real close()
    assert r.start_leases() is r and r.start_leases() is r
    assert sum(t.name == "leases-SOV" for t in threading.enumerate()) == 1
    assert _until(lambda: "filter list" in keepers.flying)       # a list is on its way
    r.close()
    assert not r._lease_thread.is_alive()
    heard = [w for w in keepers.calls if w.startswith("filter")]
    assert heard[-1] == "filter release" and heard.count("filter release") == 1
    assert _until(lambda: not keepers.flying, 2.0)
    n = len(keepers.calls)
    time.sleep(0.2)                                              # ten beats' time
    assert len(keepers.calls) == n
    assert [w for w in keepers.calls if w.startswith("filter")][-1] == "filter release"
