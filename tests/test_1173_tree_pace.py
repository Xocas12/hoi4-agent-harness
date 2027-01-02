"""#1173 (c): the pace of the world tree's log pass, and the pass a turn asks for.

In the V1-B soak a tree pass took about two seconds beside the running game and one was made
for every game day: 29 to 38 % of each responder's time. With the fast path the pass now
starts no sooner after the last one's start than four times what that one took, never sooner
than a second and never later than ten.

What must not get worse for it: an answer. The prompt of any turn has every line the tick has
read, as it had before there was a pace: lines that are held back when a prompt is built are
passed first. A line from the person, and an urgent wake (a war, a nuke, a capitulation), ask
for them sooner, when the turn begins, so the pass is made while it takes its looks. The tick
makes that pass; a prompt built on another thread waits for it, for at most ``TREE_WAIT_S``,
and not at all for a tick that is already that long inside one pass. And with no line held
back nothing is asked for and no prompt waits for anything.

The sight here is a stand-in whose tree index lists every log line a pass was given, so a
prompt shows which lines its pages had.

What these tests take from the clock (#1266, #1268). A tick on another thread is waited for
until it has returned (``ticked``, ``two_ticks_then_idle``), not until its pass shows: a tick
ends with a chat turn of its own, and a line posted while it is still on its way has two turns
(tests/test_1266_tick_chat_turn.py). "Waited for nothing" is the waits a prompt made
(``waits_of``), not the seconds it took. Where the tick has to make a pass for a prompt on
another thread, the wait's bound is set far out (``patient``): that bound has tests of its
own. What is left on the real clock is what is about the clock: how long a pass took (lower
bounds, from real pauses), when the next one is due (set 4 and 5 s before it is), and the
bound of a wait that nobody ends (0.6 s; answered within 20 s).
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import alerts
from hoi4_harness import perception as P
from hoi4_harness import responder as responder_mod
from test_1218_chat_quality import Loop, _answer, _marks, _wait_for
from test_baked_chat import News, World, quiet
from test_perception import ctl, evt

WAR = alerts.Alert("relations", alerts.URGENT, "SOV", "war: GER declared war on SOV", "1941-06-22",
                   "evt|1|GER|SOV")


class Pages:
    """A sight whose tree's index says which log lines its passes were given."""

    def __init__(self, took: float = 0.0):
        self.took = took                                  # what a pass with lines takes, seconds
        self.passes: list[list[str]] = []
        self.made_by: list[threading.Thread] = []         # the thread of each pass with lines
        self.entered, self.gate = threading.Event(), None
        self.watch = SimpleNamespace(news=list)
        self.tree = SimpleNamespace(index_text=self.index, changes_since=lambda role: "",
                                    mark_read=lambda role, at=None: None)
        self.lookup = lambda *a, **k: None

    def index(self, role=None) -> str:
        seen = [line for batch in self.passes for line in batch]
        return "# World (INDEX)\npages have: " + (", ".join(seen) or "nothing") + "."

    def on_log_lines(self, lines):
        if lines:
            self.entered.set()
            if self.gate is not None:
                self.gate.wait(60)
            if self.took:
                time.sleep(self.took)
            self.made_by.append(threading.current_thread())
        self.passes.append(list(lines))
        return list(getattr(self, "tree_alerts", ()))

    def batches(self) -> list[list[str]]:
        return [batch for batch in self.passes if batch]


def world(tmp_path, monkeypatch, *, chat=quiet, plan=quiet, took=0.0, llm=(), fast=True, **kw):
    w = World(tmp_path, monkeypatch, person="GER", llm=llm)
    news, sight = News(), Pages(took)
    r = w.responder("SOV", chat, plan, news=news, sight=sight,
                    perception=P.Perception(None, "SOV") if fast else None, **kw)
    if fast:
        r.perception.set_interest(r.interest)
    return w, r, news, sight


def tick(r, news, *lines):
    news.pending = list(lines)
    return r.tick()


