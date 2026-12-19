"""#397: rehearsal 6 (12-19, main f18182c, GER = LLM, HAI = person): the chat side.

Every chat line quoted here is copied word for word from the rehearsal's chat.jsonl (ids in the
comments); the game log lines are verbatim too.
"""

from __future__ import annotations

import socket
import struct
import time

from hoi4_harness import chat_facts as F
from hoi4_harness import chat_voice as V
from hoi4_harness import initiative as ini
from hoi4_harness import responder as R
from hoi4_harness import tools
from hoi4_harness.agent.llm.claude_session import ClaudeSession, Reply
from hoi4_harness.initiative import Initiative
from test_323_chat_initiative import Clock
from test_380_speak_at_key_moments import _ger

#: Chat id 4, the person, 1939-10-09 (ts 1797647255.1).
ASK_QUIET = "gonna focus for a bit, keep it quiet, dont ping me unless its important"
#: Chat id 5, GER's quick answer (ts 1797647290.0), sent without quiet_days.
RADIO_SILENCE = "got it, radio silence. poland's done anyway"
#: Chat id 8, unprompted, 750.6 s after the ask.
STILL_THERE = ("hey, you still there? things went sideways fast. lost a ton of divisions and france of "
               "all countries took some of my core territory. what's going on with britain?")
#: Chat id 2 and 3.
SOVIETS_Q = "yo did the soviets just go into poland too?"
SOVIETS_A = ("yeah looks like it. they're taking their slice while we handle the west. "
             "molotov-ribbentrop's doing its job so far")
#: Chat id 6 and 7, to global.
SUPPLIES_1 = ("poland's done. now let's see how long the allies hold up when their supplies are drying "
              "up")
SUPPLIES_2 = ("supplies are drying up just like i said. allies are bleeding out. this is going to be a "
              "long grind but we've got the factories to outlast them.")
#: Chat id 26, unprompted, to the person.
BALKANS = ("yeah the balkans thing went sideways. allies wanted their cut from the peace and now i'm "
           "short some core territory. can't worry about that now though, got bigger problems. army "
           "took a beating and i'm scrambling to get it back together")
#: Chat id 35 and 36.
PACT_Q = "heard your pact with the soviets is gone, true?"
EAST = "yeah looks like it. got some business to handle in the east now"
#: Chat id 29.
GREECE = ("yeah we both carved it up, but italy got the better deal lol. peace conference things "
          "happen i guess")
#: Chat id 9 and 30, plan-job lines to global.
COMMONWEALTH = ("whole commonwealth jumping in on day one was a bit much ngl. canada, australia, south "
                "africa, the lot. keeping us busy but the french front's holding")

#: What GER's prompts showed of the war in September 1939 (the State of the war's shape).
FACTS_1939 = ("- At war with: POL (since 1939-09-01, you declared war on them), ENG (since 1939-09-03), "
              "FRA (since 1939-09-03)")


def _quick_quiet(text, session, **_):
    """The rehearsal's turn: the chat session fails, the quick session says radio silence."""
    if session.role == "chat":
        return Reply(is_error=True, error="success")
    if session.role == "quick" and ASK_QUIET in text:
        return {"messages": [{"to": "person", "text": RADIO_SILENCE}], "wants_plan_change": False}
    if session.role == "speak":
        return {"messages": [{"to": "person", "text": STILL_THERE}], "wants_plan_change": False}
    return {"messages": [], "wants_plan_change": False}


# --- 1: quiet --------------------------------------------------------------------------------------


