"""#323: LLM countries speak first. The cadence and budgets (initiative.Initiative), the new
output paths (a speak turn's and a plan job's lines through the same chat path a reply uses), the
prompts, and a fake game in which two LLM countries talk without anyone writing first."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from types import SimpleNamespace

from hoi4_harness import initiative as ini
from hoi4_harness import responder as responder_mod
from hoi4_harness.chat import ChatChannel, ChatLog
from hoi4_harness.initiative import Initiative, key_events
from test_baked_chat import World, quiet


class Clock:
    """Starts at the real time: chat lines carry the real time, and the policy compares."""

    def __init__(self, t=None):
        self.t = time.time() if t is None else t

    def __call__(self):
        return self.t


class DateNews:
    """GameNews stand-in whose date the test moves."""

    def __init__(self, date="1939-09-01"):
        self.lines, self.pending, self.notes = [], [], []
        self.set(date)

    def set(self, date):
        self.date = date
        y, m, _ = (int(x) for x in date.split("-"))
        self.month = (y, m)

    def read(self):
        self.lines, self.pending = self.pending, []
        notes, self.notes = self.notes, []
        return notes


def add_days(date, n):
    y, m, d = (int(x) for x in date.split("-"))
    day = ini.game_day(date) + n
    y, rest = divmod(day, 365)
    if rest == 0:
        y, rest = y - 1, 365
    month = max(i for i, start in enumerate(ini._MONTH_START) if start < rest)
    return f"{y}-{month + 1:02d}-{rest - ini._MONTH_START[month]:02d}"


# --- the cadence ----------------------------------------------------------------------------------


def test_323_cadence_first_check_soon_then_every_n_game_days(tmp_path):
    clock = Clock()
    i = Initiative("GER", tmp_path, every_days=30, first_days=3, turn_gap_s=0, clock=clock)
    assert i.due("1939-09-01") is None                      # the first date seen: not yet
    assert i.due("1939-09-03") is None
    reasons = i.due("1939-09-04")                           # first_days later: a diplomacy check
    assert reasons and "diplomacy check" in reasons[0]
    i.mark_turn("1939-09-04")
    clock.t += 600
    assert i.due("1939-09-20") is None                      # within every_days of the last check
    assert i.due("1939-10-04")                              # 30 game days on: due again


def test_323_a_key_event_offers_a_turn_at_once(tmp_path):
    clock = Clock()
    i = Initiative("GER", tmp_path, turn_gap_s=0, clock=clock)
    assert i.due("1939-09-01") is None
    assert i.due("1939-09-01", ["war: GER declared war on POL"]) == ["war: GER declared war on POL"]


def test_323_turn_budget_per_hour_and_min_gap(tmp_path):
    clock = Clock()
    i = Initiative("GER", tmp_path, turns_per_hour=3, turn_gap_s=90, clock=clock)
    key = ["war: GER declared war on POL"]
    assert i.due("1939-09-01", key)
    i.mark_turn("1939-09-01")
    clock.t += 30
    assert i.due("1939-09-02", key) is None                 # under the 90 s gap
    for _ in range(2):
        clock.t += 100
        assert i.due("1939-09-02", key)
        i.mark_turn("1939-09-02")
    clock.t += 100
    assert i.due("1939-09-03", key) is None                 # 3 turns this hour
    clock.t += 3600
    assert i.due("1939-09-03", key)


def test_323_key_events_are_the_news_players_talk_about():
    alerts = [SimpleNamespace(kind="relations", text="war: GER declared war on POL"),
              SimpleNamespace(kind="breakthrough", text="Breakthrough at Lodz"),
              SimpleNamespace(kind="control", text="state 10 went from POL to GER"),
              SimpleNamespace(kind="stale_log", text="the log went quiet")]
    notes = ["war: POL capitulated (GER on the other side)", "peace conference began: GER (a winner) "
             "and POL (a loser)", "ITA joined GER's faction", "your plan's rule 'x' started",
             "event ger.1: you took option 1"]
    got = key_events(alerts, notes)
    assert got == ["war: GER declared war on POL", "Breakthrough at Lodz",
                   "war: POL capitulated (GER on the other side)",
                   "peace conference began: GER (a winner) and POL (a loser)", "ITA joined GER's faction"]


# --- the message budget ---------------------------------------------------------------------------


def _admit_and_send(i, msgs, date, replies_to=()):
    """admit, then record every kept line as sent (a channel that refuses nothing)."""
    kept, held = i.admit(msgs, date, replies_to)
    i.record([m["to"] for m in kept], date, replies_to)
    return kept, held


def test_323_rate_limit_per_turn_per_month_and_gap(tmp_path):
    clock = Clock()
    i = Initiative("GER", tmp_path, per_month=3, per_turn=2, gap_s=60, clock=clock)
    msgs = [{"to": "POL", "text": "a"}, {"to": "global", "text": "b"}, {"to": "ITA", "text": "c"}]
    kept, held = _admit_and_send(i, msgs, "1939-09-01")
    assert [m["text"] for m in kept] == ["a", "b"] and [h[0] for h in held] == ["ITA"]
    assert "at most 2 lines" in held[0][2]
    clock.t += 10
    kept, held = _admit_and_send(i, [{"to": "POL", "text": "d"}], "1939-09-02")
    assert kept == [] and "give the others a moment" in held[0][2]          # the wall-clock gap
    clock.t += 100
    kept, _ = _admit_and_send(i, [{"to": "POL", "text": "e"}, {"to": "POL", "text": "f"}], "1939-09-03")
    assert [m["text"] for m in kept] == ["e"]                               # month: 3 of 3
    clock.t += 100
    kept, held = _admit_and_send(i, [{"to": "POL", "text": "g"}], "1939-09-20")
    assert kept == [] and "this game month" in held[0][2]
    assert i.due("1939-09-20", ["war: x"]) is None                          # and no turn offered
    # a reply to whoever wrote is never held, even with the month spent
    kept, held = _admit_and_send(i, [{"to": "person", "text": "h"}], "1939-09-21", ["person"])
    assert [m["text"] for m in kept] == ["h"] and held == []
    # a new month opens the budget again; the counts survive a restart
    clock.t += 100
    again = Initiative("GER", tmp_path, per_month=3, per_turn=2, gap_s=60, clock=clock)
    assert again.month_left("1939-09-25") == 0 and again.month_left("1939-10-01") == 3


def test_323_a_reply_addressed_as_player_or_human_is_still_a_reply(tmp_path):
    # The channel reads "player", "human" and "me" as the person: so must the budget, or a reply
    # to the person is charged as speaking first and, with the month spent, never sent.
    i = Initiative("GER", None, per_month=0)
    msgs = [{"to": to, "text": "hi"} for to in ("player", "Human", "me", "person")]
    kept, held = i.admit(msgs, "1939-09-01", ["person"])
    assert [m["to"] for m in kept] == ["player", "Human", "me", "person"] and held == []
    assert i.record(["player", "Human"], "1939-09-01", ["person"]) == 0
    # and "all" / "everyone" is the global channel
    kept, held = i.admit([{"to": "everyone", "text": "x"}], "1939-09-01", ["global"])
    assert len(kept) == 1 and held == []


def test_323_a_reply_to_player_reaches_the_person_with_the_budget_spent(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="ENG", llm=("GER",))

    def chat(text, session, **_):
        return {"messages": [{"to": "player", "text": "No."}], "wants_plan_change": False}

    ger = w.responder("GER", chat, initiative=Initiative("GER", None, per_month=0))
    w.log.post("person", "GER", "Leave Poland alone.")
    result = ger.tick()["chat"]
    assert [(m.message.to, m.message.text) for m in result.sent] == [("person", "No.")]
    assert result.refused == []


def test_323_only_lines_really_sent_use_the_budget(tmp_path, monkeypatch):
    # A line chat_policy refuses (here: every line, as if the pair cap were hit) must not use up
    # the month, or a country can spend its whole budget and say nothing.
    w = World(tmp_path, monkeypatch, person="ENG", llm=("GER",))

    def plan(text, session, **_):
        return {"rules": [], "summary": "hold", "messages": [
            {"to": "ITA", "text": "Join me."}, {"to": "HUN", "text": "Need help?"}]}

    init = Initiative("GER", None, per_month=2, gap_s=0)
    ger = w.responder("GER", quiet, plan, initiative=init)
    from hoi4_harness.chat import Refused

    monkeypatch.setattr(ger.chat, "send_many", lambda tag, msgs, *a, **k: [
        Refused(m["to"], m["text"], "pair limit") for m in msgs])
    for _ in range(3):
        ger.queue_plan("check")
        result = ger.run_pending_job()
        assert result.sent == [] and {r.reason for r in result.refused} == {"pair limit"}
    assert init.month_left(ger._date()) == 2 and init.sent == []


def test_323_concurrent_senders_cannot_both_pass_the_gap(tmp_path, monkeypatch):
    # The speak, plan-job and chat threads share one Initiative. Two of them sending at once must
    # not both pass the gap and per-turn checks.
    w = World(tmp_path, monkeypatch, person="ENG", llm=("GER",))
    init = Initiative("GER", tmp_path, per_turn=2, gap_s=60)
    ger = w.responder("GER", quiet, initiative=init)
    from hoi4_harness.chat import Sent

    gate = threading.Barrier(2, timeout=5)
    real_admit = init.admit

    def admit(*a, **k):
        out = real_admit(*a, **k)
        try:
            gate.wait(timeout=0.5)       # without the lock both threads are here at once
        except threading.BrokenBarrierError:
            pass
        return out

    monkeypatch.setattr(init, "admit", admit)
    monkeypatch.setattr(ger.chat, "send_many", lambda tag, msgs, *a, **k: [
        Sent(SimpleNamespace(to=m["to"], text=m["text"])) for m in msgs])
    sent = []

    def go(to):
        s, _r = ger._send_own([{"to": to, "text": "a"}, {"to": to, "text": "b"}], [])
        sent.extend(s)

    threads = [threading.Thread(target=go, args=(to,)) for to in ("ITA", "HUN")]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(sent) == 2 and len(init.sent) == 2


def test_323_state_file_is_written_atomically(tmp_path, monkeypatch):
    calls = []
    import hoi4_harness.world_file as wf

    real = wf.write_atomic
    monkeypatch.setattr(wf, "write_atomic", lambda path, text, *a: calls.append(path) or real(path, text))
    i = Initiative("GER", tmp_path)
    i.record(["POL"], "1939-09-01")
    assert calls == [tmp_path / "initiative.json"]
    assert Initiative("GER", tmp_path).month_left("1939-09-02") == ini.PER_MONTH - 1


# --- the prompts ------------------------------------------------------------------------------------


HUMAN = ("talk the whole time", "threaten", "bargain", "ask for help", "boast", "keep your word or bluff",
         "never says anything is unusual", "start a conversation")


def test_323_prompts_tell_the_model_to_talk_like_a_player_and_to_speak_first(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="ENG", llm=("GER", "SOV"))
    ger = w.responder("GER")
    for session in (ger.chat_session, ger.plan_session, ger.speak_session):
        for words in HUMAN:
            assert words in session.system, (session.role, words)
        assert "with the person (they play ENG)" in session.system
        assert "Only talk about what your country can see" in session.system   # the fog holds
        assert "stays quiet" not in session.system
    assert "speak first" in ger.speak_session.system and "nothing worth saying" in ger.speak_session.system
    assert "say something" in ger.plan_session.system
    prompt = ger.speak_prompt(["war: GER declared war on POL"])
    assert "Nobody has said anything in the chat yet. Someone has to go first." in prompt
    assert "person (they play ENG)" in prompt and "SOV (another LLM-played country)" in prompt
    assert "Most of the time a player stays quiet" not in prompt
    nobody = World(tmp_path / "np", monkeypatch, person=None, llm=("GER", "POL")).responder("GER")
    assert "with any other country" in nobody.speak_session.system
    assert "the person" not in nobody.speak_session.system
    assert "person" not in nobody.speak_prompt(["x"])


# --- the output paths -------------------------------------------------------------------------------


def test_323_a_speak_turn_runs_on_its_own_session_with_a_long_deadline(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="ENG", llm=("GER",))
    deadlines = []

    def speak(text, session, **_):
        return {"messages": [{"to": "person", "text": "Your border looks thin. Want to talk?"}],
                "wants_plan_change": False}

    news = DateNews()
    ger = w.responder("GER", speak, news=news)
    ask = ger.speak_session.ask
    ger.speak_session.ask = lambda text, images=(), deadline_s=25.0, **kw: (
        deadlines.append(deadline_s), ask(text, images, deadline_s, **kw))[1]
    news.notes = ["war: ENG declared war on GER"]
    out = ger.tick()
    assert out["speak"] is not None and deadlines == [responder_mod.SPEAK_DEADLINE_S]
    assert responder_mod.SPEAK_DEADLINE_S >= 90
    assert ger.chat_session.prompts == []                    # the reply session stayed free
    assert ("GER", "person", "Your border looks thin. Want to talk?") in w.lines()
    assert "Since you last looked" in ger.speak_session.prompts[0]           # the news rides along
    assert "war: ENG declared war on GER" in ger.speak_session.prompts[0]


def test_323_the_person_is_answered_while_a_speak_turn_is_still_thinking(tmp_path, monkeypatch):
    """Threaded, as in a game: the speak turn runs in the background and a line from the person
    is answered by the chat session meanwhile; then the speak turn's line goes out."""
    w = World(tmp_path, monkeypatch, person="ENG", llm=("GER",))
    release = threading.Event()

    def script(text, session, **_):
        if session.role == "speak":
            assert release.wait(10)
            return {"messages": [{"to": "global", "text": "Germany will not be threatened."}],
                    "wants_plan_change": False}
        return {"messages": [{"to": "person", "text": "Hello. Busy week."}], "wants_plan_change": False}

    news = DateNews()
    ger = w.responder("GER", script, news=news)
    ger.threaded = True
    news.notes = ["war: ENG declared war on GER"]
    ger.tick()                                               # queues the speak turn and returns
    assert ger._speak_thread is not None and ger._speak_thread.is_alive()
    w.log.post("person", "GER", "Hi there")
    ger.tick()
    assert w.lines()[-1] == ("GER", "person", "Hello. Busy week.")
    news.notes = ["war: ENG declared war on ITA"]
    ger.tick()                                               # busy: no second turn queued
    assert len(ger.speak_session.prompts) == 1
    release.set()
    ger._speak_thread.join(10)
    assert ("GER", "global", "Germany will not be threatened.") in w.lines()


