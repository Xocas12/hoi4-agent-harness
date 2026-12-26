"""The world file as the baked player's ``world`` view and header line, and the save the log trails.

The game is test_world_file's (Sweden, the LLM's country, at war with Germany, the person's).
"""

from __future__ import annotations

import os
import time

import pytest

from hoi4_harness import hooks
from hoi4_harness import world as W
from hoi4_harness import world_file as WF
from hoi4_harness import world_file_view as V
from test_world_file import (
    game,  # noqa: F401 - the fixture
    log_lines,
    new_save,
)
from test_world_full import full_save


@pytest.fixture
def wired(game, monkeypatch):  # noqa: F811 - the fixture above
    """The plugin's builder for this game, registered as builder() would make it, no thread."""
    monkeypatch.setattr(V, "BACKGROUND", False)
    monkeypatch.setattr(V, "_BUILDERS", {})
    world = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                         game_dir=game["root"], layer=game["layer"])
    found = V.Builder(world, game["saves"], game["log"])
    V._BUILDERS[("SWE", "GER", str(game["saves"]))] = found
    ctx = hooks.ViewContext(index=None, tag="SWE", player="GER", save_path=game["saves"] / "autosave.hoi4")
    return found, ctx


def test_the_plugin_is_listed_and_offers_the_world_view():
    assert "world_file_view" in hooks.PLUGINS
    hooks.load()
    assert "world" in hooks.VIEWS and V.world_line in hooks.GOVERNMENT
    assert "world (the world file: no id = its INDEX" in hooks.view_descriptions()


def test_a_look_before_the_first_build_answers_at_once_and_says_so(wired):
    found, ctx = wired
    started = time.time()
    out = V.world_view(ctx, None)
    assert time.time() - started < 1.0
    assert out["status"] == "building" and "first build" in out["note"]
    assert V.world_line(ctx)[0].startswith("- the world file (view world, id=<file> to open one): its "
                                           "first build started with this save")


def test_no_save_and_no_game_files_are_explained_not_built(monkeypatch):
    monkeypatch.setattr(V, "_BUILDERS", {})
    monkeypatch.setattr(V, "BACKGROUND", False)
    assert V.world_view(hooks.ViewContext(tag="SWE", player="GER"), None)["status"] == "waiting"
    out = V.world_view(hooks.ViewContext(tag="SWE", player="GER", save_path=os.path.abspath("x.hoi4")),
                       None)
    assert "playset" in out["error"] and V._BUILDERS == {}
    assert V.world_line(hooks.ViewContext(tag="SWE", player="GER")) == []


def test_the_index_a_file_a_page_and_a_search_after_a_build(wired, game):  # noqa: F811
    found, ctx = wired
    assert found.step() is True
    index = V.world_view(ctx, None)
    assert index["id"] == "INDEX.md" and index["text"].startswith("# World file: you play Sweden (SWE)")
    assert len(index["text"]) < 15000
    wars = V.world_view(ctx, "world/wars.md")
    assert wars["view"] == "world" and wars["id"] == "world/wars.md" and "GER vs SWE" in wars["text"]
    assert V.world_view(ctx, "wars")["id"] == "world/wars.md"
    assert V.world_view(ctx, "GER")["id"] == "countries/GER.md"
    missing = V.world_view(ctx, "nothing-here")
    assert "no file" in missing["error"] and "INDEX.md" in missing["files"]
    hits = V.world_view(ctx, "find:Germany")
    assert hits["view"] == "world" and hits["matches"] > 0
    line = V.world_line(ctx)
    assert line[0].startswith("- the world file (view world, id=<file> to open one) is built to 1936-03-05")


def test_opening_the_index_marks_it_read(wired, game):  # noqa: F811
    found, ctx = wired
    found.step()
    V.world_view(ctx, None)
    with game["log"].open("a", encoding="utf-8") as handle:
        handle.write(log_lines("1936.03.12", focus="SWE_build_the_fleet"))
    assert found.step() is True
    since = V.world_view(ctx, None)["text"].split("## Changed since you last looked", 1)[1]
    assert "SWE_rearm -> SWE_build_the_fleet" in since.split("## Files", 1)[0]
    again = V.world_view(ctx, None)["text"].split("## Changed since you last looked", 1)[1]
    assert "SWE_build_the_fleet" not in again.split("## Files", 1)[0]


def test_the_builder_rebuilds_only_when_the_save_or_the_log_changed(wired, game, monkeypatch):  # noqa: F811
    found, ctx = wired
    calls = []
    real = found.world.refresh
    monkeypatch.setattr(found.world, "refresh", lambda: calls.append(1) or real())
    assert found.step() is True
    assert found.step() is False and len(calls) == 1          # nothing new: no pass at all
    with game["log"].open("a", encoding="utf-8") as handle:
        handle.write(log_lines("1936.03.06"))
    assert found.step() is True and len(calls) == 2
    new_save(game, full_save(), day="1936.3.8.12")
    assert found.step() is True and len(calls) == 3


def test_a_build_that_fails_is_a_note_not_a_crash(wired, monkeypatch):
    found, ctx = wired

    def boom():
        raise RuntimeError("save gone")

    monkeypatch.setattr(found.world, "refresh", boom)
    assert found.step() is True and "save gone" in found.error


