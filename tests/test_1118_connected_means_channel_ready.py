"""#1118 (follow-up to #1071): connected means the mod writes for the country and its channel is ready.

In P0 (KaiserreduX, 12-27) RUS had 274 LLMB lines and its channel never attached (#1096): the first
#1071 notice cleared on the first mod line and would have told the person nothing was wrong while
the LLM could not act. The fixture ``tests/fixtures/p0_kx_1071`` is cut from that run's evidence:
the channel journals' state rows (FRA ready, RUS three failed locates) and a slice of its game.log
(both countries' mod lines, 1936-01-01 to 1936-01-08), every line kept as the game wrote it.
"""

from __future__ import annotations

import json
import shutil
import time
from pathlib import Path

import pytest

from hoi4_harness import connection

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "p0_kx_1071"
EVIDENCE = Path("C:/dev/hoi4-rehearse/livechecks/P0/evidence")
NAMES = {"FRA": "Commune of France", "RUS": "Russian Republic"}


def _session(tmp_path, *, live=True, journals=True, log_lines=None) -> Path:
    session, user = tmp_path / "session", tmp_path / "user"
    (user / "logs").mkdir(parents=True)
    session.mkdir()
    log = (FIXTURE / "game.log").read_text(encoding="utf-8")
    (user / "logs" / "game.log").write_text(log if log_lines is None else log_lines, encoding="utf-8")
    if journals:
        for tag in ("fra", "rus"):
            shutil.copytree(FIXTURE / tag, session / tag, copy_function=shutil.copyfile)
    row = {"ais": ["FRA", "RUS"], "user_dir": str(user), "started": time.time() - 60}
    if live is not None:
        row["live_channel"] = live
    (session / "session.json").write_text(json.dumps(row), encoding="utf-8")
    return session


def _line(session) -> str | None:
    watch = connection.Watch.for_session(session, every=0.0)
    return watch.line(NAMES.get)


def test_1118_p0_fra_is_connected_and_rus_cannot_give_orders(tmp_path):
    text = _line(_session(tmp_path))
    assert text.startswith("Russian Republic cannot give new orders: the harness failed 3 times")
    assert "plan still runs" in text and "start play-ai again" in text
    assert "Commune of France" not in text                       # FRA is ready
    assert "AI mod is not running" not in text                   # the mod runs for both


def _journal(session, tag, rows):
    path = session / tag.lower() / "memchannel.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for state in rows:
            fh.write(json.dumps({"kind": "state", "tag": tag, "state": state, "was": "x"}) + "\n")


def test_1118_the_first_locate_is_not_a_warning_and_a_failed_one_says_still_trying(tmp_path):
    session = _session(tmp_path, journals=False)
    watch = connection.Watch.for_session(session, every=0.0)
    # the mod writes for both, no journal yet: the channel is starting, nothing alarming
    assert watch.line(NAMES.get) == ("Commune of France and Russian Republic: connecting to the game "
                                     "(the first time takes a few minutes).")
    _journal(session, "FRA", ["waiting", "locating"])
    _journal(session, "RUS", ["waiting", "locating"])
    assert "connecting to the game" in watch.line(NAMES.get)
    _journal(session, "FRA", ["ending_disc", "echo", "ready"])
    _journal(session, "RUS", ["backoff", "detached", "locating"])
    text = watch.line(NAMES.get)
    assert text == ("Russian Republic: the AI mod runs and its plan runs in the game, but its new "
                    "orders cannot reach the game yet. The harness is still trying.")
    _journal(session, "RUS", ["backoff", "detached", "locating", "backoff"])
    assert watch.line(NAMES.get).startswith("Russian Republic cannot give new orders")
    _journal(session, "RUS", ["detached", "locating", "ending_disc", "echo", "ready"])
    assert watch.line(NAMES.get) is None                          # both can act now


def test_1118_a_channel_lost_later_brings_the_notice_back(tmp_path):
    session = _session(tmp_path, journals=False)
    watch = connection.Watch.for_session(session, every=0.0)
    _journal(session, "FRA", ["locating", "ready"])
    _journal(session, "RUS", ["locating", "ready"])
    assert watch.line(NAMES.get) is None
    _journal(session, "RUS", ["detached", "locating"])
    assert watch.line(NAMES.get) == ("Russian Republic lost its link to the game and the harness is "
                                     "reconnecting. Its plan still runs; new orders wait until the "
                                     "link is back.")
    _journal(session, "RUS", ["backoff", "locating", "backoff", "locating", "backoff"])
    assert watch.line(NAMES.get).startswith("Russian Republic cannot give new orders")
    _journal(session, "RUS", ["locating", "ready"])
    assert watch.line(NAMES.get) is None
    _journal(session, "FRA", ["paused"])                          # the game paused: still connected
    assert watch.line(NAMES.get) is None


def test_1118_without_the_live_channel_the_mods_lines_are_enough(tmp_path):
    assert _line(_session(tmp_path, live=False, journals=False)) is None
    # a session written before the flag: a country's channel counts once its journal exists
    other = tmp_path / "old"
    other.mkdir()
    assert _line(_session(other, live=None, journals=False)) is None
    assert _line(_session(tmp_path / "old2", live=None)).startswith("Russian Republic cannot")


def test_1118_no_mod_line_is_still_the_mod_not_running(tmp_path):
    dated = "".join(f"[12:00:00][1936.01.0{d}.12]: something\n" for d in (1, 2, 3))
    text = _line(_session(tmp_path, journals=False, log_lines=dated))
    assert text.startswith("Commune of France and Russian Republic have not connected after 2 game days")
    assert "AI mod is not running" in text


def test_1118_the_last_launchs_journal_does_not_count(tmp_path):
    import os

    session = _session(tmp_path)
    old = time.time() - 3600
    for tag in ("fra", "rus"):
        os.utime(session / tag / "memchannel.jsonl", (old, old))
    # this launch has written nothing to either journal yet: both are starting, RUS's old
    # failures and FRA's old ready are the last game's
    assert _line(session) == ("Commune of France and Russian Republic: connecting to the game "
                              "(the first time takes a few minutes).")


def test_1118_play_ai_records_whether_the_live_channel_is_on():
    source = (Path(__file__).resolve().parents[1] / "src" / "hoi4_harness" / "play_session.py"
              ).read_text(encoding="utf-8")
    assert '"live_channel": bool(self.live_channel)' in source


@pytest.mark.skipif(not (EVIDENCE / "rus-memchannel.jsonl").is_file(),
                    reason="needs the P0 evidence on the rig PC")
def test_1118_the_real_p0_evidence(tmp_path):
    session, user = tmp_path / "session", tmp_path / "user"
    (user / "logs").mkdir(parents=True)
    shutil.copyfile(EVIDENCE / "game.log", user / "logs" / "game.log")
    for tag in ("fra", "rus"):
        (session / tag).mkdir(parents=True)
        shutil.copyfile(EVIDENCE / f"{tag}-memchannel.jsonl", session / tag / "memchannel.jsonl")
    (session / "session.json").write_text(json.dumps(
        {"ais": ["FRA", "RUS"], "user_dir": str(user), "started": time.time() - 60,
         "live_channel": True}), encoding="utf-8")
    text = _line(session)
    assert text.startswith("Russian Republic cannot give new orders") and "Commune" not in text