def test_323_a_line_that_arrives_while_speaking_still_wakes_the_reply(tmp_path, monkeypatch):
    """The speak turn never marks the chat read, and sending does not either: POL's line that
    landed just before GER's own is answered."""
    w = World(tmp_path, monkeypatch, person=None, llm=("GER", "POL"))

    def script(text, session, **_):
        if "Nobody wrote" in text:
            w.log.post("POL", "GER", "What are your troops doing on my border?")   # lands mid-turn
            return {"messages": [{"to": "POL", "text": "Danzig is German. Think it over."}],
                    "wants_plan_change": False}
        return {"messages": [{"to": "POL", "text": "Exercises. Nothing more, for now."}],
                "wants_plan_change": False}

    news = DateNews()
    ger = w.responder("GER", script, news=news)
    news.notes = ["war: SOV declared war on GER"]
    ger.tick()
    out = ger.tick()
    assert out["chat"] is not None
    assert "POL (an LLM-played country) wrote to you: What are your troops" in ger.chat_session.prompts[0]


def test_323_channel_send_leaves_an_unread_line_unread(tmp_path):
    log = ChatLog(tmp_path / "chat.jsonl")
    ger = ChatChannel(log, "GER")
    log.post("POL", "GER", "Talk to me.")
    ger.send("POL", "Coming.")
    assert [m.text for m in ger.wakes()] == ["Talk to me."]


