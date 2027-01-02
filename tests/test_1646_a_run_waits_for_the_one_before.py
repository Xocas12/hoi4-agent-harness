"""#1646: a run of the alert detectors waits for the run of the build written before its own.

The save pass and the log pass each build in a thread of their own. Side by side their detectors
both compared with the same older build and read the same saves for it. Here one run is held open
in a reading while the other pass arrives.
"""

from __future__ import annotations

import collections
import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import alerts as A
from hoi4_harness import heavy, readings
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness.responder import Responder
from test_1492_pages_after import _tree, _wait, pages, trees  # noqa: F401 - fixtures
from test_1632_sections_before_alerts import _shown, detectors  # noqa: F401 - fixture

OLD, NEW, NEXT = (f'HOI4txt\ndate="1942.4.{day:02d}.12"\n' + "x" * 64 for day in (1, 2, 3))


class Passes:
    """A tree whose detector reads each build's save once (readings.kept). The reading of ``NEW``
    is held open until ``gate`` is set."""

    def __init__(self, tree, monkeypatch, detectors):  # noqa: F811
        self.tree, self.text = tree, OLD
        self.reads, self.pairs, self.threads, self.errors = [], [], [], []
        self.most, self._busy = 0, 0
        self.gate, self.inside = threading.Event(), threading.Event()
        monkeypatch.setattr(tree, "_save_text_keyed", lambda path: (None, self.text))
        monkeypatch.setattr(tree, "_queue_pages", lambda ctx, base: None)
        detectors.append(("saves", self.look))

    def read(self, text):
        self.reads.append(text)
        if text is NEW:
            self.inside.set()
            self.gate.wait(20)
        return text[:30]

    def look(self, prev, ctx):
        self._busy += 1
        self.most = max(self.most, self._busy)
        self.pairs.append((prev, ctx))
        try:
            for side in (prev, ctx):
                if side is not None:
                    text = side.save_text
                    readings.kept(text, "test_1646", lambda text=text: self.read(text), "GER")
        finally:
            self._busy -= 1
        found = [A.Alert("t", A.WAKE, "GER", "detector says both", "", "both")]
        if ctx.save_text is NEW and prev is not None and prev.save_text is OLD:
            found.append(A.Alert("t", A.WAKE, "GER", "detector says brief", "1942-04-02", "brief"))
        return found

    def start(self, text):
        """A pass of its own thread over the save ``text``."""
        self.text = text

        def run():
            try:
                self.tree.refresh()
            except Exception as exc:  # noqa: BLE001 - the test looks at it
                self.errors.append(exc)

        thread = threading.Thread(target=run, daemon=True)
        self.threads.append(thread)
        thread.start()
        return thread

    def both(self, second):
        """One pass held in its reading of NEW, and another over ``second`` written beside it."""
        self.tree.refresh()
        first = self.start(NEW)
        assert self.inside.wait(20)
        return first, self.arrive(second)

    def arrive(self, text):
        before = self.tree._alert_n
        thread = self.start(text)
        assert _wait(lambda: self.tree._alert_n > before)
        time.sleep(0.3)                         # long enough to begin a run, were it let
        return thread

    def end(self):
        self.gate.set()
        for thread in self.threads:
            thread.join(20)
            assert not thread.is_alive()


@pytest.fixture
def passes(tmp_path, pages, trees, detectors, monkeypatch):  # noqa: F811
    # (a detector held open here keeps the heavy turn, and a build would wait 20 s for it)
    monkeypatch.setenv(heavy.ENV, "0")
    monkeypatch.delenv("HOI4_DETECTOR_READINGS", raising=False)
    readings.forget()
    made = Passes(_tree(tmp_path, trees, "after"), monkeypatch, detectors)
    yield made
    made.gate.set()
    for thread in made.threads:
        thread.join(20)
    readings.forget()


