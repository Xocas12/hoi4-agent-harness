"""#376: a new session never reads the world tree of an earlier campaign.

Rehearsal 3 (12-18): play-ai --me HAI --ai GER --new loaded a 1939-08-15 save. The world tree in
``harness-runs/world/GER_vs_HAI`` still held rehearsal 2's build (game date 1940-10-24, at war
with Yugoslavia since 1940-10-15, France ended), and GER's first speak turn told everyone
"france down, yugoslavia's next". The speak ran one second after the game launched, before the
log had a line of the new game.

Here: a tree like rehearsal 2's (and one built for real by WorldFile from a later-dated campaign),
a new session whose log shows an earlier load date (or no line yet), and what every reader and the
speak context get. Continuing the same campaign keeps the tree.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness.chat import Factions
from hoi4_harness.frontreport import FrontHistory
from hoi4_harness.responder import Responder
from test_1218_stale_save_campaign import save_of
from test_world_file import build, game, log_lines  # noqa: F401 - the fixture

OLD_FACTS = ("Yugoslavia", "YUG", "France", "1940-10-24", "1940-10-15", "AT WAR")
NO_PICTURE = getattr(WF, "NO_PICTURE", "No world picture yet")


def age(path: Path, seconds_ago: float) -> None:
    then = time.time() - seconds_ago
    for p in [path, *path.rglob("*")] if path.is_dir() else [path]:
        os.utime(p, (then, then))


def rehearsal2_tree(out: Path, date: str = "1940-10-24", save_date: str = "1940-10-01") -> Path:
    """The tree rehearsal 2 left behind (C:/dev/hoi4-rehearse/user/harness-runs/world/GER_vs_HAI),
    cut down: its index, a change log, a country page and the state file with read cursors."""
    (out / "countries").mkdir(parents=True)
    (out / "reference").mkdir()
    (out / "reference" / "orders.md").write_text("# Orders\n", encoding="utf-8")
    (out / "INDEX.md").write_text(
        "# World file: you play German Reich (GER); a person plays Haiti (HAI)\n"
        f"build 21 | game date {date}\n\n## Now (log {date})\n"
        "AT WAR with YUG since 1940-10-15 (enemy divisions 13-29, surrender progress 7%)\n"
        "## Alerts\n- NEW WAR with Yugoslavia (YUG) since the save\n", encoding="utf-8")
    (out / "changes.md").write_text(f"- {date} [log] you/now.md: ended: at war with France\n",
                                    encoding="utf-8")
    (out / "countries" / "YUG.md").write_text("# Yugoslavia (YUG)\nAt war with GER since 1940-10-15\n",
                                              encoding="utf-8")
    change = {"n": 560, "date": date, "src": "log", "path": "you/now.md",
              "text": "ended: at war with France", "kind": "ended"}
    state = {"me": "GER", "generation": 21, "serial": 560, "facts": {"you/now.md": {"war YUG": "yes"}},
             "changes": [change], "events": [], "hashes": {"INDEX.md": "x"},
             "cursors": {"speak": {"n": 100, "build": 9, "date": "1940-02-16", "hashes": {}},
                         "chat": {"n": 0}},
             "date": date, "log_date": date, "save_date": save_date}
    (out / WF.STATE_FILE).write_text(json.dumps(state), encoding="utf-8")
    age(out, 3600)                                    # built an hour before this session
    return out


def llmb(day: str) -> str:
    return f"[10:05:47][{day}.23]: LLMB|v5|state|date=x|tag=GER|pp=850|stab=65|ws=27\n"


def session(tmp_path: Path, log_text: str):
    log = tmp_path / "logs" / "game.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(log_text, encoding="utf-8")       # written by this session's game
    return W.begin_campaign(log, started=time.time() - 60), log


def speak_context(tree=None, tree_dir: Path | None = None) -> str:
    """What the responder puts in a speak prompt about the world (Responder._tree_text)."""
    me = SimpleNamespace(sight=SimpleNamespace(tree=tree) if tree is not None else None,
                         perception=None, _tier_sid={}, _tree_seen={}, _world_text=lambda: "",
                         tree_dir=Path(tree_dir if tree_dir is not None else tree.out))
    return Responder._tree_text(me, "speak")


def assert_no_old_facts(text: str) -> None:
    for fact in OLD_FACTS:
        assert fact not in (text or ""), f"{fact!r} from the earlier campaign reached: {text[:400]}"


def aside_folders(out: Path) -> list[Path]:
    return sorted(p for p in out.parent.iterdir() if p.name.startswith(out.name + ".old-"))


# --- the rehearsal: a 1940 tree, a game loaded at 1939-08-15 ----------------------------------------


def test_376_a_later_dated_tree_reaches_no_reader_and_no_speak_context(tmp_path):
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI")
    session(tmp_path, "[10:03:10][1939.08.15.01]: Launching SINGLEPLAYER-game\n" + llmb("1939.08.15"))
    tree = WF.WorldFile(out, "GER", "HAI")
    assert_no_old_facts(tree.text() or "")
    assert_no_old_facts(tree.index_text("speak"))
    assert tree.changes_since("speak") == "" and tree.changes_since("chat") == ""
    assert tree.find("Yugoslavia")["matches"] == 0
    assert "error" in tree.file("countries/YUG.md")
    assert_no_old_facts(json.dumps(tree.lookup("changes", None)))
    assert tree.read_point()["n"] == 0 and tree.read_point()["build"] == 0
    context = speak_context(tree)
    assert_no_old_facts(context)
    assert NO_PICTURE in context


def test_376_the_model_sessions_working_folder_holds_no_old_file_and_nothing_is_deleted(tmp_path):
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI")
    session(tmp_path, llmb("1939.08.15"))
    WF.WorldFile(out, "GER", "HAI")
    left = {p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()}
    assert left == {"reference/orders.md"}           # the reference docs are no game's facts
    aside = aside_folders(out)
    assert len(aside) == 1
    assert "France" in (aside[0] / "changes.md").read_text(encoding="utf-8")
    assert (aside[0] / "countries" / "YUG.md").exists() and (aside[0] / WF.STATE_FILE).exists()
    assert "1939-08-15" in (aside[0] / WF.ASIDE_NOTE).read_text(encoding="utf-8")


def test_376_before_the_log_has_a_line_of_the_new_game_the_tree_is_held_aside(tmp_path):
    """The rehearsal's order: the speak ran one second after the launch, before any LLMB line."""
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI")
    campaign, log = session(tmp_path, "[10:03:10][1939.08.15.01]: Launching SINGLEPLAYER-game\n")
    assert campaign.loaded() is None
    tree = WF.WorldFile(out, "GER", "HAI")
    assert not (out / "INDEX.md").exists()
    assert_no_old_facts(tree.index_text("speak"))
    assert_no_old_facts(speak_context(tree))
    assert_no_old_facts(speak_context(tree_dir=out))  # before the sight has made its tree
    assert NO_PICTURE in speak_context(tree_dir=out)
    with log.open("a", encoding="utf-8") as fh:
        fh.write(llmb("1939.08.15"))
    assert_no_old_facts(tree.index_text("speak"))     # judged now: not this game's, stays aside
    assert not (out / "INDEX.md").exists()
    assert len(aside_folders(out)) == 1


