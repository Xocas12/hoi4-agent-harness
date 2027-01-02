"""#1173 (d): the build line and the save line say where the time went.

The V1-B soak's logs gave one number for a tree build and one for a save pass, so its ranking
of what cost the responders their CPU was an estimate. The build line now ends with the
seconds of each part of the build and the log passes since the last line; the save line names
the wait for the save turn, each part of the watch's pass, the parts of the sight's share of
it, and what the save worker's child took.

Nothing of the tree itself changes: the lines only time what was there. One test builds a
tree in a save turn and one without, from the same save and log, and compares every file.

The catch-up read (the own side alone, made while the watch is busy or far behind) takes no
save turn. It has a line of its own, which says whose turn it ran beside.

The last two are (a)'s wiring: ``baked --chat`` gives the responders of one play-ai session
the same turn file, and a responder started alone none.
"""

from __future__ import annotations

import os
import re
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, fog, save_turn, save_worker, world_public
from hoi4_harness import world as W
from hoi4_harness.responder import Responder
from hoi4_harness.types import GameState
from hoi4_harness.world_public import WorldWatch
from test_1217_review_fixes import _grid

BUILD = ("responder SWE: world tree: build 7 for 1936-04-03 (save of 1936.4.1.12) in 2.5 s "
         "(31 files written)")
SAVE = "responder SWE: world tree: save of 1936.4.1.12 read and built by the watch in 118.4 s"
PARTS = {"public": 3.21, "sections": 0.08, "own": 2.04, "header": 0.0, "publish": 0.01,
         "listeners": 7.0}


@pytest.fixture(autouse=True)
def own_globals(monkeypatch):
    """What a save read publishes is process-wide (the ledger, the names): a test's own."""
    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    monkeypatch.delenv("HOI4_SAVE_TURN_WAIT", raising=False)       # the turns are on


def report(generation: int = 7, **kw):
    seconds = {"log": 0.01, "own save": 0.12, "public read": 0.0, "public save": 0.31,
               "render": 1.84, "write": 0.21}
    return SimpleNamespace(generation=generation, date="1936-04-03", save_date="1936.4.1.12",
                           written=31, seconds=kw.get("seconds", seconds))


def responder(*, tree=None, watch=None, count=None, **sight):
    said: list[str] = []
    me = SimpleNamespace(tag="SWE", _log=said.append, _now_date=lambda: "1936-04-03",
                         sight=SimpleNamespace(tree=tree, tree_error=None, watch=watch, **sight))
    if count is not None:
        me._tree_count = count
    return me, said


# --- the build line ---------------------------------------------------------------------------------


def test_1173_the_build_line_names_its_parts_and_the_passes_since_the_last_line():
    tree = SimpleNamespace(last=report(), error=None)
    me, said = responder(tree=tree, count=[3, 5.42, 7, 1])
    Responder._tree_health(me)
    assert said == [BUILD + ": log 0.0 s, own save 0.1 s, public read 0.0 s, public save 0.3 s, "
                    "render 1.8 s, write 0.2 s; since the last line 3 log passes in 5.4 s, "
                    "7 ticks held back, 1 asked for"]
    assert me._tree_count == [0, 0.0, 0, 0]              # counted from this line on
    Responder._tree_health(me)
    assert len(said) == 1                                # one line a build
    tree.last = report(8)
    Responder._tree_health(me)
    assert said[1] == BUILD.replace("build 7", "build 8") + (
        ": log 0.0 s, own save 0.1 s, public read 0.0 s, public save 0.3 s, render 1.8 s, "
        "write 0.2 s")                                   # no pass since: nothing to count


def test_1173_a_build_that_kept_no_parts_has_the_line_it_had():
    me, said = responder(tree=SimpleNamespace(last=report(seconds={}), error=None))
    Responder._tree_health(me)
    assert said == [BUILD.replace("in 2.5 s", "in 0.0 s")]


