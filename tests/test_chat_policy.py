"""chat_policy: pair cap, daily credits, repeats, acknowledgements, global wakes, the refusal log."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from hoi4_harness.chat import ChatLog, Message
from hoi4_harness.chat_policy import (
    DAILY_CREDITS,
    PAIR_CAP,
    REFUSED_FILE,
    WINDOW_SECONDS,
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


def test_pair_cap_reached_then_refused_then_reset_by_a_new_day_and_the_wall_window(tmp_path):
    policy, log = setup(tmp_path, daily_credits=99)
    day = "1941.06.01"
    texts = ["Will you stop at the Vistula?", "Only if you stay out of Romania.",
             "Romania is not yours to give.", "Then we have nothing more to discuss today."]
    results = [post_if_ok(policy, log, a, b, t, day)
               for (a, b), t in zip([("SOV", "GER"), ("GER", "SOV")] * 2, texts, strict=True)]
    assert [ok for ok, _ in results] == [True] * PAIR_CAP + [False]
    assert results[-1][1].startswith("pair limit")
    assert policy.pair_count("SOV", "GER", day) == PAIR_CAP
    assert not policy.check("GER", "SOV", texts[3], "1941.06.02")[0]   # a new day alone: not yet
    policy.clock.t += WINDOW_SECONDS                                    # and the wall window too
    assert post_if_ok(policy, log, "GER", "SOV", texts[3], "1941.06.02")[0]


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
    questions = ["Will you hold?", "Leningrad?", "Tanks or trucks?", "And Berlin?", "Japan?"]
    answers = ["Yes.", "Leningrad holds.", "We need trucks, not tanks.", "Ask Berlin, not me.",
               "Our pact with Japan stands until it does not."]
    for question, text in zip(questions, answers, strict=True):  # the person always gets an answer
        log.post("person", "SOV", question)
        assert post_if_ok(policy, log, "SOV", "person", text, day)[0]
    assert policy.day_count("SOV", day) == DAILY_CREDITS                   # replies spent nothing
    policy.clock.t += WINDOW_SECONDS
    assert policy.check("SOV", "JAP", "Japan, honour the pact", "1941.06.02")[0]


def test_m5_unprompted_lines_to_the_person_spend_credits(tmp_path):
    """Review 12-16: every line to the person was exempt, so an unprompted line to the person
    had no limit at all. Only a reply to a line of the person's is exempt now."""
    policy, log = setup(tmp_path)
    day = "1941.06.01"
    assert post_if_ok(policy, log, "SOV", "person", "Our front holds for now.", day)[0]
    assert post_if_ok(policy, log, "SOV", "person", "The Finns are restless again.", day)[0]
    ok, reason = policy.check("SOV", "person", "Romania is massing troops on the Prut.", day)
    assert not ok and reason.startswith("daily limit")
    log.post("person", "SOV", "What about Romania?")                   # the person asks
    assert post_if_ok(policy, log, "SOV", "person", "Romania is massing troops on the Prut.", day)[0]
    ok, reason = policy.check("SOV", "person", "And Hungary is not far behind.", day)  # answered
    assert not ok and reason.startswith("daily limit")
    # a person's line to a faction the country is in also asks it
    log.post("person", "faction:axis", "Allies, report.", members=["SOV", "ENG"])
    assert policy.check("SOV", "person", "And Hungary is not far behind.", day)[0]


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


def test_undated_lines_count_by_the_wall_clock(tmp_path):
    policy, log = setup(tmp_path)
    assert post_if_ok(policy, log, "SOV", "ITA", "first undated line to Rome", None)[0]
    assert post_if_ok(policy, log, "SOV", "JAP", "second undated line to Tokyo", None)[0]
    assert not policy.check("SOV", "ENG", "third undated line to London", None)[0]
    policy.clock.t += WINDOW_SECONDS
    assert policy.check("SOV", "ENG", "third undated line to London", None)[0]


def test_m1_a_moving_game_date_does_not_reset_the_counters(tmp_path):
    """Review 12-16: both counters reset on every new game day, a game day passes in ~20 s and a
    reply takes 100 s or more, so the cap almost never stopped a loop. Here the date moves 5 days
    a reply and a reply takes 100 s: the pair still stops at the cap. The credits keep a shorter
    wall window (CREDIT_WINDOW_SECONDS, audit 12-18): five lines 20 s apart still stop at two."""
    policy, log = setup(tmp_path, daily_credits=99)
    texts = iter(["Why the divisions?", "Exercises.", "Fifty is no exercise.", "We disagree.",
                  "Then so be it, Berlin.", "Moscow is warned."])
    sent, day = 0, _game_day_str(0)
    for n, (a, b) in enumerate([("SOV", "GER"), ("GER", "SOV")] * 3):
        policy.clock.t += 100
        day = _game_day_str(5 * n)
        sent += post_if_ok(policy, log, a, b, next(texts), day)[0]
    assert sent == PAIR_CAP
    credits, _ = setup(tmp_path / "credits")
    sent = 0
    for n, to in enumerate(["ITA", "JAP", "ENG", "USA", "FRA"]):
        credits.clock.t += 20
        sent += post_if_ok(credits, credits.log, "SOV", to, f"line {n} to {to}, all different",
                           _game_day_str(5 * n))[0]
    assert sent == DAILY_CREDITS


