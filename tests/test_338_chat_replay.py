"""#338: the 12-18 person-vs-LLM conversation (a person playing POL, the LLM GER), replayed through
the responder with a fake model that does what the 12-18 model and harness did.

The person's 13 lines are the real ones (tests/fixtures/chat_1218/chat.jsonl, copied from the
run's harness-home). The fake model answers each with GER's real 12-18 answer to it, and repeats
the 12-18 failures around it: half the chat turns run out of time (on 12-18 every one did), the
answer comes with a holding stub and with a line of order status, a sentence twice, and the plan
job stages the same rule over and over while the live channel is not ready (the 2,000-character
"rule ger_poland_push: set_front_order goes into the plan ..." dump). GER's own date lags once
(the reply stamped 08-16 after a line sent on 08-22) while the game, and so game_date.json, is
at 08-22. The harness's game date itself never goes back here: in one game it does not, and
when it does (a reload or a new game, line 32 of the 12-18 chat) the old dates are not a floor.

None of the issue's 1-5 may reach the chat: no holding stub, no plan or order status, no line cut
inside a word or repeating a sentence, every line from the person answered inside REPLY_BOUND_S,
every line dated with the game date and the dates monotonic per sender, and the chat command
printing "Poznań" through a pipe on Windows."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

from hoi4_harness import responder as R
from hoi4_harness.agent.llm.claude_session import Reply
from hoi4_harness.chat import ELLIPSIS, _day
from test_baked_chat import World

FIXTURE = Path(__file__).parent / "fixtures" / "chat_1218" / "chat.jsonl"
STUB = "Give me a moment, I'm looking into it and will answer properly shortly."
STATUS = ("Update on my orders: rule ger_poland_push: set_front_order goes into the plan: it takes "
          "effect at the next launch, not now (the live channel is still finding its cells in the "
          "game's memory)")
#: The game dates of GER's 12-18 lines, one per person line (the last ones repeat).
DATES = ["1939-08-15", "1939-08-16", "1939-08-22", "1939-08-16", "1939-09-19", "1939-09-26",
         "1939-10-01", "1939-10-27", "1939-11-08", "1939-11-14", "1939-12-06", "1939-12-10",
         "1940-04-28"]
#: Bad patterns of the issue, as regexes on a line to the person.
BAD = [r"give me a moment", r"looking into it", r"answer properly", r"update on my orders",
       r"\brule [a-z0-9_]+:", r"set_front_order", r"goes into the plan", r"live channel",
       r"next launch", r"planning turn"]


def transcript() -> tuple[list[str], list[str]]:
    """(the person's lines, GER's real answer to each): the first GER line after each person
    line that is neither the stub nor an order update."""
    rows = [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines()]
    person, answers = [], []
    for i, row in enumerate(rows):
        if row["from"] != "person":
            continue
        person.append(row["text"])
        answer = "ok."
        for later in rows[i + 1:]:
            if later["from"] == "person":
                break
            if later["text"] != STUB and not later["text"].startswith("Update on my orders"):
                answer = later["text"]
                break
        answers.append(answer)
    return person, answers


class DateNews:
    def __init__(self):
        self.lines, self.pending = [], []
        self.set(DATES[0])

    def set(self, date):
        self.date = date
        y, m, _ = (int(x) for x in date.split("-"))
        self.month = (y, m)

    def read(self):
        self.lines, self.pending = self.pending, []
        return []


def replay(tmp_path, monkeypatch):
    person, answers = transcript()
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    news = DateNews()
    state = {"i": 0}
    deadlines: list[tuple[str, float]] = []

    def chat(text, session, **_):
        i = state["i"]
        if session.role == "speak":
            return {"messages": [], "wants_plan_change": False}
        if text.startswith("These messages were not sent"):
            return {"messages": [], "wants_plan_change": False}
        if session.role == "quick":
            return {"messages": [{"to": "person", "text": answers[i]}], "wants_plan_change": False}
        if i % 2 == 0:                       # the 12-18 chat turn: out of time
            return Reply(timed_out=True, elapsed_s=30.0)
        first = answers[i].split(". ")[0].rstrip(".") + "."
        return {"messages": [{"to": "person", "text": STUB},
                             {"to": "person", "text": f"{first} {answers[i]} {first}"},
                             {"to": "person", "text": STATUS * 3}],
                "wants_plan_change": True}

    def plan(text, session, **_):
        for _ in range(6):
            session.host.call("add_rule", {"id": "ger_poland_push", "do": [
                {"name": "set_ai_directive", "arguments": {"directive": "protect", "target": "FIN"}}]})
        return {"rules": [], "summary": "Take Danzig.", "messages": []}

    logged: list[str] = []
    ger = w.responder("GER", chat, plan, news=news, log=logged.append)
    for session in (ger.chat_session, getattr(ger, "quick_session", None), ger.speak_session):
        if session is None:
            continue
        ask = session.ask

        def recording(text, images=(), deadline_s=25.0, _ask=ask, _role=session.role, **kw):
            deadlines.append((_role, deadline_s))
            return _ask(text, images, deadline_s, **kw)
        session.ask = recording
    # The game's date as the harness reads it: GER's lagging reading never sets it back.
    write_date, dates_seen = w.log.set_game_date, []

    def harness_date(date, _write=write_date, game_log=None):
        if date:
            dates_seen.append(date)
            _write(max(dates_seen, key=_day), game_log=game_log)
    w.log.set_game_date = harness_date
    for i, line in enumerate(person):
        state["i"] = i
        news.set(DATES[i])
        w.log.post("person", "GER", line)
        ger.tick()
        ger.run_pending_job()
    return w, ger, person, answers, logged, deadlines


def ger_lines(w):
    return [m for m in w.log.messages() if m.frm == "GER"]


def test_338_the_models_own_holding_line_goes_out_as_written_since_467(tmp_path, monkeypatch):
    # #338 refused the stub and the order status as "not a player's words"; since #467 how the
    # country talks is its own call, so what it wrote goes out (tidied, cut to the chat's length).
    w, ger, *_rest, logged, _ = replay(tmp_path, monkeypatch)
    lines = ger_lines(w)
    assert lines, "GER said nothing"
    assert any(m.text == STUB for m in lines)
    assert not any("reads like a bot" in line for line in logged)


def test_338_a_line_is_never_cut_inside_a_word_and_never_repeats_a_sentence(tmp_path, monkeypatch):
    w, _ger, _person, answers, *_ = replay(tmp_path, monkeypatch)
    for m in ger_lines(w):
        assert len(m.text) <= getattr(R, "PLAYER_MAX_CHARS", 600), len(m.text)
        body = m.text[:-len(ELLIPSIS)] if m.text.endswith(ELLIPSIS) else m.text
        source = next((a for a in [*answers, STUB, STATUS * 3] if body.split(". ")[-1][:40] in a),
                      None)
        assert source is not None, m.text
        # The last word is whole: the line ends on a sentence end, or where the source has a space.
        tail = body.split()[-1]
        assert re.search(r"[.!?]['\")]*$", body) or re.search(
            re.escape(tail) + r"(\s|$)", source), m.text
        sentences = [s.strip().lower() for s in re.split(r"(?<=[.!?])\s+", body) if s.strip()]
        assert len(sentences) == len(set(sentences)), m.text


def test_338_every_line_from_the_person_is_answered_inside_the_bound(tmp_path, monkeypatch):
    w, ger, person, *_rest, deadlines = replay(tmp_path, monkeypatch)
    rows = w.log.messages()
    for i, m in enumerate(rows):
        if m.frm != "person":
            continue
        nxt = next((r for r in rows[i + 1:] if r.frm == "person"), None)
        replies = [r for r in rows[i + 1:] if r.frm == "GER" and r.to == "person"
                   and (nxt is None or r.id < nxt.id)]
        assert replies, f"no answer to: {m.text}"
    marks = [json.loads(line) for line in
             (ger.run_dir / R.TIMELINE_FILE).read_text(encoding="utf-8").splitlines()]
    waits = [row["waited_s"] for row in marks if row["kind"] == "chat_reply"]
    bound = getattr(R, "REPLY_BOUND_S", 60.0)
    assert len(waits) == len(person) and all(0 <= s <= bound for s in waits), waits
    # The deadlines the turns were given fit the stated bound: the chat turn, its interrupt
    # grace, the quick turn and a tick.
    chat = max(d for role, d in deadlines if role == "chat")
    quick = max(d for role, d in deadlines if role == "quick")
    assert chat + 3.0 + quick + R.TICK_S <= bound, (chat, quick)


def test_338_every_line_carries_the_game_date_and_dates_never_go_back(tmp_path, monkeypatch):
    w, *_ = replay(tmp_path, monkeypatch)
    rows = w.log.messages()
    assert all(m.date for m in rows[1:]), [(m.id, m.frm, m.date) for m in rows]
    for sender in ("person", "GER"):
        days = [_day(m.date) for m in rows if m.frm == sender and m.date]
        assert days == sorted(days), (sender, [m.date for m in rows if m.frm == sender])


def test_338_the_chat_command_prints_non_ascii_through_a_pipe(tmp_path, monkeypatch):
    w, *_ = replay(tmp_path, monkeypatch)
    assert any("Poznań" in m.text for m in w.log.messages())
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    env["PYTHONPATH"] = str(Path(R.__file__).resolve().parents[1])
    # What a Windows pipe gets (cp1252), forced on every OS: CI's Linux pipe is UTF-8 already,
    # where this test would pass with the fix reverted.
    env["PYTHONIOENCODING"] = "cp1252"
    out = subprocess.run([sys.executable, "-m", "hoi4_harness.cli", "chat", "--chat", str(w.log.path),
                          "--last", "40"], capture_output=True, env=env, timeout=120)
    assert out.returncode == 0, out.stderr
    assert "Poznań".encode() in out.stdout and b"Pozna?" not in out.stdout