def test_1173_the_passes_a_responder_makes_are_the_ones_its_build_line_counts(tmp_path, monkeypatch):
    from hoi4_harness import perception as P
    from hoi4_harness import responder as responder_mod
    from test_baked_chat import News, World

    said: list[str] = []
    tree = SimpleNamespace(last=None, error=None, index_text=lambda role=None: "",
                           changes_since=lambda role: "", mark_read=lambda role, at=None: None)
    sight = SimpleNamespace(on_log_lines=lambda lines: [], watch=SimpleNamespace(news=list),
                            tree=tree, lookup=None)
    w, news = World(tmp_path, monkeypatch, person="GER", llm=()), News()
    r = w.responder("SOV", news=news, sight=sight, perception=P.Perception(None, "SOV"),
                    log=said.append)
    news.pending = ["line 0"]
    r.tick()                                             # a pass
    monkeypatch.setattr(responder_mod, "TREE_MIN_S", 3600.0)
    monkeypatch.setattr(responder_mod, "TREE_MAX_S", 3600.0, raising=False)
    for n in (1, 2):
        news.pending = [f"line {n}"]
        r.tick()                                         # two ticks held back
    r.tree_now()
    r.tick()                                             # the pass asked for
    tree.last = report()
    r.tick()
    line = next(s for s in said if "world tree: build 7" in s)
    assert line.startswith(BUILD.replace("SWE", "SOV") + ": log 0.0 s")
    assert "; since the last line 2 log passes in 0." in line
    assert line.endswith(" s, 2 ticks held back, 1 asked for")


# --- the save line ----------------------------------------------------------------------------------


def test_1173_the_save_line_names_the_turn_and_each_part_of_the_pass(monkeypatch):
    monkeypatch.setattr(save_worker, "stats", lambda: {
        "last": {"public": {"wait": 3.3, "child": 3.02, "child_cpu": 2.51, "take": 0.1},
                 "own": {"wait": 2.2, "child": 1.96, "child_cpu": 1.9, "take": 0.05}},
        "low": True, "hurried": 2})
    watch = SimpleNamespace(last_pass=("1936.4.1.12", 118.4), last_parts=dict(PARTS),
                            pass_turn=save_turn.Taken(False, 23.42, "after FRA"),
                            # what the watch asked for since, for the next save: not this line's
                            last_turn=save_turn.Taken(True, 0.0, "free"),
                            error=None, listener_error=None)
    me, said = responder(watch=watch, save_parts={"tree": 5.5, "views": 1.0, "names": 0.1,
                                                  "others": 0.4})
    Responder._tree_health(me)
    Responder._tree_health(me)
    assert said == [SAVE + ": turn 23.4 s (after FRA), public 3.2 s, sections 0.1 s, own 2.0 s, "
                    "header 0.0 s, publish 0.0 s, listeners 7.0 s (tree 5.5 s, views 1.0 s, "
                    "names 0.1 s, others 0.4 s); save worker: public 3.0 s (cpu 2.5 s), "
                    "own 2.0 s (cpu 1.9 s), below normal priority, 2 answers lifted to normal"]


def test_1173_the_save_line_without_a_turn_or_a_worker_names_the_parts_alone(monkeypatch):
    monkeypatch.setattr(save_worker, "stats", lambda: {"last": {}, "low": False, "hurried": 0})
    watch = SimpleNamespace(last_pass=("1936.4.1.12", 118.4), last_parts=dict(PARTS),
                            pass_turn=None, last_turn=save_turn.Taken(True, 0.0, "free"),
                            error=None, listener_error=None)
    me, said = responder(watch=watch)
    Responder._tree_health(me)
    assert said == [SAVE + ": public 3.2 s, sections 0.1 s, own 2.0 s, header 0.0 s, "
                    "publish 0.0 s, listeners 7.0 s"]


def test_1173_a_watch_that_keeps_no_parts_has_the_save_line_it_had():
    watch = SimpleNamespace(last_pass=("1936.4.1.12", 118.4), error=None, listener_error=None)
    me, said = responder(watch=watch)
    Responder._tree_health(me)
    assert said == [SAVE]


