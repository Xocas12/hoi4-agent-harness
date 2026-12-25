"""#355: a save from another campaign is never the AI's picture of the world.

Rehearsal 12-18: the game was loaded at 1939-08-15 while the newest file in the save folder was a
stale 1940-04-27 autosave of an earlier campaign. The responder read it before the log had a date
(the responders start before the game), kept it once the date was known, raised "the save still
shows a war" alerts against it, and the chat told the person Poland was already finished.

Here the stale save is test_world_full's (Sweden at war with Germany), re-dated to 1936-09-01;
the log shows the new game at 1936-03-05 with no war.
"""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from hoi4_harness import baked
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness import world_public as P
from hoi4_harness.types import GameState
from orders_helpers import load_layer, write_grid_game
from test_world_file import log_lines, with_ledger
from test_world_full import full_save

STALE_DAY = "1936.9.1.12"         # the other campaign's autosave: months after the log's date


def save_of(day: str) -> str:
    return with_ledger(full_save()).replace('date="1936.3.1.12"', f'date="{day}"')


def age(path: Path, seconds_ago: float) -> None:
    then = time.time() - seconds_ago
    os.utime(path, (then, then))


@pytest.fixture
def game(tmp_path, monkeypatch):
    monkeypatch.setattr(P, "SHOWN", {})          # a read's country names stay in this test
    root = tmp_path / "game"
    layer = load_layer(write_grid_game(root))
    saves = tmp_path / "save games"
    saves.mkdir()
    stale = saves / "autosave.hoi4"
    stale.write_text(save_of(STALE_DAY), encoding="utf-8")
    age(stale, 3 * 86400)                        # written days before this session
    log = tmp_path / "game.log"
    log.write_text("", encoding="utf-8")         # the game has not logged a line yet
    loc = root / "localisation" / "english"
    loc.mkdir(parents=True, exist_ok=True)
    (loc / "countries_l_english.yml").write_text(
        'l_english:\n GER:0 "Germany"\n SWE:0 "Sweden"\n', encoding="utf-8")
    return {"root": root, "layer": layer, "saves": saves, "stale": stale, "log": log,
            "out": tmp_path / "world"}


def tree(game) -> WF.WorldFile:
    return WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                        game_dir=game["root"], layer=game["layer"])


def contra(src) -> list[str]:
    return [a for a in WF.alerts(src) if "still shows a war" in a or "NEW WAR" in a]


# --- the stale save, read before the log had a date, is dropped once it has one ---------------


def test_355_a_stale_save_read_before_the_log_had_a_date_is_dropped_by_the_tree(game):
    world = tree(game)
    world.refresh()                              # no log line yet: the date is unknown
    game["log"].write_text(log_lines(day="1936.03.05"), encoding="utf-8")
    src = world.read()
    assert src.log_date == "1936-03-05"
    assert src.world is None and src.pic is None and src.public is None
    assert src.save_date == ""
    assert contra(src) == []                     # no "the save (1936-09-01) still shows a war"
    assert src.ledger == {}


def test_355_the_observer_drops_a_held_save_dated_after_the_log(game):
    observer = W.WorldObserver("SWE", game["saves"])
    assert observer.refresh(GameState(country="SWE", unknown_fields=["date"])) is not None
    assert observer.refresh(GameState(country="SWE", date="1936-03-05")) is None
    assert observer.picture(GameState(country="SWE", date="1936-03-05")) is None


def test_355_the_chat_context_carries_nothing_from_the_dropped_save(game):
    state = {"now": GameState(country="SWE", unknown_fields=["date"])}
    watch = P.WorldWatch(game["saves"], game["root"], "GER", me="SWE", state=lambda: state["now"])
    sight = baked.GameSight(watch)
    sight.read_now()                             # the first read: the date is still unknown
    state["now"] = GameState(country="SWE", date="1936-03-05")
    watch.check(settle_seconds=0)
    assert watch.text is None and watch.world is None and watch.save_key is None
    assert sight.world() is None                 # the chat prompt gets no save section at all
    assert baked.game_context(game["saves"].parent, game["root"], None, "SWE", "GER", None,
                              sight) == (None, None)