def test_397_a_quick_answer_to_keep_it_quiet_sets_the_quiet_and_holds_a_dm_750_s_later(
        tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _quick_quiet, start=1_797_647_255.0)
    news.set("1939-10-09")
    ger.tick()
    w.log.post("person", "GER", ASK_QUIET, "1939-10-09")
    ger.tick()
    assert w.lines()[-1] == ("GER", "person", RADIO_SILENCE)
    assert ger.initiative.hushed("1939-10-21")
    assert ger.initiative.quiet_wall_left() > 800
    clock.t += 750.6                                         # chat id 8's wall time
    kept, held = ger.initiative.admit([{"to": "person", "text": STILL_THERE}], "1940-06-26")
    assert kept == [] and "quiet" in held[0][2]
    news.set("1940-06-26")                                   # the diplomacy check is long due
    assert ger.tick().get("speak") is None
    assert ger.speak_session.prompts == []
    assert w.lines()[-1] == ("GER", "person", RADIO_SILENCE)


def test_397_the_quick_prompt_offers_quiet_days(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _quick_quiet, start=1_797_647_255.0)
    news.set("1939-10-09")
    w.log.post("person", "GER", ASK_QUIET, "1939-10-09")
    ger.tick()
    assert "quiet_days" in ger.quick_session.prompts[-1]
    assert "quiet_days" in ger.quick_session.system


def test_397_the_persons_words_or_our_yes_are_a_quiet_ask():
    assert ini.asked_quiet(ASK_QUIET)
    assert ini.asked_quiet("busy for a bit", RADIO_SILENCE)
    assert ini.asked_quiet("ok please stay quiet for a while, I need to think. no more messages unless "
                           "I talk to you.")
    assert not ini.asked_quiet(SOVIETS_Q, SOVIETS_A)
    assert not ini.asked_quiet("is it quiet on the western front?", "yeah pretty quiet out there")
    assert not ini.asked_quiet("i'm gonna focus on china", "good luck")


def test_397_no_speak_turn_while_the_persons_line_is_unread(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _quick_quiet, start=1_797_647_255.0)
    news.set("1939-10-09")
    ger.tick()
    assert ger._may_speak(reserved=True)
    w.log.post("person", "GER", ASK_QUIET, "1939-10-09")
    assert not ger._may_speak(reserved=True)
    ger._in_chat = True
    ger.chat.mark_seen()
    assert not ger._may_speak(reserved=True)
    ger._in_chat = False
    assert ger._may_speak(reserved=True)


def test_397_a_reserved_event_about_the_person_passes_the_quiet_one_line_to_them_only():
    clock = Clock(1_797_647_255.0)
    i = Initiative("GER", clock=clock)
    i.set_quiet("1939-10-09", 30)
    assert i.due("1939-10-12", ["war: GER declared war on POL"]) is None
    reasons = i.due("1939-10-12", ["war: GER declared war on POL"], reserved=True)
    assert reasons and "unless it is important" in reasons[-1]
    kept, held = i.admit([{"to": "global", "text": "here we go"},
                          {"to": "person", "text": "heads up, this one's on you"},
                          {"to": "person", "text": "and another thing"}], "1939-10-12", reserved=True)
    assert kept == [{"to": "person", "text": "heads up, this one's on you"}]
    assert [h[0] for h in held] == ["global", "person"]
    kept, _held = i.admit([{"to": "person", "text": STILL_THERE}], "1939-10-12")
    assert kept == []


def test_397_an_is_error_result_with_subtype_success_reports_the_result_text():
    s = ClaudeSession.__new__(ClaudeSession)
    s._cost_seen, s._last_call_tokens, s.context_tokens, s.json_schema = 0.0, 0, 0, None
    reply = Reply()
    s._take_result({"type": "result", "subtype": "success", "is_error": True,
                    "result": "API Error: 529 overloaded"}, reply)
    assert reply.is_error and reply.error == "API Error: 529 overloaded"


# --- 2: a yes to a false premise -------------------------------------------------------------------


def test_397_a_yes_to_did_the_soviets_just_go_into_poland_is_checked_against_the_facts():
    assert F.agreed_premise(SOVIETS_A, SOVIETS_Q, FACTS_1939, "GER") == [("soviets", "war")]
    backed = FACTS_1939 + "\n- Wars between other countries: SOV declared war on POL"
    assert F.agreed_premise(SOVIETS_A, SOVIETS_Q, backed, "GER") == []
    assert F.agreed_premise("nah haven't seen that", SOVIETS_Q, FACTS_1939, "GER") == []
    assert F.unsupported("yeah the soviets invaded poland", FACTS_1939, "GER") == [("soviets", "war")]
    # A hedge or a modal in the question carries no claim (chat ids 24, 35).
    assert F.premise("could britain just conditionally surrender to you? like would you take that") == ""
    assert F.premise(PACT_Q) == ""