def test_1173_the_screens_the_watch_renders_after_a_save_have_a_line_of_their_own():
    watch = SimpleNamespace(last_pass=None, prewarm_seconds=4.26, prewarmed=["army", "navy", "air"],
                            error=None, listener_error=None)
    me, said = responder(watch=watch)
    Responder._tree_health(me)
    Responder._tree_health(me)
    assert said == ["responder SWE: world tree: the save's usual screens rendered by the watch "
                    "in 4.3 s (3 screens)"]


# --- what the watch and the sight time ----------------------------------------------------------------


def wired(tmp_path):
    """A sight with its real watch, own reader and world tree over test_world_file's game."""
    tmp_path.mkdir(parents=True, exist_ok=True)
    root, layer, saves, log = _grid(tmp_path)
    then = time.time() - 300.0                           # the save was finished long ago
    os.utime(saves / "autosave.hoi4", (then, then))
    observer = W.WorldObserver("SWE", saves, layer=layer, others=("GER",))
    state = GameState(country="SWE", date="1936-03-05")
    watch = WorldWatch(saves, root, "GER", me="SWE",
                       own=lambda path: (observer.refresh(state), "")[1],
                       observer=lambda: observer)
    sight = baked.GameSight(watch, own=SimpleNamespace(observer=observer))
    sight.wire_tree(tmp_path / "tree", game_dir=root, log_path=log, save_dir=saves, run_dir=tmp_path)
    return sight, watch


def test_1173_the_watch_times_each_part_of_its_pass_and_the_sight_its_share(tmp_path):
    sight, watch = wired(tmp_path)
    began = time.perf_counter()
    assert watch.check(settle_seconds=0)
    whole = time.perf_counter() - began
    assert list(watch.last_parts) == ["public", "sections", "own", "header", "publish", "listeners"]
    assert all(seconds >= 0 for seconds in watch.last_parts.values())
    assert sum(watch.last_parts.values()) <= whole + 0.05
    assert abs(sum(watch.last_parts.values()) - watch.last_pass[1]) < 0.5
    assert list(sight.save_parts) == ["tree", "views", "names", "others"]
    assert sum(sight.save_parts.values()) <= watch.last_parts["listeners"] + 0.05
    assert sight.tree.last.generation == 1               # the tree was built in that pass
    assert sight.tree.alerts_done(20)                    # (its detectors run beside it, #1642)
    said: list[str] = []
    me = SimpleNamespace(tag="SWE", _log=said.append, _now_date=lambda: "1936-03-05", sight=sight,
                         _tree_count=[0, 0.0, 0, 0])
    Responder._tree_health(me)
    assert len(said) == 3, said          # a build line, its alerts' (#1632), a save line, no error
    build, alerts, save = said
    assert " files written): log " in build and ", render " in build and ", write " in build
    assert " alerts of build 1 for " in alerts and ", detectors " in alerts
    assert "by the watch in " in save and " s: public " in save and ", listeners " in save
    assert " (tree " in save and ", views " in save and ", others " in save


def test_1173_a_save_that_was_not_built_has_its_parse_in_the_parts(tmp_path, monkeypatch):
    """A newer save written during the parse (#637): the first is not built, and its parse is
    time of this pass too."""
    sight, watch = wired(tmp_path)
    path = watch.save_dir / "autosave.hoi4"
    stat = path.stat()
    newer = (str(path), stat.st_mtime + 1.0, stat.st_size)
    monkeypatch.setattr(watch, "_superseding", lambda mark, settle: (path, newer))
    assert watch.check(settle_seconds=0)
    assert list(watch.last_parts) == ["a save not built", "public", "sections", "own", "header",
                                      "publish", "listeners"]


# --- the tree is what it was --------------------------------------------------------------------------


def files_of(root: Path) -> dict[str, bytes]:
    return {path.relative_to(root).as_posix(): path.read_bytes()
            for path in sorted(root.rglob("*")) if path.is_file()}


