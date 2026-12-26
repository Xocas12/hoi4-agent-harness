"""Chat quality from the 12-18 play-ai rehearsal (play-pol-vs-ger, game at about speed 5).

* #361: replies waited behind the responder tick (7 of 12 over 60 s with turns of 5 to 26 s).
* #362: speak turns replayed months-old news as current (April's Italian declarations in November).
* #363: plan-job lines answered for the chat turn, and the real answer was refused.
"""

from __future__ import annotations

import inspect
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import baked, cli
from hoi4_harness import initiative as ini
from hoi4_harness import responder as responder_mod
from hoi4_harness.agent.llm.claude_session import Reply
from hoi4_harness.chat import ChatLog
from hoi4_harness.chat_policy import Policy
from hoi4_harness.initiative import Initiative
from test_baked_chat import DIRECTIVE, World, quiet


def _marks(r, kind):
    path = r.run_dir / responder_mod.TIMELINE_FILE
    if not path.exists():
        return []
    return [row for row in map(json.loads, path.read_text(encoding="utf-8").splitlines())
            if row.get("kind") == kind]


def _wait_for(pred, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.05)
    return False


class Loop:
    """``baked --chat``'s loop (cli._baked_chat): the chat thread if there is one, then tick."""

    def __init__(self, r):
        self.r, self.stop = r, threading.Event()
        getattr(r, "start_chat", lambda: None)()
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        while not self.stop.is_set():
            self.r.tick()
            self.r.kick.wait(0.05)

    def close(self):
        self.stop.set()
        self.r.close()
        self.thread.join(30)


def _answer(text):
    def chat(prompt, session, **_):
        if session.role in ("chat", "quick") and "wrote to you" in prompt:
            return {"messages": [{"to": "person", "text": text}], "wants_plan_change": False}
        return {"messages": [], "wants_plan_change": False}
    return chat


# --- #361: the reply does not wait for the tick ----------------------------------------------------


def test_361_reply_not_blocked_by_slow_tree_pass(tmp_path, monkeypatch):
    """At speed 5 a tree pass after an autosave took 15 s idle and more under load; the chat turn
    ran after it in the same tick. The reply's wait must be about the turn's own time."""
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    passing, slow = threading.Event(), threading.Event()

    def on_log_lines(lines):
        if slow.is_set():
            passing.set()
            time.sleep(6.0)
        return []

    sight = SimpleNamespace(on_log_lines=on_log_lines, tree=None, lookup=lambda *a: None)
    ger = w.responder("GER", _answer("nope, danzig stays mine"), sight=sight)
    loop = Loop(ger)
    try:
        slow.set()
        assert passing.wait(10)                        # a tick is inside its slow tree pass now
        w.log.post("person", "GER", "will you give up danzig?")
        assert _wait_for(lambda: _marks(ger, "chat_reply"), 20)
        mark = _marks(ger, "chat_reply")[0]
        assert mark["sent"] == 1
        assert mark["waited_s"] < mark["turn_s"] + 2, mark
    finally:
        slow.clear()
        loop.close()


def test_361_close_while_a_commit_thread_is_starting_does_not_raise(tmp_path, monkeypatch):
    """The CI flake of the test above (py3.10 and py3.12, runs 51961647599, 51969019115,
    51969208611, 51975831339): the chat turn queued its commit as the test closed the loop, and
    close() picked up the commit thread after it was assigned but before start() returned, so
    join() raised "cannot join thread before it is started". Here start() is held open while
    close() runs, which is that ordering every time."""
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    ger = w.responder("GER", quiet)
    applied = threading.Event()
    monkeypatch.setattr(ger, "apply", lambda staged, why: applied.set())
    starting, release = threading.Event(), threading.Event()
    real_thread = threading.Thread

    class HeldThread(real_thread):
        def start(self):
            starting.set()
            release.wait(5)
            super().start()

    monkeypatch.setattr(responder_mod.threading, "Thread", HeldThread)
    queue = real_thread(target=ger._queue_commit, args=(object(), "test"), daemon=True)
    queue.start()
    assert starting.wait(5)                          # the commit thread is assigned, not started
    threading.Timer(0.2, release.set).start()        # start() returns while close() is running
    ger.close()                                      # raised RuntimeError before the fix
    queue.join(5)
    assert applied.wait(5)                           # the queued commit still ran