def test_376_a_tree_built_by_a_later_campaign_is_rebuilt_from_this_ones_log(game):  # noqa: F811
    """End to end: WorldFile builds a tree from a 1936-09-01 campaign (Sweden at war with Germany
    in that save); a new session loads 1936-03-05. Its first build has none of the old facts and
    its change log starts from this game."""
    (game["saves"] / "autosave.hoi4").write_text(save_of("1936.9.1.12"), encoding="utf-8")
    game["log"].write_text(log_lines(day="1936.09.01", focus="SWE_old_campaign_focus"),
                           encoding="utf-8")
    old, _ = build(game)
    old.mark_read("chat")
    assert "1936-09-01" in (old.text() or "")
    age(game["out"], 3600)
    age(game["saves"] / "autosave.hoi4", 3 * 86400)
    game["log"].write_text(log_lines(day="1936.03.05"), encoding="utf-8")
    W.begin_campaign(game["log"], started=time.time() - 60)
    new, report = build(game)
    text = new.text() or ""
    assert "1936-03-05" in text
    assert "1936-09-01" not in text and "SWE_old_campaign_focus" not in text
    for path in new.paths():
        assert "SWE_old_campaign_focus" not in (new.file(path).get("text") or ""), path
    assert "SWE_old_campaign_focus" not in new.changes_since("chat")
    assert report.generation == 1                     # a first build, not build N+1 of the old tree
    assert len(aside_folders(game["out"])) == 1


