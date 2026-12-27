"""#908: GER's first chat answer at 1939-08-15 named wars "since 1942-07-19". The responder
backfilled the previous game's game.log (a 1942 save played in the same rig user folder); the new
game then replaced the log, but the ledger kept the old game's wars until the new game logged a
dated line, and the clock opens paused."""

from __future__ import annotations

from hoi4_harness import perception as P
from test_371_war_ledger import _tick

OLD_GAME = _tick("1942.07.19", {"SOV": 1, "FRA": 0, "ENG": 0, "POL": 1}) + [
    "[09:00:01][1942.07.19.24]: LLMB|v5|evt|tag=GER|other=SOV|kind=1|detail=x",
    "[09:00:01][1942.07.19.24]: LLMB|v5|diplo|k=war|tag=JAP|other=USA|on=1",
]
NEW_GAME_HEAD = ["[06:23:33][no_game_date]: 4497 defines loaded",
                 "[06:25:16][1939.08.15.01]: Launching SINGLEPLAYER-game"]


def _write(path, lines):
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_908_an_old_games_log_replaced_by_a_new_game_leaves_the_state_of_the_war_empty(tmp_path):
    log = tmp_path / "game.log"
    _write(log, OLD_GAME)
    p = P.Perception(log, "GER")
    p.backfill()
    assert "SOV" in p.war_text()                       # the old game's wars, before the new game
    _write(log, NEW_GAME_HEAD)                         # the new game rewrites game.log
    p.poll()
    assert p.war_text() == ""
    assert "1942" not in p.war_text() and "1942" not in p.world_text()


def test_908_the_new_games_own_wars_are_kept(tmp_path):
    log = tmp_path / "game.log"
    _write(log, OLD_GAME)
    p = P.Perception(log, "GER")
    p.backfill()
    _write(log, NEW_GAME_HEAD + _tick("1939.09.01", {"POL": 1}))
    p.poll()
    text = p.war_text()
    assert "POL" in text and "SOV" not in text and "1942" not in text