def test_m1_dated_and_undated_lines_share_one_window(tmp_path):
    """Review 12-16: undated lines (chat answers) and dated ones (speak turns) counted apart, each
    against its own kind, and never added up."""
    policy, log = setup(tmp_path)
    assert post_if_ok(policy, log, "SOV", "ITA", "an undated line to Rome", None)[0]
    assert post_if_ok(policy, log, "SOV", "JAP", "a dated line to Tokyo", "1941.06.01")[0]
    assert not policy.check("SOV", "ENG", "a third line, dated", "1941.06.01")[0]
    assert not policy.check("SOV", "ENG", "a third line, undated", None)[0]


def test_m1_a_paused_game_keeps_the_window_open_past_the_wall_window(tmp_path):
    """Whichever is longer: a paused game (same date) does not open the floor after 15 minutes."""
    policy, log = setup(tmp_path)
    assert post_if_ok(policy, log, "SOV", "ITA", "one", "1941.06.01")[0]
    assert post_if_ok(policy, log, "SOV", "JAP", "two", "1941.06.01")[0]
    policy.clock.t += 2 * WINDOW_SECONDS
    assert not policy.check("SOV", "ENG", "three", "1941.06.01")[0]
    assert policy.check("SOV", "ENG", "three", "1941.06.02")[0]


def _game_day_str(offset: int) -> str:
    import datetime
    d = datetime.date(1941, 1, 1) + datetime.timedelta(days=offset)
    return f"{d.year}.{d.month:02d}.{d.day:02d}"


def test_m2_the_check_runs_under_the_lock_on_the_fresh_history(tmp_path):
    """Review 12-16: send_many checked outside the chat lock, so two responders answering each
    other at once both passed and both posted (14 of 15 trials put a 4th line past a cap of 3)."""
    from hoi4_harness.chat import ChatChannel, PolicyRefusal

    policy, log = setup(tmp_path, daily_credits=99)
    for (a, b), text in zip([("SOV", "GER"), ("GER", "SOV")], ["one", "two"], strict=True):
        assert post_if_ok(policy, log, a, b, text, "1941.06.01")[0]
    other = ChatLog(tmp_path / "chat.jsonl")                  # the other responder's process
    seen = []

    def check(history):
        seen.append(len(history))
        return policy.check("GER", "SOV", "four", "1941.06.01", history=history)[1]

    log.messages()                                            # this process's cache: 2 lines
    other.post("SOV", "GER", "three", "1941.06.01")           # lands between check and post
    with pytest.raises(PolicyRefusal, match="pair limit"):
        log.post("GER", "SOV", "four", "1941.06.01", check=check)
    assert seen == [3] and len(log.messages()) == 3           # nothing written
    out = ChatChannel(log, "GER", tmp_path / "ger_seen.json").send_many(
        "GER", [{"to": "SOV", "text": "four"}], policy, date="1941.06.01")
    assert not out[0].ok and out[0].reason.startswith("pair limit")
    assert len(log.messages()) == 3


_RACER = r"""
import sys, time
from pathlib import Path
from hoi4_harness.chat import ChatChannel, ChatLog
from hoi4_harness.chat_policy import Policy
root, me, other = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
log = ChatLog(root / "chat.jsonl")
channel = ChatChannel(log, me, root / f"{me}_seen.json")
policy = Policy(root / f"run-{me}", log, daily_credits=99)
while not (root / "go").exists():
    time.sleep(0.001)
for n in range(3):
    channel.send_many(me, [{"to": other, "text": f"{me} line {n} " + "x" * n}], policy,
                      date="1941.06.01")
"""


def test_m2_two_racing_processes_stay_within_the_pair_cap(tmp_path):
    import os
    import subprocess
    import sys
    import time

    src = str(Path(__file__).resolve().parents[1] / "src")
    env = {**os.environ, "PYTHONPATH": src + os.pathsep + os.environ.get("PYTHONPATH", "")}
    for trial in range(4):
        root = tmp_path / f"t{trial}"
        root.mkdir()
        procs = [subprocess.Popen([sys.executable, "-c", _RACER, str(root), a, b], env=env)
                 for a, b in (("SOV", "GER"), ("GER", "SOV"))]
        time.sleep(1.5)                                       # both processes up and waiting
        (root / "go").write_text("", encoding="utf-8")
        assert all(p.wait(timeout=60) == 0 for p in procs)
        pair = [m for m in ChatLog(root / "chat.jsonl").messages() if {m.frm, m.to} == {"SOV", "GER"}]
        assert len(pair) == PAIR_CAP, trial