def test_397_the_quick_yes_to_the_soviet_question_is_sent_back_then_unconfirmed(tmp_path, monkeypatch):
    def script(text, session, **_):
        if session.role == "chat":
            return Reply(timed_out=True, elapsed_s=36.0)
        if session.role == "quick":
            return {"messages": [{"to": "person", "text": SOVIETS_A}], "wants_plan_change": False}
        return {"messages": [], "wants_plan_change": False}

    w, clock, news, ger = _ger(tmp_path, monkeypatch, script, start=1_797_647_186.0)
    news.set("1939-09-20")
    ger._facts["quick"] = FACTS_1939
    monkeypatch.setattr(ger, "_tree_text", lambda role: "")
    w.log.post("person", "GER", SOVIETS_Q, "1939-09-20")
    ger.tick()
    sent = [t for f, to, t in w.lines() if f == "GER" and to == "person"]
    assert SOVIETS_A not in sent
    assert sent == [F.UNCONFIRMED]
    assert any("you said yes" in p for p in ger.quick_session.prompts)


# --- 3: stray own lines ----------------------------------------------------------------------------


def test_397_own_lines_that_open_as_a_reply_ask_if_you_are_there_or_quote_yourself(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _quick_quiet, start=1_797_648_602.0)
    assert "nobody asked you anything" in ger._own_voice(BALKANS, "person")
    assert "still there" in ger._own_voice(STILL_THERE, "person")
    assert "quote yourself" in ger._own_voice(SUPPLIES_2, "global")
    assert ger._own_voice("britain's still holding up somehow. this is gonna take longer than i thought",
                          "global") == ""
    assert ger._own_voice_fix(BALKANS, "person").startswith("the balkans thing went sideways.")
    assert not ger._own_voice_fix(STILL_THERE, "person").startswith("hey, you still there")
    assert "like i said" not in ger._own_voice_fix(SUPPLIES_2, "global")
    sent, refused = ger._send_own([{"to": "person", "text": BALKANS}], (), reply_ids={})
    assert sent == [] and "nobody asked you anything" in refused[0].reason


def test_397_supplies_are_drying_up_twice_is_a_repeat():
    assert V.repeated_phrase(SUPPLIES_2, [SUPPLIES_1]) == "supplies are drying up"
    # Four words of filler are not a refrain.
    assert V.repeated_phrase("we are in it now", ["they are in it now too"]) is None


# --- 4: stale plan-job lines -----------------------------------------------------------------------


def test_397_a_plan_job_line_written_months_before_it_would_go_out_is_dropped(tmp_path, monkeypatch):
    now = {"d": "1939-12-18"}

    def plan(text, session, **_):
        now["d"] = "1940-07-24"                      # the job decided and applied for months
        return {"rules": [], "summary": "", "messages": [{"to": "global", "text": COMMONWEALTH}]}

    w, clock, news, ger = _ger(tmp_path, monkeypatch, _quick_quiet, start=1_797_648_073.0)
    ger.plan_session.script = plan
    monkeypatch.setattr(ger, "_now_date", lambda: now["d"])
    out = ger.plan_job(R.Job(reasons=["ENG, AST, CAN declared war on you (1939-09-03)"]))
    assert out.sent == []
    assert not any(t == COMMONWEALTH for _f, _to, t in w.lines())


