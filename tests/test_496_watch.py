"""#496: the watch list. The planner keeps subjects fresh without asking (the ``watch`` tool); the
responder looks at what is due live on a side thread, at most watch.PER_TICK a tick, writes the
answers with their as-of to views/watch.md, and keeps the list in the run folder."""

from __future__ import annotations

import functools
import json

import test_baked_chat
from hoi4_harness import responder, tools, watch, world_sight
from test_496_live_sight import Index, make_game, sight_for
from test_baked_chat import World


def _log(path, stamp):
    path.write_text(f"[12:00:01][{stamp}][effectimplementation.cpp:1]: x\n", encoding="utf-8")


def _ger(tmp_path, monkeypatch, live=True):
    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    r = w.responder("GER", lambda *a, **k: {"messages": [], "wants_plan_change": False})
    if live:
        g, s = make_game(tmp_path / "game")
        r.live_sight = sight_for(g, s)
        r.watch = watch.WatchList(r.run_dir, resolve=r.live_sight.resolve)
        r.plan_host.watch = r.watch
    game_log = tmp_path / "game.log"
    _log(game_log, "1943.11.7.14")
    r._game_log = lambda: game_log
    logged: list[str] = []
    r._log = logged.append
    return w, r, logged, game_log


def test_496_the_planner_adds_lists_and_removes_watches_and_hears_the_budget(tmp_path, monkeypatch):
    _w, r, _logged, _gl = _ger(tmp_path, monkeypatch)
    out = r.plan_host.call("watch", {"action": "list"})
    assert not out.is_error and "front: front" in out.text and "top: me" in out.text
    assert "budget per game day" in out.text
    out = r.plan_host.call("watch", {"action": "add", "subject": "Minsk, Vitebsk", "every_hours": 6,
                                     "facets": ["control", "divisions"], "id": "east"})
    assert not out.is_error, out.text
    assert "watching east." in out.text and "east: Minsk, Vitebsk [control, divisions], every 6" in out.text
    # over the budget: the map every hour is about 26,000 log lines a day
    out = r.plan_host.call("watch", {"action": "add", "subject": "map", "every_hours": 1})
    assert out.is_error and "over budget" in out.text and "3000" in out.text
    # a facet the query does not answer, and a screen the query does not reach
    out = r.plan_host.call("watch", {"action": "add", "subject": "Minsk", "facets": ["supply"]})
    assert out.is_error and "the live facets: control" in out.text
    out = r.plan_host.call("watch", {"action": "add", "subject": "battles"})
    assert out.is_error and "not reached by the live query" in out.text
    out = r.plan_host.call("watch", {"action": "remove", "id": "top"})
    assert not out.is_error and "stopped watching top." in out.text and "top: me" not in out.text


def test_496_the_list_is_kept_in_the_run_folder_across_a_restart(tmp_path, monkeypatch):
    _w, r, _logged, _gl = _ger(tmp_path, monkeypatch)
    r.plan_host.call("watch", {"action": "add", "subject": "SOV", "every_hours": 12})
    r.plan_host.call("watch", {"action": "remove", "id": "front"})
    saved = json.loads((r.run_dir / watch.WATCH_FILE).read_text(encoding="utf-8"))
    assert [e["id"] for e in saved["entries"]] == ["top", "sov"]
    again = watch.WatchList(r.run_dir)
    assert list(again.entries) == ["top", "sov"] and again.entries["sov"].every_hours == 12
    assert list(watch.WatchList(tmp_path / "fresh").entries) == ["front", "top"]   # the defaults


def test_496_due_watches_run_live_on_a_side_thread_and_land_in_the_tree(tmp_path, monkeypatch):
    _w, r, logged, game_log = _ger(tmp_path, monkeypatch)
    r.plan_host.call("watch", {"action": "add", "subject": "Minsk", "every_hours": 6})
    thread = r.watch_tick(wait=True)
    assert thread is not None and thread.daemon
    ran = [line for line in logged if "watch " in line and " live in " in line]
    assert len(ran) == watch.PER_TICK                     # at most two posts a tick
    r.watch_tick(wait=True)                                # the third one, next tick
    assert r.watch_tick(wait=True) is None                 # nothing due in the same game hour
    page = (r.tree_dir / watch.VIEW_FILE).read_text(encoding="utf-8")
    assert "## minsk: Minsk (every 6 game hours)" in page
    assert "live: asked the game" in page and '"controller": "SOV"' in page
    # six game hours on, the Minsk watch is due again; the daily ones are not
    _log(game_log, "1943.11.7.20")
    before = len(logged)
    r.watch_tick(wait=True)
    assert [line.split(":")[1].strip() for line in logged[before:] if "watch " in line] == [
        "watch minsk (Minsk)"]