def test_1173_a_pass_made_in_its_turn_builds_the_tree_a_pass_without_one_builds(tmp_path, monkeypatch):
    plain_sight, plain = wired(tmp_path / "plain")
    assert plain.check(settle_seconds=0)                 # as before: no turn
    plain_tree = files_of(tmp_path / "plain" / "tree")

    monkeypatch.setattr(fog, "_published", {})
    monkeypatch.setattr(world_public, "SHOWN", {})
    turned_sight, turned = wired(tmp_path / "turned")
    turn_file = tmp_path / save_turn.FILE
    other = save_turn.Turn(turn_file, "FRA", pid=4242, poll_s=0.01)
    held = other.take()                                  # another responder is reading
    turned.turn = save_turn.Turn(turn_file, "SWE", poll_s=0.01)
    turned.poll = 0.05
    thread = threading.Thread(target=turned._run, daemon=True)
    thread.start()
    try:
        end = time.monotonic() + 60                      # (not a sleep: on a busy machine the
        while not turned.turn.waiting and time.monotonic() < end:       # watch's thread had not
            time.sleep(0.02)                             # looked yet, and found the turn free)
        assert turned.turn.waiting                       # it has looked: the turn is FRA's
        assert turned.last_pass is None                  # waiting for its turn
        other.give(held)
        end = time.monotonic() + 60
        while turned.last_pass is None and time.monotonic() < end:
            time.sleep(0.02)
        assert turned.last_pass is not None and turned.last_turn.how == "after FRA"
        assert turned.pass_turn is turned.last_turn      # the turn that pass was read in
    finally:
        turned.stop()
        thread.join(60)
    assert not thread.is_alive() and save_turn.holder(turn_file) is None     # given back
    turned_tree = files_of(tmp_path / "turned" / "tree")
    assert sorted(turned_tree) == sorted(plain_tree) and len(plain_tree) > 10
    differ = [name for name in plain_tree if plain_tree[name] != turned_tree[name]]
    assert differ == []
    assert turned.text == plain.text and turned.sections == plain.sections


# --- the catch-up read --------------------------------------------------------------------------------