def test_323_plan_job_lines_go_through_the_budget_replies_do_not(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="ENG", llm=("GER",))

    def plan(text, session, **_):
        assert "Put in messages whatever you would say" in text
        return {"rules": [], "summary": "hold", "messages": [
            {"to": "person", "text": "On it."}, {"to": "ITA", "text": "Join me against France."},
            {"to": "global", "text": "Germany wants peace."}, {"to": "HUN", "text": "Need help?"}]}

    ger = w.responder("GER", quiet, plan, initiative=Initiative("GER", None, per_turn=1))
    ger.queue_plan("the person asked", reply_to=["person"])
    result = ger.run_pending_job()
    said = [(m.message.to, m.message.text) for m in result.sent]
    assert ("person", "On it.") in said and ("ITA", "Join me against France.") in said
    assert len(said) == 2                                    # one own line per turn
    assert any("at most 1 lines of your own" in f for f in ger.feedback)


def test_323_a_reply_turn_line_to_a_third_party_counts_as_own_initiative(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="ENG", llm=("GER",))

    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "No."}, {"to": "ITA", "text": "ENG is asking."},
                             {"to": "HUN", "text": "So is everyone."}], "wants_plan_change": False}

    ger = w.responder("GER", chat, initiative=Initiative("GER", None, per_turn=1))
    w.log.post("person", "GER", "Leave Poland alone.")
    result = ger.tick()["chat"]
    assert [m.message.to for m in result.sent] == ["person", "ITA"]
    assert any(r.to == "HUN" and r.reason.startswith("not sent:") for r in result.refused)
    assert len(ger.chat_session.prompts) == 1               # a budget hold is not retried