@pytest.mark.parametrize("second", [NEW, NEXT], ids=["the same save", "the next save"])
def test_1646_the_second_run_waits_and_reads_nothing_again(passes, second):
    passes.both(second)
    assert len(passes.pairs) == 2               # the first build's, and the one held open
    assert passes.tree._last[1] and len(passes.tree._alert_line) == 2       # both are written
    passes.end()
    assert passes.reads == [OLD, NEW] + [NEXT] * (second is NEXT)
    assert passes.most == 1
    # each compares with the build before it: the one it waited for, not the one before both
    assert [p for p, _ in passes.pairs[1:]] == [c for _, c in passes.pairs[:-1]]
    assert passes.tree._alert_line == [] and passes.errors == []
    last = passes.tree.alert_runs[-1]
    assert last.waited_s > 0.2 and last.behind and last.why == ""
    assert (last.read, last.kept) == ((1, 1) if second is NEXT else (0, 2))


def test_1646_what_only_the_first_run_found_goes_out_once(tmp_path, passes):
    passes.both(NEXT)
    passes.end()
    want = ["detector says both", "detector says brief"]
    assert [a.text for a in passes.tree.alerts] == want
    assert len(_shown(tmp_path)) == 2
    passes.tree.refresh()
    assert [a.text for a in passes.tree.alerts] == want[:1]


def test_1646_past_its_limit_it_goes_ahead_and_the_older_run_moves_nothing_back(passes, monkeypatch):
    monkeypatch.setattr(WF, "RUN_WAIT_S", 0.2)
    _, second = passes.both(NEXT)
    second.join(20)
    assert not second.is_alive() and not passes.gate.is_set()
    ran = passes.tree.alert_runs[-1]
    assert 0.15 < ran.waited_s < 10 and ran.why == WF._BESIDE
    newer = passes.pairs[-1][1]
    passes.end()                                # the older run ends after the newer one
    assert passes.tree._prev_ctx is newer
    assert [a.text for a in passes.tree.alerts] == ["detector says both", "detector says brief"]
    passes.tree.refresh()
    assert passes.pairs[-1][0] is newer
    assert [a.text for a in passes.tree.alerts] == ["detector says both"]


def test_1646_a_stop_ends_the_wait(passes):
    _, second = passes.both(NEXT)
    passes.tree.stop()
    second.join(10)
    assert not second.is_alive() and not passes.gate.is_set()
    assert len(passes.pairs) == 2 and passes.tree.alert_runs[-1].why == WF._STOPPED


def test_1646_a_new_campaign_ends_the_wait_and_drops_what_the_old_one_finds(passes, monkeypatch):
    _, second = passes.both(NEXT)
    monkeypatch.setattr(W, "CAMPAIGN", SimpleNamespace(name="the next one"))
    monkeypatch.setattr(WF, "begin_tree", lambda out, c=None, **k: SimpleNamespace(
        campaign=c, aside="the old tree", held=False))
    passes.tree._admit()
    second.join(10)
    assert not second.is_alive() and not passes.gate.is_set()
    assert passes.tree.alert_runs[-1].why == WF._BEGUN_AGAIN
    passes.end()
    assert len(passes.pairs) == 2
    assert passes.tree.alerts == [] and passes.tree._late_alerts == []
    assert passes.tree._prev_ctx is None


def test_1646_an_earlier_save_loaded_ends_the_wait_and_waits_for_nothing(passes, monkeypatch):
    _, second = passes.both(NEXT)
    again = [True]
    monkeypatch.setattr(passes.tree, "_rewound", lambda src: bool(again) and again.pop())
    loaded = passes.start(OLD)
    loaded.join(10)
    second.join(10)
    assert not loaded.is_alive() and not second.is_alive() and not passes.gate.is_set()
    assert sorted(ran.why for ran in passes.tree.alert_runs) == ["", "", WF._BEGUN_AGAIN]
    now = passes.pairs[-1][1]
    passes.end()                                # the run of the game before the load
    assert [a.text for a in passes.tree.alerts] == ["detector says both"]
    assert passes.tree._late_alerts == [] and passes.tree._prev_ctx is now


