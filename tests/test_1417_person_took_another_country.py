"""#1417: play-ai took the person's country once, at start. A person who loaded a save and took
another country was not noticed: the hold on requests followed the old country, and an LLM whose
country they took went on ordering it."""

from __future__ import annotations

import os
import time
from types import SimpleNamespace

import pytest

from hoi4_harness import baked, cmdchannel, deskcmd, play_session
from hoi4_harness.chat import AlertFeed
from hoi4_harness.person_watch import PERSON_FILE, read_person, write_person
from hoi4_harness.responder_watch import QUIT_FILE, STOP_FILE
from test_1294_requests import INDEXES, Game, route
from test_baked_chat import World

SESSIONS: list = []


@pytest.fixture(autouse=True)
def _stop_sessions():
    yield
    while SESSIONS:
        SESSIONS.pop().game_pids.stop()


def _session(tmp_path):
    said: list[str] = []
    saves = tmp_path / "save games"
    saves.mkdir()
    _save(saves / "old_campaign.hoi4", "ITA", time.time() - 7200)      # another session's
    session = play_session.Session(
        "GER", ["SOV", "ENG"], game_dir=tmp_path, user_dir=tmp_path, run_root=tmp_path / "runs",
        out=said.append, running=lambda: False, launch_game=False,
        spawn=lambda argv, **kw: SimpleNamespace(poll=lambda: None, terminate=lambda: None))
    session.start_helpers()
    SESSIONS.append(session)
    return session, saves, said


def _news(said):
    return [line for line in said if "closed" not in line]     # the wait's own words


def _save(path, player, mtime=None):
    path.write_text(f'HOI4txt\nplayer="{player}"\ndate="1939.9.1.1"\n', encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


def _wait_once(session):
    """One pass of play-ai's wait loop with the game running."""
    states = iter([True, True, False])
    session.running = lambda: next(states)
    session.wait(sleep=lambda s: None)


def test_1417_play_ai_says_the_person_plays_another_country_and_what_to_do(tmp_path):
    session, saves, said = _session(tmp_path)
    _wait_once(session)                                  # only the older session's save
    (tmp_path / "game.log").write_text("[1][1939.9.1.1]: LLMB|v5|state|tag=FRA|ai=0\n")
    _save(saves / "autosave.hoi4", "GER")
    _wait_once(session)                                  # ai=0 in the log alone is no change
    assert not _news(said) and read_person(session.dir) is None

    _save(saves / "autosave.hoi4", "FRA", time.time() + 5)
    _wait_once(session)
    text = "\n".join(said)
    assert "You now play FRA, not GER" in text and "--me FRA" in text
    assert read_person(session.dir) == "FRA"
    assert [a.text for a in AlertFeed(session.chat.parent / "alerts.jsonl").alerts()] == _news(said)
    assert not list(session.dir.glob("*/" + STOP_FILE))
    _wait_once(session)
    assert len(_news(said)) == 1                                # once
    session.start_helpers()                              # the next start forgets it
    assert not (session.dir / PERSON_FILE).exists()


def test_1417_the_ai_of_the_country_the_person_takes_is_stopped(tmp_path):
    session, saves, said = _session(tmp_path)
    _save(saves / "autosave.hoi4", "SOV", time.time() + 5)
    _wait_once(session)
    assert (session.dir / "sov" / QUIT_FILE).exists()    # its close() releases what it holds
    assert (session.dir / "sov" / STOP_FILE).exists()    # and the watchdog leaves it stopped
    assert not (session.dir / "eng" / QUIT_FILE).exists()
    assert "it gives no more orders" in "\n".join(said)
    # and the plan rules the game already read stop for a country a person plays
    assert "is_ai = yes tag = SOV } llm_bridge_plan_rules_SOV" in baked.hourly_plan_text(["SOV"])


def test_1417_the_hold_on_requests_follows_the_new_country(tmp_path, monkeypatch):
    game = Game()
    held = route(tmp_path, game)
    held.intents = {"docking_rights": {"answer": "accept", "months": 2}}
    monkeypatch.setitem(deskcmd.REQUEST_HOLDS, "SOV", held)
    world = World(tmp_path, monkeypatch, llm=("SOV",), person="GER")
    sov = world.responder("SOV")
    sov.tick()
    assert cmdchannel.af_sender(INDEXES["GER"]) in held.request_handles()

    write_person(tmp_path / "runs", "FRA")
    sov.tick()
    assert sov.person == "FRA" and held.person == "FRA" and held.intents == {}
    handles = held.request_handles()
    assert cmdchannel.af_sender(INDEXES["FRA"]) in handles
    assert cmdchannel.af_sender(INDEXES["GER"]) not in handles
