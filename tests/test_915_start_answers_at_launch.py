"""#915: the start's standing event answers go into the files the game reads at launch.

In livechecks B4 the live channel was found 48 s after the resume (about 13 game days at speed 5),
and GER_inner_circle.03, generic.2 and election.15 fired inside that window: no live answer could
have stood. The start questions finish before the game starts, so their answers also go into
the mod between the responders being ready and hoi4.exe starting (start_answers.py), as the
variables a live want sets, so a later live answer overrides them.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from hoi4_harness import event_steer, start_answers, steer_patch
from hoi4_harness.fakememgame import Country, FakeMemory, ScriptVM
from test_477_full_llm_decisions import _rows, line
from test_915_standing_event_answers import _desk, table  # noqa: F401 - the fixture


def _fake_rows(monkeypatch):
    """event_steer.live_orders as for a game with the weights installed: one want per option,
    the chosen ``only``, the other ``forbid`` (rows 10 + option)."""
    def live_orders(order, index, tag):
        (ident, n), = order["arguments"]["events"].items()
        base = 100 if ident == "ger.2" else 200
        return ([{"name": "answer_events", "arguments": {"kind": 2, "row": base + k,
                                                          "step": "only" if k == n else "forbid"}}
                 for k in (1, 2)], [])
    monkeypatch.setattr(event_steer, "live_orders", live_orders)


def test_915_the_desk_writes_its_start_answers_for_the_launch_files(tmp_path, table, monkeypatch):  # noqa: F811
    _fake_rows(monkeypatch)
    desk, _, _, _ = _desk(tmp_path, [], [{"answers": [{"event": "ger.2", "option": 1},
                                                      {"event": "ger.1", "option": 2}]}])
    desk._tail = None
    start_answers.record(tmp_path)              # what Desk.start writes before the chat opens
    pending = json.loads((tmp_path / start_answers.FILE).read_text(encoding="utf-8"))
    assert pending["done"] is False
    desk.begin()                                # before any dated line: the launch window
    assert desk.step()
    got = json.loads((tmp_path / start_answers.FILE).read_text(encoding="utf-8"))
    assert got["done"] is True and got["events"] == {"ger.2": 1, "ger.1": 2}
    assert got["rows"] == [[2, 101, 4], [2, 102, 1], [2, 201, 1], [2, 202, 4]]
    assert got["settled"] == 1                  # #1154: play-ai's wait ends on a first answer


def test_915_nothing_asked_at_the_start_is_done_at_once(tmp_path, table, monkeypatch):  # noqa: F811
    desk, _, _, _ = _desk(tmp_path, [])
    desk.asked_events.update({"ger.1", "ger.2", "news.1", "news.2", "sov.1"})   # nothing left
    desk.begin()
    assert json.loads((tmp_path / start_answers.FILE).read_text(encoding="utf-8"))["done"] is True


def _clock():
    now = [0.0]
    return now, (lambda: now[0]), (lambda s: now.__setitem__(0, now[0] + s))


def test_915_play_ai_compiles_what_is_done_and_launches_on_time(tmp_path):
    mod = tmp_path / "mod"
    ger, sov = tmp_path / "ger", tmp_path / "sov"
    start_answers.record(ger, [(2, 101, 4), (2, 102, 1)], {"ger.2": 1}, done=True)
    start_answers.record(sov)                                       # still answering
    stale = mod / start_answers.effect_file("ITA")                  # an earlier session's
    stale.parent.mkdir(parents=True)
    stale.write_text("x", encoding="utf-8")
    now, clock, sleep = _clock()
    said = start_answers.compile_for_launch(mod, {"GER": ger, "SOV": sov}, clock=clock,
                                            sleep=sleep, stamp=4242)
    assert now[0] == start_answers.WAIT_S                           # waited the cap, no more
    assert "GER 1 event" in said and "SOV 0 events (not done" in said
    effect = (mod / start_answers.effect_file("GER")).read_text(encoding="utf-8")
    assert f"set_variable = {{ {steer_patch.variable('event', 101)} = 4 }}" in effect
    hook = (mod / start_answers.on_actions_file("GER")).read_text(encoding="utf-8")
    assert "NOT = { check_variable = { llmb_start_answers = 4242 } }" in hook
    assert not (mod / start_answers.effect_file("SOV")).exists() and not stale.exists()
    assert start_answers.applied(ger) == {"ger.2": 1} and start_answers.applied(sov) == {}
    # every country done: no wait at all
    start_answers.record(sov, done=True)
    now[0] = 0.0
    start_answers.compile_for_launch(mod, {"GER": ger, "SOV": sov}, clock=clock, sleep=sleep)
    assert now[0] == 0.0


def test_915_the_start_effect_runs_once_and_a_live_answer_overrides_it(tmp_path):
    rows = [[2, 101, 4], [2, 102, 1]]
    effect = start_answers.effect_text("GER", rows, 4242)
    once = (f"llmb_test_daily = {{ if = {{ limit = {{ NOT = {{ check_variable = "
            f"{{ {start_answers.STAMP_VAR} = 4242 }} }} }} {start_answers.effect_name('GER')} = yes }} }}")
    vm = ScriptVM(FakeMemory(), [effect, once])
    ger = vm.countries["GER"] = Country("GER")
    vm.run("GER", "llmb_test_daily")
    only, forbid = steer_patch.variable("event", 101), steer_patch.variable("event", 102)
    assert vm.get(ger, only) == 4 and vm.get(ger, forbid) == 1
    vm.set(ger, only, 1)                        # a later live answer (a want on the same row)
    vm.set(ger, forbid, 4)
    vm.run("GER", "llmb_test_daily")            # the next day: the stamp is set, it does not run
    assert vm.get(ger, only) == 1 and vm.get(ger, forbid) == 4 and vm.unknown == []


def test_915_a_firing_with_the_answer_in_the_launch_files_counts_as_the_llms(tmp_path, table):  # noqa: F811
    desk, _, _, _ = _desk(tmp_path, [])
    (tmp_path / start_answers.APPLIED).write_text(json.dumps({"events": {"ger.2": 1}}),
                                                  encoding="utf-8")
    desk.events_queued.update({"ger.2": 1, "ger.1": 2})        # their live posts still queued
    desk.feed([line("1939-11-24", "event|id=ger.2|opt=1|tag=GER"),
               line("1939-11-25", "event|id=ger.1|opt=1|tag=GER")])
    rows = {r["event"]: r for r in _rows(tmp_path) if r.get("kind") == "events" and r.get("event")}
    assert rows["ger.2"]["llm"] == 1 and rows["ger.2"]["via"] == "launch files"
    assert rows["ger.1"]["llm"] is None and rows["ger.1"]["queued"] == 2


def test_915_play_ai_compiles_before_it_launches():
    from hoi4_harness import play_session

    calls = []
    session = SimpleNamespace(**{name: (lambda n=name: lambda *a, **k: calls.append(n) or [])()
                                 for name in ("check", "prepare_playset", "plans", "start_helpers",
                                              "wait_ready", "check_tables",
                                              "record_mod", "write_rig_inbox", "compile_start_answers",
                                              "launch", "wait", "finish", "restore_continue", "settle_dll",
                                              "out", "last_backup", "clean_backup")},
                              backup=None,
                              launch_game=False, played=False)
    play_session.Session.run(session)
    assert calls.index("compile_start_answers") == calls.index("launch") - 1


def _session(tmp_path, arm, said):
    return SimpleNamespace(arm=arm, launch_game=True, dir=tmp_path / "play", mod_dir=tmp_path / "mod",
                           responders={"GER": None}, out=said.append, clock=_clock()[1],
                           sleep=lambda s: None)


def test_915_play_ai_writes_only_for_desks_that_ask_and_clears_old_files(tmp_path, monkeypatch):
    from hoi4_harness import play_session

    stale = tmp_path / "mod" / start_answers.effect_file("GER")
    stale.parent.mkdir(parents=True)
    stale.write_text("x", encoding="utf-8")
    said = []
    play_session.Session.compile_start_answers(_session(tmp_path, "ai", said))     # game-AI arm
    assert not stale.exists() and said == []
    start_answers.record(tmp_path / "play" / "ger", [(2, 101, 4)], {"ger.2": 1}, done=True)
    play_session.Session.compile_start_answers(_session(tmp_path, "ai", said))
    assert not stale.exists() and said == []                    # the game-AI arm never writes them
    play_session.Session.compile_start_answers(_session(tmp_path, "llm", said))
    assert stale.exists() and said[-1].startswith("start answers in the launch files: GER 1 event")

    def broken(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(start_answers, "compile_for_launch", broken)
    play_session.Session.compile_start_answers(_session(tmp_path, "llm", said))   # no raise
    assert said[-1] == "start answers: not written (OSError: disk full); they go live"


def test_915_a_start_question_without_an_answer_is_still_done(tmp_path, table):  # noqa: F811
    for reply in (None, {"answers": []}):           # no answer, or left to the game's AI
        run = tmp_path / str(reply is None)
        run.mkdir()
        desk, _, bulk, _ = _desk(run, [], [reply])
        desk.begin()
        assert desk.step() and len(bulk) == 1
        got = json.loads((run / start_answers.FILE).read_text(encoding="utf-8"))
        assert got["done"] is True and got["rows"] == [] and got["events"] == {}
