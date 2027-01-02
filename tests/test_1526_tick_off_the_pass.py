"""#1526: the responder's tick does not sit inside a world tree pass.

In the war run's repeat one log pass took minutes: a new save's sections, its pages and every
alert detector, beside the responder's other threads (97 to 579 s a pass). The tick made that
pass itself, so for those minutes nothing a tick does was done. ENG's stop, written while its
tick was in a build, took hold 8.5 minutes later; log lines were passed 3 to 10 minutes late.

Now a pass of log lines has a thread of its own (``tree-pass-<TAG>``). The tick waits for it
for at most ``TREE_TICK_S``, one second: an ordinary pass takes a fraction of that and the
tick has its alerts in the same turn, as it always had. After that second the tick goes on.
What these tests hold it to:

* the tick comes back from a pass that does not end, and so does every tick after it, which
  does not wait for that pass at all; ``baked --chat``'s loop sees a stop between two ticks;
* no line is lost or passed twice: the lines read while a pass is on its way wait, in the
  order they came, for the next one;
* the alerts of a pass that ended late wake with the tick its end brings on, once;
* what comes after the pass in a tick is done: the wakes of the tick's own detectors, the
  standing orders, the raid warning, the list of what the game's AI may not order;
* a prompt still waits for the lines it is owed, for at most ``TREE_WAIT_S``, in the tick's
  own thread as in any other, and not at all for a pass that has been on its way that long.

The sight is a stand-in whose pass of log lines ends when the test lets it: a build that takes
minutes, without the minutes. Left to itself it ends after ``STUCK_S``, so the tick of a
responder that sits in its pass comes back too, late, and the test fails on the time instead
of hanging. The responder, its tick and the loop are the real ones. The rest of the suite runs
with a tick that waits 30 s for its pass (tests/conftest.py); here the bound is the real one.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import alerts, cli
from hoi4_harness import perception as P
from hoi4_harness import responder as responder_mod
from hoi4_harness.responder_watch import QUIT_FILE
from test_1218_chat_quality import _answer, _marks
from test_baked_chat import News, World, quiet

#: The tick's bound as the module has it. Read when this file is imported: tests/conftest.py
#: sets 30 s for every test, this file's fixture sets it back.
REAL_TICK_S = getattr(responder_mod, "TREE_TICK_S", None)
#: A pass nobody lets go ends by itself after this long.
STUCK_S = 14.0
#: "The tick came back without its pass": well under STUCK_S, and far more than the bound, a
#: prompt's wait and a busy runner take together.
BACK_S = 8.0

WAR = alerts.Alert("relations", alerts.URGENT, "SOV", "war: GER declared war on SOV", "1941-06-22",
                   "evt|1|GER|SOV")
WAR_LINE = "[10:00:00][1939.09.01.01] LLMB|v5|evt|tag=GER|other=SOV|kind=1|"


@pytest.fixture(autouse=True)
def _the_real_bound(monkeypatch, _a_tick_waits_for_its_tree_pass):
    monkeypatch.setattr(responder_mod, "TREE_TICK_S", REAL_TICK_S, raising=False)


class Build:
    """A sight whose pass of log lines does not end until ``gate`` opens. Its tree's index says
    which lines the finished passes were given, so a prompt shows what its pages had."""

    def __init__(self):
        self.passes: list[list[str]] = []                 # every pass that ended, in order
        self.threads: list[threading.Thread] = []         # the thread of each pass with lines
        self.entered, self.gate = threading.Event(), threading.Event()
        self.tree_alerts: list = []
        self.after: list | None = None                    # what a pass with lines finds at its end
        self.fail: BaseException | None = None            # or what it raises there
        self.watch = SimpleNamespace(news=list)
        self.tree = SimpleNamespace(index_text=self.index, changes_since=lambda role: "",
                                    mark_read=lambda role, at=None: None)
        self.lookup = lambda *a, **k: None

    def index(self, role=None) -> str:
        seen = [line for batch in self.passes for line in batch]
        return "# World (INDEX)\npages have: " + (", ".join(seen) or "nothing") + "."

    def on_log_lines(self, lines):
        if lines:
            self.threads.append(threading.current_thread())
            self.entered.set()
            self.gate.wait(STUCK_S)
            if self.fail is not None:
                raise self.fail
            if self.after is not None:
                self.tree_alerts = list(self.after)
        self.passes.append(list(lines))
        return list(self.tree_alerts)

    def batches(self) -> list[list[str]]:
        return [batch for batch in self.passes if batch]

    def let_go(self) -> None:
        """Every pass ends now, and its thread with it (no thread outlives its test, #604)."""
        self.gate.set()
        for thread in list(self.threads):
            if thread is not threading.current_thread():
                thread.join(20)


def world(tmp_path, monkeypatch, *, chat=quiet, plan=quiet, fast=True, **kw):
    w = World(tmp_path, monkeypatch, person="GER", llm=())
    news, sight = News(), Build()
    r = w.responder("SOV", chat, plan, news=news, sight=sight,
                    perception=P.Perception(None, "SOV") if fast else None, **kw)
    if fast:
        r.perception.set_interest(r.interest)
    return w, r, news, sight


def tick(r, news, *lines):
    """One tick that reads ``lines``, and the seconds it took."""
    news.pending = list(lines)
    began = time.monotonic()
    out = r.tick()
    return out, time.monotonic() - began


def due(r) -> None:
    """The next pass's time has come, whatever the last one took (the pace has its own tests)."""
    r._tree_at = float("-inf")


# --- the tick and its pass -----------------------------------------------------------------------


def test_1526_the_bound_is_one_second():
    assert REAL_TICK_S == 1.0


@pytest.mark.parametrize("fast", [True, False], ids=["fast path", "no fast path"])
def test_1526_the_tick_comes_back_from_a_pass_that_does_not_end(tmp_path, monkeypatch, fast):
    w, r, news, sight = world(tmp_path, monkeypatch, fast=fast)
    try:
        _, took = tick(r, news, "line 0")
        assert took < BACK_S, f"the tick sat in its pass for {took:.1f} s"
        assert took >= 0.8 * REAL_TICK_S                 # it did wait its second for the alerts
        # the pass is still on its way, in its own thread
        assert sight.entered.is_set() and sight.passes == []
        assert sight.threads[0].name == "tree-pass-SOV"
        assert sight.threads[0] is not threading.current_thread()
        # A tick after it does not wait for that pass at all: with a bound of ten minutes it
        # would be here until the pass gave up.
        monkeypatch.setattr(responder_mod, "TREE_TICK_S", 600.0, raising=False)
        for n in (1, 2, 3):
            _, took = tick(r, news, f"line {n}")
            assert took < BACK_S, f"tick {n} waited {took:.1f} s for a pass that is not its own"
        assert len(sight.threads) == 1 and sight.passes == []     # one pass at a time
    finally:
        sight.let_go()
        r.close()


def test_1526_the_lines_read_meanwhile_wait_in_order_and_none_is_lost_or_passed_twice(tmp_path,
                                                                                    monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    try:
        tick(r, news, "line 0")
        tick(r, news, "line 1", "line 2")
        tick(r, news)
        tick(r, news, "line 3")
        assert sight.passes == [] and r._tree_lines == ["line 1", "line 2", "line 3"]
        assert not r.kick.is_set()                       # nothing to come round for yet
        sight.gate.set()
        assert r.kick.wait(20)                           # the end of the pass brings the tick on
        assert sight.batches() == [["line 0"]]
        due(r)
        _, took = tick(r, news, "line 4")
        assert took < BACK_S
        assert sight.batches() == [["line 0"], ["line 1", "line 2", "line 3", "line 4"]]
        assert r._tree_lines == []
        # counted for the build line: two passes, and the ticks whose lines waited
        assert r._tree_count[0] == 2 and r._tree_count[2] == 2
    finally:
        sight.let_go()
        r.close()


def test_1526_the_alerts_of_a_pass_that_ended_late_wake_with_the_tick_its_end_brings_on(tmp_path,
                                                                                      monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    sight.after = [WAR]                                  # what the pass finds, when it ends
    try:
        out, took = tick(r, news, "line 0")
        assert took < BACK_S and out["woke"] == []       # not found yet: the alerts that stand
        out, _ = tick(r, news)
        assert out["woke"] == [] and not r.kick.is_set()
        sight.gate.set()
        assert r.kick.wait(20)                           # not a poll late: the tick is brought on
        out, _ = tick(r, news)
        assert [a.ident for a in out["woke"]] == [WAR.ident]
        out, _ = tick(r, news)
        assert out["woke"] == []                         # once
    finally:
        sight.let_go()
        r.close()


def test_1526_a_stop_takes_hold_while_a_pass_is_on_its_way(tmp_path, monkeypatch):
    """The loop of ``baked --chat`` sees play-ai's quit file between two ticks. ENG's was
    written while its tick was inside a build, and was seen 8.5 minutes later."""
    w, r, news, sight = world(tmp_path, monkeypatch)
    run_dir = tmp_path / "runs" / "sov"
    said: list[str] = []
    result: dict = {}
    news.pending = ["line 0"]
    loop = threading.Thread(target=lambda: result.update(code=cli._run_responder(
        r, run_dir, said.append, tick_s=0.05)), daemon=True)
    loop.start()
    try:
        assert sight.entered.wait(20)                    # a tick's pass is on its way
        began = time.monotonic()
        (run_dir / QUIT_FILE).write_text("play-ai finish", encoding="utf-8")
        loop.join(BACK_S)
        took = time.monotonic() - began
        assert not loop.is_alive(), f"the stop had not taken hold after {took:.1f} s"
        assert result["code"] == 0 and sight.passes == []      # and it did not wait for the pass
        assert any("asked this responder to stop" in line for line in said)
    finally:
        sight.let_go()
        loop.join(20)


def test_1526_what_comes_after_the_pass_in_a_tick_is_done_while_the_pass_is_on_its_way(tmp_path,
                                                                                     monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    done: dict[str, int] = {}
    for name in ("standing_tick", "raid_hold_tick", "raid_warn_tick", "ai_filter_tick",
                 "fronts_tick", "request_tick", "watch_tick"):
        real = getattr(r, name)

        def counted(*a, _name=name, _real=real, **k):
            done[_name] = done.get(_name, 0) + 1
            return _real(*a, **k)

        monkeypatch.setattr(r, name, counted)
    try:
        tick(r, news, "line 0")
        tick(r, news, "line 1")
        assert sight.passes == []                        # the pass has not ended
        assert done == dict.fromkeys(("standing_tick", "raid_hold_tick", "raid_warn_tick",
                                      "ai_filter_tick", "fronts_tick", "request_tick",
                                      "watch_tick"), 2)
    finally:
        sight.let_go()
        r.close()


def test_1526_a_war_in_the_log_wakes_in_the_tick_that_read_it_whatever_its_pass_takes(tmp_path,
                                                                                    monkeypatch):
    """The wake is the tick's own detector's, from the log line; the pass with that line is the
    tree's. The turn the wake starts is built in the tick's thread: its prompt waits for the
    pass for its bound and no longer, and says so."""
    said: list[str] = []
    w, r, news, sight = world(tmp_path, monkeypatch, fast=False, log=said.append)
    try:
        out, took = tick(r, news, WAR_LINE)
        assert took < BACK_S, f"the tick sat in its pass for {took:.1f} s"
        assert [a.kind for a in out["woke"]] == ["relations"] and out["woke"][0].severity == 3
        assert sight.passes == []                        # the pass with the line is on its way
        assert out["speak"] is not None and "GER declared war on SOV" in r.speak_session.prompts[0]
        assert "pages have: nothing." in r.speak_session.prompts[0]
        assert any("were not passed within" in line for line in said)
    finally:
        sight.let_go()
        r.close()


# --- a prompt in the tick's own thread -------------------------------------------------------------


def test_1526_the_ticks_own_prompt_has_the_ticks_lines_when_their_pass_ends_within_the_bound(
        tmp_path, monkeypatch):
    """Before, the tick's own turn always had the lines that tick read: the pass came first.
    It still has them when the pass outlasts the tick's second but not the prompt's three.
    Here the pass ends while the prompt waits for it, and not before."""
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"))
    waits: list = []
    real = r._tree_cv.wait

    def wait(timeout=None):
        waits.append(timeout)
        sight.gate.set()                                 # the pass ends under the prompt's wait
        return real(timeout)

    monkeypatch.setattr(r._tree_cv, "wait", wait)
    try:
        w.log.post("person", "SOV", "how is the front?")
        out, took = tick(r, news, "line 0")
        assert took < BACK_S, f"the tick sat in its pass for {took:.1f} s"
        assert [s.message.to for s in out["chat"].sent] == ["person"]
        assert waits and max(waits) <= responder_mod.TREE_WAIT_S     # it waited, within its bound
        assert "pages have: line 0." in r.chat_session.prompts[-1]
        assert sight.threads[0].name == "tree-pass-SOV"   # made beside the tick, not by it
        assert "tree_wait_s" in _marks(r, "chat_reply")[0]["stages"]
    finally:
        sight.let_go()
        r.close()


def test_1526_a_pass_long_on_its_way_is_not_waited_for_by_the_ticks_own_prompt(tmp_path,
                                                                             monkeypatch):
    said: list[str] = []
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"),
                              log=said.append)
    waits: list = []
    real = r._tree_cv.wait

    def wait(timeout=None):
        waits.append(timeout)
        return real(timeout)

    try:
        _, took = tick(r, news, "line 0")
        assert took < BACK_S and sight.passes == []
        r._tree_began -= 58.0                            # on its way for far longer than the bound
        monkeypatch.setattr(r._tree_cv, "wait", wait)
        w.log.post("person", "SOV", "how is the front?")
        out, took = tick(r, news, "line 1")
        assert took < BACK_S
        assert [s.message.to for s in out["chat"].sent] == ["person"]
        assert "pages have: nothing." in r.chat_session.prompts[-1]
        assert waits == []                               # the prompt waited for nothing
        assert any("a pass has been on its way for" in line
                   and "does not wait for the lines held back" in line for line in said)
    finally:
        sight.let_go()
        r.close()
    assert sight.batches() == [["line 0"]] and r._tree_lines == ["line 1"]


# --- a pass that takes minutes, or never ends --------------------------------------------------------


def test_1526_a_pass_long_on_its_way_is_said_in_the_log_once_a_minute(tmp_path, monkeypatch):
    """The tick goes on without the pass, so nothing else says that the pages are a minute old,
    or ten: the log does, each minute the pass is still on its way."""
    assert getattr(responder_mod, "TREE_LONG_S", None) == 60.0
    said: list[str] = []
    w, r, news, sight = world(tmp_path, monkeypatch, log=said.append)

    def lines() -> list[str]:
        return [line for line in said if "a log pass has been on its way for" in line]

    try:
        tick(r, news, "line 0")
        tick(r, news, "line 1", "line 2")
        assert lines() == []                             # a second or two: nothing to say
        flight = r._tree_flight
        flight.began -= 61.0                             # as if it had begun a minute ago
        flight.said -= 61.0
        tick(r, news)
        assert len(lines()) == 1
        assert "(1 lines in it, 2 more waiting for the next)" in lines()[0]
        assert "the tree's pages are as old as that" in lines()[0]
        tick(r, news)
        tick(r, news)
        assert len(lines()) == 1                         # once a minute, not once a tick
        flight.said -= 61.0                              # another minute on
        tick(r, news)
        assert len(lines()) == 2
        sight.let_go()                                   # the pass ends
        tick(r, news)
        assert len(lines()) == 2                         # and there is nothing more to say
    finally:
        sight.let_go()
        r.close()


# --- a pass that fails -------------------------------------------------------------------------------


def test_1526_a_pass_that_fails_after_its_tick_went_on_is_logged_and_the_next_one_is_made(tmp_path,
                                                                                        monkeypatch):
    said: list[str] = []
    w, r, news, sight = world(tmp_path, monkeypatch, log=said.append)
    try:
        _, took = tick(r, news, "line 0")
        assert took < BACK_S
        tick(r, news, "line 1")
        sight.fail = RuntimeError("the save was half written")
        sight.gate.set()
        assert r.kick.wait(20)                           # the tick is brought on all the same
        assert any("world tree: the log pass failed after" in line
                   and "RuntimeError: the save was half written" in line for line in said)
        sight.fail = None
        due(r)
        out, _ = tick(r, news, "line 2")
        assert out["woke"] == [] and sight.batches() == [["line 1", "line 2"]]
    finally:
        sight.let_go()
        r.close()


def test_1526_a_pass_that_fails_within_the_ticks_second_fails_the_tick_as_it_did(tmp_path,
                                                                               monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    sight.fail = RuntimeError("the save was half written")
    sight.gate.set()                                     # the pass ends at once, by raising
    try:
        news.pending = ["line 0"]
        with pytest.raises(RuntimeError, match="half written"):
            r.tick()
        assert sight.threads[0].name == "tree-pass-SOV"
        assert r._tree_flight is None                    # nothing is left on its way
    finally:
        sight.let_go()
        r.close()
