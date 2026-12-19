"""An LLM country speaks at the moments that involve the person's country, and the person can set
how much it talks (audit 12-18, features gaps 1 and 4).

Gap 1: in rehearsal 3 GER said nothing on its own at the war on its neighbour nor at that
neighbour's capitulation. Two own lines (a speak turn's, a plan job's) had spent chat_policy's
credits for 15 real minutes, months of game time at speed 5, and the key events aged out
(KEY_MAX_AGE_DAYS) before the window freed. Now the credits' wall-clock window is two minutes, a
key event about the person's country has a reserved credit, and it waits for a speak turn.

Gap 4: ``play-ai --talk quiet|normal|chatty`` sets the budgets, and a chat answer's
``quiet_days`` (the person asked for quiet) holds back speak turns while replies still go out."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from hoi4_harness import chat_policy, cli, play_session, tools
from hoi4_harness import initiative as ini
from hoi4_harness.chat_policy import Policy
from hoi4_harness.initiative import Initiative
from test_323_chat_initiative import Clock, DateNews, add_days
from test_baked_chat import World

#: Rehearsal 3 (C:/dev/hoi4-rehearse/rehearsal3-copy/ger, 12-18): the real-time offsets (seconds
#: from 1797584000) and game dates of GER's ticks around the war on POL and POL's capitulation,
#: from timeline.jsonl, with the war news that tick read. GER's own lines came at 608.0
#: (1939-08-15, to global, a speak turn's) and 766.4 (1939-09-01, to ITA, a plan job's), from
#: chat.jsonl. Rehearsal 3's person played HAI; tonight's plays POL, so POL is the person here.
REHEARSAL_3 = [
    (580.0, "1939-08-10", []), (591.0, "1939-08-15", []), (750.4, "1939-08-18", []),
    (757.1, "1939-08-24", []), (762.8, "1939-08-28", []), (763.5, "1939-08-30", []),
    (764.1, "1939-08-30", []), (764.6, "1939-08-30", ["war: GER declared war on POL"]),
    (765.6, "1939-08-30", ["war: GER entered a war against ENG", "war: GER entered a war against FRA"]),
    (769.3, "1939-09-01", []), (776.3, "1939-09-07", []), (779.4, "1939-09-08", []),
    (784.0, "1939-09-12", []), (790.3, "1939-09-17", []), (793.1, "1939-09-18", []),
    (796.3, "1939-09-21", []), (800.2, "1939-09-24", []), (805.9, "1939-09-28", []),
    (812.0, "1939-10-01", []), (816.8, "1939-10-06", []), (820.0, "1939-10-09", []),
    (821.8, "1939-10-10", []), (823.1, "1939-10-10", ["war: POL capitulated"]),
    (823.3, "1939-10-11", []), (825.2, "1939-10-12", []), (830.1, "1939-10-15", []),
    (840.1, "1939-10-22", []), (852.4, "1939-10-31", []), (860.8, "1939-11-06", []),
]
REAL_SESSION = play_session.Session
OWN_LINES = {608.0: ("global", "france down, yugoslavia's next. anyone thinking about jumping in?"),
             766.4: ("ITA", "saw you grabbed a yugoslav state. nice work, just don't get greedy")}


def _ger(tmp_path, monkeypatch, script, *, start=None, **kw):
    """GER against the person playing POL, on a fake clock, threaded=False."""
    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    clock = Clock(start)
    w.log.clock = clock
    news = DateNews()
    ger = w.responder("GER", script, news=news, clock=clock, **kw)
    ger.policy.clock = clock
    return w, clock, news, ger


def _speaks_to_person(text, session, **_):
    """The speak session says one line to the person on every speak turn; the chat says little."""
    if session.role == "speak":
        n = len(session.prompts)
        words = ["well, here we go", "told you this was coming", "no hard feelings", "your move"]
        return {"messages": [{"to": "person", "text": words[(n - 1) % len(words)]}],
                "wants_plan_change": False}
    return {"messages": [], "wants_plan_change": False}


# --- gap 1: the war on the person's country, after two own lines ------------------------------------


def test_380_war_on_the_person_gets_a_speak_turn_after_two_own_lines(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _speaks_to_person, start=1_797_584_000.0)
    news.set("1939-08-30")
    ger.tick()                                               # first date seen: nothing due yet
    w.log.post("GER", "global", "france down, who's next?", "1939-08-30", own=True)
    clock.t += 1.5
    w.log.post("GER", "ITA", "nice work in yugoslavia, don't get greedy", "1939-08-30", own=True)
    clock.t += 1.5
    assert ger.policy.day_count("GER", "1939-08-30") == ger.policy.daily_credits   # credits spent
    news.notes = ["war: GER declared war on POL"]
    out = ger.tick()
    assert out.get("speak") is not None, "no speak turn at the war on the person's country"
    assert "war: GER declared war on POL" in ger.speak_session.prompts[-1]
    assert [s.message.to for s in out["speak"].sent] == ["person"]
    assert w.lines()[-1] == ("GER", "person", "well, here we go")


def test_380_a_key_event_not_about_the_person_still_waits_for_credits(tmp_path, monkeypatch):
    """The reservation is for the person's country only: a war elsewhere waits for the credits as
    before, and goes out once the two-minute window has passed."""
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _speaks_to_person, start=1_797_584_000.0)
    news.set("1939-08-30")
    ger.tick()
    w.log.post("GER", "global", "france down, who's next?", "1939-08-30", own=True)
    w.log.post("GER", "ITA", "nice work in yugoslavia", "1939-08-30", own=True)
    news.notes = ["war: ITA declared war on YUG"]
    assert ger.tick().get("speak") is None
    clock.t += chat_policy.CREDIT_WINDOW_SECONDS + 1
    news.set("1939-09-01")                                   # a game day on as well
    out = ger.tick()
    assert out.get("speak") is not None and "ITA declared war on YUG" in ger.speak_session.prompts[-1]


def test_380_the_credit_window_is_two_minutes_or_a_game_day(tmp_path):
    """At speed 5 a game day is a few real seconds; the old 15-minute wall window was months."""
    assert chat_policy.CREDIT_WINDOW_SECONDS <= 120
    clock = Clock(1_797_584_000.0)
    log = chat_policy.ChatLog(tmp_path / "chat.jsonl", clock=clock)
    policy = Policy(tmp_path / "run", log, clock=clock)
    log.post("GER", "global", "one", "1939-08-15")
    log.post("GER", "ITA", "two", "1939-08-15")
    clock.t += 300                                           # five real minutes, months later
    assert policy.check("GER", "SOV", "three", "1939-10-10")[0]
    ok, reason = policy.check("GER", "SOV", "three again, other words", "1939-10-10",
                              history=log.messages() + [SimpleNamespace(
                                  id=99, frm="GER", to="ENG", text="x", ts=clock.t, date="1939-10-10",
                                  members=(), own=True)] * 2)
    assert not ok and "2 minutes" in reason


def test_380_rehearsal_3_replay_speaks_at_the_war_and_at_poland_s_capitulation(tmp_path, monkeypatch):
    """Rehearsal 3's ts/date pairs, replayed: GER gets a speak turn on 1939-10-10, the day POL
    capitulates, and its line reaches the person. Before the fix the war turn still ran (one
    credit was free at 764.6, as in rehearsal 3), but from 766.4 the three own lines held the
    credits for 15 real minutes, and the capitulation aged out first."""
    base = 1_797_584_000.0
    turns: list[tuple[str, str]] = []

    def script(text, session, **_):
        if session.role == "speak":
            why = text.split("Why now:")[1].split("\n\n")[0]
            turns.append((news.date, why))
            # The 08-15 diplomacy check's line is rehearsal 3's own line at 608.0 (posted below).
            if "POL capitulated" in why:
                return {"messages": [{"to": "person", "text": "gg poland, warsaw's mine now"}],
                        "wants_plan_change": False}
            if "POL" in why:
                return {"messages": [{"to": "person", "text": "danzig was always ours. here we come"}],
                        "wants_plan_change": False}
        return {"messages": [], "wants_plan_change": False}

    w, clock, news, ger = _ger(tmp_path, monkeypatch, script, start=base + 570.0)
    pending = dict(OWN_LINES)
    for offset, date, notes in REHEARSAL_3:
        for at in sorted(t for t in pending if t <= offset):
            to, text = pending.pop(at)
            clock.t = base + at
            w.log.post("GER", to, text, news.date, own=True)
        clock.t = base + offset
        news.set(date)
        news.notes = list(notes)
        ger.tick()
    war = [d for d, p in turns if "GER declared war on POL" in p]
    fall = [d for d, p in turns if "POL capitulated" in p]
    assert war == ["1939-08-30"], turns
    assert fall == ["1939-10-10"], [(d, p[:120]) for d, p in turns]
    said = [text for f, t, text in w.lines() if f == "GER" and t == "person"]
    assert said == ["danzig was always ours. here we come", "gg poland, warsaw's mine now"]


def test_380_a_person_key_event_waits_past_the_age_limit_until_a_turn_uses_it(tmp_path, monkeypatch):
    """Held back by the hourly turn cap for more than KEY_MAX_AGE_DAYS game days, POL's
    capitulation still gets its turn when the cap frees; a war elsewhere, as old, is dropped."""
    clock = Clock(1_797_584_000.0)
    initiative = Initiative("GER", None, turns_per_hour=1, clock=clock)
    w, _clock, news, ger = _ger(tmp_path, monkeypatch, _speaks_to_person, initiative=initiative)
    ger.clock = clock
    ger.policy.clock = clock
    w.log.clock = clock
    news.set("1939-10-10")
    ger.tick()
    initiative.mark_turn("1939-10-10")                       # a turn just ran: the hour is used
    news.notes = ["war: POL capitulated", "war: ITA declared war on YUG"]
    assert ger.tick().get("speak") is None
    date = "1939-10-10"
    for _ in range(10):                                      # 20 game days, a few real minutes
        clock.t += 30
        date = add_days(date, 2)
        news.set(date)
        assert ger.tick().get("speak") is None
    assert ini.game_day(date) - ini.game_day("1939-10-10") > ini.KEY_MAX_AGE_DAYS
    clock.t += 3600
    out = ger.tick()
    assert out.get("speak") is not None, "the capitulation aged out before a turn could use it"
    why_now = ger.speak_session.prompts[-1].split("Why now:")[1].split("\n\n")[0]
    assert "POL capitulated" in why_now and "ITA declared war on YUG" not in why_now


def test_380_a_speak_turn_that_gets_no_answer_keeps_the_person_event(tmp_path, monkeypatch):
    from hoi4_harness.agent.llm.claude_session import Reply

    calls = []

    def script(text, session, **_):
        if session.role == "speak":
            calls.append(text)
            if len(calls) == 1:
                return Reply(text="", timed_out=True)
            return {"messages": [{"to": "person", "text": "poland's done"}], "wants_plan_change": False}
        return {"messages": [], "wants_plan_change": False}

    w, clock, news, ger = _ger(tmp_path, monkeypatch, script, start=1_797_584_000.0)
    news.set("1939-10-10")
    ger.tick()
    news.notes = ["war: POL capitulated"]
    ger.tick()
    assert len(calls) == 1
    clock.t += ini.TURN_GAP_S + 1
    news.set("1939-10-11")
    ger.tick()
    assert len(calls) == 2 and "POL capitulated" in calls[1]
    assert w.lines()[-1] == ("GER", "person", "poland's done")


def test_380_about_person_reads_declarations_and_capitulations():
    about_person = ini.about_person
    assert about_person("war: GER declared war on POL", "POL")
    assert about_person("war: POL declared war on GER", "POL")
    assert about_person("war: POL capitulated", "POL")
    assert about_person("war: POL capitulated (GER on the other side)", "POL")
    assert not about_person("war: SLO entered a war against POL", "POL")      # a co-belligerent
    assert not about_person("war: GER declared war on ENG", "POL")
    assert not about_person("war: GER declared war on POLAND", "POL")
    assert not about_person("war: GER declared war on POL", None)


def test_380_front_alerts_of_the_war_on_the_person_reserve_nothing():
    """PR #382 review: the front alerts of a war on the person name its tag every few game days.
    Each one reserving a turn let the country speak past every budget for the whole war."""
    about_person = ini.about_person
    for text in ("Breakthrough against POL at Warsaw",
                 "Enemy build-up at Lodz: 12 POL divisions seen",
                 "Pocket forming at Krakow against POL",
                 "Sector Warsaw against POL is collapsing: own divisions 20 -> 9.",
                 "The POL front is losing: losing 3 to 1.",
                 "GER is justifying a war goal against POL",
                 "peace conference: GER and SOV divide POL",
                 "POL joined the Allies faction"):
        assert not about_person(text, "POL"), text


def test_380_news_naming_the_person_waits_for_credits_like_any_other(tmp_path, monkeypatch):
    """With the credits spent, a run of key news that names POL but is no war declaration on it
    nor its capitulation gets no speak turn: it waits for the credits as before."""
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _speaks_to_person, start=1_797_584_000.0)
    news.set("1939-09-05")
    ger.tick()
    w.log.post("GER", "global", "france down, who's next?", "1939-09-05", own=True)
    w.log.post("GER", "ITA", "nice work in yugoslavia", "1939-09-05", own=True)
    for text in ("peace conference: GER and SOV divide POL", "POL joined the Allies faction",
                 "SLO annexed part of POL"):
        clock.t += ini.TURN_GAP_S + 1
        news.notes = [text]
        assert ger.tick().get("speak") is None, text
    assert not [line for line in w.lines() if line[0] == "GER" and line[1] == "person"]


def test_380_the_reserved_credit_goes_to_the_line_to_the_person(tmp_path, monkeypatch):
    """PR #382 review: a war turn answering [global, person] with the credits spent spent the
    reserved credit on the global line, and the line to the person was refused."""
    def script(text, session, **_):
        if session.role == "speak":
            return {"messages": [{"to": "global", "text": "the reich marches east"},
                                 {"to": "person", "text": "danzig was always ours. here we come"}],
                    "wants_plan_change": False}
        return {"messages": [], "wants_plan_change": False}

    w, clock, news, ger = _ger(tmp_path, monkeypatch, script, start=1_797_584_000.0)
    news.set("1939-08-30")
    ger.tick()
    w.log.post("GER", "global", "france down, who's next?", "1939-08-30", own=True)
    w.log.post("GER", "ITA", "nice work in yugoslavia", "1939-08-30", own=True)
    news.notes = ["war: GER declared war on POL"]
    out = ger.tick()
    assert out.get("speak") is not None
    assert ("GER", "person", "danzig was always ours. here we come") in w.lines()
    assert [s.message.to for s in out["speak"].sent] == ["person"]


def test_380_an_event_given_back_mid_tick_is_not_lost(tmp_path, monkeypatch):
    """PR #382 review: the speak thread gave a reserved event back by rewriting ``pending_key``
    while the tick was between reading it and assigning it, and the tick's write dropped it."""
    from hoi4_harness import responder as responder_mod

    w, clock, news, ger = _ger(tmp_path, monkeypatch, _speaks_to_person, start=1_797_584_000.0)
    real_fresh = responder_mod.fresh
    calls = []

    def racing_fresh(items, *args, **kwargs):
        calls.append(1)
        if len(calls) == 1:          # the speak thread lands between the tick's read and write
            ger._keep_reserved([("1939-10-10", "war: POL capitulated")])
        return real_fresh(items, *args, **kwargs)

    monkeypatch.setattr(responder_mod, "fresh", racing_fresh)
    news.set("1939-10-10")
    ger.tick()
    clock.t += ini.TURN_GAP_S + 1
    out = ger.tick()
    assert out.get("speak") is not None, "the capitulation given back mid-tick was lost"
    assert "POL capitulated" in ger.speak_session.prompts[-1]


