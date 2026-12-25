"""The fast perception path (perception.py): the held-handle tail, coalescing, priority lanes with
counted drops, the situation since the last look, tier A as a diff, fog, and its wiring into the
responder (fast wakes from their own thread, the throttled tree pass, no double evt/ctl alerts)."""

from __future__ import annotations

import os
import time

from hoi4_harness import perception as P
from hoi4_harness.alerts import NOTE, URGENT, WAKE

STAMP = "[22:03:31][1941.06.22.{h:02d}]: "


def line(body: str, hour: int = 4) -> str:
    return STAMP.format(h=hour) + "LLMB|v5|" + body


def ctl(state: int, to: str, frm: str, hour: int = 4, owner: str | None = None) -> str:
    return line(f"ctl|state={state}|to={to}|from={frm}|owner={owner or frm}", hour)


def evt(a: str, b: str, kind: int, detail: str = "0", hour: int = 4) -> str:
    return line(f"evt|tag={a}|other={b}|kind={kind}|detail={detail}", hour)


def sov(**kw) -> P.Perception:
    return P.Perception(None, "SOV", interest=lambda: {"SOV", "ENG"}, **kw)


# --- the tail -----------------------------------------------------------------------------------


def test_the_tail_reads_only_what_is_new_and_waits_for_a_partial_line(tmp_path):
    log = tmp_path / "game.log"
    log.write_bytes(b"[x][1941.1.1.1]: old line LLMB|v5|ctl|state=1|to=A|from=B\n")
    tail = P.LogTail(log)                                   # from the end: old lines are not news
    assert tail.read() == []
    with log.open("ab") as fh:
        fh.write(b"[x][1941.1.1.2]: engine noise\n[x][1941.1.1.2]: LLMB|v5|ctl|state=2|to=A|fr")
    assert tail.read() == []                                # the mod line is still being written
    with log.open("ab") as fh:
        fh.write(b"om=B\n")
    assert tail.read() == [b"[x][1941.1.1.2]: LLMB|v5|ctl|state=2|to=A|from=B"]
    assert tail.read() == []
    read_before = tail.bytes_read
    with log.open("ab") as fh:
        fh.write(b"[x][1941.1.1.3]: LLMB|v5|ctl|state=3|to=A|from=B\n")
    assert len(tail.read()) == 1 and tail.bytes_read - read_before == len(
        b"[x][1941.1.1.3]: LLMB|v5|ctl|state=3|to=A|from=B\n")     # no re-scan of the old bytes
    tail.close()


def test_the_tail_starts_over_on_a_truncated_or_replaced_log(tmp_path):
    log = tmp_path / "game.log"
    log.write_bytes(b"[a][1941.1.1.1]: head of the first session\n")
    tail = P.LogTail(log)
    log.write_bytes(b"[b][1936.1.1.1]: LLMB|v5|boot|tag=SOV\n")   # the game restarted: a new log
    assert tail.read() == [b"[b][1936.1.1.1]: LLMB|v5|boot|tag=SOV"] and tail.restarts == 1
    tail.close()


def test_the_held_handle_never_blocks_the_game_deleting_its_log(tmp_path):
    log = tmp_path / "game.log"
    log.write_bytes(b"[a][1941.1.1.1]: x\n")
    tail = P.LogTail(log)
    os.remove(log)                     # Windows: fails with Python's own open() held (no share delete)
    assert tail.read() == []
    log.write_bytes(b"[b][1941.1.1.1]: LLMB|v5|boot|tag=SOV\n")
    assert tail.read() == [b"[b][1941.1.1.1]: LLMB|v5|boot|tag=SOV"]
    tail.close()


# --- coalescing and lanes --------------------------------------------------------------------------


def test_a_pocket_collapsing_is_one_alert_with_every_state_and_the_core_loss_first():
    p = sov()
    lines = [ctl(100 + n, "GER", "SOV") for n in range(14)]
    lines += [evt("GER", "SOV", 27, detail=name) for name in ("Kiev", "Odessa")]
    lines += [ctl(900, "ITA", "ETH")]                       # nobody we care about: not an alert
    alerts = p.feed(lines)
    assert [(a.kind, a.severity) for a in alerts] == [("core_lost", URGENT), ("control", WAKE)]
    assert alerts[0].text == "GER took Kiev, Odessa - your core states"
    assert alerts[1].text.startswith("lost 14 states to GER: 100, 101,") and "and 2 more" in alerts[1].text
    assert alerts[1].ident == "ctl|SOV|GER|" + ",".join(str(100 + n) for n in range(14))
    assert p.wakeup.is_set() and p.urgent.is_set()


