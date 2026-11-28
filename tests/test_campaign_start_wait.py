"""The campaign start asks the mod for a line and waits for one newer than the request.

Live 11-28, twice: the first request went out on "Initializing Game..." after the lobby's START
and the start gave up at once; and after loading a 1940 save the start read the previous 1936
game's ``ai=1`` from the log and refused sovereign mode."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness.campaign import runner
from hoi4_harness.campaign.runner import CampaignStartError
from hoi4_harness.config import HarnessConfig


class Reached(Exception):
    """begin() got past the first line: the rest of the start is not under test here."""


class Console:
    def __init__(self, env):
        self.env, self.sent = env, []

    def refresh_lines(self, tag):
        return [f"effect {tag} llm_bridge_emit"]

    def send_lines(self, lines):
        self.sent.append(list(lines))
        self.env.requests += 1


class Env:
    """``loading``: requests before the game answers one. ``stale``: the log already holds an
    old game's line, so a read succeeds before any request."""

    def __init__(self, loading=0, stale=False):
        self.loading, self.requests, self.resets = loading, 0, 0
        self.reader = SimpleNamespace(state_lines=1 if stale else 0)
        self.console = Console(self)
        self.adapter = SimpleNamespace(reader=self.reader,
                                       writer=SimpleNamespace(router=SimpleNamespace(console=self.console)))
        self.reached = False

    def reset(self):
        self.resets += 1
        if self.requests > self.loading:
            self.reader.state_lines = max(self.reader.state_lines, 1) + 1    # the fresh line
        if self.reader.state_lines == 0:
            raise RuntimeError("game.log has no LLM Bridge telemetry")

    def read_state(self):
        raise Reached()


class Log:
    def __init__(self):
        self.lines = []

    def line(self, text):
        self.lines.append(text)


def config(**kw):
    return HarnessConfig(country="GER", **kw)


def test_a_game_still_loading_is_asked_again_until_it_logs():
    env, log, slept = Env(loading=2), Log(), []
    with pytest.raises(Reached):
        runner.begin(env, config(), log, sleep=slept.append)
    assert len(env.console.sent) == 3                  # the first request and two repeats
    assert sum("may still be loading" in line for line in log.lines) == 2


def test_the_start_still_gives_up_after_the_wait_and_says_how_long():
    env, log, slept = Env(loading=100), Log(), []
    with pytest.raises(CampaignStartError, match="after requests for 90 s"):
        runner.begin(env, config(campaign_start_wait_s=90), log, sleep=slept.append)
    assert sum(slept) == 90


def test_an_old_games_line_in_the_log_is_not_taken_for_the_loaded_game():
    """The log reads fine before any request (an old game's line), and still the start asks and
    waits for a newer one."""
    env, log, slept = Env(loading=0, stale=True), Log(), []
    with pytest.raises(Reached):
        runner.begin(env, config(), log, sleep=slept.append)
    assert env.console.sent == [["effect GER llm_bridge_emit"]]
    assert env.reader.state_lines == 2


def test_a_game_that_answers_at_once_is_asked_once_and_not_waited_for():
    env, log, slept = Env(loading=0), Log(), []
    with pytest.raises(Reached):
        runner.begin(env, config(), log, sleep=slept.append)
    assert len(env.console.sent) == 1 and slept == []