def test_397_a_fresh_plan_job_line_still_goes_out(tmp_path, monkeypatch):
    def plan(text, session, **_):
        return {"rules": [], "summary": "", "messages": [{"to": "global", "text": COMMONWEALTH}]}

    w, clock, news, ger = _ger(tmp_path, monkeypatch, _quick_quiet, start=1_797_648_073.0)
    ger.plan_session.script = plan
    monkeypatch.setattr(ger, "_now_date", lambda: "1940-07-24")
    out = ger.plan_job(R.Job(reasons=["a look"]))
    assert [s.message.text for s in out.sent] == [COMMONWEALTH]


# --- 5: a plan hint in a reply to a neutral person ---------------------------------------------------


def test_397_business_in_the_east_is_a_plan_leak_in_a_reply_to_a_neutral(tmp_path, monkeypatch):
    assert F.plan_talk(EAST, "GER", set()) == [
        ("got some business to handle in the east now", "next", ("SOV",))]
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _quick_quiet, start=1_797_649_011.0)

    class Ledger:
        capitulated, since = {}, {}

        @staticmethod
        def fighting():
            return ["ENG"]

    monkeypatch.setattr(ger, "perception", type("P", (), {"ledger": Ledger()})())
    why, said, stale = ger._plan_talk(EAST, "person", own=False)
    assert "names your next operation" in why and not stale
    monkeypatch.setattr(ger, "_person_ally", lambda: True)
    assert ger._plan_talk(EAST, "person", own=False)[0] == ""


# --- 6: greece -------------------------------------------------------------------------------------


def test_397_carved_it_up_is_an_annexation_claim():
    assert F.unsupported("bulgaria carved up greece", FACTS_1939, "GER") == [
        ("bulgaria", "annex"), ("greece", "annex")]
    assert F.unsupported("yeah italy carved it up", "- ITA annexed GRE (1941-02-19)", "GER") == []
    assert F._VERBS["annex"].search(GREECE)


# --- 7: MCP ----------------------------------------------------------------------------------------


def test_397_look_find_before_the_tree_answers_from_the_reference(tmp_path):
    (tmp_path / "reference").mkdir()
    (tmp_path / "reference" / "views.md").write_text("view=find id=<word> searches the tree\n",
                                                     encoding="utf-8")

    def game(view, ident):
        return {"error": f"unknown view {view!r}: divisions, battles, fronts"}

    out = R._early_lookup(tmp_path, "find", "norway", game)
    assert "unknown view" not in str(out) and out["view"] == "find" and out["matches"] == 0
    assert "not built yet" in out["note"]
    out = R._early_lookup(tmp_path, "find", "searches", game)
    assert out["matches"] == 1
    out = R._early_lookup(tmp_path, "changes", None, game)
    assert "not built yet" in out["error"] and "unknown view" not in out["error"]
    assert "divisions" in out["error"]


def test_397_a_client_that_closes_after_its_reply_logs_nothing():
    said: list[str] = []
    server = tools.ToolServer(tools.ToolHost("GER", lambda t, o: {"accepted": True},
                                             plan={"rules": []}, log=said.append))
    try:
        host, _, port = server.endpoint.rpartition(":")
        conn = socket.create_connection((host, int(port)), timeout=10)
        conn.sendall((tools.json.dumps({"token": server.token, "list": True}) + "\n").encode("utf-8"))
        conn.settimeout(5)
        buf = b""
        while not buf.endswith(b"\n"):
            buf += conn.recv(65536)
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
        conn.close()
        time.sleep(0.5)
    finally:
        server.close()
    assert not any("went away" in line for line in said), said
    server.client_gone(ConnectionAbortedError(), None)
    assert not any("before a reply" in line for line in said)


# --- PR #401 review ----------------------------------------------------------------------------------


def test_397_review_ordinary_talk_and_a_lift_are_not_a_quiet_ask():
    for line in ("dont write off france yet", "don't talk nonsense, poland is done",
                 "no more talk of peace?", "stop talking about the soviets and tell me about italy",
                 "ok no need to keep it quiet anymore, what's happening?",
                 "you can stop being quiet now, dont stay quiet",
                 "are you gonna be quiet about your plans?"):
        assert not ini.asked_quiet(line), line
    for line in (ASK_QUIET, "stop messaging me", "dont message me for a while", "no more pings",
                 "be quiet for a bit", "leave me alone"):
        assert ini.asked_quiet(line), line