# --- the same campaign continued keeps its tree ----------------------------------------------------


def test_376_continue_of_the_save_the_tree_was_built_to_keeps_the_tree(tmp_path):
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI", date="1940-10-01")
    session(tmp_path, llmb("1940.10.01") + llmb("1940.10.02"))
    tree = WF.WorldFile(out, "GER", "HAI")
    assert "AT WAR with YUG" in (tree.text() or "")
    assert tree.read_point()["n"] == 560              # its change log and cursors are kept
    assert "France" in tree.changes_since("speak")
    assert aside_folders(out) == []


def test_376_a_held_tree_comes_back_when_the_load_date_shows_it_is_this_games(tmp_path):
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI", date="1940-10-01")
    _, log = session(tmp_path, "")
    tree = WF.WorldFile(out, "GER", "HAI")
    assert tree.text() is None and not (out / "INDEX.md").exists()
    with log.open("a", encoding="utf-8") as fh:
        fh.write(llmb("1940.10.01"))
    assert "AT WAR with YUG" in (tree.text() or "")
    assert (out / "countries" / "YUG.md").exists()
    assert tree.read_point()["n"] == 560
    assert aside_folders(out) == []


def test_376_a_tree_built_in_this_session_is_kept(tmp_path):
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI")
    age(out, -1)                                      # written after the session began
    session(tmp_path, llmb("1939.08.15"))
    assert "AT WAR with YUG" in (WF.WorldFile(out, "GER", "HAI").text() or "")


def test_376_new_starts_a_fresh_tree_even_for_a_matching_date(tmp_path):
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI", date="1940-10-01")
    campaign, _ = session(tmp_path, llmb("1940.10.01"))
    gate = WF.begin_tree(out, campaign, new=True)
    assert gate.aside is not None and not (out / "INDEX.md").exists()
    assert WF.WorldFile(out, "GER", "HAI").text() is None


def test_376_play_ai_new_and_baked_claim_the_tree_before_the_sight_is_built_text_guard():
    src = Path(WF.__file__).parent
    cli = (src / "cli.py").read_text(encoding="utf-8")
    body = cli[cli.index("def cmd_baked"):cli.index("def _baked_chat")]
    assert body.index("begin_tree(tree_dir, new=bool(args.new))") < body.index("baked.GameSight.build(")
    session_src = (src / "play_session.py").read_text(encoding="utf-8")
    plans = session_src[session_src.index("    def plans("):session_src.index("    def start_helpers(")]
    assert "set_aside(TREE_ROOT(tag, other)" in plans


# --- the other per-matchup stores ---------------------------------------------------------------


def test_376_factions_written_before_the_session_are_not_this_games(tmp_path):
    path = tmp_path / "harness-home" / "factions.json"
    Factions(path).write({"axis": {"name": "axis", "members": ["GER", "ITA", "ROM", "SLO"]}})
    age(path, 3600)
    session(tmp_path, llmb("1939.08.15"))
    assert Factions(path).all() == {} and Factions(path).of("GER") == []
    Factions(path).write({"axis": {"name": "axis", "members": ["GER"]}})     # this game's first save
    assert Factions(path).of("GER") == ["faction:axis"]


def _world(day: str):
    return SimpleNamespace(date=day, enemies=[], controllers={}, countries={}, combats=[])