# --- a fake game: two LLM countries, nobody writes first ----------------------------------------------


def _two_llms(tmp_path, monkeypatch, per_month=ini.PER_MONTH):
    w = World(tmp_path, monkeypatch, person=None, llm=("GER", "POL"))
    clock = Clock()
    w.log.clock = clock                                     # the lines' times, for the policy

    topics = ["the corridor", "Danzig", "the Baltic coast", "Silesian coal", "the Slovak border",
              "Lithuania", "an armistice", "prisoners", "Memel", "the harvest", "Romania", "rail lines"]

    def script_for(me, other):
        def script(text, session, **_):
            n = len(session.prompts)
            topic = topics[n % len(topics)]
            if "Nobody wrote to you" in text:   # distinct lines: chat_policy refuses near-repeats
                return {"messages": [{"to": other, "text": f"{me} opens ({n}). What about {topic}?"}],
                        "wants_plan_change": False}
            return {"messages": [{"to": other, "text": f"{me} answers ({n}): {topic}, maybe."}],
                    "wants_plan_change": False}
        return script

    news = {"GER": DateNews(), "POL": DateNews()}
    rs = {}
    for me, other in (("GER", "POL"), ("POL", "GER")):
        rs[me] = w.responder(me, script_for(me, other), news=news[me], clock=clock,
                             initiative=Initiative(me, tmp_path / me, per_month=per_month,
                                                   clock=clock))
        rs[me].policy.clock = clock
    return w, clock, news, rs