# --- the new month's save is read although the log has not reached its date yet ----------------------


def test_a_save_a_few_days_ahead_of_the_log_is_this_moment(tmp_path):
    folder = tmp_path / "saves"
    folder.mkdir()
    old = folder / "old.hoi4"
    old.write_text(full_save(date="1936.2.1.12"), encoding="utf-8")
    new = folder / "autosave.hoi4"
    new.write_text(full_save(date="1936.3.1.12"), encoding="utf-8")
    now = time.time()
    os.utime(old, (now - 30, now - 30))
    os.utime(new, (now - 20, now - 20))
    # Weekly telemetry: the last log line is of 02-24 when the game writes the save of 03-01.
    assert W.newest_save(folder, "1936-02-24") == new
    assert W.newest_save(folder, "1936-02-28") == new          # the game has no 02-29 (#706)
    # --telemetry-hours 720 (every 30 days): the last tick can be a whole month before the save.
    assert W.newest_save(folder, "1936-01-31") == new
    # A save more than one telemetry interval ahead is another (later) game left in the folder.
    assert W.newest_save(folder, "1935-12-20") is None


def test_the_save_lag_covers_every_supported_telemetry_cadence():
    from hoi4_harness import cadence

    assert W.LOG_LAG_DAYS > max(cadence.SLOW_DAYS)


def test_the_world_file_reads_the_new_save_before_the_next_log_tick(game):  # noqa: F811
    world = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                         game_dir=game["root"], layer=game["layer"])
    world.refresh()                                     # save of 03-01, log to 03-05
    assert "- GER vs SWE" in (game["out"] / "world/wars.md").read_text(encoding="utf-8")
    with game["log"].open("a", encoding="utf-8") as handle:
        handle.write(log_lines("1936.03.28"))           # the last tick before the new month
    new_save(game, full_save().replace("war_relation=", "old_war="), day="1936.4.1.12")
    world.refresh()
    assert "- GER vs SWE" not in (game["out"] / "world/wars.md").read_text(encoding="utf-8")
    index = (game["out"] / "INDEX.md").read_text(encoding="utf-8")
    assert "autosave of 1936-04-01, 4 days newer than the last log line" in index
    assert "-4 days old" not in index


# --- review fixes ---------------------------------------------------------------------------------


def test_a_save_still_being_written_does_not_start_a_pass(wired, game):  # noqa: F811
    found, _ = wired
    assert found.step() is True
    temp = game["saves"] / "autosave_temp.hoi4"
    temp.write_text("HOI4txt\n", encoding="utf-8")
    later = time.time() + 120
    os.utime(temp, (later, later))
    assert found.key()[0][0].endswith("autosave.hoi4")
    assert found.step() is False


def test_another_campaign_of_the_same_pair_starts_a_new_change_log(game):  # noqa: F811
    first = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                         game_dir=game["root"], layer=game["layer"])
    first.refresh()
    # The next run: an earlier campaign date (another game, or a reload) in the same folder.
    game["log"].write_text(log_lines("1936.02.10", focus="SWE_other_path"), encoding="utf-8")
    new_save(game, full_save(), day="1936.2.1.12")
    second = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                          game_dir=game["root"], layer=game["layer"])
    report = second.refresh()
    assert report.generation == 1 and report.changes == 0
    changes = (game["out"] / "changes.md").read_text(encoding="utf-8")
    assert "SWE_rearm" not in changes and "nothing has changed since the first build" in changes


# --- one parse per save: the builder takes what the chat already read -----------------------------


def test_a_shared_build_never_parses_the_save(game, monkeypatch):  # noqa: F811
    """The game's WorldWatch read the public world and the OwnView's observer read the own
    country; the world file is built from those two, and both readers raise if called."""
    from hoi4_harness import world_public as WP

    monkeypatch.setattr(V, "BACKGROUND", False)
    monkeypatch.setattr(V, "_BUILDERS", {})
    save = game["saves"] / "autosave.hoi4"
    public = WP.read(save)
    observer = W.WorldObserver("SWE", game["saves"], layer=game["layer"], others=("GER",))
    from hoi4_harness.types import GameState

    observer.refresh(GameState(country="SWE", unknown_fields=["date"]))
    assert observer.world is not None

    def no_parse(*args, **kwargs):
        raise AssertionError("the builder parsed the save again")

    monkeypatch.setattr(WP, "read", no_parse)
    monkeypatch.setattr(W, "read_world", no_parse)
    world = WF.WorldFile(game["out"], "SWE", "GER", save_dir=game["saves"], log_path=game["log"],
                         game_dir=game["root"], layer=game["layer"])
    found = V.Builder(world, game["saves"], game["log"], shared=True)
    found.ctx = hooks.ViewContext(index=None, tag="SWE", player="GER", save_path=save)
    assert found.step() is False                     # no shared objects yet: it waits, no read
    found.ctx = hooks.ViewContext(index=None, tag="SWE", player="GER", save_path=save, world=public,
                                  observer=observer)
    assert found.step() is True and found.error is None
    assert "- GER vs SWE" in (game["out"] / "world/wars.md").read_text(encoding="utf-8")
    assert found.ready and found.world.last.date.startswith("1936-03")
    # The OwnView's observer is not touched (a copy answers the world file's looks).
    assert "refresh" not in observer.__dict__
