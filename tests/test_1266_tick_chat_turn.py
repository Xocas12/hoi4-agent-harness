"""#1266: a line posted while a tick is on its way has two chat turns in a test that asks for one.

``test_1173_with_no_line_held_back_nothing_is_asked_for_and_the_prompt_waits_for_nothing``
failed in CI now and then: its ``chat_turn()`` sent nothing (``[] == ['person']``).

A tick ends with a chat turn of its own on a responder that has no chat thread. That test
ran a tick on another thread and went on as soon as the tick's tree pass showed, which is in
the middle of the tick. On a busy machine it posted the person's line and asked for a chat
turn while the tick was still on its way to its own. Both turns saw the line. The tick's turn
answered it; the test's turn said the same again and that line was dropped as a repeat.

The responder is not at fault. The person was answered once, and nothing outside a test
calls ``chat_turn`` beside a tick: a responder's chat turns are made either by its chat
thread or by its tick (``_chat_threaded``). The test was: it now waits until the tick has
returned. Here the order that CI met is forced, so that it is what the comment says it is.
"""

from __future__ import annotations

import threading

from test_1173_tree_pace import _answer, hold_back, tick, world


def test_1266_a_line_posted_while_a_tick_is_on_its_way_is_answered_by_the_tick_and_only_once(
        tmp_path, monkeypatch):
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"))
    assert not r._chat_threaded()                        # no chat thread: the tick makes the turns
    passed, go, ticked, in_looks = (threading.Event() for _ in range(4))
    probe_ops, look_first = r.probe_ops, r._look_first
    out: dict = {}

    def after_the_pass():
        # a step of the tick between its tree pass and its own chat turn
        passed.set()
        go.wait(60)
        return probe_ops()

    def looks(*args, **kwargs):
        if threading.current_thread() is outside:
            in_looks.set()                               # this turn has the line; it is held here
            ticked.wait(60)                              # until the tick, and its turn, are over
        return look_first(*args, **kwargs)

    monkeypatch.setattr(r, "probe_ops", after_the_pass)
    monkeypatch.setattr(r, "_look_first", looks)
    ticker = threading.Thread(target=lambda: (out.update(tick=tick(r, news, "line 0")), ticked.set()),
                              daemon=True)
    outside = threading.Thread(target=lambda: out.update(turn=r.chat_turn()), daemon=True)
    ticker.start()
    try:
        assert passed.wait(60) and not ticked.is_set()   # the tick is on its way
        # ... and what the test waited for was true already: the pass shows, nothing is asked
        assert sight.batches() == [["line 0"]] and not r.kick.is_set()
        hold_back(monkeypatch)
        w.log.post("person", "SOV", "how is the front?")
        outside.start()                                  # the chat turn the test asked for
        assert in_looks.wait(60)                         # it has seen the person's line
        go.set()                                         # the tick goes on, to its own chat turn
        ticker.join(60)
        outside.join(60)
        assert not ticker.is_alive() and not outside.is_alive()

        # the tick's turn answered the person
        assert [s.message.to for s in out["tick"]["chat"].sent] == ["person"]
        # the turn that was asked for beside it sent nothing: what CI saw as [] == ['person']
        assert out["turn"] is not None and out["turn"].sent == []
        # and the person has one answer
        assert [m.text for m in w.log.messages() if m.frm == "SOV" and m.to == "person"] == [
            "the front holds"]
    finally:
        go.set()
        ticked.set()
        ticker.join(30)
        if outside.ident is not None:
            outside.join(30)
        r.close()


def test_1266_a_chat_turn_asked_for_after_the_tick_has_returned_is_the_only_one(tmp_path, monkeypatch):
    """What the tests of the tree's pace do now: the tick has returned before the line is
    posted, so its own chat turn found nothing, and the turn asked for answers."""
    w, r, news, sight = world(tmp_path, monkeypatch, chat=_answer("the front holds"))
    ticked, idle = threading.Event(), threading.Event()
    out: dict = {}
    ticker = threading.Thread(
        target=lambda: (out.update(tick=tick(r, news, "line 0")), ticked.set(), idle.wait(60)),
        daemon=True)
    ticker.start()
    try:
        assert ticked.wait(60) and out["tick"]["chat"] is None       # its turn had no line to answer
        hold_back(monkeypatch)
        w.log.post("person", "SOV", "how is the front?")
        result = r.chat_turn()
        assert [s.message.to for s in result.sent] == ["person"]
        assert [m.text for m in w.log.messages() if m.frm == "SOV" and m.to == "person"] == [
            "the front holds"]
    finally:
        idle.set()
        ticker.join(30)
        r.close()