def test_323_two_llms_exchange_messages_without_anyone_writing_first(tmp_path, monkeypatch):
    w, clock, news, rs = _two_llms(tmp_path, monkeypatch)
    assert w.lines() == []                                  # nobody has written
    date = "1939-09-01"
    for _ in range(12):                                     # a few game days, 2 real minutes apart
        for tag in ("GER", "POL"):
            news[tag].set(date)
            rs[tag].tick()
        clock.t += 120
        date = add_days(date, 1)
    lines = w.lines()
    assert any(f == "GER" and to == "POL" for f, to, _ in lines)
    assert any(f == "POL" and to == "GER" for f, to, _ in lines)
    # each side was woken by the other's line, in a reply turn naming it
    assert any("POL (an LLM-played country) wrote to you" in p for p in rs["GER"].chat_session.prompts)
    assert any("GER (an LLM-played country) wrote to you" in p for p in rs["POL"].chat_session.prompts)
    # and at least one side spoke first, unprompted
    assert any("opens" in t for _f, _t, t in lines)


def test_323_two_chatty_llms_stay_within_the_budgets_over_a_game_year(tmp_path, monkeypatch):
    w, clock, news, rs = _two_llms(tmp_path, monkeypatch, per_month=3)
    date = "1939-09-01"
    for _ in range(120):                                    # 360 game days, 3 a tick, 40 s a tick
        for tag in ("GER", "POL"):
            news[tag].set(date)
            news[tag].notes = ["war: GER declared war on POL"]   # a key event every tick
            rs[tag].tick()
        clock.t += 40
        date = add_days(date, 3)
    hours = 120 * 40 / 3600
    for tag, r in rs.items():
        speaks = len(r.speak_session.prompts)
        assert 1 <= speaks <= ini.TURNS_PER_HOUR * (hours + 1)
        months: dict[str, int] = {}
        for m in w.log.messages():
            if m.frm == tag and "opens" in m.text:
                months[ini.game_month(m.date)] = months.get(ini.game_month(m.date), 0) + 1
        assert months and max(months.values()) <= 3         # per_month, every game month
    assert len(w.lines()) < 120                             # far from a line per tick