def test_361_reply_not_blocked_by_plan_commit(tmp_path, monkeypatch):
    """On 12-18 the tick's apply_live_updates waited 58 s on the plan lock a plan job's apply
    held. The reply must not wait for it, the tick must not either, and what the chat turn
    staged is applied once the lock is free."""
    w = World(tmp_path, monkeypatch, person="POL", llm=())

    def chat(prompt, session, **_):
        if session.role == "chat" and "wrote to you" in prompt:
            session.host.call("add_rule", {"id": "guard_fin", "do": [DIRECTIVE]})
            return {"messages": [{"to": "person", "text": "sure, i'll keep an eye on finland"}],
                    "wants_plan_change": False}
        return {"messages": [], "wants_plan_change": False}

    ger = w.responder("GER", chat)
    held, release = threading.Event(), threading.Event()

    def plan_job_apply():                                # a plan job inside apply()
        with ger._plan_lock:
            held.set()
            release.wait(30)

    holder = threading.Thread(target=plan_job_apply, daemon=True)
    holder.start()
    assert held.wait(5)
    with ger._live_lock:                                 # a queued order settled meanwhile
        ger._live_updates.append(("fired", "r1", {"id": "r1", "do": [], "every_weeks": 1}, []))
    loop = Loop(ger)
    try:
        w.log.post("person", "GER", "will you help with finland?")
        assert _wait_for(lambda: _marks(ger, "chat_reply"), 6), "the reply waited for the plan lock"
        mark = _marks(ger, "chat_reply")[0]
        assert mark["sent"] == 1 and mark["waited_s"] < mark["turn_s"] + 2, mark
        began = time.monotonic()
        ger.tick()                                       # the tick does not wait for the lock
        assert time.monotonic() - began < 2.0
        assert not any(r.get("id") == "guard_fin" for r in ger.plan.get("rules") or [])
        release.set()
        holder.join(5)
        assert _wait_for(lambda: any(r.get("id") == "guard_fin" for r in ger.plan.get("rules") or []),
                         10), "the chat turn's rule was never applied"
    finally:
        release.set()
        loop.close()


def test_361_bound_counts_from_arrival(tmp_path, monkeypatch):
    """A person's line that already waited 50 s gets the quick session at once: the chat session
    (with its tools, up to CHAT_DEADLINE_S) no longer fits the 60 s bound."""
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    ger = w.responder("GER", _answer("not telling you that lol"))
    real = w.log.clock
    w.log.clock = lambda: time.time() - 50.0             # it arrived 50 s ago
    w.log.post("person", "GER", "how many divisions on my border?")
    w.log.clock = real
    result = ger.tick()["chat"]
    assert [s.message.text for s in result.sent] == ["not telling you that lol"]
    assert ger.chat_session.prompts == [] and len(ger.quick_session.prompts) == 1
    mark = _marks(ger, "chat_reply")[0]
    assert mark["path"] == "quick" and mark["waited_s"] <= responder_mod.REPLY_BOUND_S


class Months:
    """News whose game month moves on every tick (speed 5: a month per tick)."""

    def __init__(self):
        self.path, self.lines, self.y, self.m = None, [], 1940, 1
        self._set()

    def _set(self):
        self.month, self.date = (self.y, self.m), f"{self.y}-{self.m:02d}-01"

    def next(self):
        self.y, self.m = (self.y + 1, 1) if self.m == 12 else (self.y, self.m + 1)
        self._set()

    def read(self):
        return []