def test_376_a_front_history_of_another_campaign_at_a_later_date_starts_over(tmp_path):
    old = FrontHistory.for_run(tmp_path)
    old.record(_world("1940.10.1"), "GER", None)
    old.save()
    age(tmp_path / "front_history.json", 3600)
    session(tmp_path, llmb("1941.03.01"))            # another campaign, loaded later in time
    history = FrontHistory.for_run(tmp_path)
    history.record(_world("1941.3.1"), "GER", None)
    assert [s["date"] for s in history.snapshots] == ["1941.3.1"]


def test_376_a_front_history_of_the_continued_campaign_is_kept(tmp_path):
    old = FrontHistory.for_run(tmp_path)
    old.record(_world("1940.10.1"), "GER", None)
    old.save()
    age(tmp_path / "front_history.json", 3600)
    session(tmp_path, llmb("1940.10.01"))
    history = FrontHistory.for_run(tmp_path)
    history.record(_world("1940.11.1"), "GER", None)
    assert [s["date"] for s in history.snapshots] == ["1940.10.1", "1940.11.1"]


@pytest.mark.parametrize("log_text", ["", llmb("1939.08.15")])
def test_376_the_rehearsal_folder_shape_is_judged_from_index_alone(tmp_path, log_text):
    """A tree with an INDEX.md but no readable state file is judged by the index's date."""
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI")
    (out / WF.STATE_FILE).unlink()
    age(out, 3600)
    session(tmp_path, log_text)
    assert_no_old_facts(WF.WorldFile(out, "GER", "HAI").text() or "")
    assert not (out / "INDEX.md").exists()


# --- review: a continued campaign keeps its tree, every launch ----------------------------------


def test_376_continue_of_the_campaigns_latest_save_keeps_a_tree_built_past_it(tmp_path):
    """The normal Continue: the tree was last built from the 1940-10-01 autosave and the log ran on
    to 1940-10-24 before the game was closed. Continue loads that autosave, and the mod's first line
    may come the next day. The tree is this campaign's: it is not set aside."""
    for first_line in ("1940.10.01", "1940.10.02", "1940.10.24", "1940.10.26"):
        root = tmp_path / first_line
        out = rehearsal2_tree(root / "world" / "GER_vs_HAI", date="1940-10-24", save_date="1940-10-01")
        session(root, llmb(first_line))
        tree = WF.WorldFile(out, "GER", "HAI")
        assert "AT WAR with YUG" in (tree.text() or ""), first_line
        assert tree.read_point()["n"] == 560 and aside_folders(out) == [], first_line


def test_376_the_harness_restarted_while_the_game_ran_on_keeps_the_tree(tmp_path):
    """A relaunch mid-session: the game was loaded at 1939-08-15 and has run to 1940-11-01; the
    tree the last harness process built (to 1940-10-24) is this run's."""
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI", date="1940-10-24", save_date="1940-10-01")
    session(tmp_path, llmb("1939.08.15") + llmb("1940.03.01") + llmb("1940.10.24") + llmb("1940.11.01"))
    tree = WF.WorldFile(out, "GER", "HAI")
    assert "AT WAR with YUG" in (tree.text() or "")
    assert aside_folders(out) == []


def test_376_an_earlier_save_of_the_campaign_or_a_new_game_still_sets_the_tree_aside(tmp_path):
    for first_line in ("1940.09.01", "1939.08.15", "1940.10.28"):
        root = tmp_path / first_line
        out = rehearsal2_tree(root / "world" / "GER_vs_HAI", date="1940-10-24", save_date="1940-10-01")
        session(root, llmb(first_line))
        assert_no_old_facts(WF.WorldFile(out, "GER", "HAI").text() or "")
        assert len(aside_folders(out)) == 1, first_line