# --- with the session marked (play-ai's responders): the stale save is never read -------------


def test_355_a_save_written_before_the_session_is_refused_while_the_date_is_unknown(game):
    campaign = W.begin_campaign(game["log"], started=time.time() - 60)
    assert campaign.loaded() is None             # the log has no line of this game yet
    assert W.newest_save(game["saves"], None) is None
    assert P.newest_save(game["saves"]) is None
    game["log"].write_text(log_lines(day="1936.03.05"), encoding="utf-8")
    assert campaign.loaded() == "1936-03-05"
    assert W.newest_save(game["saves"], "1936-03-05") is None


def test_355_with_a_session_the_tree_never_shows_the_stale_save(game):
    W.begin_campaign(game["log"], started=time.time() - 60)
    world = tree(game)
    world.refresh()
    game["log"].write_text(log_lines(day="1936.03.05"), encoding="utf-8")
    report = world.refresh()
    src = world.read()
    assert src.world is None and src.public is None and contra(src) == []
    assert world.save_reads == 0
    timeline = " ".join(str(a) for a in world.alerts)
    assert "still shows a war" not in timeline and "1936-09-01" not in timeline
    assert report is not None


def test_355_a_pre_session_save_dated_after_the_log_is_refused_even_within_the_lag(game):
    W.begin_campaign(game["log"], started=time.time() - 60)
    game["stale"].write_text(save_of("1936.3.10.12"), encoding="utf-8")
    age(game["stale"], 3 * 86400)
    game["log"].write_text(log_lines(day="1936.03.05"), encoding="utf-8")
    # 5 days ahead of the log is within LOG_LAG_DAYS, but the file was there before the game ran
    assert W.newest_save(game["saves"], "1936-03-05") is None


# --- a save that is this game's is still used ------------------------------------------------------


def test_355_continue_the_loaded_save_whose_date_is_the_logs_load_date_is_used(game):
    W.begin_campaign(game["log"], started=time.time() - 60)
    game["stale"].write_text(save_of("1936.3.1.12"), encoding="utf-8")
    age(game["stale"], 3 * 86400)                # an old file: the save the person loaded
    game["log"].write_text(log_lines(day="1936.03.01") + log_lines(day="1936.03.05"),
                           encoding="utf-8")
    assert W.CAMPAIGN.loaded() == "1936-03-01"
    assert W.newest_save(game["saves"], "1936-03-05") == game["stale"]
    src = tree(game).read()
    assert src.save_date == "1936-03-01" and src.public is not None and src.world is not None


def test_355_a_save_the_running_game_wrote_is_used_and_may_lead_the_log(game):
    W.begin_campaign(game["log"], started=time.time() - 60)
    game["log"].write_text(log_lines(day="1936.03.05"), encoding="utf-8")
    fresh = game["saves"] / "autosave.hoi4"
    fresh.write_text(save_of("1936.3.10.12"), encoding="utf-8")   # written now, in the session
    assert W.newest_save(game["saves"], "1936-03-05") == fresh
    assert W.newest_save(game["saves"], None) == fresh


def test_355_a_second_load_moves_the_load_date(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(log_lines(day="1936.03.01") + log_lines(day="1936.05.01"), encoding="utf-8")
    campaign = W.Campaign(log, started=time.time() - 60)
    assert campaign.loaded() == "1936-03-01"
    with log.open("a", encoding="utf-8") as fh:  # the person loaded an older save
        fh.write(log_lines(day="1936.02.10") + log_lines(day="1936.02.11"))
    assert campaign.loaded() == "1936-02-10"


def test_355_an_old_game_log_from_the_last_launch_is_not_this_games_load_date(tmp_path):
    log = tmp_path / "game.log"
    log.write_text(log_lines(day="1940.04.27"), encoding="utf-8")
    age(log, 3600)
    assert W.Campaign(log, started=time.time() - 60).loaded() is None


def test_355_the_responder_marks_the_session_before_it_reads_a_save():
    source = Path(baked.__file__).with_name("cli.py").read_text(encoding="utf-8")
    body = source[source.index("def cmd_baked"):source.index("def _baked_chat")]
    assert body.index("W.begin_campaign(game_log)") < body.index("baked.GameSight.build(")
