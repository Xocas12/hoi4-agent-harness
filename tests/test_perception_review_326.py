"""Review of PR #326 (the fast perception path): what a turn is marked as having read, the tree's
standing alerts across a throttled pass, and tier A cut for the process that really answers."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from hoi4_harness import perception as P
from hoi4_harness.alerts import URGENT, Alert
from test_claude_session import fake, session, tree  # noqa: F401 - fake and tree are fixtures
from test_perception import INDEX, _world, ctl, line

# --- the situation is marked read at the point the prompt showed, not when the turn ends --------------


def test_a_change_filed_while_the_turn_runs_is_still_new_next_prompt():
    p = P.Perception(None, "GER")
    p.feed([line("state|tag=GER|pp=100|stab=80|ws=60|mp_k=900|cstates=20", hour=1)])
    p.feed([ctl(64, "GER", "POL", hour=2)])
    shown = p.situation_text("plan")
    assert "took 1 state from POL: 64" in shown
    # The turn runs; meanwhile POL takes a GER state back and GER's manpower drops.
    p.feed([ctl(11, "POL", "GER", hour=6),
            line("state|tag=GER|pp=100|stab=80|ws=60|mp_k=850|cstates=19", hour=6)])
    p.mark("plan")                                         # the turn ends
    after = p.situation_text("plan")
    assert "lost 1 state to POL: 11" in after, after
    assert "took 1 state from POL: 64" not in after         # that one it did see
    assert "manpower pool 900k -> 850k" in after, after
    assert "nothing changed" not in after
    assert "(+0 game hours" not in after


def test_the_plan_job_marks_only_what_its_prompt_showed(tmp_path, monkeypatch):
    w, news = _world(tmp_path, monkeypatch)
    p = P.Perception(None, "SOV")
    r = w.responder("SOV", news=news, perception=p)
    p.feed([ctl(300, "GER", "SOV", hour=2)])
    real = r.plan_session.script

    def mid_turn(text, s, **kw):
        p.feed([ctl(301, "GER", "SOV", hour=9)])           # filed while the model thinks
        return real(text, s, **kw)

    r.plan_session.script = mid_turn
    r.queue_plan("first look")
    r.run_pending_job()
    assert "300" in r.plan_session.prompts[-1] and "301" not in r.plan_session.prompts[-1]
    r.plan_session.script = real
    r.queue_plan("second look")
    r.run_pending_job()
    second = r.plan_session.prompts[-1]
    assert "lost 1 state to GER: 301" in second, second
    assert "lost 1 state to GER: 300" not in second


def test_the_tree_is_marked_read_at_the_point_its_prompt_showed(tmp_path, monkeypatch):
    w, news = _world(tmp_path, monkeypatch)
    state = {"n": 1}
    marks: list = []
    tree_ = SimpleNamespace(index_text=lambda role: INDEX, changes_since=lambda role: "",
                            read_point=lambda: {"n": state["n"]},
                            mark_read=lambda role, at=None: marks.append((role, at)))
    sight = SimpleNamespace(on_log_lines=lambda lines: [], watch=SimpleNamespace(news=list),
                            tree=tree_, lookup=None)
    r = w.responder("SOV", news=news, sight=sight)
    real = r.plan_session.script

    def mid_turn(text, s, **kw):
        state["n"] = 7                                      # the tree moved on during the turn
        return real(text, s, **kw)

    r.plan_session.script = mid_turn
    r.queue_plan("look")
    r.run_pending_job()
    assert marks == [("plan", {"n": 1})]


# --- a throttled tree pass keeps the standing alerts standing ------------------------------------------


def test_a_throttled_tree_pass_does_not_re_raise_a_standing_pocket(tmp_path, monkeypatch):
    w, news = _world(tmp_path, monkeypatch)
    pocket = Alert("pocket", URGENT, "SOV", "pocket forming at Kiev", "1941-06-22", key="pocket|X")
    sight = SimpleNamespace(on_log_lines=lambda lines: [pocket], watch=SimpleNamespace(news=list),
                            tree=None, lookup=None)
    r = w.responder("SOV", news=news, sight=sight, perception=P.Perception(None, "SOV"))
    fresh = []
    for n in range(4):
        if n == 2:
            r._tree_at -= 10                                # a real pass again, after the throttle
        fresh.append([a.ident for a in r._new_standing(r._tree_pass([f"line {n}"]))])
    assert fresh == [["pocket|X"], [], [], []]


# --- tier A goes to the process it was cut for ------------------------------------------------------


def test_a_month_change_while_the_plan_prompt_is_built_does_not_hand_a_new_process_a_diff(
        fake, tree, tmp_path, monkeypatch):  # noqa: F811
    w, news = _world(tmp_path, monkeypatch)
    tree_ = SimpleNamespace(index_text=lambda role: INDEX, changes_since=lambda role: "",
                            mark_read=lambda role: None)
    sight = SimpleNamespace(on_log_lines=lambda lines: [], watch=SimpleNamespace(news=list),
                            tree=tree_, lookup=None)
    r = w.responder("SOV", news=news, sight=sight, perception=P.Perception(None, "SOV"))
    said: list[str] = []
    s = session(fake, tree, log=said.append, label="SOV plan")
    r.plan_session = s
    try:
        s.new_month("1941-06")
        r.queue_plan("first look")
        r.run_pending_job()                                 # starts process 1 with tier A whole
        assert s.starts == 1 and "PP 121" in r.turns[-1]["prompt"]
        built = r._tree_text

        def then_the_month_turns(role):
            text = built(role)                              # a diff, keyed to process 1
            tick = threading.Thread(target=s.new_month, args=("1941-07",))
            tick.start()
            tick.join(10)                                   # the tick thread, between build and ask
            return text

        monkeypatch.setattr(r, "_tree_text", then_the_month_turns)
        r.queue_plan("second look")
        r.run_pending_job()
        prompt = r.turns[-1]["prompt"]
        assert "Tier A: nothing changed" in prompt
        assert s.starts == 1, said                          # the process that has tier A answered
        monkeypatch.setattr(r, "_tree_text", built)
        r.queue_plan("third look")
        r.run_pending_job()                                 # the month's rebuild, before this turn
        assert s.starts == 2 and "PP 121" in r.turns[-1]["prompt"], said
    finally:
        s.close()
