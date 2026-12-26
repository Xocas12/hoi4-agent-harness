"""#768: news gathers for a third as long while the country is at war.

The responder and the clock are test_652_plan_gather's: the job loop runs in the test's thread
and "30 s later" costs no time.
"""

from __future__ import annotations

import pytest

from hoi4_harness import responder as R
from hoi4_harness import speed5
from test_652_plan_gather import make, news


def at_war(sov, enemies=("GER",)):
    sov.at_war = lambda: bool(enemies)


def gathered(sov) -> list[float]:
    return [r.get("gathered_s", 0.0) for r in speed5.read_jsonl(sov.run_dir / "timeline.jsonl")
            if r["kind"] == "plan_start"]


def second_turn(sov, clock):
    """One turn, then news that can wait: when does its turn start, counted from the first's end?"""
    news(sov, 1)
    sov._run_jobs()
    ended = clock.t
    news(sov, 2)
    sov._run_jobs()
    return round(clock.t - 6.0 - ended, 1)             # the turn itself is 6 s


def test_768_at_war_the_news_waits_a_third_of_the_gather(tmp_path, monkeypatch):
    sov, clock, turns = make(tmp_path, monkeypatch, 30.0)
    at_war(sov)
    assert sov.gather_s() == pytest.approx(10.0)
    assert second_turn(sov, clock) == pytest.approx(10.0, abs=0.3)
    assert len(turns) == 2 and gathered(sov)[1] == pytest.approx(10.0, abs=0.3)      # (c)
    sov.close()


def test_768_negative_in_peace_the_same_news_waits_the_whole_gather(tmp_path, monkeypatch):
    sov, clock, turns = make(tmp_path, monkeypatch, 30.0)
    at_war(sov, enemies=())
    assert sov.gather_s() == 30.0
    assert second_turn(sov, clock) == pytest.approx(30.0, abs=0.3)
    sov.close()


def test_768_the_war_time_gather_can_be_set_exactly(tmp_path, monkeypatch):
    sov, clock, _turns = make(tmp_path, monkeypatch, 30.0)
    at_war(sov)
    sov.plan_gather_war_s = 4.0
    assert second_turn(sov, clock) == pytest.approx(4.0, abs=0.3)
    sov.plan_gather_war_s = 0.0                         # no gather at war at all
    assert sov.gather_s() == 0.0
    sov.plan_gather_s = 0.0                             # no gather: the war figure sets nothing
    sov.plan_gather_war_s = 9.0
    assert sov.gather_s() == 0.0
    sov.close()


def test_768_at_war_is_what_the_war_ledger_says(tmp_path, monkeypatch):
    from types import SimpleNamespace

    sov, _clock, _turns = make(tmp_path, monkeypatch, 30.0)
    assert sov.at_war() is False                        # no fast path, no ledger: peace
    sov.perception = SimpleNamespace(ledger=SimpleNamespace(fighting=lambda: {"GER": True}))
    assert sov.at_war() is True and sov.gather_s() == pytest.approx(10.0)
    sov.perception = SimpleNamespace(ledger=SimpleNamespace(fighting=lambda: {}))
    assert sov.at_war() is False and sov.gather_s() == 30.0
    sov.perception = None
    sov.close()


def test_768_the_flag_and_the_environment(monkeypatch):
    from hoi4_harness import cli

    parser = cli.build_parser()
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--plan-gather", "30"])
    assert args.plan_gather == 30.0 and args.plan_gather_war is None
    args = parser.parse_args(["play-ai", "--me", "HAI", "--ai", "GER", "--plan-gather", "30",
                              "--plan-gather-war", "5"])
    assert args.plan_gather_war == 5.0
    assert parser.parse_args(["baked", "--tag", "GER", "--game-dir", "x", "--plan-gather-war", "7"]
                             ).plan_gather_war == 7.0
    assert R.gather_from_env({}, R.GATHER_WAR_ENV) is None
    assert R.gather_from_env({R.GATHER_WAR_ENV: "8"}, R.GATHER_WAR_ENV) == 8.0
    assert R.gather_from_env({R.GATHER_WAR_ENV: "soon"}, R.GATHER_WAR_ENV) is None
    assert R.gather_from_env({R.GATHER_WAR_ENV: "0"}, R.GATHER_WAR_ENV) == 0.0
    assert R.gather_from_env({}) == 0.0 and R.gather_from_env({R.GATHER_ENV: "30"}) == 30.0