def test_376_lobby_history_lines_are_not_the_load_date(tmp_path):
    """game.log of the rehearsal: the lobby writes 1936-01-01 history lines before the bookmark or
    save is loaded. They are not the load date: the tree is held, not judged against 1936."""
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI", date="1940-10-24", save_date="1940-10-01")
    campaign, log = session(tmp_path, (
        "[09:52:02][no_game_date]: Resetting game\n"
        "[09:52:05][1936.01.01.12]: Executing History from -1.1.1.1 to  2.1.1.1\n"
        "[09:52:06][1936.01.01.12]: Executing History from 2.1.1.1 to  1936.1.1.12\n"))
    assert campaign.loaded() is None
    tree = WF.WorldFile(out, "GER", "HAI")
    assert tree.text() is None
    with log.open("a", encoding="utf-8") as fh:
        fh.write("[10:03:10][1940.10.01.01]: Launching SINGLEPLAYER-game\n" + llmb("1940.10.01"))
    assert "AT WAR with YUG" in (tree.text() or "")   # Continue: back, and nothing left aside
    assert aside_folders(out) == []


def test_376_launch_after_launch_of_one_campaign_sets_nothing_aside(tmp_path):
    """No loop: each session of the same campaign (Continue) keeps the tree the last one built."""
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI", date="1940-10-24", save_date="1940-10-01")
    # (the save Continue loads, how far the log ran in that session before the game was closed)
    for n, (day, ran_to) in enumerate((("1940.10.01", "1940-11-20"), ("1940.11.01", "1940-12-09"),
                                       ("1940.12.01", "1941-01-03"))):
        WF._GATES.clear()
        session(tmp_path / f"s{n}", llmb(day))
        tree = WF.WorldFile(out, "GER", "HAI")
        assert "AT WAR with YUG" in (tree.text() or ""), day
        state = json.loads((out / WF.STATE_FILE).read_text(encoding="utf-8"))
        # This session's last build: the newest autosave and the log's last date.
        autosave = f"{ran_to[:7]}-01"
        state.update(date=ran_to, log_date=ran_to, save_date=autosave)
        (out / WF.STATE_FILE).write_text(json.dumps(state), encoding="utf-8")
        age(out, 3600)
    assert aside_folders(out) == []


def test_376_a_tree_held_by_a_session_that_ended_comes_back_next_launch(tmp_path):
    """Session 1 holds the tree and ends before the game writes a line (a launch that never got
    going); session 2 Continues the campaign: its tree is back, not lost in an .old folder."""
    out = rehearsal2_tree(tmp_path / "world" / "GER_vs_HAI", date="1940-10-24", save_date="1940-10-01")
    session(tmp_path / "s1", "")
    assert WF.WorldFile(out, "GER", "HAI").text() is None
    assert len(aside_folders(out)) == 1
    WF._GATES.clear()
    session(tmp_path / "s2", llmb("1940.10.01"))
    assert "AT WAR with YUG" in (WF.WorldFile(out, "GER", "HAI").text() or "")
    assert aside_folders(out) == []


def test_376_set_aside_trees_are_capped(tmp_path):
    out = tmp_path / "world" / "GER_vs_HAI"
    for n in range(WF.KEEP_ASIDE + 3):
        (out / "countries").mkdir(parents=True, exist_ok=True)
        (out / "INDEX.md").write_text(f"build {n}\n", encoding="utf-8")
        dest = WF.set_aside(out, f"a new game {n}")
        assert dest is not None
        then = time.time() - 1000 + n                   # set aside in this order, a second apart
        os.utime(dest / WF.ASIDE_NOTE, (then, then))
    kept = aside_folders(out)
    assert len(kept) == WF.KEEP_ASIDE
    builds = sorted(int((p / "INDEX.md").read_text(encoding="utf-8").split()[1]) for p in kept)
    assert builds == list(range(3, WF.KEEP_ASIDE + 3))   # the newest are kept


def test_376_a_front_history_of_the_continued_campaign_is_kept_when_the_first_line_is_a_day_on(tmp_path):
    old = FrontHistory.for_run(tmp_path)
    old.record(_world("1940.10.1"), "GER", None)
    old.save()
    age(tmp_path / "front_history.json", 3600)
    session(tmp_path, llmb("1940.10.02"))
    history = FrontHistory.for_run(tmp_path)
    history.record(_world("1940.11.1"), "GER", None)
    assert [s["date"] for s in history.snapshots] == ["1940.10.1", "1940.11.1"]
