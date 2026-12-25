"""Chat accuracy after rehearsal 3 (a #371/#372 follow-up; the 12-18 audit, area chat-accuracy).

Rehearsal 3's GER told the person "soviets have been grabbing the baltic states" (chat id 24):
no line of the game showed it, and rehearsal 2 had made the same claim. Nothing checked a reply
before it went out, the war rule spoke only of wars with us, the ledger had no sign of how a
front moved ("france ... getting crushed" five months before France fell), the plan summary read
as fact in a speak turn that ran before the log had a date, the one unprompted line to the
person was a war bulletin, and nothing told the chat what a deal can be in HOI4.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

from hoi4_harness import chat_facts as F
from hoi4_harness import perception as P
from hoi4_harness import responder as R
from hoi4_harness import war_ledger as WL
from test_371_war_ledger import _lines

#: What GER's prompt showed in rehearsal 3 around chat id 24, cut down: the wars, Poland beaten,
#: the Soviet share of Poland.
FACTS = """## State of the war (live from the game log)
- At war with 3
  - front: FRA (since 1939-09-03)
  - no front: ENG, AST (since 1939-09-03)
- Capitulated to your side (beaten, no longer fighting): POL 1939-10-10
- [1939-10-29] handed 7 states to SOV: Bialystok, Lwow (you are not at war with them)
Anyone not named here is not at war with you."""


# --- (1) the check ------------------------------------------------------------------------------


def test_371_the_baltic_claim_has_nothing_behind_it():
    claims = F.unsupported("soviets have been grabbing the baltic states", FACTS, "GER")
    assert claims == [("baltic states", "annex")]
    assert F.drop_unsupported("soviets have been grabbing the baltic states", FACTS, "GER") == ""


def test_371_claims_the_prompt_backs_pass():
    for line in ("poland fell weeks ago, france is next",
                 "britain jumped in on the 3rd",
                 "the soviets took their cut of poland and britain jumped in"):
        assert F.unsupported(line, FACTS, "GER") == [], line


def test_371_questions_hedges_negations_and_predictions_are_not_claims():
    for line in ("has romania joined?",
                 "britain hasn't jumped in", "romania will have joined by spring",
                 "if italy joined i'd be laughing"):
        assert F.unsupported(line, FACTS, "GER") == [], line


def test_371_a_hedge_in_our_own_line_is_still_the_claim():
    # the owner's rule: false information never goes out, not as a rumour either
    for line in ("i heard the soviets annexed the baltics",
                 "not sure but i heard soviets grabbed the baltics",
                 "soviets probably grabbed the baltics", "looks like the soviets grabbed the baltics"):
        assert F.unsupported(line, FACTS, "GER") != [], line
        assert F.drop_unsupported(line, FACTS, "GER") == "", line
    # what another player hedges still backs nothing, and their hedged question carries no premise
    assert F.asserted("i heard the soviets annexed latvia") == ""


def test_371_only_the_sentence_with_the_claim_is_dropped():
    # The whole sentence since #550: a clause cut left rehearsal 9's "Our Italian, and Hungary
    # joined the Axis on 1 September."
    line = "poland's done. soviets grabbed the baltics too, still waiting on you"
    assert F.unsupported(line, FACTS, "GER") == [("the baltics", "annex")]
    assert F.drop_unsupported(line, FACTS, "GER") == "poland's done."


def test_371_a_lately_elsewhere_line_backs_a_third_party_claim():
    facts = FACTS + "\n- Lately elsewhere: 1940-06-15 SOV annexed LIT"
    assert F.unsupported("soviets have been grabbing the baltic states", facts, "GER") == []


# --- (1) the check in the responder: one send-back, then cut or dropped -----------------------------


def _world(tmp_path, monkeypatch, chat, person="HAI"):
    from test_baked_chat import News, World

    w = World(tmp_path, monkeypatch, person=person, llm=())
    p = P.Perception(None, "GER")
    r = w.responder("GER", chat, news=News(), perception=p)
    p.set_interest(r.interest)
    p.feed(_lines("1939-11-01"))
    return w, r, p


def test_371_an_unbacked_claim_goes_back_once_and_the_fixed_line_is_sent(tmp_path, monkeypatch):
    def chat(text, session, **_):
        if "were not sent" in text:
            assert "nothing you were shown" in text and "baltic states" in text
            return {"messages": [{"to": "person", "text": "no idea what stalin's doing up north"}],
                    "wants_plan_change": False}
        return {"messages": [{"to": "person", "text": "soviets have been grabbing the baltic states"}],
                "wants_plan_change": False}

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "what are the soviets up to?")
    result = r.chat_turn()
    assert len(r.chat_session.prompts) == 2
    assert [s.message.text for s in result.sent] == ["no idea what stalin's doing up north"]


def test_371_a_second_unbacked_answer_is_cut_not_sent_back_again(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "person",
                              "text": "soviets grabbed the baltics, anyway you're next"}],
                "wants_plan_change": False}

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "what are the soviets up to?")
    result = r.chat_turn()
    assert len(r.chat_session.prompts) == 2              # one send-back, no loop
    # Since #550 a cut drops the whole sentence; since the owner's ruling a line left with
    # nothing true is dropped, not hedged ("not sure but i heard ..." still passed it on).
    texts = [s.message.text for s in result.sent]
    assert not any("baltic" in t or "heard" in t for t in texts), texts
    assert len(texts) == 1 and texts[0].startswith(R.HONEST_UNSURE[:-1]), texts


def test_371_a_line_left_with_nothing_is_dropped_and_the_harness_says_it_is_not_sure(tmp_path, monkeypatch):
    # The owner does not want false information passed on, hedged or not: the one-sentence line
    # whose only claim nothing backs is dropped, and the question it leaves owed gets the
    # harness's status line, which never repeats the claim.
    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "soviets grabbed the baltics"}],
                "wants_plan_change": False}

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "what are the soviets up to?")
    result = r.chat_turn()
    texts = [s.message.text for s in result.sent]
    assert len(texts) == 1 and texts[0].startswith("[harness status] not sure right now"), texts
    assert "baltic" not in texts[0] and "heard" not in texts[0]
    assert not any("baltic" in m.text for m in w.log.messages())      # nothing in the chat log either
    # it answers the person's line, and the turn is done: nothing left unread
    assert result.sent[0].message.to == "person"


def test_371_a_dropped_line_with_a_true_one_beside_it_sends_only_the_true_one(tmp_path, monkeypatch):
    # nothing owed is left unanswered, so no harness line: only the true line goes out
    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "soviets grabbed the baltics"},
                             {"to": "person", "text": "poland capitulated weeks ago"}],
                "wants_plan_change": False}

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "what's new?")
    result = r.chat_turn()
    assert [s.message.text for s in result.sent] == ["poland capitulated weeks ago"]


def test_371_a_hedge_the_model_writes_goes_back_once_then_is_dropped(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "i heard the soviets grabbed the baltics"}],
                "wants_plan_change": False}

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "what are the soviets up to?")
    result = r.chat_turn()
    assert len(r.chat_session.prompts) == 2                   # sent back, not let through
    texts = [s.message.text for s in result.sent]
    assert len(texts) == 1 and texts[0].startswith("[harness status] not sure right now"), texts
    assert not any("baltic" in m.text for m in w.log.messages())


def test_371_two_questions_one_answer_dropped_the_other_still_gets_a_line(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "poland capitulated weeks ago"},
                             {"to": "person", "text": "soviets grabbed the baltics"}],
                "wants_plan_change": False}

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "how's poland?")
    w.log.post("person", "GER", "what are the soviets up to?")
    result = r.chat_turn()
    texts = [s.message.text for s in result.sent]
    assert texts[0] == "poland capitulated weeks ago"
    assert len(texts) == 2 and texts[1].startswith("[harness status] not sure right now about"), texts
    assert "soviet" in texts[1] and "baltic" not in texts[1]
    assert getattr(r._turn_looks, "dropped", None) is None     # nothing carried to the next turn


def test_371_a_true_answer_from_the_quick_turn_needs_no_harness_line(tmp_path, monkeypatch):
    def chat(text, session, **_):
        if session is not None and "quick" in str(getattr(session, "name", "")):
            return {"messages": [{"to": "person", "text": "poland capitulated weeks ago"}],
                    "wants_plan_change": False}
        return {"messages": [{"to": "person", "text": "soviets grabbed the baltics"}],
                "wants_plan_change": False}

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    r.quick_session.name = "quick"
    w.log.post("person", "GER", "anything new?")
    result = r.chat_turn()
    texts = [s.message.text for s in result.sent]
    assert len(r.quick_session.prompts) >= 1                  # the quick turn answered in its place
    assert texts == ["poland capitulated weeks ago"], texts


def test_371_the_send_back_never_asks_for_a_hedge():
    note = F.note([("the baltics", "annex")])
    assert "drop it" in note and "hedge" not in note
    assert not hasattr(F, "hedge")


def test_371_a_backed_claim_goes_out_first_time(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "poland capitulated weeks ago"}],
                "wants_plan_change": False}

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "how's poland?")
    result = r.chat_turn()
    assert len(r.chat_session.prompts) == 1
    assert [s.message.text for s in result.sent] == ["poland capitulated weeks ago"]


def test_371_a_speak_line_is_checked_too(tmp_path, monkeypatch):
    def chat(text, session, **_):
        if "were not sent" in text:
            return {"messages": [], "wants_plan_change": False}
        return {"messages": [{"to": "global", "text": "romania joined the axis today"}],
                "wants_plan_change": False}

    _w, r, _p = _world(tmp_path, monkeypatch, chat)
    result = r.speak_turn(["a regular look"])
    assert result.sent == [] and len(r.speak_session.prompts) == 2


# --- (2) the rule speaks of third parties -------------------------------------------------------------


def test_371_the_war_rule_says_third_party_moves_come_only_from_lately_elsewhere_and_the_news():
    third = "What other countries did to each other"
    assert third in WL.RULE and "Lately elsewhere" in WL.RULE
    done = WL.block("GER", enemies={"FRA": True}, since={}, capitulated={})
    partial = WL.block("GER", enemies={"FRA": True}, since={}, capitulated={}, complete=False)
    assert third in done[-1] and third in partial[-1]


# --- (3) front progress in the chat and speak ledger -----------------------------------------------


def _front_history(run_dir):
    blank = {"gained": 0, "lost": 0, "gained_states": 0, "lost_states": 0}
    data = {"version": 1, "since": {"FRA": "1939-10-01", "ENG": "1939-09-01"}, "open": {}, "closed": [],
            "snapshots": [
                {"date": "1939-09-01", "fronts": {"FRA": {**blank, "baseline": True},
                                                  "ENG": {**blank, "baseline": True}}},
                {"date": "1939-10-01", "fronts": {
                    "FRA": {**blank, "gained": 12, "gained_states": 3, "baseline": False,
                            "taken": [], "lost_set": []},
                    "ENG": {**blank, "baseline": False, "taken": [], "lost_set": []}}}]}
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "front_history.json").write_text(json.dumps(data), encoding="utf-8")


def _quiet(text, session, **_):
    return {"messages": [], "wants_plan_change": False} if session.role != "plan" else \
        {"rules": [], "summary": ""}


def test_371_chat_and_speak_prompts_say_how_each_front_moved(tmp_path, monkeypatch):
    w, r, _p = _world(tmp_path, monkeypatch, _quiet)
    _front_history(r.run_dir)
    w.log.post("person", "GER", "how's france going?")
    r.chat_turn()
    r.speak_turn(["a regular look"])
    for prompt in (r.chat_session.prompts[-1], r.speak_session.prompts[-1]):
        war = prompt.split("## State of the war (live from the game log)", 1)[1]
        assert "How your fronts moved (your own map, from the saves up to 1939-10-01" in war
        assert "vs FRA: over 30 days you took 12 provinces (3 states) and lost 0" in war
        assert "vs ENG: no province changed hands in 30 days" in war
        assert "POL" not in war.split("How your fronts moved", 1)[1].split("\n- ", 1)[0]
    r.queue_plan("first look")
    r.run_pending_job()
    assert "How your fronts moved" not in r.plan_session.prompts[-1]


def test_371_a_front_history_from_far_before_today_is_not_shown():
    hist = SimpleNamespace(snapshots=[{"date": "1939-01-01", "fronts": {}},
                                      {"date": "1939-02-01", "fronts": {"FRA": {}}}], since={})
    assert WL.front_lines(hist, {"FRA": True}, "1939-11-01") == []


# --- (4) the plan summary is intent; no speak before the log has a date --------------------------


def test_371_the_plan_summary_is_labelled_as_intent_in_chat_and_speak(tmp_path, monkeypatch):
    w, r, _p = _world(tmp_path, monkeypatch, _quiet)
    w.log.post("person", "GER", "what's the plan?")
    r.chat_turn()
    r.speak_turn(["a regular look"])
    for prompt in (r.chat_session.prompts[-1], r.speak_session.prompts[-1]):
        assert "Your plan's summary (what you intend; none of it has happened unless the State of " \
               "the war says so): hold" in prompt


def test_371_no_speak_turn_before_perception_has_dated_the_game(tmp_path, monkeypatch):
    from test_baked_chat import News, World

    w = World(tmp_path, monkeypatch, person="HAI", llm=())
    p = P.Perception(None, "GER")
    r = w.responder("GER", _quiet, news=News(), perception=p)
    p.set_interest(r.interest)
    assert r._may_speak() is False            # rehearsal 3: the first speak ran before any LLMB line
    r.pending_key = [("1939-08-15", "a diplomacy check")]
    assert r.tick()["speak"] is None and r.speak_session.prompts == []
    p.feed(_lines("1939-09-05"))
    assert r._may_speak() is True
    r.perception = SimpleNamespace(dating=True)
    assert r._may_speak() is True


# --- (5) the person's relation and a line aimed at an enemy ---------------------------------------


def test_371_speak_marks_a_person_at_peace_and_asks_for_no_threat(tmp_path, monkeypatch):
    _w, r, _p = _world(tmp_path, monkeypatch, _quiet, person="HAI")
    prompt = r.speak_prompt(["a regular look"])
    assert "person (they play HAI, not at war with you)" in prompt
    assert "aim the line at them" not in prompt


# --- (6) what a deal can be ---------------------------------------------------------------------------


def test_371_chat_and_plan_system_text_say_what_a_deal_can_mean(tmp_path, monkeypatch):
    _w, r, _p = _world(tmp_path, monkeypatch, _quiet)
    for role in ("chat", "plan"):
        text = r.system_text(role)
        assert "avoid-war or befriend directive" in text, role
        assert "there is no negotiated or white peace" in text, role
        assert "capitulates and a peace conference" in text, role
        assert "volunteers or lend-lease" in text and "docking rights" in text, role


# --- (7) the review of #387: whose deed, what counts as heard, one event per part, what was seen --------


def test_371_our_own_annexation_is_not_a_claim_about_the_country_we_took():
    for line in ("we swallowed czechoslovakia without a shot", "germany annexed austria",
                 "austria was annexed by us back in 38", "we declared war on denmark"):
        assert F.unsupported(line, FACTS, "GER") == [], line
        assert F.drop_unsupported(line, FACTS, "GER") == line, line
    # Someone else's deed with us as the object is still checked, and so is a fall.
    assert F.unsupported("the soviets annexed latvia", FACTS, "GER") == [("latvia", "annex")]
    assert F.unsupported("we knocked out denmark", FACTS, "GER") == [("denmark", "fall")]


def test_371_a_question_or_denial_from_the_person_backs_nothing():
    assert F.asserted("did the soviets annex latvia?") == ""
    assert F.asserted("romania never joined anything lol") == ""
    assert F.asserted("france folded. what now?") == "france folded."


def test_371_a_news_line_backs_each_event_on_its_own():
    news = ("Since you last looked (wars first, newest first): war: GER declared war on FRA; "
            "POL capitulated; ITA annexed ALB.")
    for line, claim in (("france capitulated", ("france", "fall")),
                        ("italy capitulated", ("italy", "fall")),
                        ("france annexed albania", ("france", "annex"))):
        assert F.unsupported(line, news, "GER") == [claim], line
    for line in ("poland capitulated", "italy annexed albania", "france declared war"):
        assert F.unsupported(line, news, "GER") == [], line
    # A part keeps its line's label: the second group of a war list is still a war.
    facts = "  - no front: ENG, AST (since 1939-09-03); DEN (since 1940-01-28)"
    assert F.unsupported("denmark declared war on us", facts, "GER") == []


def test_371_the_persons_question_does_not_back_the_answer(tmp_path, monkeypatch):
    def chat(text, session, **_):
        if "were not sent" in text:
            return {"messages": [{"to": "person", "text": "no clue honestly"}],
                    "wants_plan_change": False}
        return {"messages": [{"to": "person", "text": "yeah the soviets annexed latvia"}],
                "wants_plan_change": False}

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    w.log.post("person", "GER", "did the soviets annex latvia?")
    result = r.chat_turn()
    assert len(r.chat_session.prompts) == 2
    assert [s.message.text for s in result.sent] == ["no clue honestly"]


def test_371_what_the_plan_job_reported_backs_a_chat_line(tmp_path, monkeypatch):
    def chat(text, session, **_):
        return {"messages": [{"to": "person", "text": "italy joined us last week"}],
                "wants_plan_change": False}

    w, r, _p = _world(tmp_path, monkeypatch, chat)
    r.plan_news = ["ITA joined GER's faction"]
    w.log.post("person", "GER", "who's with you?")
    result = r.chat_turn()
    assert len(r.chat_session.prompts) == 1
    assert [s.message.text for s in result.sent] == ["italy joined us last week"]


def test_371_a_world_event_seen_earlier_still_backs_a_line_after_it_ages_out(tmp_path, monkeypatch):
    def chat(text, session, **_):
        line = ("yeah stalin swallowed latvia back in october" if "and up north" in text
                else "the soviets annexed latvia")
        return {"messages": [{"to": "person", "text": line}], "wants_plan_change": False}

    w, r, p = _world(tmp_path, monkeypatch, chat)
    p.ledger.world.append(("1939-10-20", "SOV annexed LAT"))
    w.log.post("person", "GER", "anything new?")
    r.chat_turn()
    assert "SOV annexed LAT" in r.chat_session.prompts[0]
    p.ledger.world.clear()                      # five newer events pushed it out
    w.log.post("person", "GER", "and up north?")
    n = len(r.chat_session.prompts)
    result = r.chat_turn()
    assert "SOV annexed LAT" not in r.chat_session.prompts[n]
    assert len(r.chat_session.prompts) == n + 1
    assert [s.message.text for s in result.sent] == ["yeah stalin swallowed latvia back in october"]