def test_1646_an_error_in_the_first_run_ends_the_wait(passes, monkeypatch):
    run, calls = A.run, []

    def broken(prev, ctx, between=None):
        calls.append(ctx)
        out = run(prev, ctx, between=between)
        if len(calls) == 2:
            raise RuntimeError("the run broke")
        return out

    monkeypatch.setattr(A, "run", broken)
    passes.both(NEXT)
    passes.end()
    assert [str(e) for e in passes.errors] == ["the run broke"]
    assert len(calls) == 3 and passes.tree._alert_line == []
    assert passes.pairs[-1][0] is passes.pairs[0][1]        # the broken run is compared with by none


def test_1646_a_run_whose_thread_is_gone_or_is_this_one_is_not_waited_for(passes):
    tree = passes.tree
    gone = threading.Thread(target=lambda: None)
    gone.start()
    gone.join()
    for thread in (gone, threading.current_thread()):
        tree._alert_line[:] = [WF._Run(1, 0, 1, None, thread)]
        assert tree._run_before(WF._Run(2, 0, 2, None, threading.current_thread())) is None
    tree._alert_line.clear()


def test_1646_the_heavy_turn_is_given_away_for_the_wait(tmp_path, pages, trees, monkeypatch):  # noqa: F811
    monkeypatch.delenv(heavy.ENV, raising=False)
    tree, got = _tree(tmp_path, trees, "after"), []
    first = WF._Run(1, 0, 1, None, threading.current_thread())
    mine = threading.Event()

    def other():
        mine.wait(10)
        with heavy.turn("the run before", wait_s=10) as turn:
            got.append(turn.held)
            with tree._alert_cv:
                tree._alert_line.remove(first)
                tree._alert_cv.notify_all()

    first.thread = threading.Thread(target=other, daemon=True)
    first.thread.start()
    tree._alert_line.append(first)
    second = WF._Run(2, 0, 2, None, threading.current_thread())
    with heavy.turn("the run after") as turn:
        assert turn.held
        mine.set()
        waited, behind, why = tree._wait_for_runs(second, SimpleNamespace(save_text=""), {})
        assert heavy.holder().startswith("the run after")           # and taken again
    first.thread.join(10)
    assert got == [True] and waited < 9 and (behind, why) == (1, "")


def test_1646_the_readings_of_the_next_save_take_none_of_the_two_compared(monkeypatch):
    monkeypatch.delenv("HOI4_DETECTOR_READINGS", raising=False)
    readings.forget()
    asked = []
    for text in (OLD, NEW, NEXT, OLD, NEW):         # the worker's answer for NEXT comes in between
        readings.kept(text, "r", lambda text=text: asked.append(text), "GER")
    readings.forget()
    assert asked == [OLD, NEW, NEXT]


def test_1646_the_log_says_what_a_run_waited_for():
    said: list[str] = []
    tree = SimpleNamespace(last=None, last_pages=None, today="", alert_runs=collections.deque([
        WF.AlertRun(10, "1942-04-01", "1942-03-31", 1.0, 4.0, 1.5, 30.0, 9, "", 12, 3),
        WF.AlertRun(11, "1942-04-02", "", 1.0, 5.0, 0.0, 90.0, 10, WF._BESIDE)]))
    me = SimpleNamespace(tag="SOV", sight=SimpleNamespace(tree=tree), _log=said.append,
                         _now_date=lambda: "1942-04-02")
    Responder._tree_health(me)
    assert [x for x in said if "alerts of build" in x] == [
        "responder SOV: world tree: alerts of build 10 for 1942-04-01 (save of 1942-03-31) out in "
        "35.0 s: build 1.0 s, detectors 4.0 s (heavy turn 1.5 s), waited 30.0 s for those of build 9"
        "; readings: 12 kept, 3 read",
        "responder SOV: world tree: alerts of build 11 for 1942-04-02 out in 96.0 s: build 1.0 s, "
        "detectors 5.0 s (heavy turn 0.0 s), waited 90.0 s for those of build 10 "
        "(went ahead beside it)"]
