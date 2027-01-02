"""#1642: one run of the alert detectors at a time, and no save waits for the last one's alerts.

In the play session the detectors run on one thread per tree, one build at a time in the order
the builds were written. A build returns with its sections on disk whatever the detectors do.
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import alerts as A
from hoi4_harness import baked, heavy, readings, responder
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness import world_public as WP
from hoi4_harness.baked import GameSight
from hoi4_harness.responder import Responder
from test_1492_pages_after import _wait, pages, trees  # noqa: F401 - fixtures
from test_1526_tick_off_the_pass import Build
from test_1632_sections_before_alerts import _shown, detectors  # noqa: F401 - fixture
from test_baked_chat import News, World, quiet


def _say(text, key=None, severity=A.WAKE):
    return A.Alert("t", severity, "GER", text, "1942-04-05", key or text)


@pytest.fixture
def tree(tmp_path, pages, trees, monkeypatch):  # noqa: F811
    # (a detector held open here keeps the heavy turn, and a build would wait 20 s for it)
    monkeypatch.setenv(heavy.ENV, "0")
    made = WF.WorldFile(tmp_path / "tree", "GER", "HAI", pages="after", alerts="after")
    trees.append(made)
    return made


def _held(detectors, per_run):  # noqa: F811
    """A detector whose first run waits for ``gate``; (gate, began, contexts, most runs at once)."""
    gate, began, seen, busy, most = threading.Event(), threading.Event(), [], [], [0]

    def look(prev, ctx):
        busy.append(1)
        most[0] = max(most[0], len(busy))
        seen.append((prev, ctx))
        n = len(seen)
        began.set()
        if n == 1:
            gate.wait(20)
        time.sleep(0.02)
        busy.pop()
        return per_run(n)

    detectors.append(("held", look))
    return gate, began, seen, most


def test_1642_a_build_returns_while_the_last_ones_detectors_run(tmp_path, tree, detectors):  # noqa: F811
    gate, began, seen, _ = _held(detectors, lambda n: [])
    tree.refresh()
    assert began.wait(10)
    at = time.time()
    report = tree.refresh()                     # the next save
    assert time.time() - at < 10 and not gate.is_set() and len(seen) == 1
    assert f"build {report.generation} " in (tmp_path / "tree" / WF.INDEX).read_text(encoding="utf-8")
    assert not tree.alerts_done()
    gate.set()
    assert tree.alerts_done(10)


def test_1642_builds_of_two_threads_have_one_run_at_a_time_in_order(tree, detectors):  # noqa: F811
    gate, began, seen, most = _held(detectors, lambda n: [])
    tree.refresh()
    assert began.wait(10)
    threads = [threading.Thread(target=tree.refresh) for _ in range(3)]     # the watch, the log pass
    [t.start() for t in threads]
    [t.join(20) for t in threads]
    gate.set()
    assert tree.alerts_done(20)
    assert most[0] == 1 and len(seen) == 4 and len(tree.alert_runs) == 4
    assert seen[0][0] is None
    assert [p for p, _ in seen[1:]] == [c for _, c in seen[:-1]]        # none left out, none twice


def test_1642_what_only_an_older_build_showed_goes_out_once(tmp_path, tree, detectors):  # noqa: F811
    gate, began, _, _ = _held(detectors, lambda n: [_say("detector says both", "both")]
                              + [_say("detector says brief")] * (n == 1))
    tree.refresh()
    assert began.wait(10)
    tree.refresh()
    gate.set()
    assert tree.alerts_done(10)
    brief = "- ! detector says brief (1942-04-05)"
    assert [a.text for a in tree.alerts] == ["detector says both", "detector says brief"]
    assert _shown(tmp_path).count(brief) == 1
    tree.refresh()
    assert tree.alerts_done(10)
    assert [a.text for a in tree.alerts] == ["detector says both"]
    assert brief not in _shown(tmp_path)


def test_1642_an_alert_no_tick_has_read_stands_through_the_next_run():
    sight = SimpleNamespace(_alerts_lock=threading.Lock(), _alerts_unread={},
                            tree_alerts=[], alerts_kick=None)

    def out(*alerts):
        GameSight._alerts_out(sight, list(alerts))
        return [a.text for a in sight.tree_alerts]

    out(_say("brief"), _say("worse", "k", A.URGENT))
    assert out(_say("calmer", "k")) == ["worse", "brief"]           # two runs between two ticks
    GameSight.alerts_read(sight, sight.tree_alerts)
    assert out(_say("calmer", "k")) == ["calmer"]
    GameSight.alerts_read(sight, sight.tree_alerts)
    assert out() == []


def test_1642_a_run_of_another_campaign_says_nothing(tree, detectors, monkeypatch):  # noqa: F811
    gate, began, _, _ = _held(detectors, lambda n: [_say(f"run {n}")])
    said = []
    tree.alerts_out = lambda alerts: said.append([a.text for a in alerts])
    tree.refresh()
    assert began.wait(10)
    campaign = SimpleNamespace(name="the next one")
    monkeypatch.setattr(W, "CAMPAIGN", campaign)
    monkeypatch.setattr(WF, "begin_tree", lambda out, c=None, **k: SimpleNamespace(
        campaign=c, aside="the old tree", held=False))
    tree.refresh()
    gate.set()
    assert tree.alerts_done(10)
    assert said == [["run 2"]] and [a.text for a in tree.alerts] == ["run 2"]


def test_1642_the_context_has_its_saves_text_before_the_next_save_is_read(tree, detectors):  # noqa: F811
    """A run that comes late compares its own build's save, not the one the readers have by then."""
    gate, began, _, _ = _held(detectors, lambda n: [])
    texts, now = [], ["first save"]
    detectors.append(("texts", lambda prev, ctx: texts.append(ctx.save_text) or []))
    tree._save_text_keyed = lambda path: (None, now[0])
    tree.refresh()
    assert began.wait(10)
    now[0] = "second save"
    tree.refresh()
    now[0] = "third save"
    gate.set()
    assert tree.alerts_done(10)
    assert texts == ["first save", "second save"]


