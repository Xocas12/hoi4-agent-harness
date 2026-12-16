"""chat_policy: pair cap, daily credits, repeats, acknowledgements, global wakes, the refusal log."""

from __future__ import annotations

import json

from hoi4_harness.chat import ChatLog, Message
from hoi4_harness.chat_policy import (
    DAILY_CREDITS,
    PAIR_CAP,
    REFUSED_FILE,
    Policy,
    is_ack,
    wakes,
)


class Clock:
    def __init__(self, t=1_700_000_000.0):
        self.t = t

    def __call__(self):
        self.t += 1
        return self.t


def setup(tmp_path, **kw):
    clock = Clock()
    log = ChatLog(tmp_path / "chat.jsonl", clock=clock)
    return Policy(tmp_path / "run", log, clock=clock, **kw), log


def post_if_ok(policy, log, frm, to, text, date):
    ok, reason = policy.check(frm, to, text, date)
    if ok:
        log.post(frm, to, text, date)
    return ok, reason


def test_pair_cap_reached_then_refused_then_reset_by_a_new_day(tmp_path):
    policy, log = setup(tmp_path, daily_credits=99)
    day = "1941.06.01"
    texts = ["Will you stop at the Vistula?", "Only if you stay out of Romania.",
             "Romania is not yours to give.", "Then we have nothing more to discuss today."]
    results = [post_if_ok(policy, log, a, b, t, day)
               for (a, b), t in zip([("SOV", "GER"), ("GER", "SOV")] * 2, texts, strict=True)]
    assert [ok for ok, _ in results] == [True] * PAIR_CAP + [False]
    assert results[-1][1].startswith("pair limit")
    assert policy.pair_count("SOV", "GER", day) == PAIR_CAP
    assert post_if_ok(policy, log, "GER", "SOV", texts[3], "1941.06.02")[0]      # a new day


def test_pair_cap_reset_by_an_act(tmp_path):
    policy, log = setup(tmp_path, daily_credits=99)
    day = "1941.06.01"
    lines = ["Why are your divisions on the Bug?", "Exercises, nothing more.",
             "Fifty divisions is no exercise."]
    for (a, b), text in zip([("SOV", "GER"), ("GER", "SOV"), ("SOV", "GER")], lines, strict=True):
        assert post_if_ok(policy, log, a, b, text, day)[0]
    assert not policy.check("GER", "SOV", "a fourth line on the border", day)[0]
    policy.record_act("GER", "ordered a pullback", day)
    assert policy.check("GER", "SOV", "a fourth line on the border", day)[0]
    assert (tmp_path / "chat_acts.jsonl").exists()            # beside the chat, shared


def test_daily_credits_and_replies_to_the_person_are_exempt(tmp_path):
    policy, log = setup(tmp_path)
    day = "1941.06.01"
    assert post_if_ok(policy, log, "SOV", "global", "Comrades of the world, hear us", day)[0]
    assert post_if_ok(policy, log, "SOV", "ITA", "Italy, stay neutral", day)[0]
    ok, reason = policy.check("SOV", "JAP", "Japan, honour the pact", day)
    assert not ok and reason.startswith("daily limit")
    assert policy.day_count("SOV", day) == DAILY_CREDITS
    answers = ["Yes.", "Leningrad holds.", "We need trucks, not tanks.", "Ask Berlin, not me.",
               "Our pact with Japan stands until it does not."]
    for text in answers:                                       # the person always gets an answer
        assert post_if_ok(policy, log, "SOV", "person", text, day)[0]
    assert policy.check("SOV", "JAP", "Japan, honour the pact", "1941.06.02")[0]


def test_a_repeat_is_dropped(tmp_path):
    policy, log = setup(tmp_path)
    assert post_if_ok(policy, log, "SOV", "person", "We will hold Moscow at all costs.", "1941.10.01")[0]
    ok, reason = policy.check("SOV", "person", "We will hold Moscow, at all costs!", "1941.10.02")
    assert not ok and reason.startswith("repeat")
    assert policy.check("SOV", "person", "Leningrad is surrounded.", "1941.10.02")[0]
    assert policy.check("SOV", "GER", "We will hold Moscow at all costs.", "1941.10.02")[0]  # other recipient


def test_the_person_is_never_limited(tmp_path):
    policy, log = setup(tmp_path, pair_cap=0, daily_credits=0)
    log.post("person", "SOV", "same")
    assert policy.check("person", "SOV", "same", "1941.01.01") == (True, "")


def test_an_acknowledgement_does_not_wake():
    for text in ("Agreed.", "Noted, thanks.", "OK", "Understood, Moscow.", "Very well."):
        assert is_ack(text), text
    for text in ("Agreed, but only if you leave Finland alone.", "No.", "Why?",
                 "Agreed, we attack Poland tomorrow at dawn together"):
        assert not is_ack(text), text
    ack = Message(1, 0, None, "SOV", "GER", "Agreed.")
    real = Message(2, 0, None, "SOV", "GER", "Why are you massing on the Bug?")
    mine = Message(3, 0, None, "person", "GER", "ok")
    assert not wakes(ack, "GER") and wakes(real, "GER") and wakes(mine, "GER")


def test_global_does_not_wake_and_other_pairs_do_not_wake():
    assert not wakes(Message(1, 0, None, "SOV", "global", "War is coming, who stands with us?"), "GER")
    assert not wakes(Message(1, 0, None, "person", "global", "Hello all"), "GER")
    assert not wakes(Message(1, 0, None, "SOV", "ITA", "Hello Rome, a long message"), "GER")
    assert not wakes(Message(1, 0, None, "GER", "SOV", "Hello Moscow, a long message"), "GER")


def test_the_refusal_log_is_written(tmp_path):
    policy, log = setup(tmp_path, daily_credits=0)
    ok, reason = policy.check("SOV", "GER", "a line nobody will read", "1941.06.01")
    assert not ok
    rows = [json.loads(x) for x in (tmp_path / "run" / REFUSED_FILE).read_text(encoding="utf-8")
            .splitlines()]
    assert rows == policy.refusals()
    assert rows[0]["from"] == "SOV" and rows[0]["to"] == "GER" and rows[0]["reason"] == reason


def test_state_survives_a_restart(tmp_path):
    policy, log = setup(tmp_path, daily_credits=99)
    lines = ["Finland is ours to settle.", "Finland is under our protection.", "Then we disagree."]
    for (a, b), text in zip([("SOV", "GER"), ("GER", "SOV"), ("SOV", "GER")], lines, strict=True):
        assert post_if_ok(policy, log, a, b, text, "1941.06.01")[0]
    fresh = Policy(tmp_path / "run2", ChatLog(tmp_path / "chat.jsonl"), daily_credits=99)
    assert not fresh.check("GER", "SOV", "yet another view on Finland", "1941.06.01")[0]


def test_undated_lines_count_by_the_wall_clock_day(tmp_path):
    policy, log = setup(tmp_path)
    assert post_if_ok(policy, log, "SOV", "ITA", "first undated line to Rome", None)[0]
    assert post_if_ok(policy, log, "SOV", "JAP", "second undated line to Tokyo", None)[0]
    assert not policy.check("SOV", "ENG", "third undated line to London", None)[0]