# --- a replayed run: the 1939 GER/POL game.log through baked.GameNews --------------------------------


FIXTURE = Path(__file__).parent / "fixtures" / "real_1939_ger_pol_game_log.txt"


def test_323_replayed_1939_log_two_llms_talk_and_the_war_is_spoken_about(tmp_path, monkeypatch):
    """The bridge lines of a real 1939 game.log (fixtures/real_1939_ger_pol_game_log.txt: 1939-08-15 to
    08-30, GER declares war on POL) are replayed into a game.log, 12 lines a minute, and read by
    each responder's own baked.GameNews, as in ``baked --chat``. No person, nobody writes first:
    the two countries end up talking to each other, and the war declaration is offered as a
    moment to speak."""
    from hoi4_harness import baked

    w, clock, _news, rs = _two_llms(tmp_path, monkeypatch)
    game_log = tmp_path / "game.log"
    game_log.write_text("", encoding="utf-8")
    for tag, other in (("GER", "POL"), ("POL", "GER")):
        rs[tag].news = baked.GameNews(game_log, tag, other)
        rs[tag].news.read()                                  # start from now, like baked --chat
    lines = FIXTURE.read_text(encoding="utf-8").splitlines()
    for start in range(0, len(lines), 12):
        with game_log.open("a", encoding="utf-8") as handle:
            handle.write("\n".join(lines[start:start + 12]) + "\n")
        for tag in ("GER", "POL"):
            rs[tag].tick()
        clock.t += 60
    said = w.lines()
    assert any(f == "GER" and to == "POL" for f, to, _ in said)
    assert any(f == "POL" and to == "GER" for f, to, _ in said)
    assert any("wrote to you" in p for r in rs.values() for p in r.chat_session.prompts)
    war = [p for r in rs.values() for p in r.speak_session.prompts if "GER declared war on POL" in p]
    assert war, [p[:200] for r in rs.values() for p in r.speak_session.prompts]