def test_priority_lanes_order_war_capitulation_and_relations():
    p = sov()
    got = p.feed([evt("GER", "SOV", 1), evt("ENG", "GER", 2), evt("ITA", "ENG", 25),
                  evt("GER", "POL", 1), evt("JAP", "CHI", 21), evt("GER", "SOV", 30, "Crimea")])
    kinds = [(a.severity, a.text) for a in got]
    assert kinds[:3] == [(URGENT, "war: GER declared war on SOV"),
                         (URGENT, "war: ENG capitulated (GER on the other side)"),
                         (URGENT, "GER landed by sea in your state Crimea")]
    assert (WAKE, "ITA joined ENG's faction") in kinds
    assert not any("POL" in t or "CHI" in t for _s, t in kinds)   # wars of strangers: no alert
    taken = p.take()
    assert [a.severity for a in taken] == sorted((a.severity for a in taken), reverse=True)


def test_a_full_lane_drops_the_oldest_and_says_so_and_urgent_is_never_dropped():
    p = sov(bound={"urgent": 2, "wake": 2, "note": 2})
    for n in range(5):
        p.feed([ctl(200 + n, "SOV", "GER", hour=n + 1)])     # five batches of 'took a state'
    for n in range(4):
        p.feed([evt("GER", "SOV", 27, detail=f"core{n}", hour=n + 6)])
    # A 27 that ends a batch waits for its ctl in the next one (#400 review); nothing comes, so
    # the last one is read once its hold is over.
    p._clock = lambda: 1e12
    p.feed([])
    assert p.stats.dropped == {"urgent": 0, "wake": 3, "note": 0}
    assert p.stats.merged_urgent == 2
    taken = p.take()
    assert taken[0].kind == "perception_dropped" and taken[0].severity == NOTE
    assert "3 wake alert(s)" in taken[0].text
    assert [a.severity for a in taken[1:3]] == [URGENT, URGENT]
    assert taken[2].text.endswith("; and more")               # the overflow, merged, not lost
    assert [a.text for a in taken[3:]] == ["took 1 state from GER: 203", "took 1 state from GER: 204"]
    assert p.take() == []                                       # the drop is reported once


# --- the situation -----------------------------------------------------------------------------------


def test_the_situation_counts_game_hours_and_own_numbers_since_the_last_look():
    p = sov()
    p.feed([line("state|tag=SOV|pp=121.3|stab=76.9|ws=64.7|mp_k=738.6|cstates=40", hour=1)])
    p.mark("plan")
    p.feed([ctl(300, "GER", "SOV", hour=20), evt("GER", "SOV", 27, "Minsk", hour=20),
            line("state|tag=SOV|pp=99|stab=70|ws=64.7|mp_k=700|cstates=39", hour=24)])
    text = p.situation_text("plan")
    assert text.startswith("Situation now 1941-06-22 24:00 (+23 game hours since 1941-06-22 01:00):")
    lines = text.splitlines()
    assert "GER took Minsk - your core state" in lines[1]          # urgent first
    assert "lost 1 state to GER: 300 (yours)" in lines[2]
    assert lines[-1] == ("Your numbers: political power 121 -> 99; stability 77% -> 70%; "
                         "manpower pool 739k -> 700k; "
                         "states controlled 40 -> 39")
    assert p.situation_text("chat").count("\n- ") == 2              # chat never looked: all of it
    p.mark("plan")
    assert p.situation_text("plan").endswith("nothing changed.")


def test_the_situation_never_shows_a_foreign_number():
    """Fog: the war line's enemy division count and the intel buckets are foreign numbers the
    tree bands through fog.py; the fast path does not read them at all."""
    p = sov()
    p.feed([line("state|tag=SOV|pp=121|stab=76|ws=64|mp_k=738|cstates=40"),
            line("war|tag=SOV|enemy=GER|divs=546|border=1|surr=37"),
            line("intelb|tag=SOV|of=GER|civ=4|army=7|navy=1|air=3"),
            line("state|tag=GER|pp=959.695|stab=100|ws=100|mp_k=3301|cstates=691"),
            ctl(301, "GER", "SOV"), evt("GER", "SOV", 1)])
    text = p.situation_text("plan") + "".join(a.text for a in p.take())
    for secret in ("546", "37", "959", "3301", "691"):
        assert secret not in text, secret


# --- tier A as a diff --------------------------------------------------------------------------------


INDEX = "# SOV\nNOW 1941-06-22\n## Top bar\nPP 121\n## Front\nKiev held\n## News\nnothing\n"


