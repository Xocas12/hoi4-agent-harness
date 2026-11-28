"""The campaign start waits for a game still loading after the lobby's START (live 11-28: the
first request went out on "Initializing Game..." and the start gave up at once)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness.campaign import runner
from hoi4_harness.campaign.runner import CampaignStartError
from hoi4_harness.config import HarnessConfig


class Reached(Exception):
    """begin() got past the first line: the rest of the start is not under test here."""


class Console:
    def __init__(self):
        self.sent = []

    def refresh_lines(self, tag):
        return [f"effect {tag} llm_bridge_emit"]

    def send_lines(self, lines):
        self.sent.append(list(lines))


class Env:
    def __init__(self, fail_times):
        self.fail_times, self.resets = fail_times, 0
        self.console = Console()
        self.adapter = SimpleNamespace(writer=SimpleNamespace(router=SimpleNamespace(console=self.console)))

    def reset(self):
        self.resets += 1
        if self.resets <= self.fail_times:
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
    env, log, slept = Env(fail_times=4), Log(), []
    with pytest.raises(Reached):
        runner.begin(env, config(), log, sleep=slept.append)
    assert env.resets == 5            # the first read, three failed requests, one that lands
    assert len(env.console.sent) == 4 and slept == [45.0] * 3
    assert sum("may still be loading" in line for line in log.lines) == 3


def test_the_start_still_gives_up_after_the_wait_and_says_how_long():
    env, log, slept = Env(fail_times=100), Log(), []
    with pytest.raises(CampaignStartError, match="after requests for 90 s"):
        runner.begin(env, config(campaign_start_wait_s=90), log, sleep=slept.append)
    assert slept == [45.0, 45.0]


def test_a_game_already_logging_is_not_asked_or_waited_for():
    env, log, slept = Env(fail_times=0), Log(), []
    with pytest.raises(Reached):
        runner.begin(env, config(), log, sleep=slept.append)
    assert env.console.sent == [] and slept == []