def test_1173_a_catch_up_read_has_a_line_of_its_own_that_says_whose_turn_it_ran_beside(
        tmp_path, monkeypatch):
    from hoi4_harness import clock
    from test_world_file import with_ledger
    from test_world_full import full_save

    # the processes of this test's lines: FRA's (4242) runs, ITA's (5151) is gone
    monkeypatch.setattr(clock, "_pid_alive", lambda pid: pid != 5151)
    sight, watch = wired(tmp_path)
    assert watch.check(settle_seconds=0)                 # the first read
    observer, today = sight.own.observer, {"is": "1936-03-05"}
    sight.own._state = lambda: GameState(country="SWE", date=today["is"])
    assert sight.catch_ups == 0 and sight.caught_up is None

    def later(month: int, age_s: float, busy: bool = True, today_is: str | None = None) -> str:
        """The game finished a later autosave ``age_s`` ago; the log pass starts a catch-up read
        (here in this thread), with the watch inside a pass of another save or idle."""
        path = watch.save_dir / "autosave.hoi4"
        path.write_text(with_ledger(full_save(date=f"1936.{month}.1.12")), encoding="utf-8")
        then = time.time() - age_s
        os.utime(path, (then, then))
        today["is"] = today_is or f"1936-{month:02d}-03"
        watch.reading = ("the save the watch is busy with", 0.0, 0) if busy else None
        try:
            sight._read_newer(observer, observer.world)
        finally:
            watch.reading = None
        assert sight.tree_error is None
        return sight.caught_up

    def line(n: int, month: int, why: str = "the watch was inside a pass") -> str:
        # the save's day as the build's line writes it ("build 7 for ... (save of 1936-04-01)")
        return (rf"catch-up read {n}: autosave\.hoi4 \(save of 1936-{month:02d}-01\) in \d+\.\d s, "
                rf"own side only, with no save turn \({why}\)")

    # a responder alone: no turns, and its line names none
    assert re.fullmatch(line(1, 4), later(4, 90.0))
    sight._read_newer(observer, observer.world)          # no newer save: no read, no line
    assert sight.catch_ups == 1

    turn_file = tmp_path / save_turn.FILE
    watch.turn = save_turn.Turn(turn_file, "SWE", poll_s=0.01)
    other = save_turn.Turn(turn_file, "FRA", pid=4242, poll_s=0.01)
    held = other.take()                                  # FRA is inside its save pass
    assert re.fullmatch(line(2, 5) + "; the save turn was FRA's", later(5, 80.0))
    other.give(held)
    mine = watch.turn.take()                             # this responder's own pass has the turn
    assert re.fullmatch(line(3, 6) + "; the save turn was its own", later(6, 70.0))
    watch.turn.give(mine)
    assert re.fullmatch(line(4, 7) + "; the save turn was nobody's", later(7, 60.0))
    # the other reason for one: the own picture is more than 45 game days behind, watch idle
    assert re.fullmatch(line(5, 9, "the own picture was 92 game days behind")
                        + "; the save turn was nobody's",
                        later(9, 50.0, busy=False, today_is="1936-10-01"))
    assert sight.catch_ups == 5
    # #1272: a country whose process ended inside its pass left its line on the turn. The turn
    # is nobody's, and the read is not counted as one made beside that country's pass.
    dead = save_turn.Turn(turn_file, "ITA", pid=5151, poll_s=0.01)
    assert dead.take().held
    fd, dead._fd = dead._fd, None
    os.close(fd)                                         # the system lets its lock go; its line stays
    assert save_turn.holder(turn_file).tag == "ITA"
    assert re.fullmatch(line(6, 11, "the own picture was 63 game days behind")
                        + r"; the save turn was nobody's \(ITA's process is gone and its line is "
                        r"still there\)", later(11, 40.0))
    assert sight.catch_ups == 6

    me, said = responder(caught_up=sight.caught_up)
    Responder._tree_health(me)
    Responder._tree_health(me)
    assert said == ["responder SWE: world tree: " + sight.caught_up]     # once, with its label
    me.sight.caught_up = sight.caught_up.replace("read 6", "read 7")
    Responder._tree_health(me)
    assert len(said) == 2 and said[1].startswith("responder SWE: world tree: catch-up read 7: ")


# --- the wiring ---------------------------------------------------------------------------------------


def test_1173_the_responders_of_one_session_take_their_turns_at_one_file(tmp_path):
    from hoi4_harness import cli

    said: list[str] = []
    pids = str(tmp_path / "session" / "pids.json")
    fra, rus = SimpleNamespace(turn=None), SimpleNamespace(turn=None)
    cli._save_turn(SimpleNamespace(pid_files=[pids]), "fra", SimpleNamespace(watch=fra), said.append)
    cli._save_turn(SimpleNamespace(pid_files=[pids]), "RUS", SimpleNamespace(watch=rus), said.append)
    assert isinstance(fra.turn, save_turn.Turn) and isinstance(rus.turn, save_turn.Turn)
    assert fra.turn.path == rus.turn.path == tmp_path / "session" / save_turn.FILE
    assert (fra.turn.tag, rus.turn.tag) == ("FRA", "RUS")
    fra.turn._say("went ahead")
    assert said == ["save turn FRA: went ahead"]         # its lines go to the responder's log


def test_1173_a_responder_started_alone_takes_no_turn(tmp_path):
    from hoi4_harness import cli

    watch = SimpleNamespace(turn=None)
    cli._save_turn(SimpleNamespace(pid_files=[]), "FRA", SimpleNamespace(watch=watch), print)
    assert watch.turn is None
    cli._save_turn(SimpleNamespace(), "FRA", SimpleNamespace(watch=watch), print)
    assert watch.turn is None
    cli._save_turn(SimpleNamespace(pid_files=[str(tmp_path / "pids.json")]), "FRA",
                   SimpleNamespace(), print)                # a sight with no watch: nothing to do