def hold_back(monkeypatch) -> None:
    """From here on no pass is due for an hour: one is made only when it is asked for."""
    monkeypatch.setattr(responder_mod, "TREE_MIN_S", 3600.0)
    monkeypatch.setattr(responder_mod, "TREE_MAX_S", 3600.0, raising=False)


def waits_of(r, monkeypatch) -> list:
    """Every wait a prompt makes for the tick's pass from here on: the timeouts it was given
    (``_tree_settle`` waits on the tree's condition and nowhere else). [] is "waited for
    nothing", however long this machine took between two lines of the test."""
    made: list = []
    real = r._tree_cv.wait

    def wait(timeout=None):
        made.append(timeout)
        return real(timeout)

    monkeypatch.setattr(r._tree_cv, "wait", wait)
    return made


def patient(monkeypatch) -> None:
    """A prompt waits for the tick's pass for as long as this test may take. The bound itself
    (3 s) is not what a test that calls this is about, and a tick's thread that comes a few
    seconds late on a busy machine must not decide it."""
    monkeypatch.setattr(responder_mod, "TREE_WAIT_S", 60.0, raising=False)


def two_ticks_then_idle(r, news, sight, monkeypatch):
    """A tick thread that passes line 0, holds line 1 back and then never ticks again (it stays
    alive). Returns it, a call that waits until line 1 is held back and that tick has
    returned, and the event that ends it.

    Returned, and not only "its pass shows" (#1266): a tick ends with a chat turn of its own.
    A test that posts a line from the person while the tick is still on its way has two
    turns for that line, the tick's and the one it asks for."""
    go, idle = threading.Event(), threading.Event()
    first, second = threading.Event(), threading.Event()

    def run():
        tick(r, news, "line 0")
        first.set()
        go.wait(60)
        tick(r, news, "line 1")
        second.set()
        idle.wait(60)

    ticker = threading.Thread(target=run, daemon=True)
    ticker.start()

    def held() -> bool:
        if not first.wait(60) or sight.batches() != [["line 0"]]:
            return False
        hold_back(monkeypatch)
        go.set()
        return second.wait(60) and r._tree_lines == ["line 1"] and not r.kick.is_set()

    return ticker, held, idle


def carrying_pass(r, news, sight, monkeypatch) -> threading.Thread:
    """Line 0 is passed, line 1 held back; then the pass's time comes and the tick's thread is
    inside it, with line 1 and line 2, until ``sight.gate`` opens. Returns that thread. (Its
    tick is the tree pass alone: a whole tick would go on to answer the person as well.)"""
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    tick(r, news, "line 1")
    assert sight.batches() == [["line 0"]] and r._tree_lines == ["line 1"]
    sight.entered.clear()
    sight.gate = threading.Event()
    r._tree_at = float("-inf")                           # its time has come

    def the_ticks_pass():
        r._tick_thread = threading.current_thread()
        r._tree_pass(["line 2"])

    ticker = threading.Thread(target=the_ticks_pass, daemon=True)
    ticker.start()
    assert sight.entered.wait(20)
    assert r._tree_carrying and r._tree_lines == []
    return ticker


# --- the pace ---------------------------------------------------------------------------------------