def test_397_review_our_reply_alone_sets_no_quiet():
    assert not ini.asked_quiet("", RADIO_SILENCE)
    for answer in ("it's going fine, won't bother you with the details", "i'll leave you to it then",
                   "keeping quiet about my plans for now", "radio silence from london lately"):
        assert not ini.asked_quiet("how's the war going?", answer), answer


def _plain(text, session, **_):
    if session.role == "chat":
        return Reply(is_error=True, error="success")
    if session.role == "quick":
        return {"messages": [{"to": "person", "text": "sure, here's what's up"}],
                "wants_plan_change": False}
    return {"messages": [], "wants_plan_change": False}


def test_397_review_dont_write_off_france_sets_no_quiet_end_to_end(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _plain, start=1_797_647_255.0)
    news.set("1939-10-09")
    ger.tick()
    w.log.post("person", "GER", "dont write off france yet", "1939-10-09")
    ger.tick()
    assert ger.initiative.quiet_reason("1939-11-01") == ""


def test_397_review_asking_us_to_talk_again_lifts_the_quiet(tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _plain, start=1_797_647_255.0)
    news.set("1939-10-09")
    ger.tick()
    ger.initiative.set_quiet("1939-10-09", 30)
    news.set("1939-10-20")
    w.log.post("person", "GER", "ok no need to keep it quiet anymore, what's happening?", "1939-10-20")
    ger.tick()
    assert ger.initiative.quiet_reason("1939-10-25") == ""


def test_397_review_the_reserved_line_to_the_persons_tag_passes_the_quiet():
    i = Initiative("GER", clock=Clock(1_797_647_255.0))
    i.set_quiet("1939-10-09", 30)
    kept, _held = i.admit([{"to": "POL", "text": "heads up, this one's on you"}], "1939-10-12",
                          reserved=True, person="POL")
    assert kept == [{"to": "POL", "text": "heads up, this one's on you"}]
    kept, _held = i.admit([{"to": "ENG", "text": "heads up"}], "1939-10-12", reserved=True,
                          person="POL")
    assert kept == []


def test_397_review_a_dodge_is_not_a_yes_and_unconfirmed_keeps_the_other_answer():
    for dodge in ("right now i'm only watching the west, ask me later",
                  "true story, i was busy with france lol",
                  "it is what it is, i only watch my own fronts", "exactly what i was wondering..."):
        assert F.agreed_premise(dodge, SOVIETS_Q, FACTS_1939, "GER") == [], dodge
    assert F.agreed_premise("right, they did", SOVIETS_Q, FACTS_1939, "GER") == [("soviets", "war")]
    out = F.unconfirm("yeah looks like it. anyway italy's in and britain's still holding")
    assert out.startswith(F.UNCONFIRMED) and "britain's still holding" in out
    assert F.unconfirm(SOVIETS_A) == F.UNCONFIRMED


def test_397_review_the_short_refrain_rule_spares_replies_and_idioms():
    assert V.repeated_phrase("yeah the eastern front is holding", ["eastern front is holding fine for now"],
                             short=False) is None
    assert V.repeated_phrase("gonna take a while to grind them down", ["this is gonna take a while"]) is None
    assert V.repeated_phrase("eh can't complain too much honestly", ["can't complain too much"]) is None
    assert V.repeated_phrase(SUPPLIES_2, [SUPPLIES_1]) is not None


def test_397_review_a_return_phrase_outside_a_quiet_does_not_skip_the_own_line_checks(
        tmp_path, monkeypatch):
    w, clock, news, ger = _ger(tmp_path, monkeypatch, _quick_quiet, start=1_797_648_602.0)
    assert "nobody asked you anything" in ger._own_voice(
        "yeah i'm back, supplies are drying up just like i said", "person")