def test_tier_a_goes_whole_once_then_only_its_changed_sections_to_the_same_session():
    diff = P.TierDiff()
    assert diff.push("plan", INDEX, session_id=("s", 1)) == INDEX
    again = INDEX.replace("Kiev held", "Kiev lost")
    out = diff.push("plan", again, session_id=("s", 1))
    assert "Kiev lost" in out and "PP 121" not in out and "Top bar" in out.splitlines()[0]
    assert diff.push("plan", again, session_id=("s", 1)).startswith("Tier A: nothing changed")
    assert diff.push("plan", again, session_id=("s", 2)) == again        # a new process: whole
    assert diff.push("chat", again, session_id=None) == again            # not known alive: whole


# --- in the responder ----------------------------------------------------------------------------------


def _world(tmp_path, monkeypatch):
    from test_baked_chat import News, World

    return World(tmp_path, monkeypatch, person="GER", llm=()), News()


def test_a_fast_wake_queues_the_plan_job_while_the_tick_never_runs(tmp_path, monkeypatch):
    w, news = _world(tmp_path, monkeypatch)
    p = P.Perception(None, "SOV")
    r = w.responder("SOV", news=news, perception=p)
    r.perception.set_interest(r.interest)
    # The mod's order: the 27, then its ctl (a 27 that ends a batch waits for the next, #400).
    p.feed([evt("GER", "SOV", 27, "Kiev"), ctl(400, "GER", "SOV")])
    woke = r.fast_wake(p.take())
    assert [a.kind for a in woke] == ["core_lost", "control"]
    assert r._job is not None and "GER took Kiev - your core state" in r._job.reasons[0]
    assert r.kick.is_set() and [a.kind for a in r._urgent] == ["core_lost"]
    out = r.tick()                                   # the tick's speak-first turn takes them
    assert out["speak"] is not None and r._urgent == []
    assert "GER took Kiev" in r.speak_session.prompts[-1]       # its own session (#323)
    assert "Situation now 1941-06-22 04:00" in r.speak_session.prompts[-1]


def test_with_the_fast_path_the_tick_does_not_alert_evt_and_ctl_twice(tmp_path, monkeypatch):
    w, news = _world(tmp_path, monkeypatch)
    r = w.responder("SOV", news=news, perception=P.Perception(None, "SOV"))
    news.pending = [ctl(401, "GER", "SOV"), evt("GER", "SOV", 1)]
    assert r.tick()["woke"] == []
    w2, news2 = _world(tmp_path / "old", monkeypatch)
    old = w2.responder("SOV", news=news2)
    news2.pending = list(news.lines)
    assert {a.kind for a in old.tick()["woke"]} == {"control", "relations"}


def test_the_tree_pass_is_throttled_but_no_line_is_skipped(tmp_path, monkeypatch):
    from types import SimpleNamespace

    w, news = _world(tmp_path, monkeypatch)
    passes: list[list[str]] = []
    sight = SimpleNamespace(on_log_lines=lambda lines: passes.append(list(lines)) or [],
                            watch=SimpleNamespace(news=list), tree=None, lookup=None)
    r = w.responder("SOV", news=news, sight=sight, perception=P.Perception(None, "SOV"))
    for n in range(3):
        news.pending = [f"line {n}"]
        r.tick()
    assert passes == [["line 0"]]                    # within TREE_MIN_S: lines held, not dropped
    r._tree_at -= 10
    news.pending = ["line 3"]
    r.tick()
    assert passes[-1] == ["line 1", "line 2", "line 3"]


def test_the_plan_job_reasons_are_bounded_and_the_rest_counted(tmp_path, monkeypatch):
    from hoi4_harness.responder import MAX_REASONS

    w, news = _world(tmp_path, monkeypatch)
    r = w.responder("SOV", news=news)
    for n in range(MAX_REASONS + 5):
        r.queue_plan(f"reason {n}")
    assert len(r._job.reasons) == MAX_REASONS and r._job.more == 5
    r.run_pending_job()
    assert "and 5 more wakes while this turn was queued" in r.plan_session.prompts[-1]


def test_the_perception_thread_wakes_the_consumer_within_a_game_hour(tmp_path, monkeypatch):
    """The threads end to end: a line appended to game.log queues the plan job without a tick."""
    w, news = _world(tmp_path, monkeypatch)
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")
    r = w.responder("SOV", news=news, perception=P.Perception(log, "SOV"))
    r.start_perception()
    try:
        time.sleep(0.1)
        with log.open("a", encoding="utf-8") as fh:
            fh.write(ctl(402, "GER", "SOV") + "\n")
        written = time.perf_counter()
        while r._job is None and time.perf_counter() - written < 5:
            time.sleep(0.005)
        assert r._job is not None and "lost 1 state to GER: 402" in r._job.reasons[0]
    finally:
        r.close()