# --- gap 4: --talk and quiet_days -----------------------------------------------------------------------


def _checks(initiative, start, days, step):
    """The game dates on which a diplomacy check comes due, marking each as taken."""
    out, date = [], start
    for _ in range(days // step):
        if initiative.due(date):
            out.append(date)
            initiative.mark_turn(date)
        date = add_days(date, step)
        initiative.clock.t += 600
    return out


@pytest.mark.parametrize("level,every", [("quiet", 60), ("normal", 30), ("chatty", 15)])
def test_380_talk_presets_set_the_cadence(tmp_path, level, every):
    kw, _policy = ini.talk(level)
    clock = Clock(1_797_584_000.0)
    i = Initiative("GER", None, clock=clock, **kw)
    due = _checks(i, "1939-09-01", 180, 1)
    gaps = [ini.game_day(b) - ini.game_day(a) for a, b in zip(due, due[1:], strict=False)]
    assert gaps and set(gaps) == {every}, (level, due)


def test_380_talk_presets_set_the_budgets():
    assert ini.talk("normal") == ({}, {})
    assert ini.talk(None) == ({}, {})
    quiet, quiet_p = ini.talk("quiet")
    chatty, chatty_p = ini.talk("chatty")
    assert quiet["per_month"] < ini.PER_MONTH < chatty["per_month"]
    assert quiet_p["daily_credits"] < chat_policy.DAILY_CREDITS < chatty_p["daily_credits"]
    with pytest.raises(ValueError):
        ini.talk("loud")
    clock = Clock(1_797_584_000.0)
    i = Initiative("GER", None, clock=clock, turn_gap_s=0, gap_s=0, **chatty)
    msgs = [{"to": t, "text": f"to {t}"} for t in ("ITA", "HUN", "ROM", "BUL")]
    kept, held = i.admit(msgs, "1939-09-01")
    assert len(kept) == chatty["per_turn"] and len(held) == 1


def test_380_responder_takes_the_talk_level(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    assert w.responder("GER", talk="chatty").initiative.every_days == 15
    assert w.responder("GER").initiative.every_days == ini.EVERY_DAYS


def test_380_play_ai_passes_talk_to_every_responder(tmp_path, monkeypatch):
    parser = cli.build_parser()
    assert parser.parse_args(["play-ai", "--me", "POL", "--ai", "GER"]).talk == "normal"
    assert parser.parse_args(["play-ai", "--talk", "quiet"]).talk == "quiet"
    baked = parser.parse_args(["baked", "--tag", "GER", "--game-dir", "x", "--talk", "chatty"])
    assert baked.talk == "chatty"
    with pytest.raises(SystemExit):
        parser.parse_args(["play-ai", "--talk", "loud"])
    made = {}

    class FakeSession:
        def __init__(self, *a, **kw):
            made.update(kw)

        def run(self):
            return 0

    from hoi4_harness import paths

    monkeypatch.setattr(play_session, "Session", FakeSession)
    monkeypatch.setattr(paths, "find_game_dir", lambda: tmp_path)
    args = parser.parse_args(["play-ai", "--me", "POL", "--ai", "GER", "--game-dir", str(tmp_path),
                              "--runs", str(tmp_path / "runs"), "--talk", "chatty", "--no-launch"])
    assert args.func(args) == 0 and made["talk"] == "chatty"

    spawned = []

    def spawn(argv, **kw):
        spawned.append(argv)
        return SimpleNamespace(poll=lambda: None, terminate=lambda: None, pid=1)

    for level in ("chatty", "normal"):
        spawned.clear()
        folder = tmp_path / level
        folder.mkdir()
        session = REAL_SESSION("POL", ["GER"], game_dir=folder, user_dir=folder,
                               run_root=folder / "runs", out=lambda _s: None, spawn=spawn,
                               running=lambda: False, launch_game=False, talk=level)
        session.start_helpers()
        responder = next(a for a in spawned if "baked" in a)
        if level == "normal":
            assert "--talk" not in responder                # today's command line, unchanged
        else:
            assert responder[responder.index("--talk") + 1] == "chatty"


def test_380_chat_answer_carries_quiet_days(tmp_path, monkeypatch):
    assert tools.CHAT_SCHEMA["properties"]["quiet_days"] == {"type": "integer", "minimum": 0,
                                                             "maximum": 60}
    assert "quiet_days" not in tools.CHAT_SCHEMA["required"]
    w = World(tmp_path, monkeypatch, person="POL", llm=("GER",))
    assert "quiet_days" in w.responder("GER").chat_session.system


def test_380_quiet_days_hold_speak_turns_and_replies_still_go_out(tmp_path, monkeypatch):
    def script(text, session, **_):
        if session.role == "speak":
            return {"messages": [{"to": "person", "text": f"news, again ({len(session.prompts)})"}],
                    "wants_plan_change": False}
        if "wrote to you: shut up" in text:
            return {"messages": [{"to": "person", "text": "fine, fine"}], "wants_plan_change": False,
                    "quiet_days": 30}
        return {"messages": [{"to": "person", "text": f"yes? ({len(session.prompts)})"}],
                "wants_plan_change": False}

    # The real time: the reply bound (#338) reads a person's line's age off the wall clock.
    w, clock, news, ger = _ger(tmp_path, monkeypatch, script, start=None)
    news.set("1939-09-01")
    ger.tick()
    w.log.post("person", "GER", "shut up", "1939-09-01")
    ger.tick()
    assert w.lines()[-1] == ("GER", "person", "fine, fine")
    assert ger.initiative.quiet_left("1939-09-01") == 30
    date = "1939-09-01"
    for n in range(14):                                      # 28 game days of news and wars
        clock.t += 200
        date = add_days(date, 2)
        news.set(date)
        # Not a war on the person's own country: since #397 that one may say a line to them
        # through the quiet ("dont ping me unless its important", rehearsal 6).
        news.notes = [f"war: ITA declared war on YUG{n}", "war: GER declared war on LIT"]
        assert ger.tick().get("speak") is None, date
    w.log.post("person", "GER", "still there?", date)
    ger.tick()
    assert w.lines()[-1][0:2] == ("GER", "person") and w.lines()[-1][2].startswith("yes?")
    assert ger.speak_session.prompts == []
    clock.t += 200
    news.set(add_days("1939-09-01", 31))
    news.notes = ["war: SOV declared war on FIN"]
    out = ger.tick()
    assert out.get("speak") is not None and "SOV declared war on FIN" in ger.speak_session.prompts[-1]


def test_380_quiet_days_survive_a_restart_and_are_capped(tmp_path):
    clock = Clock(1_797_584_000.0)
    i = Initiative("GER", tmp_path, clock=clock)
    assert i.set_quiet("1939-09-01", 500) == ini.game_day("1939-09-01") + ini.QUIET_MAX_DAYS
    again = Initiative("GER", tmp_path, clock=clock)
    assert again.quiet_left("1939-09-11") == ini.QUIET_MAX_DAYS - 10
    kept, held = again.admit([{"to": "person", "text": "hi"}, {"to": "ITA", "text": "hi"}],
                             "1939-09-11", replies_to=["person"])
    assert [m["to"] for m in kept] == ["person"] and held and "quiet" in held[0][2]
    assert again.set_quiet("1939-09-11", 0) is None and again.quiet_left("1939-09-12") == 0
