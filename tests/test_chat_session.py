"""Acceptance for Track 4, headless: a fake three-party session (the person plays ENG; SOV and GER
are LLM responders that always answer whoever woke them). The pair loop must end at the cap, and
the person must never see a private line between the two LLMs unless spectating."""

from __future__ import annotations

import datetime
import itertools

import pytest

from hoi4_harness.chat import ChatChannel, ChatLog, Typing
from hoi4_harness.chat_gui import OVERHEARD, ChatModel
from hoi4_harness.chat_policy import PAIR_CAP, Policy
from hoi4_harness.players import PlayersRegistry

LINES = itertools.cycle([
    "Your divisions on the border are a provocation.",
    "Then move yours back from the Bug first.",
    "We will not discuss Romania while you hold Bessarabia.",
    "Finland is none of your concern.",
    "Trade continues only if the oil keeps flowing.",
    "Our patience with Berlin is not endless.",
    "Moscow has been warned, and that is all.",
])


class FakeResponder:
    """A stand-in for the chat responder (Track 3), with a canned model: wake, type, answer each
    sender through send_many under the shared policy, mark seen."""

    def __init__(self, tag, log, policy, typing, tmp_path):
        self.tag = tag
        self.channel = ChatChannel(log, tag, tmp_path / f"{tag}_seen.json")
        self.policy = policy
        self.typing = typing
        self.calls = 0
        self.woken_by: list[str] = []

    def turn(self, date):
        woke = self.channel.wakes(policy=self.policy)
        if not woke:
            return 0
        self.calls += 1                                   # one model call
        self.woken_by += [m.to for m in woke]
        self.channel.brief_lines()
        targets = sorted({m.frm for m in woke})
        self.typing.set(self.tag, targets[0])
        out = self.channel.send_many(self.tag, [{"to": t, "text": next(LINES)} for t in targets],
                                     self.policy, date=date)
        self.typing.clear(self.tag)
        self.channel.mark_seen()
        return sum(1 for r in out if r.ok)


def _date(offset: int) -> str:
    d = datetime.date(1941, 6, 1) + datetime.timedelta(days=offset)
    return f"{d.year}.{d.month:02d}.{d.day:02d}"


def run_session(tmp_path, max_rounds=50, policy=True, days_per_round=0, daily_credits=99):
    log = ChatLog(tmp_path / "chat.jsonl")
    typing = Typing(tmp_path / "typing.json")
    # Daily credits out of the way by default: the pair cap alone must end the loop.
    responders = {t: FakeResponder(t, log, Policy(tmp_path / f"run-{t}", log, daily_credits=daily_credits)
                                   if policy else None, typing, tmp_path)
                  for t in ("SOV", "GER")}
    date = _date(0)
    log.post("GER", "global", "Germany seeks only peace in the east.", date)
    log.post("SOV", "GER", "Explain the forty divisions in Poland.", date)
    log.post("person", "SOV", "Will you hold if Germany attacks?")
    rounds = 0
    while rounds < max_rounds:
        rounds += 1
        date = _date(days_per_round * rounds)
        sent = sum(r.turn(date) for r in responders.values())
        if not sent and not any(r.channel.wakes() for r in responders.values()):
            break
    return log, responders, rounds


def test_pair_loop_ends_at_the_cap(tmp_path):
    log, responders, rounds = run_session(tmp_path)
    assert rounds < 50                                         # it ended by itself
    pair = [m for m in log.messages() if {m.frm, m.to} == {"SOV", "GER"}]
    assert len(pair) == PAIR_CAP
    reasons = [r["reason"] for t in ("SOV", "GER") for r in Policy(tmp_path / f"run-{t}", log).refusals()]
    assert reasons and all(r.startswith("pair limit") for r in reasons)   # the cap stopped it
    # the person got an answer from SOV, outside the pair cap
    assert [m.frm for m in log.messages() if m.to == "person"] == ["SOV"]
    # global lines woke no one
    assert all(to != "global" for r in responders.values() for to in r.woken_by)
    assert Typing(tmp_path / "typing.json").now() == []


@pytest.mark.parametrize("days_per_round,daily_credits", [(1, 99), (5, 99), (1, 2), (5, 2)])
def test_m1_pair_loop_ends_while_the_game_date_moves(tmp_path, days_per_round, daily_credits):
    """Review 12-16: in a running game the date moves between every two replies (a game day is
    ~20 s, a reply 100 s or more). With the counters reset per game day this ran 40/40 rounds and
    80 pair lines; the window must hold across the date change."""
    log, _, rounds = run_session(tmp_path, days_per_round=days_per_round, daily_credits=daily_credits)
    assert rounds < 50
    assert sum(1 for m in log.messages() if {m.frm, m.to} == {"SOV", "GER"}) <= PAIR_CAP
    assert [m.frm for m in log.messages() if m.to == "person"] == ["SOV"]   # the person answered


def test_without_the_policy_the_pair_never_stops(tmp_path):
    """The negative control: the same two responders with no policy talk until the round limit."""
    log, _, rounds = run_session(tmp_path, max_rounds=20, policy=False)
    assert rounds == 20
    assert sum(1 for m in log.messages() if {m.frm, m.to} == {"SOV", "GER"}) >= 20


def test_person_never_sees_dms_unless_spectating(tmp_path):
    log, _, _ = run_session(tmp_path)
    registry = PlayersRegistry(tmp_path / "players.json", alive=lambda pid: True)
    person = ChatModel(log, registry, ("ENG",))
    seen = [line for c in person.channels() for line in person.lines(c.id)]
    dms = [m for m in log.messages() if m.is_direct]
    assert dms and not any(m.text in line for m in dms for line in seen)
    assert not any(m.is_direct for m in log.visible_to("person", person_tags=("ENG",)))
    spy = ChatModel(log, registry, ("ENG",), spectate=True)
    assert [m.id for m in spy.conversation(OVERHEARD)] == [m.id for m in dms]
    assert sum(1 for c in spy.channels() if c.id == OVERHEARD) == 1