def test_1642_the_pages_come_after_the_alerts_from_their_own_save(tree, detectors, monkeypatch):  # noqa: F811
    gate, began, seen, _ = _held(detectors, lambda n: [])
    queued = []
    monkeypatch.setattr(tree, "_queue_pages", lambda *a: queued.append(a))
    monkeypatch.setattr(tree, "_pictured", lambda: key[0])
    key = ["save 1"]
    tree.refresh()
    assert began.wait(10) and queued == []
    tree.refresh()
    key[0] = "save 2"                               # the watch has read on
    gate.set()
    assert tree.alerts_done(10) and _wait(lambda: queued)
    assert [(a[0], a[2]) for a in queued] == [(seen[1][1], "save 1")]


def test_1642_a_failed_run_does_not_end_the_runs(tree, detectors, monkeypatch):  # noqa: F811
    real, calls = A.run, []

    def run(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("no")
        return real(*args, **kwargs)

    monkeypatch.setattr(A, "run", run)
    detectors.append(("say", lambda prev, ctx: [_say("so")]))
    tree.refresh()
    assert tree.alerts_done(10) and "no" in tree.error
    tree.refresh()
    assert tree.alerts_done(10) and [a.text for a in tree.alerts] == ["so"]


def test_1642_a_run_says_where_its_seconds_went(tree, detectors):  # noqa: F811
    detectors.append(("slow.detect", lambda prev, ctx: time.sleep(0.2) or []))
    tree.refresh()
    assert tree.alerts_done(10)
    ran = tree.alert_runs.pop()
    assert ran.slowest[0][0] == "slow.detect" and ran.slowest[0][1] >= 0.15 > ran.slowest[0][2]
    line = WF.AlertRun(3, "", "", 1.0, 40.0, 5.0, 12.0, 4.0, (("a.detect", 20.0, 3.0),), 9, 2,
                       True, 1).parts()
    assert line == ("; behind earlier runs 12.0 s, CPU 4.0 s, slowest (wall/CPU) a.detect 20.0/3.0; "
                    "readings 9 kept, 2 read, the save worker's there; 1 more runs waiting")


def test_1642_the_watch_lets_go_of_the_last_save_when_it_has_been_compared():
    gone = []
    watch = SimpleNamespace(_lock=threading.RLock(), _data=("m2", b""), _owed=("m2", b""),
                            _let_go=lambda *a: gone.append(a))
    WP.WorldWatch.let_go_owed(watch)
    WP.WorldWatch.let_go_owed(watch)
    assert gone == [("m2", b"")]                    # once
    watch._owed, watch._data = ("m2", b""), ("m3", b"")
    WP.WorldWatch.let_go_owed(watch)                # a newer save is being read: its pass does it
    assert len(gone) == 1


def test_1642_the_play_sessions_tree_runs_them_on_their_own_thread(tmp_path, monkeypatch):
    sight = GameSight.__new__(GameSight)
    watch = SimpleNamespace(me="GER", other="HAI", let_go_owed=lambda: None, comparing=None)
    observer = SimpleNamespace(me="GER", layer=None)
    sight.__dict__.update(_tree_args={"out_dir": tmp_path / "t", "game_dir": None, "index": None,
                                      "log_path": None, "save_dir": None, "run_dir": None, "maps": False},
                          own=SimpleNamespace(observer=observer), _held=None, tree=None, watch=watch,
                          live=None, front=None, tree_error=None)
    tree = sight._make_tree()
    assert tree.alert_mode == "after" and watch.comparing() is False
    assert tree.alerts_out is not None and tree.alerts_idle is not None


def test_1642_the_next_saves_readings_do_not_push_out_the_two_being_compared():
    """The save worker may send the next save's while the comparison is still to run."""
    readings.forget()
    asked = []
    for text in ("the save before", "this save", "the next save", "the save before", "this save"):
        readings.kept(text, "r", lambda text=text: asked.append(text) or text)
    readings.forget()
    assert asked == ["the save before", "this save", "the next save"]


def test_1642_a_log_pass_gives_the_alerts_of_its_own_build(tree, detectors):  # noqa: F811
    detectors.append(("say", lambda prev, ctx: [_say("so")]))
    sight = GameSight.__new__(GameSight)
    sight.__dict__.update(tree=tree, front=None, tree_error=None, _maps_at=0.0, tree_alerts=[],
                          alerts_kick=None, _alerts_unread={}, _alerts_lock=threading.Lock(),
                          _catch_up=lambda: None)
    tree.alerts_out = sight._alerts_out
    got = sight.on_log_lines(["[12:00:00][1942.04.05.01][x]: LLMB|1|GER|tick|1942.4.5"])
    assert sight.tree_error is None and [a.text for a in got] == ["so"]


# --- what alerts on a thread of their own could lose ---------------------------------------------------

PENDING = "is still being compared: its alerts come in a moment"


def test_1642_the_index_says_that_a_saves_alerts_are_still_to_come(tmp_path, tree, detectors):  # noqa: F811
    gate, began, _, _ = _held(detectors, lambda n: [])
    index = tmp_path / "tree" / WF.INDEX
    tree._save_key = ("autosave.hoi4", 1.0, 5)
    tree.refresh()
    assert began.wait(10) and PENDING in index.read_text(encoding="utf-8")
    gate.set()
    assert tree.alerts_done(10) and PENDING not in index.read_text(encoding="utf-8")
    tree.refresh()                                  # a build from the log: the same save, compared
    assert PENDING not in index.read_text(encoding="utf-8")
    assert tree.alerts_done(10)


def test_1642_an_urgent_alert_found_between_two_ticks_brings_the_tick_on_and_wakes_once(
        tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="GER", llm=())
    sight = Build()
    sight.gate.set()
    sight.__dict__.update(alerts_kick=None, _alerts_unread={}, _alerts_lock=threading.Lock())
    sight.alerts_read = lambda found: GameSight.alerts_read(sight, found)
    r = w.responder("SOV", quiet, quiet, news=News(), sight=sight)
    r.tick()
    assert not r.kick.is_set()
    war = A.Alert("pocket_forming", A.URGENT, "SOV", "Own divisions cut off", "1942-04-05", "pocket")
    GameSight._alerts_out(sight, [war])             # the alert thread, and its next run at once
    GameSight._alerts_out(sight, [])
    assert r.kick.is_set()
    assert [a.text for a in r.tick()["woke"]] == ["Own divisions cut off"]
    assert r.tick()["woke"] == [] and not r.kick.is_set()
    GameSight._alerts_out(sight, [])
    assert sight.tree_alerts == []                  # read by that tick: it stands no longer
    GameSight._alerts_out(sight, [_say("a note", severity=A.NOTE)])
    assert not r.kick.is_set()                      # nothing to wake for


def test_1642_runs_that_fall_behind_are_counted_said_and_hold_the_log_passes(tree, detectors, monkeypatch):  # noqa: F811
    gate, began, _, _ = _held(detectors, lambda n: [])
    assert tree.alerts_behind() == (0, 0.0)
    for _ in range(3):
        tree.refresh()
    assert began.wait(10) and tree.alerts_behind()[0] == 3
    said, waited = [], []
    me = SimpleNamespace(tag="SOV", sight=SimpleNamespace(tree=tree), _log=said.append,
                         _now_date=lambda: "1942-04-08")
    monkeypatch.setattr(responder, "ALERTS_LONG_S", 0.0)
    Responder._tree_health(me)
    assert [x for x in said if "3 builds' runs waiting or under way" in x]
    done = tree.alerts_done
    monkeypatch.setattr(tree, "alerts_done", lambda wait=0.0: waited.append(wait) or done(0))
    sight = GameSight.__new__(GameSight)
    sight.__dict__.update(tree=tree, front=None, tree_error=None, _maps_at=0.0, tree_alerts=[],
                          _catch_up=lambda: None)
    monkeypatch.setattr(tree, "on_log_lines", lambda lines: None)
    sight.on_log_lines(["a line"])
    assert sight.tree_error is None and waited == [baked.ALERTS_ROOM_S]
    gate.set()
    assert done(20) and tree.alerts_behind()[0] == 0
    assert [ran.waiting for ran in tree.alert_runs] == [2, 1, 0]
    sight.on_log_lines(["a line"])
    assert waited[-1] == baked.ALERTS_WAIT_S


def test_1642_a_stop_while_a_run_is_under_way_ends_the_line(tree, detectors):  # noqa: F811
    gate, began, seen, _ = _held(detectors, lambda n: [_say("late")])
    told = []
    tree.alerts_out = told.append
    tree.refresh()
    assert began.wait(10)
    tree.refresh()
    threading.Timer(0.2, gate.set).start()
    tree.stop()                                     # waits for the run under way, starts none after it
    assert tree.alerts_done(10) and len(seen) == 1 and told == [] and tree.alerts == []


def test_1642_a_detector_that_raises_and_an_index_that_cannot_be_written_silence_nothing(
        tree, detectors, monkeypatch):  # noqa: F811
    def broken(prev, ctx):
        raise ValueError("no")

    told, real = [], tree._write_index
    tree.alerts_out = lambda found: told.append([a.text for a in found if a.kind == "t"])
    detectors += [("broken", broken), ("say", lambda prev, ctx: [_say(f"alert {len(told) + 1}")])]

    def no_index():
        if threading.current_thread().name == "world-alerts":
            raise PermissionError("open elsewhere")
        return real()

    monkeypatch.setattr(tree, "_write_index", no_index)
    for _ in range(3):
        tree.refresh()
        assert tree.alerts_done(10)
    assert told == [["alert 1"], ["alert 2"], ["alert 3"]] and "open elsewhere" in tree.error


def test_1642_a_run_knows_whether_the_save_workers_readings_were_there():
    readings.forget()
    readings.kept("read here", "r", lambda: 1)
    readings.text_is(("a", 1.0), "sent text")
    readings.take(("a", 1.0), {("r", ("GER",)): 1})
    got = [readings.from_worker(text) for text in ("read here", "sent text", "another", "")]
    readings.forget()
    assert got == [False, True, False, False]


def test_1642_the_pages_wait_for_the_run_under_way_and_not_for_the_line(tree, detectors, monkeypatch):  # noqa: F811
    """Runs that follow each other do not starve the pages, nor does a run that fails."""
    gates, began, n = [threading.Event() for _ in range(3)], [threading.Event() for _ in range(3)], []

    def run(prev, ctx, **kw):
        k = len(n)
        n.append(ctx)
        began[k].set()
        gates[k].wait(20)
        if k == 0:
            raise RuntimeError("no")
        return []

    queued = []
    monkeypatch.setattr(A, "run", run)
    monkeypatch.setattr(tree, "_queue_pages", lambda *a: queued.append(a[0]))
    tree.refresh()
    assert began[0].wait(10)
    tree.refresh()
    tree.refresh()
    newest = tree._page_next[0]
    gates[0].set()
    assert began[1].wait(10) and queued == [newest]         # two runs are still to come
    gates[1].set()
    gates[2].set()
    assert tree.alerts_done(10) and n[2] is newest and queued == [newest]


def test_1642_a_build_that_never_read_its_save_is_said(tree, detectors, monkeypatch):  # noqa: F811
    monkeypatch.setattr(WF, "PIN_WAIT_S", 0.1)
    monkeypatch.setattr(tree, "_pin", lambda ctx: time.sleep(0.6))
    tree.refresh()
    assert tree.alerts_done(10) and "did not read its save in 0 s" in tree.error


def test_1642_a_page_job_keeps_the_picture_its_build_had(tree, monkeypatch):
    monkeypatch.setattr(tree, "_page_loop", lambda: None)
    monkeypatch.setattr(tree, "_pictured", lambda: "save 2")
    tree._queue_pages("context", {"you/now.md"}, "save 1")
    assert tree._page_job == ("context", {"you/now.md"}, "save 1")
    tree._queue_pages("context", set())                     # a build that queues its own
    assert tree._page_job[2] == "save 2"