# --- review fixes: tier A reaches the model whole, and only a process that has it gets a diff -------


def _tree_world(tmp_path, monkeypatch, index=INDEX):
    from types import SimpleNamespace

    w, news = _world(tmp_path, monkeypatch)
    state = {"index": index}
    tree = SimpleNamespace(index_text=lambda role: state["index"], changes_since=lambda role: "",
                           mark_read=lambda role: None)
    sight = SimpleNamespace(on_log_lines=lambda lines: [], watch=SimpleNamespace(news=list), tree=tree,
                            lookup=None)
    r = w.responder("SOV", news=news, sight=sight, perception=P.Perception(None, "SOV"))
    for s in (r.chat_session, r.plan_session, r.speak_session):
        s.alive, s.starts = True, 1
    return r, state


def test_the_first_prompt_to_a_live_session_carries_tier_a_whole(tmp_path, monkeypatch):
    """The prompt used to build the tree text twice (once to test it, once to send it): the
    second call was already a diff, so a live session got 'nothing changed' and never tier A."""
    r, state = _tree_world(tmp_path, monkeypatch)
    r.queue_plan("first look")
    r.run_pending_job()
    assert "Kiev held" in r.plan_session.prompts[-1]
    assert "Tier A: nothing changed" not in r.plan_session.prompts[-1]
    state["index"] = INDEX.replace("Kiev held", "Kiev lost")
    r.queue_plan("second look")
    r.run_pending_job()
    second = r.plan_session.prompts[-1]
    assert "Kiev lost" in second and "PP 121" not in second           # now a diff, to the same process
    r.speak_turn(["something"])
    assert "PP 121" in r.speak_session.prompts[-1]                   # the speak session (#323): whole


def test_a_session_about_to_rebuild_gets_tier_a_whole(tmp_path, monkeypatch):
    r, state = _tree_world(tmp_path, monkeypatch)
    r.queue_plan("first look")
    r.run_pending_job()
    r.plan_session._month_stale = "1941-06 -> 1941-07"               # rebuilds at its next ask
    r.queue_plan("second look")
    r.run_pending_job()
    assert "PP 121" in r.plan_session.prompts[-1]
    r.plan_session._month_stale = None
    r.plan_session.needs_rebuild = lambda: True                       # a full context, likewise
    r.queue_plan("third look")
    r.run_pending_job()
    assert "PP 121" in r.plan_session.prompts[-1]


def test_a_diff_that_reached_a_restarted_process_sends_tier_a_whole_next(tmp_path, monkeypatch):
    r, state = _tree_world(tmp_path, monkeypatch)
    r.queue_plan("first look")
    r.run_pending_job()
    real = r.plan_session.script

    def restarts(text, session, **kw):
        session.starts += 1                                            # the process died and came back
        return real(text, session, **kw)

    r.plan_session.script = restarts
    r.queue_plan("second look")
    r.run_pending_job()
    assert "PP 121" not in r.plan_session.prompts[-1]                 # a diff, but it went astray
    r.plan_session.script = real
    r.queue_plan("third look")
    r.run_pending_job()
    assert "PP 121" in r.plan_session.prompts[-1]                     # so the next one is whole


def test_a_turn_that_started_its_process_lets_the_next_prompt_be_a_diff(tmp_path, monkeypatch):
    r, state = _tree_world(tmp_path, monkeypatch)
    r.plan_session.alive, r.plan_session.starts = False, 0
    real = r.plan_session.script

    def starts(text, session, **kw):
        session.alive, session.starts = True, session.starts + 1
        return real(text, session, **kw)

    r.plan_session.script = starts
    r.queue_plan("first look")
    r.run_pending_job()
    assert "PP 121" in r.plan_session.prompts[-1]
    r.plan_session.script = real
    r.queue_plan("second look")
    r.run_pending_job()
    assert r.plan_session.prompts[-1].count("Tier A: nothing changed") == 1


def test_a_state_we_own_changing_hands_between_others_is_ours():
    p = sov()
    alerts = p.feed([ctl(219, "ROM", "GER", owner="SOV")])
    assert [a.text for a in alerts] == ["ROM took 1 state you own from GER: 219"]
    assert p.lanes.pending()["wake"] == 1