def test_1173_the_next_pass_waits_four_times_what_the_last_one_took(tmp_path, monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    tick(r, news, "line 0")
    assert sight.batches() == [["line 0"]]
    r._tree_took = 2.0                                   # as if that pass had taken two seconds
    for n in range(1, 6):
        r._tree_at = time.monotonic() - 4.0              # four seconds after it began
        tick(r, news, f"line {n}")
    assert sight.batches() == [["line 0"]]               # held back: four times two are not over
    r._tree_at = time.monotonic() - 8.5
    tick(r, news, "line 6")
    # made, with every line it held back, in the order they came
    assert sight.batches() == [["line 0"], [f"line {n}" for n in range(1, 7)]]


def test_1173_what_a_pass_took_sets_the_wait_for_the_next(tmp_path, monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch, took=0.35)
    tick(r, news, "line 0")
    took = r._tree_took
    assert took >= 0.3                                   # (the clock here ticks every 16 ms)
    assert r._tree_gap() == pytest.approx(min(10.0, 4 * took))
    tick(r, news)                                        # a tick with no line passes none
    r._tree_at = float("inf")                            # not due, whatever the clock says
    tick(r, news, "line 1")                              # a tick whose pass is held back
    assert r._tree_took == took and sight.batches() == [["line 0"]]
    sight.took = took + 0.5                              # the next pass is a slower one
    r._tree_at = time.monotonic() - r._tree_gap() - 0.1
    tick(r, news)
    assert sight.batches() == [["line 0"], ["line 1"]]
    assert r._tree_took >= took + 0.4                    # the newest pass's own
    assert r._tree_gap() == pytest.approx(min(10.0, 4 * r._tree_took))


def test_1173_the_wait_is_never_under_a_second_nor_over_ten(tmp_path, monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    waits = {}
    for took in (0.0, 0.2, 0.25, 1.0, 2.0, 2.5, 60.0):
        r._tree_took = took
        waits[took] = r._tree_gap()
    assert waits == {0.0: 1.0, 0.2: 1.0, 0.25: 1.0, 1.0: 4.0, 2.0: 8.0, 2.5: 10.0, 60.0: 10.0}
    tick(r, news, "line 0")
    r._tree_took = 60.0                                  # a pass that waited behind a save's build
    r._tree_at = time.monotonic() - 5.0
    tick(r, news, "line 1")
    assert sight.batches() == [["line 0"]]
    r._tree_at = time.monotonic() - 10.5                 # ten seconds on it is made whatever it took
    tick(r, news, "line 2")
    assert sight.batches() == [["line 0"], ["line 1", "line 2"]]


def test_1173_a_tick_whose_pass_is_held_back_has_the_alerts_that_stand_now(tmp_path, monkeypatch):
    """A new save's build moves the sight's alerts between two log passes. A tick whose pass
    is held back for seconds reads that list, not the last pass's answer."""
    w, r, news, sight = world(tmp_path, monkeypatch)
    sight.tree_alerts = []
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    sight.tree_alerts = [WAR]                            # the watch's thread built a save
    assert r._tree_pass(["line 1"]) == [WAR]
    assert sight.batches() == [["line 0"]]               # and no pass was made for it
    del sight.tree_alerts                                # a sight that keeps no list: the last pass's
    r._tree_last = ["as the last pass left them"]
    assert r._tree_pass(["line 2"]) == ["as the last pass left them"]


def test_1173_without_the_fast_path_every_tick_passes_its_lines_and_nothing_is_asked(tmp_path,
                                                                                    monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"), fast=False)
    for n in range(3):
        tick(r, news, f"line {n}")
    assert sight.batches() == [["line 0"], ["line 1"], ["line 2"]]
    w.log.post("person", "SOV", "how is the front?")
    passes = len(sight.passes)
    out = tick(r, news, "line 3")
    assert [s.message.to for s in out["chat"].sent] == ["person"]
    assert len(sight.passes) == passes + 1 and sight.passes[-1] == ["line 3"]      # the tick's own
    assert r._tree_asked == 0


# --- a line from the person ------------------------------------------------------------------------


def test_1173_a_line_from_the_person_makes_the_held_back_pass_before_its_prompt_reads_the_tree(
        tmp_path, monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"))
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    tick(r, news, "line 1")
    assert sight.batches() == [["line 0"]]               # held back
    w.log.post("person", "SOV", "how is the front?")
    out = tick(r, news, "line 2")
    assert [s.message.to for s in out["chat"].sent] == ["person"]
    prompt = r.chat_session.prompts[-1]
    assert "how is the front?" in prompt
    assert "pages have: line 0, line 1, line 2." in prompt
    assert sight.batches() == [["line 0"], ["line 1", "line 2"]]


def test_1173_a_line_from_another_llm_country_has_the_held_back_lines_in_its_prompt_too(
        tmp_path, monkeypatch):
    """No turn's prompt is built on pages that lack lines the tick has read."""
    w, r, news, sight = world(tmp_path, monkeypatch, llm=("SOV", "ITA"),
                              chat=lambda *a, **k: {"messages": [{"to": "ITA", "text": "agreed"}],
                                                    "wants_plan_change": False})
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    tick(r, news, "line 1")
    w.log.post("ITA", "SOV", "shall we split the balkans?")
    out = tick(r, news, "line 2")
    assert [s.message.to for s in out["chat"].sent] == ["ITA"]
    assert "pages have: line 0, line 1, line 2." in r.chat_session.prompts[-1]
    assert sight.batches() == [["line 0"], ["line 1", "line 2"]]


def test_1173_the_chat_thread_waits_for_the_tick_to_make_the_pass_and_reads_the_tree_after_it(
        tmp_path, monkeypatch):
    said: list[str] = []
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"), log=said.append)
    patient(monkeypatch)
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    news.pending = ["line 1"]
    loop = Loop(r)                                       # the chat on its thread, the tick on another
    try:
        assert _wait_for(lambda: not news.pending)       # a tick has read the line
        time.sleep(0.3)
        assert sight.batches() == [["line 0"]]           # and tick after tick holds it back
        w.log.post("person", "SOV", "how is the front?")
        assert _wait_for(lambda: _marks(r, "chat_reply"), 60)
        assert "pages have: line 0, line 1." in r.chat_session.prompts[-1]
        assert sight.batches() == [["line 0"], ["line 1"]]
        # the tick had it made (in the pass's own thread, #1526); the chat thread waited
        assert sight.made_by[-1].name == "tree-pass-SOV" and sight.made_by[-1] is not r._chat_thread
        row = _marks(r, "chat_reply")[0]
        assert row["sent"] == 1 and row["stages"]["tree_wait_s"] >= 0
        assert not [line for line in said if "world tree:" in line]      # the wait ended with the pass
    finally:
        loop.close()


def test_1173_the_person_is_answered_after_the_bound_when_the_tick_does_not_come(tmp_path,
                                                                                 monkeypatch):
    said: list[str] = []
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"), log=said.append)
    monkeypatch.setattr(responder_mod, "TREE_WAIT_S", 0.6, raising=False)
    ticker, held, idle = two_ticks_then_idle(r, news, sight, monkeypatch)
    try:
        assert held()                                    # line 1 is held back, and no tick comes
        w.log.post("person", "SOV", "how is the front?")
        began = time.monotonic()
        result = r.chat_turn()                           # this thread: not the tick's, which is alive
        took = time.monotonic() - began
        assert [s.message.to for s in result.sent] == ["person"]
        assert 0.6 <= took < 20.0
        assert "pages have: line 0." in r.chat_session.prompts[-1]
        late = [line for line in said if "the lines held back were not passed within" in line]
        assert len(late) == 1 and late[0].endswith("this prompt reads the pages as they are")
        assert _marks(r, "chat_reply")[0]["stages"]["tree_wait_s"] >= 0.6
    finally:
        idle.set()
        ticker.join(30)
        r.close()


def test_1173_a_tick_long_inside_one_pass_is_not_waited_for(tmp_path, monkeypatch):
    """A save's build beside it keeps a log pass for tens of seconds (58 s in V1-B). A prompt
    asked for meanwhile would wait its whole bound for nothing, every time."""
    said: list[str] = []
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"), log=said.append)
    ticker = carrying_pass(r, news, sight, monkeypatch)  # the tick is inside it, with line 1 and 2
    waits = waits_of(r, monkeypatch)
    try:
        r._tree_began -= 58.0                            # inside it for far longer than the bound
        w.log.post("person", "SOV", "how is the front?")
        result = r.chat_turn()
        assert [s.message.to for s in result.sent] == ["person"]
        assert "pages have: line 0." in r.chat_session.prompts[-1]
        assert waits == []                               # the prompt waited for nothing
        assert "tree_wait_s" in _marks(r, "chat_reply")[0]["stages"]
        assert any("a pass has been on its way for" in line
                   and "does not wait for the lines held back" in line for line in said)
        assert not any("were not passed within" in line for line in said)
    finally:
        sight.gate.set()
        ticker.join(30)
        r.close()
    assert sight.batches() == [["line 0"], ["line 1", "line 2"]]


def test_1173_a_prompt_waits_for_the_pass_that_carries_the_lines_held_back(tmp_path, monkeypatch):
    """The pass that takes the held-back lines is being made when the person's turn builds its
    prompt. The prompt waits for it to end; nothing is asked for, the pass is on already."""
    said: list[str] = []
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"), log=said.append)
    patient(monkeypatch)
    ticker = carrying_pass(r, news, sight, monkeypatch)
    waits, real_wait = threading.Event(), r._tree_cv.wait

    def wait(timeout=None):
        waits.set()
        return real_wait(timeout)

    def opener():
        waits.wait(60)                                   # the prompt is waiting for the pass
        time.sleep(0.4)
        sight.gate.set()

    monkeypatch.setattr(r._tree_cv, "wait", wait)
    opening = threading.Thread(target=opener, daemon=True)
    opening.start()
    try:
        w.log.post("person", "SOV", "how is the front?")
        result = r.chat_turn()
        assert [s.message.to for s in result.sent] == ["person"]
        assert "pages have: line 0, line 1, line 2." in r.chat_session.prompts[-1]
        assert r._tree_asked == 0 and sight.made_by[-1].name == "tree-pass-SOV"
        # it waited (the pass was let go 0.4 s after its wait began), and the wait ended with
        # the pass and not at its bound: the log has no line of a late pass
        assert waits.is_set() and _marks(r, "chat_reply")[0]["stages"]["tree_wait_s"] >= 0.3
        assert not [line for line in said if "world tree:" in line]
    finally:
        sight.gate.set()
        opening.join(30)
        ticker.join(30)
        r.close()


def test_1173_a_pass_of_lines_that_were_never_held_back_is_not_waited_for(tmp_path, monkeypatch):
    """As before there was a pace: a prompt built while the tick passes the lines it has just
    read reads the pages as they are."""
    said: list[str] = []
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"), log=said.append)
    sight.gate = threading.Event()                       # the pass stays in the sight until it opens
    ticker = threading.Thread(target=tick, args=(r, news, "line 0"), daemon=True)
    ticker.start()
    try:
        assert sight.entered.wait(60)
        waits = waits_of(r, monkeypatch)
        w.log.post("person", "SOV", "how is the front?")
        result = r.chat_turn()
        assert [s.message.to for s in result.sent] == ["person"]
        assert "pages have: nothing." in r.chat_session.prompts[-1]
        assert waits == []                               # the prompt waited for nothing
        assert "tree_wait_s" in _marks(r, "chat_reply")[0]["stages"]
        assert r._tree_asked == 0 and not [line for line in said if "world tree:" in line]
    finally:
        sight.gate.set()
        ticker.join(30)
        r.close()
    assert sight.batches() == [["line 0"]]


def test_1173_with_no_line_held_back_nothing_is_asked_for_and_the_prompt_waits_for_nothing(
        tmp_path, monkeypatch):
    """The tick has passed every line it read and does not come again. A line from the person
    must not wait for it: there is nothing its pass would add."""
    said: list[str] = []
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"), log=said.append)
    ticked, idle = threading.Event(), threading.Event()
    ticker = threading.Thread(target=lambda: (tick(r, news, "line 0"), ticked.set(), idle.wait(60)),
                              daemon=True)
    ticker.start()
    try:
        # The tick has returned, its own chat turn behind it. This waited for the pass to show
        # once, which it does in the middle of the tick: a line posted then had two turns, the
        # tick's and this test's, and the tick's answered it (#1266).
        assert ticked.wait(60) and sight.batches() == [["line 0"]] and not r.kick.is_set()
        hold_back(monkeypatch)
        passes = len(sight.passes)
        waits = waits_of(r, monkeypatch)
        w.log.post("person", "SOV", "how is the front?")
        result = r.chat_turn()                           # this thread: not the tick's, which is alive
        assert [s.message.to for s in result.sent] == ["person"]
        assert "pages have: line 0." in r.chat_session.prompts[-1]
        assert waits == []                               # the prompt waited for nothing
        assert "tree_wait_s" in _marks(r, "chat_reply")[0]["stages"]
        assert r._tree_asked == 0 and not r.kick.is_set() and len(sight.passes) == passes
        assert not [line for line in said if "world tree:" in line]
    finally:
        idle.set()
        ticker.join(30)
        r.close()


def test_1173_the_lines_the_tick_reads_while_a_turn_takes_its_looks_are_in_its_prompt(
        tmp_path, monkeypatch):
    """The tick goes on reading the log while a chat turn takes its looks, and holds what it
    reads back. Those lines are in the turn's prompt, as they were before there was a pace:
    the prompt asks for what is held back when it is built."""
    w, r, news, sight = world(tmp_path, monkeypatch)
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    r.tree_now()                                         # as chat_turn does for a line from the person
    assert r._tree_asked == 0                            # no line was held back: nothing asked for
    tick(r, news, "line 1")
    tick(r, news, "line 2")
    assert sight.batches() == [["line 0"]]               # held back, tick after tick
    assert "pages have: line 0, line 1, line 2." in r._tree_text("chat")
    assert sight.batches() == [["line 0"], ["line 1", "line 2"]] and r._tree_asked == 1
    passes = len(sight.passes)
    assert "pages have: line 0, line 1, line 2." in r._tree_text("chat")
    assert len(sight.passes) == passes and r._tree_asked == 1     # nothing held back: no pass, no ask


def test_1173_a_responder_that_is_closing_does_not_wait(tmp_path, monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    ticker, held, idle = two_ticks_then_idle(r, news, sight, monkeypatch)
    try:
        assert held()
        waits = waits_of(r, monkeypatch)
        r._stopping.set()
        r.tree_now()
        assert r._tree_asked == 1                        # asked for, and no tick comes
        text = r._tree_text("chat")
        assert waits == []                               # closing: it waited for nothing
        assert "pages have: line 0." in text
    finally:
        idle.set()
        ticker.join(30)
        r.close()


# --- an urgent wake ---------------------------------------------------------------------------------


def lost_kiev(r):
    """The fast path's wake for a core state lost: urgent."""
    r.perception.feed([evt("GER", "SOV", 27, "Kiev"), ctl(400, "GER", "SOV")])
    return r.fast_wake(r.perception.take())


def test_1173_an_urgent_wake_makes_the_held_back_pass_before_the_plan_job_reads_the_tree(
        tmp_path, monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    tick(r, news, "line 1")
    assert sight.batches() == [["line 0"]]
    woke = lost_kiev(r)
    assert [a.kind for a in woke] == ["core_lost", "control"] and r.kick.is_set()
    assert r._tree_asked == 1                            # asked for with the wake, not later
    r.run_pending_job()
    prompt = r.plan_session.prompts[-1]
    assert "GER took Kiev" in prompt and "pages have: line 0, line 1." in prompt
    assert sight.batches() == [["line 0"], ["line 1"]]


def test_1173_a_wake_that_is_not_urgent_does_not_bring_the_pass_on_and_its_prompt_has_the_lines(
        tmp_path, monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    tick(r, news, "line 1")
    r.perception.feed([ctl(402, "GER", "SOV")])          # a state that is not a core: a wake, not urgent
    woke = r.fast_wake(r.perception.take())
    assert [a.kind for a in woke] == ["control"] and r._urgent == []
    assert r._tree_asked == 0 and sight.batches() == [["line 0"]]    # the wake asked for nothing
    r.run_pending_job()
    assert "pages have: line 0, line 1." in r.plan_session.prompts[-1]    # its prompt did
    assert sight.batches() == [["line 0"], ["line 1"]] and r._tree_asked == 1


def test_1173_a_prompt_built_on_another_thread_waits_for_the_tick_to_pass_the_lines_held_back(
        tmp_path, monkeypatch):
    """Any turn: here the plan job of a wake that is not urgent, which asked for nothing."""
    w, r, news, sight = world(tmp_path, monkeypatch)
    patient(monkeypatch)
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    news.pending = ["line 1"]
    loop = Loop(r)                                       # the tick on its own thread
    try:
        assert _wait_for(lambda: not news.pending)
        time.sleep(0.3)
        assert sight.batches() == [["line 0"]]
        r.perception.feed([ctl(402, "GER", "SOV")])
        r.fast_wake(r.perception.take())
        assert r._tree_asked == 0
        r.run_pending_job()                              # this thread: the prompt asks, and waits
        assert "pages have: line 0, line 1." in r.plan_session.prompts[-1]
        # the tick had the pass made, in the pass's own thread (#1526): not this one
        assert sight.made_by[-1].name == "tree-pass-SOV"
        assert sight.made_by[-1] is not threading.current_thread()
    finally:
        loop.close()


def test_1173_a_wake_on_the_fast_path_thread_waits_for_the_tick_to_make_the_pass(tmp_path,
                                                                                 monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    patient(monkeypatch)
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    news.pending = ["line 1"]
    loop = Loop(r)                                       # the tick on its own thread
    try:
        assert _wait_for(lambda: not news.pending)
        time.sleep(0.3)
        assert sight.batches() == [["line 0"]]
        lost_kiev(r)                                     # this thread, as the wakes thread does
        r.run_pending_job()                              # and the turn it starts, on this thread too
        assert "pages have: line 0, line 1." in r.plan_session.prompts[-1]
        # the tick had the pass made, in the pass's own thread (#1526): not this one
        assert sight.made_by[-1].name == "tree-pass-SOV"
        assert sight.made_by[-1] is not threading.current_thread()
    finally:
        loop.close()


def test_1173_the_urgent_lane_reads_the_tree_after_the_pass_its_wake_asked_for(tmp_path, monkeypatch):
    from test_481_clock_hold import FakeGame
    from test_647_urgent_hold import paced
    from test_baked_chat import AlwaysLive

    game = FakeGame()
    urgent_hold = paced(game, tmp_path)
    urgent_hold.name = "sov-urgent"
    w, r, news, sight = world(
        tmp_path, monkeypatch, plan=lambda text, session, **_: {"rules": [], "summary": "held"},
        live=AlwaysLive(), clock_hold=paced(game, tmp_path), urgent_hold=urgent_hold)
    r.urgent_session.host = r.urgent_host
    try:
        tick(r, news, "line 0")
        hold_back(monkeypatch)
        tick(r, news, "line 1")
        assert sight.batches() == [["line 0"]]
        r.fast_wake([WAR])
        assert game.paused                               # the lane holds the game for its turn
        r.urgent.run_pending()
        prompt = r.urgent_session.prompts[-1]
        assert "GER declared war on SOV" in prompt and "pages have: line 0, line 1." in prompt
        assert sight.batches() == [["line 0"], ["line 1"]]
    finally:
        r.close()


def test_1173_an_urgent_wake_the_tick_finds_while_its_pass_is_held_back_brings_the_pass_on(
        tmp_path, monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch)
    sight.tree_alerts = []
    tick(r, news, "line 0")
    hold_back(monkeypatch)
    sight.tree_alerts = [WAR]                            # a save's build found it meanwhile
    out = tick(r, news, "line 1")
    assert [a.ident for a in out["woke"]] == [WAR.ident]
    # no turn ran inside this tick (one that had would have made the pass for its own prompt)
    assert out["speak"] is None and out["chat"] is None
    assert sight.batches() == [["line 0"]] and r.kick.is_set()       # asked for; the next tick is now
    tick(r, news)
    assert sight.batches() == [["line 0"], ["line 1"]]