def test_496_a_watch_that_cannot_run_live_says_why_and_tries_again_later(tmp_path, monkeypatch):
    _w, r, logged, game_log = _ger(tmp_path, monkeypatch)
    r.live_sight = world_sight.LiveSight(
        "GER", lambda *a, **k: None, lambda seq: None, index=Index(),
        why_not=lambda: "the live channel is not ready: locating (12 s)")
    r.watch.remove("top")
    r.watch_tick(wait=True)
    assert any("watch front (front): not live" in line and "locating" in line for line in logged)
    page = (r.tree_dir / watch.VIEW_FILE).read_text(encoding="utf-8")
    assert "locating" in page
    _log(game_log, "1943.11.7.19")
    assert r.watch_tick(wait=True) is None                 # not before RETRY_HOURS
    _log(game_log, "1943.11.7.20")
    assert r.watch_tick(wait=True) is not None


def test_496_negative_control_without_the_live_channel_there_is_no_watch(tmp_path, monkeypatch):
    _w, r, logged, _gl = _ger(tmp_path, monkeypatch, live=False)
    assert r.watch is None and r.watch_tick(wait=True) is None
    out = r.plan_host.call("watch", {"action": "add", "subject": "Minsk"})
    assert out.is_error and "needs the live channel" in out.text
    assert "watch" not in [s.name for s in tools.order_specs("GER", live=False)]
    assert "watch" in [s.name for s in tools.order_specs("GER", live=True)]
    assert "watch" not in [s.name for s in tools.chat_specs("GER", live=True)]
    assert not (r.tree_dir / watch.VIEW_FILE).exists()


def test_496_lines_per_post_and_game_hours():
    assert watch.game_hour("1936.1.1.0") == 0 and watch.game_hour("1936-01-02") == 24
    assert watch.lines_per_post("map") > 1000 and watch.lines_per_post("GER") == 8
    assert watch.lines_per_post("Minsk, Vitebsk") == 4


def test_496_a_live_responder_builds_its_watch_list_and_offers_it_to_the_planner(tmp_path, monkeypatch):
    g, s = make_game(tmp_path / "game")
    monkeypatch.setattr(world_sight, "for_responder", lambda tag, delivery, index=None: sight_for(g, s))
    # a responder built with live=True (the live channel configured); its channel wiring is not
    # what this test is about
    monkeypatch.setattr(responder.Responder, "_wire_live", lambda self: None)
    monkeypatch.setattr(test_baked_chat, "Responder", functools.partial(responder.Responder, live=True))
    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    r = w.responder("GER")
    assert r.watch is not None and r.plan_host.watch is r.watch
    assert r.watch.path == r.run_dir / watch.WATCH_FILE
    assert not r.plan_host.call("watch", {"action": "list"}).is_error


def test_496_the_budget_counts_what_the_subject_resolves_to(tmp_path, monkeypatch):
    _w, r, _logged, _gl = _ger(tmp_path, monkeypatch)
    out = r.plan_host.call("watch", {"action": "add", "subject": "the map", "every_hours": 2})
    assert out.is_error and "over budget" in out.text       # 12 map posts are ~13,000 lines
    r.plan_host.call("watch", {"action": "add", "subject": "the front", "every_hours": 12, "id": "f2"})
    assert r.watch.entries["f2"].lines == 60
    r.plan_host.call("watch", {"action": "add", "subject": "country sov", "every_hours": 12})
    assert r.watch.entries["country_sov"].lines == 8


def test_496_a_bad_watch_file_never_stops_the_tick(tmp_path, monkeypatch):
    _w, r, logged, _gl = _ger(tmp_path, monkeypatch)
    (r.run_dir / watch.WATCH_FILE).write_text(json.dumps({"entries": [
        {"id": "x", "subject": "front", "every_hours": 24, "last_hour": "5"},
        {"id": "y", "subject": "front", "every_hours": 0},
        {"id": "z", "subject": "Minsk", "every_hours": 6}]}), encoding="utf-8")
    loaded = watch.WatchList(r.run_dir)
    assert list(loaded.entries) == ["z"]                       # the bad rows are dropped
    assert "budget per game day" in loaded.listing()
    r.watch = loaded
    r.watch.due = lambda hour: (_ for _ in ()).throw(TypeError("boom"))
    r.tick()                                                    # logged, not raised
    assert any("watch: TypeError: boom" in line for line in logged)


def test_496_an_unreadable_log_tail_does_not_make_every_watch_due(tmp_path, monkeypatch):
    _w, r, _logged, game_log = _ger(tmp_path, monkeypatch)
    r.watch_tick(wait=True)                                     # front and top at 1943.11.7.14
    game_log.write_text("", encoding="utf-8")                   # no stamp readable this tick
    r._date = lambda: "1943-11-06"                              # and the tick's date lags a day
    assert r.watch_tick(wait=True) is None


def test_496_a_failed_look_keeps_the_last_live_answer_on_the_page(tmp_path, monkeypatch):
    _w, r, _logged, game_log = _ger(tmp_path, monkeypatch)
    r.watch.remove("top")
    r.watch_tick(wait=True)
    r.live_sight = world_sight.LiveSight(
        "GER", lambda *a, **k: None, lambda seq: None, index=Index(),
        why_not=lambda: "the live channel is not ready: locating (12 s)")
    _log(game_log, "1943.11.8.14")
    r.watch_tick(wait=True)
    page = (r.tree_dir / watch.VIEW_FILE).read_text(encoding="utf-8")
    assert "did not run live" in page and "locating" in page
    assert "live: asked the game" in page                       # the last good answer stays
