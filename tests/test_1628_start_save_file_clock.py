"""#1628: the kept start-day save is this session's file whatever the file clock's resolution.

``os.utime(path)`` stamps the file from the system's coarse clock, which can lag the
``time.time()`` that world.begin_campaign stamped the session with. The copy then read as a save
from before the session and the plan was written from the bookmark alone, with no line saying so
(CI, integ 85b2983f, py3.10). Here the session is stamped ahead of the file clock on purpose."""

from __future__ import annotations

import time
from types import SimpleNamespace

from hoi4_harness import baked
from hoi4_harness import world as W
from test_384_new_game_stale_plan import channel, rehearsal3
from test_406_plan_start_save import start_day_save


def _ahead_of_the_file_clock(monkeypatch, ahead: float = 2.0):
    begin = W.begin_campaign

    def stamped_later(log_path, started=None, start_save=None):
        return begin(log_path, time.time() + ahead, start_save)

    monkeypatch.setattr(W, "begin_campaign", stamped_later)


def _cli_baked_new(tmp_path, monkeypatch):
    from hoi4_harness import cli, paths
    from hoi4_harness.agent.llm import claude_cli

    user, matchup = rehearsal3(tmp_path)
    start_day_save(user, "GER_1939_08_14_12.hoi4")
    path = user / "save games" / "GER_1939_08_14_12.hoi4"
    path.write_text(path.read_text(encoding="utf-8").replace('date="1936.1.1.12"',
                                                             'date="1939.8.14.12"', 1),
                    encoding="utf-8")
    asked = {}
    monkeypatch.setattr(paths, "find_game_dir", lambda *a, **k: user)
    monkeypatch.setattr(claude_cli, "ClaudeCliClient", lambda **kw: object())
    monkeypatch.setattr(baked, "offline_channel", lambda *a: channel())

    def make_plan(client, channel_, tag, player, **kw):
        asked.update(kw)
        return {"rules": []}, SimpleNamespace(rules=[], refused=[], waiting=[])

    monkeypatch.setattr(baked, "make_plan", make_plan)
    monkeypatch.setattr(baked, "install", lambda *a: [])
    monkeypatch.setattr(baked, "save", lambda *a: tmp_path / "plan.json")
    monkeypatch.setenv("HOI4_TREE_ROOT", str(tmp_path / "world"))
    code = cli.main(["baked", "--tag", "GER", "--player", "HAI", "--game-dir", str(tmp_path / "game"),
                     "--mod-dir", str(user / "mod" / "llm_bridge"), "--run-dir", str(matchup / "ger"),
                     "--start", "1939", "--new"])
    return code, asked, matchup / "ger" / "start_1939" / "save games" / "start.hoi4"


def test_1628_session_stamped_after_the_file_clock_still_passes_the_start_day_world(tmp_path,
                                                                                   monkeypatch):
    _ahead_of_the_file_clock(monkeypatch)
    code, asked, _kept = _cli_baked_new(tmp_path, monkeypatch)
    assert code == 0
    assert asked.get("world") and asked["world"].startswith("The game has not started yet.")


def test_1628_the_kept_copy_is_never_older_than_the_session_stamp(tmp_path, monkeypatch):
    _ahead_of_the_file_clock(monkeypatch)
    code, _asked, kept = _cli_baked_new(tmp_path, monkeypatch)
    assert code == 0
    assert kept.is_file()
    assert kept.stat().st_mtime >= W.CAMPAIGN.started