def test_361_rebuild_min_interval(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    now = [1000.0]
    news = Months()
    ger = w.responder("GER", news=news, clock=lambda: now[0])
    for _ in range(10):                                  # 400 s, ten game months
        news.next()
        now[0] += 40
        ger.tick()
    assert ger.chat_session.months == [] and ger.quick_session.months == []
    # #423: nor the plan and speak sessions: a game month is a real minute at speed 5
    assert ger.plan_session.months == [] and ger.speak_session.months == []
    now[0] += responder_mod.REBUILD_MIN_S
    news.next()
    ger.tick()
    assert len(ger.chat_session.months) == 1 and len(ger.quick_session.months) == 1
    for _ in range(5):
        news.next()
        now[0] += 40
        ger.tick()
    assert len(ger.chat_session.months) == 1             # at most one per REBUILD_MIN_S


def test_361_no_rebuild_while_person_waiting(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    now = [1000.0]
    news = Months()
    ger = w.responder("GER", _answer("hold on, yes"), news=news, clock=lambda: now[0])
    now[0] += responder_mod.REBUILD_MIN_S + 1
    w.log.post("person", "GER", "you there?")              # waiting when the month changes
    news.next()
    ger.tick()
    assert ger.chat_session.months == [] and ger.quick_session.months == []
    assert any(m.to == "person" for m in w.log.messages() if m.frm == "GER")   # answered
    news.next()
    ger.tick()                                           # answered, but under PERSON_QUIET_S ago
    assert ger.chat_session.months == []
    monkeypatch.setattr(responder_mod, "PERSON_QUIET_S", 0.0)
    news.next()
    ger.tick()
    assert len(ger.chat_session.months) == 1


def test_361_baked_chat_starts_the_chat_thread_text_guard():
    assert "responder.start_chat()" in inspect.getsource(cli._baked_chat)


# --- #362: dated news that ages out --------------------------------------------------------------


class Dated:
    """GameNews stand-in: ``notes`` and evt ``pending`` lines for the next read, at ``date``."""

    def __init__(self, date):
        self.path, self.lines, self.pending, self.notes = None, [], [], []
        self.set(date)

    def set(self, date):
        self.date = date
        y, m, _ = (int(x) for x in date.split("-"))
        self.month = (y, m)

    def read(self):
        self.lines, self.pending = self.pending, []
        notes, self.notes = self.notes, []
        return notes


ITA_TARGETS = ["ENG", "FRA", "POL", "CAN", "AST", "SAF", "NZL", "RAJ", "NOR", "DEN", "HOL", "BEL",
               "LUX", "YUG", "GRE", "EGY", "IRQ", "INS", "COG", "MAL", "BRA", "MEX"]


def _speak_prompts(r):
    return [p for p in r.speak_session.prompts if "Nobody wrote to you" in p]


def test_362_key_event_older_than_limit_is_dropped(tmp_path, monkeypatch):
    """April's mass declarations, seen while the speak path is shut (credits spent), are not
    in October's speak prompt; October's own war line is."""
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    news = Dated("1940-04-14")
    ger = w.responder("GER", news=news)
    for text in ("danzig is mine, everyone relax", "polish customs can go home"):
        w.log.post("GER", "global", text, date="1940-04-10")   # the two credits are spent
    news.notes = [f"war: ITA entered a war against {t}" for t in ITA_TARGETS]
    news.pending = [f"[06:32:57][1940.04.14.03] LLMB|v5|evt|tag=ITA|other={t}|kind=21|"
                    for t in ("POL", "ENG")]
    ger.tick()
    assert _speak_prompts(ger) == []                     # shut: nothing offered in April
    news.set("1940-10-14")
    ger.policy.clock = lambda: time.time() + 1000        # the credit window has passed
    news.notes = ["war: ITA declared war on GRE"]
    ger.tick()
    prompts = _speak_prompts(ger)
    assert len(prompts) == 1
    assert "ITA declared war on GRE" in prompts[0]
    assert "against ENG" not in prompts[0] and "against POL" not in prompts[0]
    assert "entered wars against" not in prompts[0]


def test_362_mass_declaration_collapses_to_one_line(tmp_path, monkeypatch):
    notes = [("1940-04-16", f"war: AOI entered a war against {t}") for t in ITA_TARGETS]
    notes.append(("1940-10-09", "war: AOI entered a war against GRE"))
    text = baked.since_you_looked(notes)
    assert text.count("AOI entered") == 2
    assert "[1940-04-16] war: AOI entered wars against 22 countries (ENG, FRA, POL, CAN, ...)" in text
    assert "[1940-10-09] war: AOI entered a war against GRE" in text
    assert "older" not in text
    # and in the speak turn's reasons
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    news = Dated("1940-10-09")
    ger = w.responder("GER", news=news)
    news.notes = [f"war: ITA entered a war against {t}" for t in ITA_TARGETS]
    ger.tick()
    prompt = _speak_prompts(ger)[0]
    why = prompt.split("Why now:")[1].split("\n\n")[0]
    assert why.count("ITA entered") == 1 and "22 countries" in why, why


def test_362_speak_prompt_dates_each_reason(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    news = Dated("1940-10-14")
    ger = w.responder("GER", news=news)
    prompt = ger.speak_prompt([baked.dated_text(("1940-10-09", "war: ITA declared war on GRE"))],
                              [("1940-10-10", "war: MNT entered a war against GRE")])
    assert "- [1940-10-09] war: ITA declared war on GRE" in prompt
    assert "[1940-10-10, 4 days ago] war: MNT entered a war against GRE" in prompt
    assert "Today is 1940-10-14: anything dated weeks before today is old news" in prompt


def _game_log(path: Path, *dates):
    with path.open("a", encoding="utf-8") as fh:
        for d in dates:
            y, m, day = d.split("-")
            fh.write(f"[12:00:00][{y}.{int(m)}.{int(day)}.12][effect.cpp:1]: LLMB|v1|tick|tag=GER\n")
    return path


def test_362_mark_turn_uses_log_date_not_stale_tick_date(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    news = Dated("1940-07-26")                           # the tick's date, standing still
    news.path = _game_log(tmp_path / "game.log", "1940-07-26", "1940-10-14")
    ger = w.responder("GER", news=news)
    ger.queue_speak(["it has been a while"])
    ger.run_pending_speak()
    assert ger.initiative.checked == ini.game_day("1940-10-14")
    speak = _marks(ger, "speak")
    assert speak and speak[0]["now"] == "1940-10-14" and speak[0]["reasons"] == ["it has been a while"]


def test_362_initiative_json_from_other_campaign_is_ignored(tmp_path, monkeypatch):
    run = tmp_path / "play-x" / "ger"
    run.mkdir(parents=True)
    stale = {"checked": ini.game_day("1940-04-27"), "turns": [], "sent": [[time.time(), "1939-08"]] * 5,
             "campaign": "1.0|old-backup"}
    (run / "initiative.json").write_text(json.dumps(stale), encoding="utf-8")
    fresh = Initiative("GER", run, campaign="2.0|new-backup")
    assert fresh.checked is None and fresh.month_left("1939-08-15") == ini.PER_MONTH
    assert fresh.due("1939-08-15") is None               # no turn the moment the game launches
    # the responder reads the campaign from the play session's session.json
    (tmp_path / "play-x" / "session.json").write_text(json.dumps({"started": 2.0, "backup": "nb"}),
                                                      encoding="utf-8")
    assert responder_mod._campaign_key(run) == "2.0|nb"
    # with no campaign key, a date earlier than ``checked`` starts over instead of speaking
    (run / "initiative.json").write_text(json.dumps(stale), encoding="utf-8")
    again = Initiative("GER", run)
    assert again.due("1939-08-15") is None
    assert again.sent == [] and again.checked == ini.game_day("1939-08-15") - 30 + 3


# --- #363: a plan job never answers for the chat turn ---------------------------------------------


def test_363_plan_job_line_to_person_dropped_when_person_wrote_meanwhile(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())

    def plan(text, session, **_):
        w.log.post("person", "GER", "france folded?")      # the person writes mid-turn
        return {"rules": [], "summary": "hold", "messages": [
            {"to": "person", "text": "russia's a grind, manpower's getting thin"},
            {"to": "ITA", "text": "need your fleet in the med"}]}

    ger = w.responder("GER", quiet, plan, initiative=Initiative("GER", None, gap_s=0))
    ger.queue_plan("the person asked for a look", reply_to=["person"])
    result = ger.run_pending_job()
    assert [m.message.to for m in result.sent] == ["ITA"]
    assert not any(f == "GER" and to == "person" for f, to, _ in w.lines())
    # a job the person did not ask for never writes to them either
    def plan2(text, session, **_):
        return {"rules": [], "summary": "hold",
                "messages": [{"to": "person", "text": "romania's grabbing greek land"}]}
    ger2 = w.responder("SOV", quiet, plan2)
    ger2.queue_plan("something happened in the game: ROM took 1 state from GRE")
    assert ger2.run_pending_job().sent == []
    assert "your chat turn answers the person" in ger2.plan_session.prompts[0]


def test_363_unprompted_line_keeps_reply_exemption(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    policy = Policy(tmp_path / "run", log)
    day = "1941.06.10"
    log.post("GER", "global", "barbarossa's on", day, own=True)
    log.post("person", "GER", "france folded but their government bailed to london?")
    log.post("GER", "person", "russia's a grind, manpower's getting thin", day, own=True)
    assert policy.day_count("GER", day) >= policy.daily_credits
    _replies, owes = policy.replies_to_person("GER", log.messages())
    assert owes                                         # the own line did not answer it
    ok, reason = policy.check("GER", "person", "yeah vichy's a puppet, the rest fight on", day)
    assert ok, reason
    # but an own line to the person is still limited
    ok, reason = policy.check("GER", "person", "also my tanks are fine", day, own=True)
    assert not ok and reason.startswith("daily limit")


def test_363_chat_answer_goes_out_after_an_unprompted_line(tmp_path, monkeypatch):
    """The 12-18 France question: credits spent, the person asks, an own line to the person comes
    first (a speak turn here; a plan job on 12-18), then the chat turn's answer must still reach
    them."""
    w = World(tmp_path, monkeypatch, person="POL", llm=())

    def script(text, session, **_):
        if session.role == "speak":
            return {"messages": [{"to": "person", "text": "barbarossa's turning into a meat grinder"}],
                    "wants_plan_change": False}
        if "wrote to you" in text:
            return {"messages": [{"to": "person", "text": "france folded, vichy's a puppet now"}],
                    "wants_plan_change": False}
        return {"messages": [], "wants_plan_change": False}

    ger = w.responder("GER", script, initiative=Initiative("GER", None, gap_s=0, turn_gap_s=0))
    for text in ("barbarossa's on", "the east is mine"):
        w.log.post("GER", "global", text)
    w.log.post("person", "GER", "france folded but their government bailed to london?")
    # Credits spent. Before #363 the speak line went out as "the reply" (exempt) and the answer
    # was then refused with the daily limit; now the speak line is the one refused.
    ger.queue_speak(["a diplomacy check"])
    ger.run_pending_speak()
    result = ger.chat_turn()
    assert [(s.message.to, s.message.text) for s in result.sent] == [
        ("person", "france folded, vichy's a puppet now")]
    assert not [r for r in ger.policy.refusals() if r["text"].startswith("france folded")]


def test_363_refused_answer_is_not_marked_read(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    ger = w.responder("GER", _answer("vichy's a puppet lol"))
    w.log.post("person", "GER", "what happened to france?")
    real = ger.policy.check

    def refuse_person(sender, to, text, game_date=None, history=None, **kw):
        if to == "person":
            return False, "daily limit: 2 lines per 1 game day; wait"
        return real(sender, to, text, game_date, history=history, **kw)

    monkeypatch.setattr(ger.policy, "check", refuse_person)
    seen = ger.chat.seen
    ger.tick()
    assert ger.chat.seen == seen                         # still unread: it is tried again
    assert [m.text for m in ger.chat.wakes(policy=ger.policy)] == ["what happened to france?"]


def test_363_prompt_quotes_latest_line_and_own_last_line(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    prompts = []

    def chat(text, session, **_):
        prompts.append((session.role, text))
        if session.role == "chat":
            return Reply(timed_out=True)                 # the quick session answers too
        return {"messages": [{"to": "person", "text": "i mean the soviets are done soon"}]}

    ger = w.responder("GER", chat)
    w.log.post("person", "GER", "ok wow, barbarossa")
    w.log.post("GER", "person", "yeah barbarossa's real, moscow by winter")
    ger.chat.seen = 2
    w.log.post("person", "GER", "?")
    ger.tick()
    for role in ("chat", "quick"):
        text = [t for r, t in prompts if r == role][0]
        end = text[text.rindex("The latest line to answer"):]
        assert end.startswith('The latest line to answer, from the person (playing POL): "?"'), role
        assert "yeah barbarossa's real, moscow by winter" in end and "status update" in end, role


def test_362_unreadable_log_keeps_the_last_log_date(tmp_path, monkeypatch):
    """A failed read of game.log must not drop back to the tick's date, weeks behind at speed 5:
    the initiative takes a date before ``checked`` for a reload and wipes its budget."""
    w = World(tmp_path, monkeypatch, person="POL", llm=())
    news = Dated("1940-07-26")
    news.path = _game_log(tmp_path / "game.log", "1940-07-26", "1940-10-14")
    ger = w.responder("GER", news=news)
    ger.queue_speak(["it has been a while"])
    ger.run_pending_speak()
    sent = list(ger.initiative.sent)
    monkeypatch.setattr(responder_mod, "log_date", lambda path: None)   # the game holds the file
    assert ger._now_date() == "1940-10-14"
    ger.initiative.due(ger._now_date())
    assert ger.initiative.checked == ini.game_day("1940-10-14") and ger.initiative.sent == sent


def test_363_plan_job_line_the_person_asked_for_is_own(tmp_path, monkeypatch):
    """A plan job the person asked for may write to them, but its line is the country's own: it
    never clears what the chat turn owes the person."""
    w = World(tmp_path, monkeypatch, person="POL", llm=())

    def plan(text, session, **_):
        return {"rules": [], "summary": "hold",
                "messages": [{"to": "person", "text": "orders are in, panzers move on kiev"}]}

    ger = w.responder("GER", quiet, plan, initiative=Initiative("GER", None, gap_s=0))
    ger.queue_plan("the person asked for a look", reply_to=["person"])
    result = ger.run_pending_job()
    assert [m.message.to for m in result.sent] == ["person"]
    line = [m for m in w.log.messages() if m.frm == "GER" and m.to == "person"][-1]
    assert line.own and line.reply_to is None
